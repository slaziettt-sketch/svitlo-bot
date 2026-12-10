FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV TZ=Europe/Kyiv
ENV DB_PATH=/app/data/bot.db
ENV PORT=8765

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY svitlo_bot ./svitlo_bot
RUN mkdir -p /app/data

EXPOSE 8765
CMD ["python", "-m", "svitlo_bot"]
