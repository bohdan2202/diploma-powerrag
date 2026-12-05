# worker.py
import os
import sys
import time
import json
import shutil
import logging
import requests
import hashlib
import subprocess
from dotenv import load_dotenv

# власні модулі для роботи з базою даних, парсингом документів та взаємодії з мовною моделлю
import db_core
import document_processor
import llm_service
import google_sync

# завантажую змінні оточення з .env файлу та дістаю токен Telegram-бота, який потрібен  для відправки реакцій на повідомлення користувачів
load_dotenv()
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")

# базове логування системи, щоб у консолі було чітко видно кожен мій крок та статус виконання завдань під час роботи воркера
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# прописую шляхи до робочих директорій. 
INCOMING_DIR = os.path.join("downloads", "incoming")
PROCESSED_DIR = os.path.join("downloads", "processed")
FAILED_DIR = os.path.join("downloads", "failed")
GARBAGE_DIR = os.path.join("downloads", "garbage")
IMAGES_DIR = os.path.join("downloads", "images")   

# проходжуся циклом по всіх визначених вище директоріях і автоматично створюю їх у файловій системі, якщо вони ще не існують
for directory in [INCOMING_DIR, PROCESSED_DIR, FAILED_DIR, GARBAGE_DIR, IMAGES_DIR]:
    os.makedirs(directory, exist_ok=True)


def calculate_file_hash(filepath):
    """
    Ця функція відповідає за генерацію MD5-хешу для конкретного файлу
    У ній я створюю унікальний "відбиток" документа, зчитуючи його невеликими порціями (по 4096 байт) 
    Такий підхід дозволяє ефективно працювати з оперативною пам'яттю, незалежно від загального розміру файлу, та повертати готовий шістнадцятковий рядок хешу
    """
    hasher = hashlib.md5()
    with open(filepath, 'rb') as f:
        for chunk in iter(lambda: f.read(4096), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def set_telegram_reaction(chat_id, message_id, emoji):
    """
    Ця функція відповідає за відправку HTTP-запиту безпосередньо до Telegram API для встановлення реакцій на повідомлення користувача
    формую JSON-навантаження з ID чату, ID повідомлення та потрібним емодзі 
    Тут також додав таймаут у 5 секунд на виконання запиту, щоб уникнути зависання всього воркера у випадку відсутності зв'язку із серверами Telegram
    """
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/setMessageReaction"
    
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "reaction": [{"type": "emoji", "emoji": emoji}],
        "is_big": False
    }
    
    try:
        requests.post(url, json=payload, timeout=5)
    except Exception as e:
        print(f"Помилка зміни реакції в Телеграм: {e}")


