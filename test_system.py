import os
import sys
import json
import types
import hashlib
from unittest.mock import MagicMock, patch
import pytest
import docx
from PIL import Image

#  Налаштування тестового оточення до імпорту модулів проєкту
# (щоб не звертатися до реальних API, БД та не завантажувати модель 1.5 ГБ)
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "123456:TEST_TOKEN")
os.environ.setdefault("GEMINI_API_KEY", "TEST_GEMINI_KEY")
os.environ.setdefault("DB_HOST", "localhost")
os.environ.setdefault("DB_PORT", "5432")
os.environ.setdefault("POSTGRES_DB", "test_db")
os.environ.setdefault("POSTGRES_USER", "test_user")
os.environ.setdefault("POSTGRES_PASSWORD", "test_pass")

# Підміна важкого модуля sentence_transformers перед імпортом retriever_RAG
fake_st_module = types.ModuleType("sentence_transformers")
fake_st_module.SentenceTransformer = MagicMock()
sys.modules["sentence_transformers"] = fake_st_module

import document_processor
import llm_service
import db_core
import worker
import generator_RAG
import orchestrator_RAG



# 1. DUMMY-ОБ'ЄКТ (передається у сигнатуру, але не використовується)

def test_dummy_generator_empty_context():
    """Перевірка захисту від галюцинацій при порожньому контексті (NFR-07)."""
    dummy_user_query = "Яка напруга комірки F111?"  # Dummy-параметр
    result = generator_RAG.create_answer(dummy_user_query, [])
    assert "немає релевантної інформації" in result



# 2. FAKE-ОБ'ЄКТ (імітація БД PostgreSQL у пам'яті)

class FakeCursor:
    def __init__(self, storage):
        self.storage = storage
        self._last_result = None

    def execute(self, query, params=None):
        q = query.strip().upper()
        if "SELECT 1 FROM BLOCK1_EXPERIMENTS WHERE FILE_HASH" in q:
            self._last_result = (1,) if params[0] in self.storage["exp_hashes"] else None
        elif "SELECT 1 FROM BLOCK2_KNOWLEDGE WHERE FILE_HASH" in q:
            self._last_result = (1,) if params[0] in self.storage["know_hashes"] else None
        elif "INSERT INTO BLOCK1_EXPERIMENTS" in q:
            self.storage["exp_hashes"].add(params[1])
            self._last_result = (101,)
        elif "INSERT INTO BLOCK2_KNOWLEDGE" in q:
            self.storage["know_hashes"].add(params[1])
        elif "INSERT INTO BLOCK1_IMAGES" in q:
            self.storage["images"].append(params)
        elif "WHERE EMBEDDING IS NULL" in q:
            self._last_result = (1,) if self.storage["unvectorized"] else None

    def fetchone(self):
        return self._last_result

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        pass


class FakeConnection:
    def __init__(self, storage):
        self.storage = storage
        self.committed = False
        self.rolled_back = False

    def cursor(self):
        return FakeCursor(self.storage)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        pass


def test_fake_db_deduplication_and_insert():
    """Перевірка дедуплікації (FR-03) та запису експерименту через Fake БД."""
    storage = {"exp_hashes": set(), "know_hashes": set(), "images": [], "unvectorized": True}
    fake_conn = FakeConnection(storage)

    with patch("db_core.get_connection", return_value=fake_conn):
        assert db_core.is_file_processed("hash_abc123") is False

        exp_id = db_core.insert_experiment(
            parsed_data={"research_domain": "Воднева енергетика", "object_name": "Adapta-Stack F111"},
            original_file_name="report.pdf",
            file_path="downloads/incoming/report.pdf",
            raw_text="Тестовий текст",
            tables_data=[{"page": 1, "data": [["I", "U"], ["0.5", "0.8"]]}],
            file_hash="hash_abc123",
            message_id=777,
        )
        assert exp_id == 101
        assert fake_conn.committed is True
        assert db_core.is_file_processed("hash_abc123") is True
        assert db_core.has_unvectorized_records() is True



# 3. STUB-ОБ'ЄКТ (повертає фіксовані відповіді замість Gemini API)

