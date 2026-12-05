import os
import json  
import psycopg2
from psycopg2.extras import DictCursor
from sentence_transformers import SentenceTransformer
from dotenv import load_dotenv

# Завантажуємо змінні з .env
load_dotenv()


DB_HOST = os.environ.get("DB_HOST") 
DB_PORT = os.environ.get("DB_PORT")
DB_NAME = os.environ.get("POSTGRES_DB")
DB_USER = os.environ.get("POSTGRES_USER")
DB_PASS = os.environ.get("POSTGRES_PASSWORD")

if not all([DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASS]):
    raise ValueError("❌ Не всі змінні бази даних знайдені! Перевір файл .env")

print("Завантаження моделі multilingual-e5-base для пошуку...")
model = SentenceTransformer('intfloat/multilingual-e5-base')

def get_connection():
    return psycopg2.connect(
        host=DB_HOST, port=DB_PORT, dbname=DB_NAME, user=DB_USER, password=DB_PASS
    )

def sql_keyword_search(search_term: str, limit: int = 5) -> list:
    """
    СЦЕНАРІЙ 1: Прямий пошук по ключових словах.
    """
    conn = get_connection()
    cursor = conn.cursor(cursor_factory=DictCursor)
    
    search_pattern = f"%{search_term}%"
    results = []
    
    try:
        # Пошук по Експериментах
        cursor.execute("""
            SELECT 'Експеримент' as source_type, original_file_name, object_name as title, date_and_author as author_or_source 
            FROM block1_experiments 
            WHERE CONCAT_WS(' ', 
                research_domain, experiment_type, object_name, 
                date_and_author, equipment, mode, changing_parameter, 
                main_result, conclusion, problems
            ) ILIKE %s
            LIMIT %s
        """, (search_pattern, limit))
        results.extend([dict(row) for row in cursor.fetchall()])

        # Пошук по Статтях
        cursor.execute("""
            SELECT 'Стаття' as source_type, original_file_name, title, author_or_source 
            FROM block2_knowledge 
            WHERE CONCAT_WS(' ', 
                research_domain, title, doc_type, author_or_source, 
                theme, conditions, main_results, main_conclusion, 
                practical_application, keywords, what_it_explains
            ) ILIKE %s
            LIMIT %s
        """, (search_pattern, limit))
        results.extend([dict(row) for row in cursor.fetchall()])
        
    finally:
        cursor.close()
        conn.close()
        
    return results

def hybrid_search(search_term: str, research_domain: str, limit: int = 3) -> list:
    """
    СЦЕНАРІЙ 2: Векторний пошук (Гібридний).
    """
    query_text = f"query: {search_term}"
    query_vector = model.encode(query_text, normalize_embeddings=True).tolist()
    
    conn = get_connection()
    cursor = conn.cursor(cursor_factory=DictCursor)
    context_docs = []
    
    try:
        
        cursor.execute("""
            SELECT original_file_name, object_name, equipment, main_result, conclusion, experiment_metrics,
                   1 - (embedding <=> %s::vector) as similarity
            FROM block1_experiments
            WHERE research_domain = %s AND embedding IS NOT NULL
            ORDER BY embedding <=> %s::vector
            LIMIT %s
        """, (query_vector, research_domain, query_vector, limit))
        
        for row in cursor.fetchall():
            if row['similarity'] > 0.78:
                # Витягуємо JSON-таблиці та конвертуємо в текст
                metrics_data = row['experiment_metrics']
                json_text = f" Табличні дані (JSON): {json.dumps(metrics_data, ensure_ascii=False)}" if metrics_data else ""
                
                context_docs.append(
                    f"[ЕКСПЕРИМЕНТ] Файл: {row['original_file_name']}. Об'єкт: {row['object_name']}, Обладнання: {row['equipment']}. "
                    f"Результат: {row['main_result']}. Висновок: {row['conclusion']}.{json_text}"
                )

        cursor.execute("""
            SELECT original_file_name, title, theme, main_results, main_conclusion, 
                   1 - (embedding <=> %s::vector) as similarity
            FROM block2_knowledge
            WHERE research_domain = %s AND embedding IS NOT NULL
            ORDER BY embedding <=> %s::vector
            LIMIT %s
        """, (query_vector, research_domain, query_vector, limit))
        
        for row in cursor.fetchall():
            if row['similarity'] > 0.78:
                context_docs.append(
                    f"[СТАТТЯ] Файл: {row['original_file_name']}. Тема: {row['theme']}. "
                    f"Результати: {row['main_results']}. Висновок: {row['main_conclusion']}."
                )

    finally:
        cursor.close()
        conn.close()
        
    return context_docs