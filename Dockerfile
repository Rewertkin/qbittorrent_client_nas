FROM python:3.10-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LOG_FILE=/app/logs/app.log

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# бот работает не от root; папка логов принадлежит ему и подключается как volume
RUN useradd --create-home --uid 1000 bot \
    && mkdir -p /app/logs \
    && chown bot:bot /app/logs

COPY config.json ./config.json
COPY src ./src

USER bot
CMD ["python", "-m", "src.main"]
