# bot.py
import os
import json
import asyncio
import logging
import glob
import psycopg2
from datetime import datetime
from aiogram import Bot, Dispatcher, types, F
from aiogram.types import ReactionTypeEmoji, FSInputFile 
from aiogram.filters.command import Command
from dotenv import load_dotenv 
import google_sync
import orchestrator_RAG
from excel_handler import export_data_to_excel, import_data_from_excel

load_dotenv()
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
ADMIN_IDS_STR = os.getenv("ADMIN_IDS", "")
ADMIN_IDS = [x.strip() for x in ADMIN_IDS_STR.split(",") if x.strip()]

if not BOT_TOKEN:
    raise ValueError("Токен бота не знайдено. Перевір файл .env!")

if not ADMIN_IDS:
    logging.warning("ADMIN_IDS не знайдено в .env! Ніхто не зможе керувати доступом.")

bot = Bot(token=BOT_TOKEN) 
dp = Dispatcher() 

# Налаштування папок
BASE_DIR = "downloads"
INCOMING_DIR = os.path.join(BASE_DIR, "incoming")
PROCESSED_DIR = os.path.join(BASE_DIR, "processed")
FAILED_DIR = os.path.join(BASE_DIR, "failed")
GARBAGE_DIR = os.path.join(BASE_DIR, "garbage")
IMAGES_DIR = os.path.join(BASE_DIR, "images")
DB_BACKUPS_DIR = os.path.join(BASE_DIR, "db_backups")
EXCEL_DIR = os.path.join(BASE_DIR, "excel")

for directory in [INCOMING_DIR, PROCESSED_DIR, FAILED_DIR, GARBAGE_DIR, IMAGES_DIR, DB_BACKUPS_DIR, EXCEL_DIR]:
    os.makedirs(directory, exist_ok=True)

ALLOWED_EXTENSIONS = {'.pdf', '.docx'}
WHITELIST_FILE = "whitelist.json"

def get_whitelist():
    if not os.path.exists(WHITELIST_FILE):
        return []
    with open(WHITELIST_FILE, "r") as f:
        return json.load(f)

def save_whitelist(whitelist):
    with open(WHITELIST_FILE, "w") as f:
        json.dump(whitelist, f)

@dp.message(Command("add_user"))
async def cmd_add_user(message: types.Message):
    if str(message.from_user.id) not in ADMIN_IDS:
        return 
    parts = message.text.split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("⚠️ Використання: `/add_user <ID_користувача>`", parse_mode="Markdown")
        return
    new_id = int(parts[1])
    whitelist = get_whitelist()
    if new_id not in whitelist:
        whitelist.append(new_id)
        save_whitelist(whitelist)
        await message.answer(f"✅ Користувача `{new_id}` успішно додано до білого списку!", parse_mode="Markdown")
    else:
        await message.answer(f"ℹ️ Користувач `{new_id}` вже має доступ.", parse_mode="Markdown")

@dp.message(Command("remove_user"))
async def cmd_remove_user(message: types.Message):
    if str(message.from_user.id) not in ADMIN_IDS:
        return 
    parts = message.text.split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("⚠️ Використання: `/remove_user <ID_користувача>`", parse_mode="Markdown")
        return
    remove_id = int(parts[1])
    whitelist = get_whitelist()
    if remove_id in whitelist:
        whitelist.remove(remove_id)
        save_whitelist(whitelist)
        await message.answer(f"🚫 Користувача `{remove_id}` видалено з білого списку.", parse_mode="Markdown")
    else:
        await message.answer(f"ℹ️ Користувача `{remove_id}` немає у списку.", parse_mode="Markdown")

