import os
import google.generativeai as genai
from dotenv import load_dotenv

load_dotenv()

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
if not GEMINI_API_KEY:
    raise ValueError("❌ GEMINI_API_KEY не знайдено! Перевір файл .env")


genai.configure(api_key=GEMINI_API_KEY)


GENERATOR_MODEL = genai.GenerativeModel('gemini-3.5-flash')

def create_answer(user_query: str, context_docs: list) -> str:
    """
    Приймає запит користувача та знайдені документи з бази.
    Генерує фінальну відповідь, спираючись виключно на наданий контекст.
    """
    if not context_docs:
        return "На жаль, у базі знань немає релевантної інформації для відповіді на це питання."

    context_text = "\n\n".join(context_docs)

    prompt = f"""
    Ти — професійний AI-асистент наукової лабораторії Plasmatec.
    Твоє завдання — дати розгорнуту, грамотну та зрозумілу відповідь на запитання користувача,
    використовуючи ВИКЛЮЧНО наданий контекст із нашої бази даних.

    ПРАВИЛА:
    1. Спирайся ТІЛЬКИ на факти з блоку "КОНТЕКСТ З БАЗИ". Нічого не вигадуй від себе.
    2. Якщо в контексті немає інформації для повноцінної відповіді, чесно скажи про це.
    3. Форматуй відповідь красиво: використовуй марковані списки, виділяй жирним ключові терміни.
    4. Ніколи не пиши фрази типу "Згідно з наданим контекстом". Відповідай природно, як експерт.
    5. ОБОВ'ЯЗКОВО в самому кінці своєї відповіді додай блок "📚 **Джерела:**" і виведи маркованим списком оригінальні назви файлів, з яких ти взяв інформацію (у контексті вони йдуть після слова "Файл:").

    КОНТЕКСТ З БАЗИ:
    {context_text}

    ЗАПИТАННЯ КОРИСТУВАЧА: 
    {user_query}
    """

    try:
        response = GENERATOR_MODEL.generate_content(prompt)
        return response.text.strip()
        
    except Exception as e:
        print(f"Помилка генерації (Gemini): {e}")
        raise RuntimeError(f"Помилка API Gemini при генерації відповіді: {e}")