FROM python:3.12-slim

WORKDIR /app

RUN useradd --create-home --uid 1000 app \
    && mkdir -p /data \
    && chown app:app /data

COPY watcher.py cpu.py cpu_table.json filters.py scoring.py notify.py llm.py ui.py app_state.py ./
COPY sources ./sources

USER app

ENV PYTHONUNBUFFERED=1
VOLUME ["/data"]

CMD ["python3", "watcher.py", "--config", "/app/config.json"]
