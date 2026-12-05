# Беремо готовий легкий образ Python
FROM python:3.10-slim

# Створюємо робочу папку всередині контейнера
WORKDIR /app

# Копіюємо файл із залежностями та встановлюємо їх
COPY requirements.txt .
RUN pip install -r requirements.txt

# Копіюємо весь наш код
COPY . .

# Команда для запуску бота
CMD ["python", "bot.py"]