def process_single_file(meta_path):
    """
    Ця функція відповідає за основний конвеєр обробки одного документа: від його зчитування до фінального запису результатів у базу даних
    """
    # зчитую JSON-файл з метаданими, який був попередньо залишений ботом для поточного документа
    with open(meta_path, 'r', encoding='utf-8') as f:
        metadata = json.load(f)
    
    #  дістаю з метаданих оригінальну назву файлу, системну назву (або оригінальну, якщо системної немає), а також ідентифікатори чату та повідомлення
    original_file_name = metadata.get("original_file_name")
    system_file_name = metadata.get("system_file_name", original_file_name)
    chat_id = metadata.get("chat_id")
    message_id = metadata.get("message_id")
    
    # формую повний шлях до фізичного файлу документа в папці вхідних даних
    doc_path = os.path.join(INCOMING_DIR, system_file_name)
    
    #  перевіряю, чи дійсно фізичний файл існує за вказаним шляхом. Якщо його немає — я логую попередження і припиняю обробку
    if not os.path.exists(doc_path):
        logging.warning(f"Файл {system_file_name} не знайдено.")
        return False

    logging.info(f"Починаю обробку файлу: {original_file_name}")

    #починаю блок перехоплення можливих помилок (try-except) із самого початку логіки обробки, щоб гарантувати відмовостійкість воркера
    try:
        # ПЕРЕВІРКА НА ДУБЛІКАТИ
        #обчислюю хеш файлу, щоб перевірити його унікальність
        file_hash = calculate_file_hash(doc_path)
        logging.info(f"-> Хеш файлу: {file_hash}")
        
        # звертаюсь до базу даних, щоб дізнатися, чи оброблявся файл з таким хешем раніше. 
        # Якщо база лежить, помилка вилетить тут і буде перехоплена загальним блоком except
        if db_core.is_file_processed(file_hash):
            logging.info("-> Цей файл вже є в базі! Видаляю дублікат.")
            # Якщо файл виявився дублікатом, фізично видаляю його та відповідний файл метаданих, після чого ставлю реакцію "👌" у Telegram і завершую виконання
            os.remove(doc_path)
            os.remove(meta_path)
            if chat_id and message_id:
                set_telegram_reaction(chat_id, message_id, "👌")
            return True
       

        # встановлюю реакцію "блискавка", щоб сигналізувати користувачу про успішний старт активної фази обробки
        if chat_id and message_id:
            set_telegram_reaction(chat_id, message_id, "⚡")

        #  Парсинг тексту та таблиць
        logging.info("-> Парсинг тексту та таблиць...")
        #  передаю документ у модуль парсингу і витягую з нього "сирий" текст та дані експериментальних метрик (таблиці)
        parsed_doc = document_processor.process_document(doc_path)
        raw_text = parsed_doc["raw_text"]
        tables_data = parsed_doc["experiment_metrics"]
        
        #  LLM Аналіз
        logging.info("-> Аналіз тексту через LLM...")
        #  відправляю "сирий" текст до великої мовної моделі (LLM) для його смислового аналізу та визначення типу блоку
        llm_result = llm_service.analyze_text(raw_text)
        block_type = llm_result.get("block_type")
        
        #  Розподіл по категоріях
        # маршрутизую логіку залежно від того, який тип блоку розпізнала нейромережа.

        if block_type == 1:
            #  ЗАХИСТ ВІД /undo ПЕРЕД ЗАПИСОМ 
            if not os.path.exists(doc_path):
                logging.warning(f"⚠️ Файл {original_file_name} був скасований (/undo) під час роботи LLM. Скасовую запис у БД.")
                return True
            
            
            logging.info("-> Визначено як БЛОК 1 (Експеримент). Записую в базу...")
            experiment_id = db_core.insert_experiment(
                parsed_data=llm_result,
                original_file_name=original_file_name, 
                file_path=doc_path, 
                raw_text=raw_text,
                tables_data=tables_data,
                file_hash=file_hash,
                message_id=message_id  
            )
            
            # Якщо запис експерименту успішний (я отримав його ID), я ініціюю пошук та вирізання графіків і зображень із документа
            if experiment_id:
                logging.info("-> Шукаю та вирізаю графіки/картинки...")
                
                
                if not os.path.exists(doc_path):
                    logging.warning(f"⚠️ Файл {doc_path} зник (можливо, видалений через /undo). Зупиняю обробку картинок.")
                    return True 
                
                try:
                    # вказую парсеру правильну цільову директорію (IMAGES_DIR) для фізичного збереження знайдених картинок.
                    images_paths = document_processor.extract_images(doc_path, output_folder=IMAGES_DIR)
                    
                    #проходжуся по всіх знайдених зображеннях і по черзі відправляю їх на аналіз у Vision LLM.
                    for img_path in images_paths:
                        logging.info(f"--> Аналізую картинку {os.path.basename(img_path)} через Vision LLM...")
                        img_description = llm_service.analyze_image(img_path)
                        
                        if img_description: 
                            # Якщо модель повернула опис (картинка валідна),записую її шлях та опис у базу даних, прив'язуючи до поточного експерименту.
                            logging.info("--> Картинка валідна. Записую опис в базу...")
                            db_core.insert_image(
                                experiment_id=experiment_id,
                                image_path=img_path,
                                llm_description=img_description
                            )
                        else:
                            # Якщо модель не розпізнала змістовний графік (визначила як сміття),фізично видаляю цей файл зображення
                            logging.info("--> LLM визначила картинку як сміття. Видаляю файл.")
                            os.remove(img_path)
                except FileNotFoundError:
                     logging.warning("⚠️ Файл зник під час обробки картинок. Скасовано.")
                     return True
                        
        elif block_type == 2:
            # ЗАХИСТ ВІД /undo ПЕРЕД ЗАПИСОМ 
            if not os.path.exists(doc_path):
                logging.warning(f"⚠️ Файл {original_file_name} був скасований (/undo) під час роботи LLM. Скасовую запис у БД.")
                return True
            
            
            logging.info("-> Визначено як БЛОК 2 (База Знань / Стаття). Записую в базу...")
            db_core.insert_knowledge(
                parsed_data=llm_result,
                original_file_name=original_file_name, 
                file_path=doc_path, 
                raw_text=raw_text,
                file_hash=file_hash,
                message_id=message_id  
            )
            
        elif block_type == 3:
            # Цей блок відповідає за відбракування. Якщо документ класифіковано як сміття, я переношу сам файл та його метадані до директорії GARBAGE_DIR
            logging.info("-> Визначено як СМІТТЯ (Категорія 3). Переношу в garbage.")
            
            
            if os.path.exists(doc_path) and os.path.exists(meta_path):
                shutil.move(doc_path, os.path.join(GARBAGE_DIR, system_file_name))
                shutil.move(meta_path, os.path.join(GARBAGE_DIR, os.path.basename(meta_path)))
                # ставлю клоунську реакцію в Telegram, щоб повідомити користувача, що документ відхилено, і завершую роботу з цим файлом
                if chat_id and message_id:
                    set_telegram_reaction(chat_id, message_id, "🤡")
            return True 
            
        else:
            # Цей блок на випадок, якщо LLM повернула непередбачений тип блоку. Я просто логую це як попередження
            logging.warning(f"-> Невідомий тип блоку: {block_type}")

        #  Фінал: після успішної обробки я переміщую і документ, і його метадані до директорії успішно завершених файлів (PROCESSED_DIR)
        if os.path.exists(doc_path) and os.path.exists(meta_path):
            shutil.move(doc_path, os.path.join(PROCESSED_DIR, system_file_name))
            shutil.move(meta_path, os.path.join(PROCESSED_DIR, os.path.basename(meta_path)))
            logging.info(f"Файл {original_file_name} успішно оброблено!\n")
            
            # встановлюю реакцію "палець вгору" як фінальне підтвердження успіху для користувача.
            if chat_id and message_id:
                set_telegram_reaction(chat_id, message_id, "👍")

            logging.info("Новий запис додано! Оновлюю Google Таблицю...")
            try:
                google_sync.sync_to_google_sheets()
            except Exception as sync_e:
                logging.error(f"Помилка синхронізації після додавання: {sync_e}")
           
            
        return True

    except Exception as e:
        # У цьому блоці перехоплюю будь-які критичні помилки, які виникли під час всього процесу обробки документа
        error_message = str(e)
        logging.error(f"ПОМИЛКА при обробці {original_file_name}: {error_message}")
        
        if chat_id and message_id:
            # аналізую текст помилки і встановлюю відповідну реакцію в Telegram, щоб користувач розумів, на якому саме етапі (API, База, Парсинг) стався збій
            if "API Gemini" in error_message:
                set_telegram_reaction(chat_id, message_id, "🤯")  
            elif "Бази Даних" in error_message:
                set_telegram_reaction(chat_id, message_id, "🤬")  
            elif "парсингу" in error_message or "читання" in error_message or "розпакування" in error_message:
                set_telegram_reaction(chat_id, message_id, "🥴")  
            else:
                set_telegram_reaction(chat_id, message_id, "👎")  
            
        # За будь-яких умов помилки гарантовано переміщую проблемний файл і його метадані до папки FAILED_DIR, щоб уникнути зациклення на одному битому файлі
        if os.path.exists(doc_path) and os.path.exists(meta_path):
            shutil.move(doc_path, os.path.join(FAILED_DIR, system_file_name))
            shutil.move(meta_path, os.path.join(FAILED_DIR, os.path.basename(meta_path)))
        return False


