import gspread
import psycopg2
import json
import os
import time
from dotenv import load_dotenv

# Завантажуємо паролі та налаштування з файлу .env
load_dotenv()

# Налаштування підключення 
DB_HOST = os.environ.get("DB_HOST") 
DB_PORT = os.environ.get("DB_PORT")      
DB_NAME = os.environ.get("POSTGRES_DB")
DB_USER = os.environ.get("POSTGRES_USER")
DB_PASSWORD = os.environ.get("POSTGRES_PASSWORD")

# Витягую назву таблиці та ключі доступу з .env файлу
GOOGLE_SHEET_NAME = os.environ.get("GOOGLE_SHEET_NAME")
GOOGLE_CREDS = os.environ.get("GOOGLE_CREDS")

def sync_table_to_sheet(cursor, worksheet, table_name):
    """Функція-помічник для запису конкретної таблиці БД у конкретну вкладку Google"""
    try:
        
        cursor.execute(f"""
            SELECT column_name 
            FROM information_schema.columns 
            WHERE table_name = '{table_name}' AND column_name NOT IN ('embedding', 'raw_text')
            ORDER BY ordinal_position;
        """)
        safe_columns = [row[0] for row in cursor.fetchall()]
        
        if not safe_columns:
             print(f"❌ Помилка: Таблиця {table_name} порожня або не існує.")
             return
             
        columns_str = ", ".join(safe_columns)
        
        # Робимо безпечний запит без векторів
        cursor.execute(f"SELECT {columns_str} FROM {table_name}")
        
        # Витягуємо назви колонок
        col_names = [desc[0] for desc in cursor.description]
        db_rows = cursor.fetchall()
        print(f"✅ [{table_name}] Знайдено {len(col_names)} колонок та {len(db_rows)} записів.")

        # Очищаємо вкладку перед записом
        worksheet.clear()
        google_data = [col_names]

        # Перебираємо рядки
        for row in db_rows:
            string_row = []
            for item in row:
                if isinstance(item, (dict, list)):
                    val = json.dumps(item, ensure_ascii=False, indent=2)
                else:
                    val = str(item) if item is not None else ""
                
                
                if len(val) > 49000:
                    val = val[:49000] + "\n\n... [УВАГА: ТЕКСТ ОБРІЗАНО, ОСКІЛЬКИ ВІН ПЕРЕВИЩУЄ ЛІМІТ GOOGLE SHEETS В 50 000 СИМВОЛІВ]"
                
                
                string_row.append(val)
            google_data.append(string_row)

        # Масово записуємо
        if google_data:
            worksheet.append_rows(google_data)
        print(f"🎉 [{table_name}] Дані успішно перенесено!\n")
    except Exception as e:
        print(f"❌ Помилка з таблицею {table_name}: {e}")


def sync_to_google_sheets():
    if not GOOGLE_SHEET_NAME:
        print("❌ КРИТИЧНА ПОМИЛКА: Змінна GOOGLE_SHEET_NAME не знайдена в .env!")
        return

    print("Крок 1: Підключення до бази даних PostgreSQL...")
    try:
        conn = psycopg2.connect(
            dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD, host=DB_HOST, port=DB_PORT
        )
        cursor = conn.cursor()
        print("✅ Успішно підключено до БД!\n")
    except Exception as e:
        print(f"❌ Помилка підключення до бази: {e}")
        return

    print(f"Крок 2: Підключення до Google Sheets (Таблиця: {GOOGLE_SHEET_NAME})...")
    try:
        if not GOOGLE_CREDS:
            raise ValueError("Змінна GOOGLE_CREDS не знайдена в .env! Додайте її через веб-панель або файл.")

        # Перетворюємо однорядковий JSON з .env на словник Python
        creds_dict = json.loads(GOOGLE_CREDS, strict=False)
        #  примусово робимо справжні переноси рядків для ключа
        creds_dict["private_key"] = creds_dict["private_key"].replace("\\n", "\n")
        
        # Підключаємося, передаючи словник напряму в пам'ять (без фізичного файлу)
        gc = gspread.service_account_from_dict(creds_dict)
        sh = gc.open(GOOGLE_SHEET_NAME)  
        print("✅ Успішно підключено до Таблиці!\n")
    except Exception as e:
        print(f"❌ Помилка підключення до Google Sheets: {e}")
        cursor.close()
        conn.close()
        return

    # СИНХРОНІЗАЦІЯ БЛОКУ 1 (Експерименти) 
    print("Крок 3: Синхронізація Експериментів (Блок 1)...")
    worksheet1 = sh.get_worksheet(0)
    worksheet1.update_title("Експерименти")
    sync_table_to_sheet(cursor, worksheet1, "block1_experiments")

    #  СИНХРОНІЗАЦІЯ БЛОКУ 2 (Статті)
    print("Крок 4: Синхронізація Бази Знань (Блок 2)...")
    try:
        worksheet2 = sh.worksheet("База Знань")
    except gspread.exceptions.WorksheetNotFound:
        worksheet2 = sh.add_worksheet(title="База Знань", rows="100", cols="20")
    
    sync_table_to_sheet(cursor, worksheet2, "block2_knowledge")

    # СИНХРОНІЗАЦІЯ ЗОБРАЖЕНЬ 
    print("Крок 5: Синхронізація Зображень (block1_images)...")
    try:
        worksheet3 = sh.worksheet("Зображення та Графіки")
    except gspread.exceptions.WorksheetNotFound:
        worksheet3 = sh.add_worksheet(title="Зображення та Графіки", rows="100", cols="5")
    
    sync_table_to_sheet(cursor, worksheet3, "block1_images")

    # Закриваємо з'єднання
    cursor.close()
    conn.close()

if __name__ == "__main__":
    sync_to_google_sheets()