def test_stub_llm_analyze_text_cleans_markdown():
    """Перевірка класифікації тексту та очищення JSON-відповіді (FR-05)."""
    stub_json_response = '```json\n{"block_type": 1, "research_domain": "Воднева енергетика", "object_name": "F111"}\n```'
    with patch("llm_service.generate_text", return_value=stub_json_response):
        parsed = llm_service.analyze_text("Звіт випробування паливної комірки F111")
        assert parsed["block_type"] == 1
        assert parsed["research_domain"] == "Воднева енергетика"
        assert parsed["object_name"] == "F111"


def test_stub_llm_analyze_image_filters_garbage(tmp_path):
    """Перевірка відсіювання декоративних зображень Vision LLM (FR-06)."""
    img_path = tmp_path / "logo.png"
    Image.new("RGB", (250, 250), color="white").save(img_path)

    with patch("llm_service.generate_vision", return_value="СМІТТЯ"):
        assert llm_service.analyze_image(str(img_path)) is None

    with patch("llm_service.generate_vision", return_value="Графік ВАХ: пікова потужність 432 мВт"):
        desc = llm_service.analyze_image(str(img_path))
        assert "432 мВт" in desc



# 4. SPY-ОБ'ЄКТ (фіксує виклики та аргументи реального конвеєра)

def test_spy_worker_duplicate_and_garbage_routing(tmp_path, monkeypatch):
    """Перевірка маршрутизації дублікатів та сміття у воркері з фіксацією реакцій (FR-03, FR-09)."""
    incoming = tmp_path / "incoming"
    garbage = tmp_path / "garbage"
    processed = tmp_path / "processed"
    failed = tmp_path / "failed"
    for d in (incoming, garbage, processed, failed):
        d.mkdir()

    monkeypatch.setattr(worker, "INCOMING_DIR", str(incoming))
    monkeypatch.setattr(worker, "GARBAGE_DIR", str(garbage))
    monkeypatch.setattr(worker, "PROCESSED_DIR", str(processed))
    monkeypatch.setattr(worker, "FAILED_DIR", str(failed))

    # Тест 1: Дублікат -> реакція "👌" і видалення з incoming
    dup_file = incoming / "10_dup.pdf"
    dup_file.write_bytes(b"duplicate content")
    dup_meta = incoming / "10_dup_meta.json"
    dup_meta.write_text(json.dumps({
        "original_file_name": "dup.pdf",
        "system_file_name": "10_dup.pdf",
        "chat_id": 1,
        "message_id": 10
    }), encoding="utf-8")

    reaction_spy = MagicMock()
    with patch("worker.set_telegram_reaction", reaction_spy), \
         patch("db_core.is_file_processed", return_value=True):
        assert worker.process_single_file(str(dup_meta)) is True
        reaction_spy.assert_called_once_with(1, 10, "👌")
        assert not dup_file.exists()

    # Тест 2: Категорія 3 (сміття) -> переміщення у garbage/ і реакція "🤡"
    spam_file = incoming / "11_spam.pdf"
    spam_file.write_bytes(b"invoice content")
    spam_meta = incoming / "11_spam_meta.json"
    spam_meta.write_text(json.dumps({
        "original_file_name": "spam.pdf",
        "system_file_name": "11_spam.pdf",
        "chat_id": 1,
        "message_id": 11
    }), encoding="utf-8")

    reaction_spy.reset_mock()
    with patch("worker.set_telegram_reaction", reaction_spy), \
         patch("db_core.is_file_processed", return_value=False), \
         patch("document_processor.process_document", return_value={"raw_text": "Кошторис", "experiment_metrics": []}), \
         patch("llm_service.analyze_text", return_value={"block_type": 3}):
        assert worker.process_single_file(str(spam_meta)) is True
        assert (garbage / "11_spam.pdf").exists()
        assert any(call.args == (1, 11, "🤡") for call in reaction_spy.call_args_list)



# 5. MOCK-ОБ'ЄКТ (сувора перевірка взаємодії модулів RAG і відмовостійкості)