def main():
    """
    Ця функція відповідає за точку входу — з неї починається  життя як процесу-воркера
    """
    logging.info("Ініціалізація бази даних...")
    # Тут намагаюсь проініціалізувати підключення до бази даних при старті. Якщо база "лежить", я перехоплюю виняток і повідомляю про це в логах.
    try:
        db_core.init_db() 
    except Exception as e:
        logging.error(f"Не вдалося ініціалізувати базу при старті: {e}")
    
    logging.info(f"Воркер запущено. Очікування файлів у {INCOMING_DIR}...")
    
    # Це головний безперервний цикл роботи. 
    while True:
        try:
            #  сканую директорію INCOMING_DIR на наявність нових файлів і відфільтровую серед них лише ті, що закінчуються на "_meta.json"
            files_in_dir = os.listdir(INCOMING_DIR)
            meta_files = [f for f in files_in_dir if f.endswith("_meta.json")]
            
            #  проходжуся по всіх знайдених файлах метаданих і по черзі передаю їхні шляхи у функцію process_single_file для повної обробки.
            for meta_file in meta_files:
                meta_path = os.path.join(INCOMING_DIR, meta_file)
                process_single_file(meta_path)

            # Перевіряю, чи з'явилися в БД записи без векторів (нові документи або правки після Excel-імпорту)
            if db_core.has_unvectorized_records():
                logging.info("Знайдено записи без векторів (embedding IS NULL). Запускаю vectorize_db.py...")
                try:
                    subprocess.run([sys.executable, "vectorize_db.py"], check=True)
                    logging.info("Векторизацію успішно завершено.")
                except Exception as vec_e:
                    logging.error(f"Помилка під час запуску vectorize_db.py: {vec_e}")
                
            # Після сканування і можливої обробки  зупиняюсь на 5 секунд, щоб не перевантажувати процесор
            time.sleep(5)
            
        except KeyboardInterrupt:
            # Якщо отримую сигнал переривання (наприклад, Ctrl+C від розробника), логую це і коректно завершую головний цикл
            logging.info("Воркер зупинено вручну.")
            break
        except Exception as e:
            # Якщо в головному циклі стається якась непередбачена критична помилка,  логую її та засинаю на 10 секунд перед наступною спробою
            logging.error(f"Помилка в головному циклі: {e}")
            time.sleep(10)


if __name__ == "__main__":
    main()