@dp.message(Command("undo", "delete"))
async def cmd_undo(message: types.Message):
    if not message.reply_to_message or not message.reply_to_message.document:
        try: await message.delete() 
        except: pass
        return
    original_msg = message.reply_to_message
    user_id = message.from_user.id
    is_sender = (user_id == original_msg.from_user.id)
    is_admin = (str(user_id) in ADMIN_IDS)
    if not (is_sender or is_admin):
        try: await message.delete()
        except: pass
        return
        
    target_message_id = original_msg.message_id
    doc_name = original_msg.document.file_name
    sys_name = f"{target_message_id}_{doc_name}"
    meta_name = f"{os.path.splitext(sys_name)[0]}_meta.json"
    
    try:
        conn = psycopg2.connect(
            dbname=os.getenv("POSTGRES_DB"),
            user=os.getenv("POSTGRES_USER"),
            password=os.getenv("POSTGRES_PASSWORD"),
            host=os.getenv("DB_HOST"), 
            port=os.getenv("DB_PORT")   
        )
        cursor = conn.cursor()
        cursor.execute("DELETE FROM block1_experiments WHERE message_id = %s", (target_message_id,))
        cursor.execute("DELETE FROM block2_knowledge WHERE message_id = %s", (target_message_id,))
        conn.commit()
        cursor.close()
        conn.close()
    except Exception as e:
        logging.error(f"Помилка видалення з БД: {e}")
        
    for folder in [INCOMING_DIR, PROCESSED_DIR, FAILED_DIR, GARBAGE_DIR]:
        if os.path.exists(folder):
            file_path = os.path.join(folder, sys_name)
            meta_path = os.path.join(folder, meta_name)
            if os.path.exists(file_path):
                try: os.remove(file_path)
                except: pass
            if os.path.exists(meta_path):
                try: os.remove(meta_path)
                except: pass

    if os.path.exists(IMAGES_DIR):
        for img_path in glob.glob(os.path.join(IMAGES_DIR, f"{target_message_id}_*")):
            try: os.remove(img_path)
            except: pass

    try:
        await original_msg.react([ReactionTypeEmoji(emoji="🔥")])
        await message.delete()
        logging.info("Файл видалено з БД. Оновлюю Google Таблицю...")
        try: google_sync.sync_to_google_sheets()
        except Exception as sync_e: logging.error(f"Помилка синхронізації після видалення: {sync_e}")
    except Exception as e:
        logging.error(f"Не вдалося оновити реакції: {e}")

@dp.message(Command("start")) 
async def cmd_start(message: types.Message):
    user_id = message.from_user.id
    welcome_text = (
        "👋 *Привіт! Я — Plasmatec AI Bot.*\n"
        "Я автоматично аналізую лабораторні звіти, ВАХ та наукові статті.\n\n"
        "📂 *Як користуватись:*\n"
        "Просто надішліть мені файл у форматі PDF або DOCX.\n"
        "Якщо ви помилилися, зробіть Reply на свій файл і напишіть `/undo`.\n\n"
        "🔍 *Пошук по базі:*\n"
        "`/find <слово>` — швидкий і точний SQL-пошук (наприклад, прізвище або марка сталі).\n"
        "Або просто напишіть мені розгорнуте питання розмовною мовою, і я згенерую наукову відповідь за допомогою ШІ.\n\n"
        "📊 *Що означають мої реакції на ваші файли:*\n"
        "👀 — Файл прийнято, очікує в черзі.\n"
        "⚡ — Розпочато ШІ-аналіз та парсинг.\n"
        "👍 — Успіх! Дані додано до Бази Знань.\n"
        "🔥 — Файл та дані успішно видалені з системи.\n"
        "🐳 — Файл завеликий (ліміт Telegram 20 МБ).\n"
        "🤡 — Відхилено (ненауковий текст / сміття).\n"
        "🤯 — Помилка ШІ (проблеми з токенами Gemini).\n"
        "🤬 — Критична помилка Бази Даних.\n"
        "🥴 — Битий файл (неможливо прочитати).\n"
        "👎 — Невідома системна помилка.\n\n"
        f"Ваш Telegram ID: `{user_id}`"
    )
    if str(user_id) in ADMIN_IDS:
        welcome_text += (
            "\n\n👑 *Панель Адміністратора:*\n"
            "`/add_user <ID>` — Додати доступ\n"
            "`/remove_user <ID>` — Забрати доступ\n"
            "`/undo` (як Reply) — Видалити чужий файл\n"
            "`/export` — Вивантажити БД в Excel"
        )
    await message.answer(welcome_text, parse_mode="Markdown")