def test_mock_orchestrator_sql_and_hybrid_modes():
    """Перевірка двоконтурного пошуку: SQL не викликає LLM, Hybrid викликає генератор (FR-07)."""
    sql_rows = [{"title": "Adapta-Stack F111", "author_or_source": "О. Горностай", "original_file_name": "report.pdf"}]

    with patch("retriever_RAG.sql_keyword_search", return_value=sql_rows) as mock_sql, \
         patch("generator_RAG.create_answer") as mock_gen:
        res = orchestrator_RAG.process_chat_query("F111", search_mode="sql")
        mock_sql.assert_called_once_with("F111")
        mock_gen.assert_not_called()
        assert "Adapta-Stack F111" in res

    with patch("retriever_RAG.hybrid_search", return_value=["[ЕКСПЕРИМЕНТ] Файл: report.pdf. Потужність 432 мВт"]) as mock_hyb, \
         patch("generator_RAG.create_answer", return_value="Максимальна потужність 432 мВт.\nДжерела: report.pdf") as mock_gen:
        res = orchestrator_RAG.process_chat_query("Яка потужність F111?", search_mode="hybrid")
        mock_hyb.assert_called_once_with("Яка потужність F111?", "Воднева енергетика")
        mock_gen.assert_called_once()
        assert "432 мВт" in res


def test_mock_worker_error_isolation_to_failed(tmp_path, monkeypatch):
    """Перевірка ізоляції битого файлу у failed/ при збої парсингу (NFR-03)."""
    incoming = tmp_path / "incoming"
    failed = tmp_path / "failed"
    incoming.mkdir()
    failed.mkdir()
    monkeypatch.setattr(worker, "INCOMING_DIR", str(incoming))
    monkeypatch.setattr(worker, "FAILED_DIR", str(failed))

    broken_file = incoming / "12_broken.pdf"
    broken_file.write_bytes(b"not a real pdf")
    broken_meta = incoming / "12_broken_meta.json"
    broken_meta.write_text(json.dumps({
        "original_file_name": "broken.pdf",
        "system_file_name": "12_broken.pdf",
        "chat_id": 1,
        "message_id": 12
    }), encoding="utf-8")

    mock_react = MagicMock()
    with patch("worker.set_telegram_reaction", mock_react), \
         patch("db_core.is_file_processed", return_value=False), \
         patch("document_processor.process_document", side_effect=RuntimeError("Критична помилка парсингу тексту PDF")):
        assert worker.process_single_file(str(broken_meta)) is False
        assert (failed / "12_broken.pdf").exists()
        assert any(call.args == (1, 12, "🥴") for call in mock_react.call_args_list)



# 6. ДЕТЕРМІНОВАНІ ТЕСТИ ПАРСЕРА ТА ХЕШУВАННЯ (FR-03, FR-04)

def test_calculate_file_hash_matches_md5(tmp_path):
    """Перевірка потокового обчислення MD5-хешу файлу."""
    sample = tmp_path / "sample.bin"
    payload = b"Plasmatec PEMFC test data" * 300
    sample.write_bytes(payload)
    assert worker.calculate_file_hash(str(sample)) == hashlib.md5(payload).hexdigest()


def test_document_processor_docx_and_unsupported(tmp_path):
    """Перевірка детермінованого вилучення тексту і таблиць з DOCX та відхилення .txt."""
    docx_path = tmp_path / "lab_report.docx"
    doc = docx.Document()
    doc.add_paragraph("Лабораторний звіт F111")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Струм, мА"
    table.cell(0, 1).text = "Напруга, В"
    table.cell(1, 0).text = "500"
    table.cell(1, 1).text = "0.75"
    doc.save(str(docx_path))

    parsed = document_processor.process_document(str(docx_path))
    assert "Лабораторний звіт F111" in parsed["raw_text"]
    assert len(parsed["experiment_metrics"]) == 1
    assert parsed["experiment_metrics"][0]["data"][1] == ["500", "0.75"]

    txt_path = tmp_path / "notes.txt"
    txt_path.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError):
        document_processor.process_document(str(txt_path))
    assert document_processor.extract_images(str(txt_path)) == []


    
# 7. ІНТЕГРАЦІЙНІ ТЕСТИ БАЗИ ДАНИХ, ПАРСЕРА ТА КОНВЕЄРА

def test_db_core_init_knowledge_and_images():
    """Перевірка ініціалізації схеми БД, запису статті (Блок 2) та опису графіка."""
    storage = {"exp_hashes": set(), "know_hashes": set(), "images": [], "unvectorized": False}
    fake_conn = FakeConnection(storage)

    with patch("db_core.get_connection", return_value=fake_conn):
        db_core.init_db()
        db_core.insert_image(101, "downloads/images/vax.png", "Графік ВАХ F111")
        db_core.insert_knowledge(
            parsed_data={"research_domain": "Воднева енергетика", "title": "Огляд PEMFC"},
            original_file_name="article.pdf",
            file_path="downloads/incoming/article.pdf",
            raw_text="Наукова стаття про мембрани",
            file_hash="hash_art_001",
            message_id=888,
        )
        assert len(storage["images"]) == 1
        assert db_core.is_file_processed("hash_art_001") is True
        assert db_core.has_unvectorized_records() is False


