ARG PYTHON_VERSION=3.11
FROM python:${PYTHON_VERSION}-slim

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends cmake build-essential libpq5 \
    && rm -rf /var/lib/apt/lists/*

COPY apps/api/requirements.txt /app/requirements.txt
COPY apps/api/requirements-test.txt /app/requirements-test.txt
RUN pip install --no-cache-dir -r /app/requirements.txt \
    && pip install --no-cache-dir -r /app/requirements-test.txt
RUN pip install --no-cache-dir python-multipart==0.0.9

COPY libs /app/libs
COPY apps/api/app /app/app
COPY apps/api/tests /app/apps/api/tests
COPY apps/api/app /app/apps/api/app
COPY apps/api/alembic.ini /app/alembic.ini

ENV PYTHONPATH=/app

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
