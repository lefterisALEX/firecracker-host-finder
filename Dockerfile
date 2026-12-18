FROM python:3.12-slim

WORKDIR /app

RUN useradd --create-home --uid 1000 app \
    && mkdir -p /data \
    && chown app:app /data

COPY watcher.py ./
COPY hostfinder ./hostfinder

USER app

ENV PYTHONUNBUFFERED=1
VOLUME ["/data"]

CMD ["python3", "watcher.py", "--config", "/app/config.json"]