def test_document_processor_pdf_and_image_extraction(tmp_path):
    """Перевірка парсингу PDF (PyMuPDF + pdfplumber) та геометричної фільтрації картинок."""
    import fitz

    # Створюємо тестове зображення 250x250 (проходить поріг min_size=200)
    big_img = tmp_path / "vax_chart.png"
    Image.new("RGB", (250, 250), color="blue").save(big_img)

    # Створюємо валідний PDF з текстом та зображенням
    pdf_path = tmp_path / "test_report.pdf"
    pdf_doc = fitz.open()
    page = pdf_doc.new_page()
    page.insert_text((72, 72), "PEMFC F111 experiment report")
    page.insert_image(fitz.Rect(72, 100, 322, 350), filename=str(big_img))
    pdf_doc.save(str(pdf_path))
    pdf_doc.close()

    parsed_pdf = document_processor.process_document(str(pdf_path))
    assert "PEMFC F111" in parsed_pdf["raw_text"]

    out_pdf_imgs = tmp_path / "out_pdf"
    extracted_pdf = document_processor.extract_images(str(pdf_path), output_folder=str(out_pdf_imgs))
    assert len(extracted_pdf) == 1

    # Створюємо DOCX із вбудованим зображенням
    docx_path = tmp_path / "with_img.docx"
    w_doc = docx.Document()
    w_doc.add_paragraph("Графік ВАХ")
    w_doc.add_picture(str(big_img))
    w_doc.save(str(docx_path))

    out_docx_imgs = tmp_path / "out_docx"
    extracted_docx = document_processor.extract_images(str(docx_path), output_folder=str(out_docx_imgs))
    assert len(extracted_docx) == 1


def test_generator_rag_success_and_api_error():
    """Перевірка успішної генерації відповіді RAG та обробки збою Gemini API."""
    fake_resp = MagicMock()
    fake_resp.text = "Максимальна потужність 432 мВт.\nДжерела: report.pdf"

    with patch.object(generator_RAG.GENERATOR_MODEL, "generate_content", return_value=fake_resp):
        ans = generator_RAG.create_answer("Яка потужність?", ["Файл: report.pdf. Потужність 432 мВт"])
        assert "432 мВт" in ans

    with patch.object(generator_RAG.GENERATOR_MODEL, "generate_content", side_effect=Exception("Quota 429")):
        with pytest.raises(RuntimeError, match="Помилка API Gemini"):
            generator_RAG.create_answer("Питання", ["Контекст"])


def test_orchestrator_empty_results():
    """Перевірка коректної відповіді оркестратора, коли в БД нічого не знайдено."""
    with patch("retriever_RAG.sql_keyword_search", return_value=[]):
        res_sql = orchestrator_RAG.process_chat_query("НеіснуючийСплав", search_mode="sql")
        assert "нічого не знайдено" in res_sql

    with patch("retriever_RAG.hybrid_search", return_value=[]):
        res_hyb = orchestrator_RAG.process_chat_query("Питання поза базою", search_mode="hybrid")
        assert "немає релевантної інформації" in res_hyb


def test_llm_service_error_propagation(tmp_path):
    """Перевірка прокидання RuntimeError при збої Gemini API у текстовому та Vision модулях."""
    with patch("llm_service.generate_text", side_effect=Exception("API timeout")):
        with pytest.raises(RuntimeError, match="Помилка API Gemini"):
            llm_service.analyze_text("Текст звіту")

    img_path = tmp_path / "chart.png"
    Image.new("RGB", (220, 220), color="gray").save(img_path)
    with patch("llm_service.generate_vision", side_effect=Exception("Vision quota")):
        with pytest.raises(RuntimeError, match="Помилка API Gemini"):
            llm_service.analyze_image(str(img_path))


