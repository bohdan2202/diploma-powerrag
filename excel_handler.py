import pandas as pd
import psycopg2
import logging
import json     
import ast

# Точний маппінг вкладок Excel до таблиць у БД
SHEETS_MAPPING = {
    'Експерименти': 'block1_experiments',
    'База Знань': 'block2_knowledge',
    'Зображення та Графіки': 'block1_images'
}

def export_data_to_excel(conn, export_filepath):
    """
    Витягує дані з усіх таблиць і зберігає в Excel.
    Автоматично ВИДАЛЯЄ raw_text та вектори перед створенням файлу.
    """
    print("Вивантаження ВСІЄЇ бази даних у багатосторінковий Excel...")
    
    with pd.ExcelWriter(export_filepath, engine='openpyxl') as writer:
        for sheet_name, table_name in SHEETS_MAPPING.items():
            query = f"SELECT * FROM {table_name} ORDER BY id ASC"
            try:
                df = pd.read_sql_query(query, conn)
                
                # 1. видаляю raw_text (щоб він не потрапив у Excel)
                if 'raw_text' in df.columns:
                    df = df.drop(columns=['raw_text'])
                    
                # 2. видаляю вектори
                cols_to_drop = [c for c in df.columns if 'embedding' in c.lower() or 'vector' in c.lower()]
                df = df.drop(columns=cols_to_drop)
                
                # 3. обрізаю текст до 32000 символів (захист від крашу Excel)
                for col in df.select_dtypes(include=['object']):
                    df[col] = df[col].astype(str).str.slice(0, 32000)
                
                # Записую на відповідну вкладку
                df.to_excel(writer, sheet_name=sheet_name, index=False)
                print(f"Вкладку '{sheet_name}' додано.")
                
            except Exception as e:
                print(f"Помилка вивантаження таблиці {table_name}: {e}")
                
    print(f"✅ Файл успішно створено: {export_filepath}")
    return export_filepath


def import_data_from_excel(conn, import_filepath):
    """
    Читає відредагований Excel і БЕЗПЕЧНО оновлює записи.
    """
    print(f"Читання файлу {import_filepath}...")
    
    all_sheets = pd.read_excel(import_filepath, sheet_name=None)
    cursor = conn.cursor()
    
    updated_something = False 
    
    for sheet_name, df in all_sheets.items():
        if sheet_name not in SHEETS_MAPPING:
            continue  
            
        
        if 'id' not in df.columns:
            logging.error(f"❌ На вкладці '{sheet_name}' відсутня колонка 'id'. Пропускаю.")
            continue

        updated_something = True 
        table_name = SHEETS_MAPPING[sheet_name]
        print(f"Оновлення таблиці {table_name}...")
        
        df = df.fillna('')
        columns_to_update = [col for col in df.columns if col != 'id']
        
        for index, row in df.iterrows():
            record_id = row['id']
            set_clause = ", ".join([f"{col} = %s" for col in columns_to_update])
            
            # Я примусово занулюю старий вектор, бо текст міг змінитися після імпорту Excel.
            # воркер потім побачить цей NULL і згенерує новий вектор.
            
            if table_name in ['block1_experiments', 'block2_knowledge', 'block1_images']:
                query = f"UPDATE {table_name} SET {set_clause}, embedding = NULL WHERE id = %s"
            else:
                query = f"UPDATE {table_name} SET {set_clause} WHERE id = %s"
                
            
            clean_values = []
            for col in columns_to_update:
                val = row[col]
                # Якщо текст виглядає як список або словник (починається з [ або { )
                if isinstance(val, str) and val.startswith(('[', '{')) and val.endswith((']', '}')):
                    try:
                        # Перетворюю текст на Python-об'єкт, а потім роблю з нього правильний JSON з подвійними лапками
                        parsed_val = ast.literal_eval(val)
                        val = json.dumps(parsed_val, ensure_ascii=False)
                    except Exception:
                        pass # Якщо це просто текст, який випадково почався з дужки, залишаю як є
                
                clean_values.append(val)
                
            values = tuple(clean_values) + (record_id,)
           
            
            try:
                cursor.execute(query, values)
            except Exception as e:
                logging.error(f"❌ Помилка оновлення рядка з ID {record_id} у таблиці {table_name}: {e}")
                conn.rollback()
                return False
                
    if not updated_something:
        logging.error("❌ У файлі не знайдено правильної структури бази даних.")
        return False
        
    conn.commit()
    cursor.close()
    print("✅ Усі таблиці успішно оновлено!")
    return True