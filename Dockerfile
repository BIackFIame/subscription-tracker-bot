FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# зависимости
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# код
COPY main.py /app/main.py

# каталог данных
RUN mkdir -p /app/data

# по умолчанию SUBS_DB укажет на /app/data/subscriptions.db
CMD ["python", "main.py"]