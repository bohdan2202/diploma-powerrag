import json
import os
from PIL import Image
from dotenv import load_dotenv

load_dotenv()

# НАЛАШТУВАННЯ МОДЕЛЕЙ (ТУМБЛЕР ПРОВАЙДЕРІВ)

# ВАРІАНТ 1: GEMINI 
import google.generativeai as genai

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
if not GEMINI_API_KEY:
    raise ValueError("GEMINI_API_KEY не знайдено! Перевір файл .env")

genai.configure(api_key=GEMINI_API_KEY)

TEXT_MODEL_GEMINI = genai.GenerativeModel('gemini-3.5-flash')
VISION_MODEL_GEMINI = genai.GenerativeModel('gemini-3.5-flash')

def generate_text(prompt):
    """Обгортка для виклику текстової моделі Gemini"""
    response = TEXT_MODEL_GEMINI.generate_content(prompt)
    return response.text

def generate_vision(prompt, image):
    """Обгортка для виклику моделі комп'ютерного зору Gemini"""
    response = VISION_MODEL_GEMINI.generate_content([prompt, image])
    return response.text


# ВАРІАНТ 2: OPENROUTER (Llama, Claude, Mistral) 

# from openai import OpenAI
# 
# OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY")
# if not OPENROUTER_API_KEY:
#     raise ValueError("OPENROUTER_API_KEY не знайдено! Перевір файл .env")
# 
# openrouter_client = OpenAI(
#     base_url="https://openrouter.ai/api/v1",
#     api_key=OPENROUTER_API_KEY,
# )
# 
# OPENROUTER_TEXT_MODEL = "meta-llama/llama-3-8b-instruct"
# OPENROUTER_VISION_MODEL = "meta-llama/llama-3.2-90b-vision-instruct"
# 
# def generate_text(prompt):
#     response = openrouter_client.chat.completions.create(
#         model=OPENROUTER_TEXT_MODEL,
#         messages=[{"role": "user", "content": prompt}]
#     )
#     return response.choices[0].message.content
#
# def generate_vision(prompt, image):
#     # Для OpenRouter/OpenAI картинку треба конвертувати в base64
#     import base64
#     import io
#     buffered = io.BytesIO()
#     image.save(buffered, format="PNG")
#     img_str = base64.b64encode(buffered.getvalue()).decode("utf-8")
#     
#     response = openrouter_client.chat.completions.create(
#         model=OPENROUTER_VISION_MODEL,
#         messages=[{
#             "role": "user",
#             "content": [
#                 {"type": "text", "text": prompt},
#                 {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_str}"}}
#             ]
#         }]
#     )
#     return response.choices[0].message.content


# ЧАСТИНА 1: АНАЛІЗ ТЕКСТУ (ОДИН ЗАПИТ)