def test_worker_full_pipelines_and_reactions(tmp_path, monkeypatch):
    """Перевірка повного циклу Блоку 1 (з графіками), Блоку 2, HTTP-реакцій та помилок API."""
    incoming = tmp_path / "incoming"
    processed = tmp_path / "processed"
    failed = tmp_path / "failed"
    images = tmp_path / "images"
    for d in (incoming, processed, failed, images):
        d.mkdir()

    monkeypatch.setattr(worker, "INCOMING_DIR", str(incoming))
    monkeypatch.setattr(worker, "PROCESSED_DIR", str(processed))
    monkeypatch.setattr(worker, "FAILED_DIR", str(failed))
    monkeypatch.setattr(worker, "IMAGES_DIR", str(images))

    # Перевірка HTTP-запиту встановлення реакції в Telegram
    with patch("worker.requests.post") as mock_post:
        worker.set_telegram_reaction(100, 200, "👍")
        mock_post.assert_called_once()

    # 1. Повний цикл Блоку 1 (Експеримент + 1 валідний графік + 1 сміттєва картинка)
    f1 = incoming / "21_exp.pdf"
    f1.write_bytes(b"exp content")
    m1 = incoming / "21_exp_meta.json"
    m1.write_text(json.dumps({
        "original_file_name": "exp.pdf", "system_file_name": "21_exp.pdf", "chat_id": 1, "message_id": 21
    }), encoding="utf-8")

    valid_img = images / "valid.png"
    trash_img = images / "trash.png"
    valid_img.write_bytes(b"img1")
    trash_img.write_bytes(b"img2")

    with patch("worker.set_telegram_reaction"), \
         patch("db_core.is_file_processed", return_value=False), \
         patch("document_processor.process_document", return_value={"raw_text": "Звіт", "experiment_metrics": []}), \
         patch("llm_service.analyze_text", return_value={"block_type": 1}), \
         patch("db_core.insert_experiment", return_value=55), \
         patch("document_processor.extract_images", return_value=[str(valid_img), str(trash_img)]), \
         patch("llm_service.analyze_image", side_effect=["Опис ВАХ", None]), \
         patch("db_core.insert_image") as mock_ins_img, \
         patch("google_sync.sync_to_google_sheets") as mock_sync:
        assert worker.process_single_file(str(m1)) is True
        mock_ins_img.assert_called_once()
        mock_sync.assert_called_once()
        assert not trash_img.exists()
        assert (processed / "21_exp.pdf").exists()

    # 2. Повний цикл Блоку 2 (Наукова стаття)
    f2 = incoming / "22_art.pdf"
    f2.write_bytes(b"article content")
    m2 = incoming / "22_art_meta.json"
    m2.write_text(json.dumps({
        "original_file_name": "art.pdf", "system_file_name": "22_art.pdf", "chat_id": 1, "message_id": 22
    }), encoding="utf-8")

    with patch("worker.set_telegram_reaction"), \
         patch("db_core.is_file_processed", return_value=False), \
         patch("document_processor.process_document", return_value={"raw_text": "Стаття", "experiment_metrics": []}), \
         patch("llm_service.analyze_text", return_value={"block_type": 2}), \
         patch("db_core.insert_knowledge") as mock_ins_know, \
         patch("google_sync.sync_to_google_sheets"):
        assert worker.process_single_file(str(m2)) is True
        mock_ins_know.assert_called_once()
        assert (processed / "22_art.pdf").exists()

    # 3. Перевірка реакції на помилку API Gemini (🤯)
    f3 = incoming / "23_api_err.pdf"
    f3.write_bytes(b"api err")
    m3 = incoming / "23_api_err_meta.json"
    m3.write_text(json.dumps({
        "original_file_name": "api_err.pdf", "system_file_name": "23_api_err.pdf", "chat_id": 1, "message_id": 23
    }), encoding="utf-8")

    react_spy = MagicMock()
    with patch("worker.set_telegram_reaction", react_spy), \
         patch("db_core.is_file_processed", return_value=False), \
         patch("document_processor.process_document", return_value={"raw_text": "Текст", "experiment_metrics": []}), \
         patch("llm_service.analyze_text", side_effect=RuntimeError("Помилка API Gemini: 429")):
        assert worker.process_single_file(str(m3)) is False
        assert (failed / "23_api_err.pdf").exists()
        assert any(call.args == (1, 23, "🤯") for call in react_spy.call_args_list)