# 🔬 Plasmatec AI Automation System

Автоматизована система збору, аналізу та структуризації лабораторних звітів, ВАХ та наукових статей для лабораторії Plasmatec.

## 🏗 Архітектура системи
* **Telegram Bot (`bot.py`)**: Приймає PDF/DOCX файли та метадані від користувачів.
* **AI Worker (`worker.py`)**: Витягує текст, обробляє таблиці, аналізує графіки через Gemini Vision та класифікує документи.
* **PostgreSQL (`db`)**: Зберігає експерименти (`block1_experiments`), опис графіків (`block1_images`) та базу знань (`block2_knowledge`).
* **Google Sync (`google_sync.py`)**: Експортує дані у Google Таблиці.

---

## 💻 Швидкий запуск (Local Development)

###  Клонування проєкту та встановлення залежностей
```bash
git clone https://github.com/bohdan2202/diploma-powerrag
cd diploma-powerrag
python -m venv venv
source venv/bin/activate  # Для Linux/macOS
# або: venv\Scripts\activate  # Для Windows
pip install -r requirements.txt
```