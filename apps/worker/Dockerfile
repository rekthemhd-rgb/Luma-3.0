ARG PYTHON_VERSION=3.11
FROM python:${PYTHON_VERSION}-slim

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends cmake build-essential libpq5 \
    && rm -rf /var/lib/apt/lists/*

COPY apps/worker/requirements.txt /app/requirements.txt
ENV PIP_DEFAULT_TIMEOUT=200 PIP_RETRIES=10
RUN pip install --no-cache-dir --timeout 200 --retries 10 -r /app/requirements.txt

COPY libs /app/libs
COPY apps/worker/worker.py /app/worker.py
COPY apps/worker/health_app.py /app/health_app.py

ENV PYTHONPATH=/app

CMD ["sh", "-c", "uvicorn health_app:app --host 0.0.0.0 --port 9000 & celery -A worker.celery_app worker --loglevel=info"]
