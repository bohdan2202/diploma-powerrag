import os
import time
import psycopg2
from psycopg2.extras import DictCursor
from sentence_transformers import SentenceTransformer
from dotenv import load_dotenv

load_dotenv()

print("Завантаження моделі multilingual-e5-base...")
model = SentenceTransformer('intfloat/multilingual-e5-base')

DB_HOST = os.environ.get("DB_HOST")
DB_PORT = os.environ.get("DB_PORT")
DB_NAME = os.environ.get("POSTGRES_DB")
DB_USER = os.environ.get("POSTGRES_USER")
DB_PASS = os.environ.get("POSTGRES_PASSWORD")

if not all([DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASS]):
    raise ValueError("❌ Не всі змінні бази даних знайдені! Перевірте файл .env")

def get_db_connection():
    return psycopg2.connect(
        host=DB_HOST, port=DB_PORT, dbname=DB_NAME, user=DB_USER, password=DB_PASS
    )

def prepare_database(conn):
    """Примусово створює векторні колонки, якщо їх немає в існуючих таблицях"""
    print("🔧 Перевірка та відновлення векторних колонок у БД...")
    cursor = conn.cursor()
    try:
        cursor.execute("CREATE EXTENSION IF NOT EXISTS vector;")
        cursor.execute("ALTER TABLE block1_experiments ADD COLUMN IF NOT EXISTS embedding vector(768);")
        cursor.execute("ALTER TABLE block2_knowledge ADD COLUMN IF NOT EXISTS embedding vector(768);")
        cursor.execute("ALTER TABLE block1_images ADD COLUMN IF NOT EXISTS embedding vector(768);")
        conn.commit()
        print("✅ Векторні колонки готові!")
    except Exception as e:
        print(f"❌ Помилка створення колонок: {e}")
        conn.rollback()
    finally:
        cursor.close()

def create_smart_text(table_name, row):
    row_data = dict(row)
    
    if table_name == 'block1_experiments':
        parts = [
            f"Ключові слова: {row_data.get('keywords', '')}",
            f"Галузь: {row_data.get('research_domain', '')}",
            f"Тип експерименту: {row_data.get('experiment_type', '')}",
            f"Об'єкт: {row_data.get('object_name', '')}",
            f"Автори та дата: {row_data.get('date_and_author', '')}",
            f"Обладнання: {row_data.get('equipment', '')}",
            f"Режим: {row_data.get('mode', '')}",
            f"Змінюваний параметр: {row_data.get('changing_parameter', '')}",
            f"Результат: {row_data.get('main_result', '')}",
            f"Висновок: {row_data.get('conclusion', '')}",
            f"Проблеми: {row_data.get('problems', '')}"
        ]
        
    elif table_name == 'block2_knowledge':
        parts = [
            f"Ключові слова: {row_data.get('keywords', '')}",
            f"Галузь: {row_data.get('research_domain', '')}",
            f"Назва: {row_data.get('title', '')}",
            f"Тип документа: {row_data.get('doc_type', '')}",
            f"Автор або джерело: {row_data.get('author_or_source', '')}",
            f"Тема: {row_data.get('theme', '')}",
            f"Умови: {row_data.get('conditions', '')}",
            f"Результати: {row_data.get('main_results', '')}",
            f"Висновок: {row_data.get('main_conclusion', '')}",
            f"Застосування: {row_data.get('practical_application', '')}",
            f"Що пояснює: {row_data.get('what_it_explains', '')}"
        ]
        
    elif table_name == 'block1_images':
        desc = row_data.get('llm_description', '')
        parts = [f"Тип: Зображення. Опис: {desc}"] if desc else []
        
    else:
        parts = []

    valid_parts = []
    for part in parts:
        split_part = part.split(": ", 1)
        if len(split_part) == 2 and split_part[1].strip() and split_part[1].strip() != 'None':
            valid_parts.append(part)
            
    return ". ".join(valid_parts)

def update_vectors_for_table(conn, table_name):
    cursor = conn.cursor(cursor_factory=DictCursor)
    
    print(f"\nШукаю нові записи в таблиці {table_name}...")
    cursor.execute(f"SELECT * FROM {table_name} WHERE embedding IS NULL")
    records = cursor.fetchall()
    
    if not records:
        print("Всі вектори актуальні. Немає чого оновлювати.")
        return 0

    print(f"Знайдено {len(records)} записів для векторизації. Починаю обробку...")
    updated_count = 0
    start_time = time.time()

    for row in records:
        record_id = row['id']
        smart_text = create_smart_text(table_name, row)
        
        if not smart_text:
            continue
            
        formatted_text = f"passage: {smart_text}"
        vector = model.encode(formatted_text, normalize_embeddings=True).tolist()
        
        update_query = f"UPDATE {table_name} SET embedding = %s WHERE id = %s"
        cursor.execute(update_query, (vector, record_id))
        
        updated_count += 1
        
        if updated_count % 10 == 0:
            conn.commit()
            print(f"  Оброблено {updated_count}/{len(records)}...")

    conn.commit()
    end_time = time.time()
    cursor.close()
    
    print(f"✅ Готово! Згенеровано {updated_count} векторів за {end_time - start_time:.2f} сек.")
    return updated_count

def update_all_vectors():
    conn = get_db_connection()
    try:
        prepare_database(conn) # Створюємо колонки перед роботою!
        update_vectors_for_table(conn, 'block1_experiments')
        update_vectors_for_table(conn, 'block2_knowledge')
        update_vectors_for_table(conn, 'block1_images')
    except Exception as e:
        print(f"❌ Виникла помилка під час векторизації: {e}")
        conn.rollback()
    finally:
        conn.close()

if __name__ == "__main__":
    print("🚀 Запуск рушія векторизації...")
    update_all_vectors()