@dp.message(Command("export"))
async def cmd_export(message: types.Message):
    user_id = message.from_user.id
    if str(user_id) not in ADMIN_IDS and user_id not in get_whitelist():
        await message.answer("⛔ У вас немає прав для вивантаження бази даних.")
        return
    await message.answer("Збираю дані з бази, хвилинку... ⏳")
    export_path = os.path.join(EXCEL_DIR, "plasmatec_export.xlsx")
    try:
        conn = psycopg2.connect(
            dbname=os.getenv("POSTGRES_DB"),
            user=os.getenv("POSTGRES_USER"),
            password=os.getenv("POSTGRES_PASSWORD"),
            host=os.getenv("DB_HOST"), 
            port=os.getenv("DB_PORT")   
        )
        export_data_to_excel(conn, export_path)
        conn.close()
        doc = FSInputFile(export_path)
        await message.answer_document(doc, caption="Ось файл бази даних! 📝\n\n⚠️ Якщо будете редагувати, не змінюйте колонку 'id'.")
    except Exception as e:
        await message.answer(f"❌ Помилка при експорті: {e}")

@dp.message(F.document.file_name.endswith(".xlsx"))
async def handle_excel_import(message: types.Message, bot: Bot):
    user_id = str(message.from_user.id)
    file_name = message.document.file_name.lower()
    if not file_name.startswith("plasmatec_export"): return
    if user_id not in ADMIN_IDS:
        await message.answer("⛔ Тільки адміністратори мають право перезаписувати базу даних!")
        return
    await message.answer("Отримав файл! ⏱ Створюю резервну копію (Машина часу) та починаю оновлення... 🔄")
    try:
        file_id = message.document.file_id
        file = await bot.get_file(file_id)
        import_path = os.path.join(EXCEL_DIR, message.document.file_name)
        await bot.download_file(file.file_path, import_path)
        conn = psycopg2.connect(
            dbname=os.getenv("POSTGRES_DB"),
            user=os.getenv("POSTGRES_USER"),
            password=os.getenv("POSTGRES_PASSWORD"),
            host=os.getenv("DB_HOST"), 
            port=os.getenv("DB_PORT")   
        )
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_filename = f"plasmatec_export_backup_{timestamp}.xlsx"
        backup_path = os.path.join(DB_BACKUPS_DIR, backup_filename)
        export_data_to_excel(conn, backup_path)
        success = import_data_from_excel(conn, import_path)
        conn.close()
        if success:
            await message.answer(f"✅ Базу успішно оновлено!\n\n*(Резервну копію до змін збережено на сервері: {backup_filename})*")
            if os.path.exists(import_path): os.remove(import_path)
            try: google_sync.sync_to_google_sheets()
            except Exception as sync_e: logging.error(f"Помилка синхронізації після імпорту Excel: {sync_e}")
        else:
            await message.answer("❌ Файл відхилено: порушено структуру таблиці (немає колонки 'id') або сталася помилка БД.")
    except Exception as e:
        await message.answer(f"❌ Помилка при обробці файлу: {e}")

