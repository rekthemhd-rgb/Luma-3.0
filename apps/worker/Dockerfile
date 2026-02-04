ARG PYTHON_VERSION=3.11
FROM python:${PYTHON_VERSION}-slim

WORKDIR /app

COPY apps/worker/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY libs /app/libs
COPY apps/worker/worker.py /app/worker.py
COPY apps/worker/health_app.py /app/health_app.py

ENV PYTHONPATH=/app

CMD ["sh", "-c", "uvicorn health_app:app --host 0.0.0.0 --port 9000 & celery -A worker.celery_app worker --loglevel=info"]
