import retriever_RAG
import generator_RAG

def process_chat_query(user_query: str, search_mode: str = "hybrid") -> str:
    """
    Головна точка входу. 
    search_mode передається жорстко: "sql" (кнопка точного пошуку) або "hybrid" (звичайний текстовий запит).
    """
    try:
        # СЦЕНАРІЙ 1: Прямий пошук по словах (без ШІ)
        if search_mode == "sql":
            results = retriever_RAG.sql_keyword_search(user_query)
            if not results:
                return f"🔍 За вашим запитом '{user_query}' в базі нічого не знайдено."
            return format_sql_results(results, user_query)
            
        # СЦЕНАРІЙ 2: Повноцінний RAG (Вектор + LLM-відповідь)
        else:
            # Для гібриду поки ставимо дефолтну галузь
            domain = "Воднева енергетика"
            
            # Шукаємо контекст у базі
            context_docs = retriever_RAG.hybrid_search(user_query, domain)
            if not context_docs:
                return "На жаль, у базі знань немає релевантної інформації для відповіді на це питання."
                
            # Генеруємо фінальну відповідь
            final_answer = generator_RAG.create_answer(user_query, context_docs)
            return final_answer

    except Exception as e:
        print(f"Помилка в оркестраторі: {e}")
        raise e

def format_sql_results(results: list, search_term: str) -> str:
    response = f"🔍 **Знайдено за запитом '{search_term}':**\n\n"
    for idx, row in enumerate(results, 1):
        title = row.get('title') or row.get('object_name') or 'Документ'
        author = row.get('author_or_source') or 'Невідомий автор'
        file_name = row.get('original_file_name') or 'Файл невідомий'
        
        response += f"{idx}. 📄 *{title}* (Автор: {author})\n"
        response += f"   📁 Файл: `{file_name}`\n\n"
    
    response += "💡 *Напишіть питання розгорнуто, якщо хочете отримати аналітичну відповідь від ШІ.*"
    return response