@dp.message(F.document) 
async def handle_document(message: types.Message):
    user_id = message.from_user.id
    if str(user_id) not in ADMIN_IDS and user_id not in get_whitelist():
        await message.answer("❌ *Доступ заборонено.*\nУ вас немає прав для завантаження файлів у базу даних. Зверніться до адміністраторів.", parse_mode="Markdown")
        return
    document = message.document 
    original_file_name = document.file_name 
    if document.file_size and document.file_size > 20 * 1024 * 1024:
        try: await message.react([ReactionTypeEmoji(emoji="🐳")]) 
        except: pass
        return
    file_ext = os.path.splitext(original_file_name)[1].lower() 
    if file_ext not in ALLOWED_EXTENSIONS: 
        await message.answer("⚠️ Я приймаю тільки файли у форматах .pdf або .docx")
        return 
    system_file_name = f"{message.message_id}_{original_file_name}"
    save_path = os.path.join(INCOMING_DIR, system_file_name)
    file_info = await bot.get_file(document.file_id) 
    await bot.download_file(file_info.file_path, save_path) 
    metadata = {
        "message_id": message.message_id,  
        "sender_name": message.from_user.full_name, 
        "chat_id": message.chat.id, 
        "chat_title": message.chat.title or "Особисті повідомлення", 
        "caption": message.caption or "", 
        "original_file_name": original_file_name, 
        "system_file_name": system_file_name      
    }
    json_path = os.path.join(INCOMING_DIR, f"{os.path.splitext(system_file_name)[0]}_meta.json")
    with open(json_path, "w", encoding="utf-8") as f: 
        json.dump(metadata, f, ensure_ascii=False, indent=4) 
    try: await message.react([ReactionTypeEmoji(emoji="👀")]) 
    except: pass

@dp.message(Command("find"), F.chat.type == "private")
async def cmd_find_sql(message: types.Message):
    user_id = message.from_user.id
    if str(user_id) not in ADMIN_IDS and user_id not in get_whitelist():
        await message.answer("❌ *Доступ заборонено.*", parse_mode="Markdown")
        return
    search_term = message.text.replace("/find", "").strip()
    if not search_term:
        await message.answer("⚠️ Напишіть слово для пошуку. Наприклад: `/find лазер`", parse_mode="Markdown")
        return
    await bot.send_chat_action(chat_id=message.chat.id, action="typing")
    try:
        loop = asyncio.get_running_loop()
        response_text = await loop.run_in_executor(
            None, orchestrator_RAG.process_chat_query, search_term, "sql"
        )
        try:
            await message.answer(response_text, parse_mode="Markdown")
        except Exception:
            # Запобіжник від кривого форматування
            await message.answer(response_text, parse_mode=None)
    except Exception as e:
        logging.error(f"Помилка SQL пошуку: {e}")
        await message.answer("❌ Виникла помилка при пошуку.")

@dp.message(F.text & ~F.text.startswith('/'), F.chat.type == "private")
async def handle_text_query(message: types.Message):
    user_id = message.from_user.id
    if str(user_id) not in ADMIN_IDS and user_id not in get_whitelist():
        await message.answer("❌ *Доступ заборонено.*", parse_mode="Markdown")
        return
    try: await message.react([ReactionTypeEmoji(emoji="⚡")])
    except: pass
    await bot.send_chat_action(chat_id=message.chat.id, action="typing")
    try:
        loop = asyncio.get_running_loop()
        response_text = await loop.run_in_executor(
            None, orchestrator_RAG.process_chat_query, message.text, "hybrid" 
        )
        try:
            await message.answer(response_text, parse_mode="Markdown")
        except Exception:
            # Запобіжник від кривого форматування від LLM
            await message.answer(response_text, parse_mode=None)
    except Exception as e:
        error_msg = str(e)
        logging.error(f"Помилка обробки текстового запиту: {error_msg}")
        if "API Gemini" in error_msg:
            try: await message.react([ReactionTypeEmoji(emoji="🤯")])
            except: pass
            await message.answer("🤯 *Помилка ШІ:*\nПеревищено ліміт безкоштовних запитів до Gemini або сервери Google тимчасово недоступні. Спробуйте трохи пізніше.", parse_mode="Markdown")
        else:
            try: await message.react([ReactionTypeEmoji(emoji="👎")])
            except: pass
            await message.answer("🤖 Виникла системна помилка при обробці запиту.", parse_mode="Markdown")

async def main(): 
    logging.basicConfig(level=logging.INFO)
    print(f"Бот успішно запущений! Папка для файлів: {INCOMING_DIR}") 
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot) 

if __name__ == "__main__": 
    asyncio.run(main())