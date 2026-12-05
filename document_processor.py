import os
import io
import zipfile       
import fitz          
import pdfplumber    
import docx          
from PIL import Image 

# ЧАСТИНА 1: ТЕКСТ ТА ТАБЛИЦІ (ДЛЯ БАЗИ ТА LLM)

def process_document(file_path):
    """
    Головна функція, яку я викликаю з воркера для першого етапу.
    Вона визначає тип файлу і дістає:
    1. Суцільний текст (щоб відправити в LLM і зберегти для пошуку).
    2. Готові таблиці (щоб одразу покласти їх у JSONB колонку бази, минаючи LLM).
    """
    ext = os.path.splitext(file_path)[1].lower()
    
    if ext == '.pdf':
        return _process_pdf(file_path)
    elif ext == '.docx':
        return _process_docx(file_path)
    else:
       
        raise ValueError(f"Формат {ext} поки не підтримується парсером.")

def _process_pdf(file_path):
    """внутрішній метод для розбору PDF на текст та таблиці."""
    raw_text = ""
    tables_data = []
    
    # 1. Швидко зчитую весь текст сторінка за сторінкою
    try:
        with fitz.open(file_path) as doc:
            for page in doc:
                raw_text += page.get_text()
    except Exception as e:
        print(f"Помилка читання тексту PDF {file_path}: {e}")
        
        raise RuntimeError(f"Критична помилка парсингу тексту PDF: {e}")
        
    # 2. Акуратно витягую таблиці з лініями, щоб не згубити цифри 
    try:
        with pdfplumber.open(file_path) as pdf:
            for i, page in enumerate(pdf.pages):
                extracted_tables = page.extract_tables()
                for table in extracted_tables:
                    cleaned_table = [row for row in table if any(cell for cell in row)]
                    if cleaned_table:
                        tables_data.append({
                            "page": i + 1,
                            "type": "pdfplumber_table",
                            "data": cleaned_table
                        })
    except Exception as e:
        print(f"Помилка парсингу таблиць з PDF {file_path}: {e}")
        
        raise RuntimeError(f"Критична помилка парсингу таблиць PDF: {e}")

    return {"raw_text": raw_text, "experiment_metrics": tables_data}

def _process_docx(file_path):
    """внутрішній метод для розбору Word (.docx) на текст та таблиці."""
    raw_text = ""
    tables_data = []
    
    try:
        doc = docx.Document(file_path)
        
        # 1. запис всих абзаців до купи через перенесення рядка
        raw_text = "\n".join([para.text for para in doc.paragraphs])
        
        # 2. Проходжуся по всіх таблицях у Ворді.
        for i, table in enumerate(doc.tables):
            table_content = []
            for row in table.rows:
                row_data = [cell.text.strip() for cell in row.cells]
                table_content.append(row_data)
            
            if table_content:
                 tables_data.append({
                     "table_index": i + 1,
                     "type": "docx_table",
                     "data": table_content
                 })
    except Exception as e:
        print(f"Помилка обробки DOCX {file_path}: {e}")
       
        raise RuntimeError(f"Критична помилка читання DOCX: {e}")
        
    return {"raw_text": raw_text, "experiment_metrics": tables_data}

# ЧАСТИНА 2: РОБОТА З КАРТИНКАМИ (ДЛЯ VISION LLM)

def extract_images(file_path, output_folder="downloads/processing/images/", min_size=200):
    """
    функцію викликаю ТІЛЬКИ якщо LLM сказала, що це Звіт (Категорія 1).
    """
    ext = os.path.splitext(file_path)[1].lower()
    os.makedirs(output_folder, exist_ok=True)
    
    if ext == '.pdf':
        return _extract_images_from_pdf(file_path, output_folder, min_size)
    elif ext == '.docx':
        return _extract_images_from_docx(file_path, output_folder, min_size)
    else:
        return []

def _extract_images_from_pdf(file_path, output_folder, min_size):
    """Метод для вирізання картинок саме з PDF."""
    extracted_images = []
    
    try:
        with fitz.open(file_path) as doc:
            for page_index in range(len(doc)):
                page = doc[page_index]
                image_list = page.get_images(full=True)
                
                for img_index, img in enumerate(image_list):
                    xref = img[0]
                    base_image = doc.extract_image(xref)
                    image_bytes = base_image["image"]
                    image_ext = base_image["ext"]
                    
                    image = Image.open(io.BytesIO(image_bytes))
                    width, height = image.size
                    
                    if width < min_size or height < min_size:
                        continue 
                    
                    image_name = f"page{page_index+1}_img{img_index}.{image_ext}"
                    image_path = os.path.join(output_folder, image_name)
                    
                    with open(image_path, "wb") as f:
                        f.write(image_bytes)
                        
                    extracted_images.append(image_path)
                    
    except Exception as e:
        print(f"Помилка вилучення картинок з PDF {file_path}: {e}")
        
        raise RuntimeError(f"Критична помилка вилучення картинок з PDF: {e}")
        
    return extracted_images

def _extract_images_from_docx(file_path, output_folder, min_size):
    """
    Метод для вилучення картинок з Word. 
    """
    extracted_images = []
    
    try:
        with zipfile.ZipFile(file_path, 'r') as docx_zip:
            for item in docx_zip.namelist():
                if item.startswith('word/media/'):
                    image_bytes = docx_zip.read(item)
                    
                    try:
                        image = Image.open(io.BytesIO(image_bytes))
                        width, height = image.size
                        
                        if width >= min_size and height >= min_size:
                            filename = os.path.basename(item)
                            image_path = os.path.join(output_folder, f"docx_{filename}")
                            
                            with open(image_path, "wb") as f:
                                f.write(image_bytes)
                                
                            extracted_images.append(image_path)
                    except Exception as img_e:
                        
                        print(f"Не зміг обробити окрему картинку {item}: {img_e}")
                        
    except Exception as e:
        print(f"Помилка вилучення картинок з DOCX {file_path}: {e}")
        
        raise RuntimeError(f"Критична помилка розпакування DOCX архіву: {e}")
        
    return extracted_images