def analyze_text(raw_text):
    """
    Відправляю сухий текст у LLM, щоб вона одночасно визначила тип документа 
    і розклала його по поличках згідно з нашою розширеною структурою.
    Цей JSON потім ідеально ляже у векторну базу для семантичного пошуку.
    """
    # Обрізаю текст, щоб не витрачати зайві токени (30к символів зазвичай вистачає для класифікації)
    text_snippet = raw_text[:30000] 
    
    prompt = f"""
    Ти — технічний асистент у науковій лабораторії, що займається водневими паливними комірками (PEMFC), електролізерами та суміжними технологіями.
    Проаналізуй текст документа і поверни результат ТІЛЬКИ у форматі валідного JSON, без жодних markdown-розміток (без ```json).
    
    Спочатку визнач категорію документа:
    1 - Звіт (лабораторна робота, результати експериментів, ВАХ, вимірювання).
    2 - Стаття (наукова публікація, теорія, огляд літератури, база знань).
    3 - Ненаукове сміття (рецепти, спам, художні тексти, чеки, КОШТОРИСИ, таблиці закупівель, фінансові звіти, специфікації з цінами, комерційні пропозиції).
    
    ВАЖЛИВЕ УТОЧНЕННЯ ЩОДО КАТЕГОРІЙ:
    Документ належить до Категорії 3 (сміття), ТІЛЬКИ ЯКЩО його ГОЛОВНА мета і структура — це перелік товарів для купівлі (кошторис) із зазначенням цін, кількості та постачальників. 
    АЛЕ якщо це повноцінна наукова стаття, звіт чи дослідження, у якому просто побіжно згадується вартість матеріалів, економічна доцільність або ціна обладнання — такий документ ЗАЛИШАЄТЬСЯ Категорією 1 або 2. 
    Оцінюй загальний сенс документа, а не лише наявність слів про гроші!

    КЛАСИФІКАЦІЯ ГАЛУЗІ (research_domain):
    Для Категорій 1 та 2 обов'язково визнач галузь дослідження, обравши строго ОДИН з цих варіантів, який найкраще підходить:
    - "Воднева енергетика" (паливні комірки, електролізери, водень, PEMFC)
    - "Матеріалознавство та антикорозійні покриття" (корозія, метали, сплави, масометрія, покриття)
    - "Загальна хімія"
    - "Інше"
    
    Якщо це Категорія 1, використовуй таку структуру JSON:
    {{
        "block_type": 1,
        "research_domain": "вибрана галузь зі списку вище",
        "keywords": "5-10 ключових слів хештегами через пробіл (наприклад: #PEMFC #30ХГСА #Корозія #ВАХ)",
        "date_and_author": "витягни дату і автора (наприклад: 10.02.2026 — Ім’я Призвище)",
        "experiment_type": "тип експерименту (наприклад: ВАХ паливної комірки)",
        "object_name": "об’єкт дослідження (наприклад: Adapta Stack)",
        "equipment": "обладнання (наприклад: стенд PEMFC, електролізер)",
        "mode": "режим роботи (наприклад: H2/O2, температура 28 °C)",
        "changing_parameter": "що змінювали (наприклад: витрата H2 — 20…60 мл/хв)",
        "main_result": "основний результат (наприклад: максимальна потужність — 149 мВт)",
        "conclusion": "головний висновок",
        "problems": "описані проблеми (наприклад: нестабільність тиску водню)",
        "related_files": "згадані пов'язані файли (протокол, Excel-таблиця, графік ВАХ)",
        "experiment_metrics": "витягни всі числові дані або текстові таблиці (струм, напруга, потужність), які є в тексті"
    }}
    
    Якщо це Категорія 2, використовуй таку структуру JSON:
    {{
        "block_type": 2,
        "research_domain": "вибрана галузь зі списку вище",
        "title": "назва документа",
        "doc_type": "тип документа (наукова стаття, посібник тощо)",
        "author_or_source": "автор(и) або джерело",
        "theme": "тематика (наприклад: PEMFC, водний менеджмент)",
        "conditions": "основні умови або параметри (вказуй тільки ті, які є в документі, напр. температура 80 °C)",
        "main_results": "основні результати дослідження",
        "main_conclusion": "основний висновок авторів",
        "practical_application": "поясни, чим цей документ може бути корисний для дослідників (наприклад: для вибору режимів роботи барботера)",
        "keywords": "ключові слова у форматі хештегів (наприклад: #PEMFC #Humidity)",
        "related_docs": "пов'язані документи (якщо згадані)",
        "what_it_explains": "коротко напиши, на яке питання цей документ може дати відповідь"
    }}
    
    Якщо якоїсь інформації немає в тексті, пиши "Не вказано". Не пиши ніяких вступних слів, тільки чистий JSON.
    
    Текст для аналізу:
    {text_snippet}
    """
    
    try:
        response_text = generate_text(prompt)
        clean_json_str = response_text.replace('```json', '').replace('```', '').strip()
        parsed_data = json.loads(clean_json_str)
        return parsed_data
        
    except Exception as e:
        print(f"Помилка при аналізі тексту: {e}")
        
        raise RuntimeError(f"Помилка API Gemini: {e}")


# ЧАСТИНА 2: АНАЛІЗ КАРТИНОК (VISION)


def analyze_image(image_path):
    """
    Цю функцію я викликаю з головного воркера ТІЛЬКИ для Звітів (block_type == 1).
    Вона отримує шлях до вже вирізаної і відфільтрованої картинки.
    """
    try:
        img = Image.open(image_path)
        
        prompt = """
        КРИТИЧНЕ ПРАВИЛО ФОРМАТУВАННЯ:
        Тобі АБСОЛЮТНО ЗАБОРОНЕНО використовувати розмітку LaTeX, математичні блоки та символи долара ($) у тексті! 
        Усі змінні, формули та одиниці вимірювання пиши виключно звичайним плоским текстом. 
        Наприклад: пиши U замість $U$, пиши мА/м2 замість $\text{мА/м}^2$, пиши r_1 замість $r_1$. 
        Якщо ти використаєш хоча б один символ $, система видасть критичну помилку!
        Ти — інженер-аналітик. Подивись на це зображення.
        Якщо це графік, схема, креслення або таблиця — детально опиши ключові показники, тренди або значення, які ти бачиш.
        Якщо це фотографія обладнання — коротко напиши, що це.
        Якщо це декоративна картинка, фон, фото тварини (наприклад, котика) або зображення, що не несе ніякої наукової або технічної інформації — поверни рівно одне слово: СМІТТЯ.
        """
        
        result_text = generate_vision(prompt, img).strip()
        
        # Перевіряю на сміття, ігноруючи регістр
        if "СМІТТЯ" in result_text.upper():
            return None # Повертаю None, щоб воркер зрозумів, що ці дані не треба додавати
            
        return result_text
        
    except Exception as e:
        print(f"Помилка при обробці картинки {image_path}: {e}")
        raise RuntimeError(f"Помилка API Gemini: {e}")