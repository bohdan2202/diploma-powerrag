import os
import psycopg2
from psycopg2.extras import Json
from dotenv import load_dotenv

# Завантажуємо змінні оточення (для паролів та налаштувань)
load_dotenv()


DB_HOST = os.environ.get("DB_HOST") 
DB_PORT = os.environ.get("DB_PORT") 
DB_NAME = os.environ.get("POSTGRES_DB")
DB_USER = os.environ.get("POSTGRES_USER")
DB_PASSWORD = os.environ.get("POSTGRES_PASSWORD")

def get_connection():
    """
    Створює і повертає підключення до бази даних PostgreSQL.
    Якщо база лежить, одразу викидає нашу кастомну помилку, яку чекає воркер!
    """
    try:
        return psycopg2.connect(
            host=DB_HOST,
            port=DB_PORT,
            dbname=DB_NAME,
            user=DB_USER,
            password=DB_PASSWORD
        )
    except Exception as e:
        
        raise RuntimeError(f"Помилка Бази Даних (Відсутнє підключення): {e}")

def init_db():
    """
    Ініціалізує базу даних: вмикає pgvector і створює таблиці для експериментів, зображень та бази знань
    """
    conn = get_connection()
    cur = conn.cursor()

    try:
        # Вмикаємо підтримку векторів перед створенням таблиць
        cur.execute("""
            CREATE EXTENSION IF NOT EXISTS vector;
        """)
        
        # 1. Таблиця для БЛОКУ 1 (Експерименти)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS block1_experiments (
                id SERIAL PRIMARY KEY,
                message_id BIGINT,
                file_hash VARCHAR(64) UNIQUE,
                original_file_name VARCHAR(255),
                file_path TEXT,
                research_domain VARCHAR(100) DEFAULT 'Воднева енергетика',
                date_and_author VARCHAR(255),
                experiment_type VARCHAR(255),
                object_name VARCHAR(255),
                equipment TEXT,
                mode TEXT,
                changing_parameter TEXT,
                main_result TEXT,
                conclusion TEXT,
                problems TEXT,
                related_files TEXT,
                raw_text TEXT,
                experiment_metrics JSONB,
                keywords TEXT,
                embedding vector(768),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # 2. Таблиця для КАРТИНОК Блоку 1
        cur.execute("""
            CREATE TABLE IF NOT EXISTS block1_images (
                id SERIAL PRIMARY KEY,
                experiment_id INTEGER REFERENCES block1_experiments(id) ON DELETE CASCADE,
                image_path TEXT,
                llm_description TEXT,
                embedding vector(768),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # 3. Таблиця для БЛОКУ 2 (База Знань)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS block2_knowledge (
                id SERIAL PRIMARY KEY,
                message_id BIGINT,
                file_hash VARCHAR(64) UNIQUE,
                original_file_name VARCHAR(255),
                file_path TEXT,
                research_domain VARCHAR(100) DEFAULT 'Воднева енергетика',
                title TEXT,
                doc_type VARCHAR(255),
                author_or_source VARCHAR(255),
                theme TEXT,
                conditions TEXT,
                main_results TEXT,
                main_conclusion TEXT,
                practical_application TEXT,
                keywords TEXT,
                related_docs TEXT,
                what_it_explains TEXT,
                raw_text TEXT,
                embedding vector(768),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.commit()
        print("База даних успішно ініціалізована (з підтримкою pgvector та research_domain)!")
    except Exception as e:
        print(f"Помилка при ініціалізації БД: {e}")
        conn.rollback()
        raise RuntimeError(f"Помилка Бази Даних (Ініціалізація): {e}") 
    finally:
        cur.close()
        conn.close()


def is_file_processed(file_hash):
    """
    Перевіряє, чи є файл із таким хешем у будь-якій з таблиць.
    Повертає True, якщо файл вже оброблявся.
    """
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            # Шукаємо відбиток у першій таблиці
            cur.execute("SELECT 1 FROM block1_experiments WHERE file_hash = %s", (file_hash,))
            if cur.fetchone():
                return True
                
            # Шукаємо відбиток у другій таблиці
            cur.execute("SELECT 1 FROM block2_knowledge WHERE file_hash = %s", (file_hash,))
            if cur.fetchone():
                return True
                
            return False
    except Exception as e:
        print(f"Помилка при перевірці хешу: {e}")
        raise RuntimeError(f"Помилка Бази Даних (Перевірка хешу): {e}") 
    finally:
        conn.close()



# ФУНКЦІЇ ДЛЯ ЗАПИСУ ДАНИХ (ВИКЛИКАЮТЬСЯ З WORKER.PY)

def insert_experiment(parsed_data, original_file_name, file_path, raw_text, tables_data, file_hash, message_id):
    """Записує розібраний звіт в Блок 1 і повертає його ID."""
    conn = get_connection()
    cur = conn.cursor()
    experiment_id = None
    
    query = """
        INSERT INTO block1_experiments (
            message_id, file_hash, original_file_name, file_path, research_domain, 
            date_and_author, experiment_type, object_name, equipment, mode, 
            changing_parameter, main_result, conclusion, problems, related_files, 
            raw_text, experiment_metrics, keywords
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id;
    """
    
    values = (
        message_id, 
        file_hash, 
        original_file_name, 
        file_path,
        parsed_data.get("research_domain", "Воднева енергетика"), # Дефолт, якщо LLM не впоралась
        parsed_data.get("date_and_author"), 
        parsed_data.get("experiment_type"),
        parsed_data.get("object_name"), 
        parsed_data.get("equipment"),
        parsed_data.get("mode"), 
        parsed_data.get("changing_parameter"),
        parsed_data.get("main_result"), 
        parsed_data.get("conclusion"),
        parsed_data.get("problems"), 
        parsed_data.get("related_files"),
        raw_text, 
        Json(tables_data),
        parsed_data.get("keywords", "")
    )
    
    try:
        cur.execute(query, values)
        experiment_id = cur.fetchone()[0]
        conn.commit()
    except Exception as e:
        print(f"Помилка запису експерименту: {e}")
        conn.rollback()
        raise RuntimeError(f"Помилка Бази Даних (Запис Блок 1): {e}")  
    finally:
        cur.close()
        conn.close()
        
    return experiment_id

def insert_image(experiment_id, image_path, llm_description):
    """Записує шлях до картинки та її опис, прив'язуючи до ID експерименту."""
    conn = get_connection()
    cur = conn.cursor()
    
    query = """
        INSERT INTO block1_images (experiment_id, image_path, llm_description)
        VALUES (%s, %s, %s);
    """
    
    try:
        cur.execute(query, (experiment_id, image_path, llm_description))
        conn.commit()
    except Exception as e:
        print(f"Помилка запису картинки: {e}")
        conn.rollback()
        raise RuntimeError(f"Помилка Бази Даних (Запис картинки): {e}")  
    finally:
        cur.close()
        conn.close()

def insert_knowledge(parsed_data, original_file_name, file_path, raw_text, file_hash, message_id):
    """Записує наукову статтю в Блок 2."""
    conn = get_connection()
    cur = conn.cursor()
    
    query = """
        INSERT INTO block2_knowledge (
            message_id, file_hash, original_file_name, file_path, research_domain, 
            title, doc_type, author_or_source, theme, conditions, main_results, 
            main_conclusion, practical_application, keywords, related_docs, 
            what_it_explains, raw_text
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
    """
    
    values = (
        message_id, 
        file_hash, 
        original_file_name, 
        file_path,
        parsed_data.get("research_domain", "Воднева енергетика"), # Дефолт, якщо LLM не впоралась
        parsed_data.get("title"), 
        parsed_data.get("doc_type"),
        parsed_data.get("author_or_source"), 
        parsed_data.get("theme"),
        parsed_data.get("conditions"), 
        parsed_data.get("main_results"),
        parsed_data.get("main_conclusion"), 
        parsed_data.get("practical_application"),
        parsed_data.get("keywords"), 
        parsed_data.get("related_docs"),
        parsed_data.get("what_it_explains"), 
        raw_text
    )
    
    try:
        cur.execute(query, values)
        conn.commit()
    except Exception as e:
        print(f"Помилка запису в базу знань: {e}")
        conn.rollback()
        raise RuntimeError(f"Помилка Бази Даних (Запис Блок 2): {e}")  
    finally:
        cur.close()
        conn.close()

def has_unvectorized_records():
    """
    Швидко перевіряє, чи є у будь-якій таблиці записи без вектора (embedding IS NULL).
    Повертає True, якщо потрібно запустити векторизацію.
    """
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            for table in ("block1_experiments", "block2_knowledge", "block1_images"):
                cur.execute(f"SELECT 1 FROM {table} WHERE embedding IS NULL LIMIT 1;")
                if cur.fetchone():
                    return True
            return False
    except Exception as e:
        print(f"Помилка перевірки неіндексованих записів: {e}")
        return False
    finally:
        conn.close()