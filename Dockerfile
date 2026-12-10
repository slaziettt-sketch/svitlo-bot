FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/Kyiv
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY svitlo_bot ./svitlo_bot

VOLUME ["/app/data"]
CMD ["python", "-m", "svitlo_bot"]
