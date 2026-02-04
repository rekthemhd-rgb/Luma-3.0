ARG PYTHON_VERSION=3.11
FROM python:${PYTHON_VERSION}-slim

WORKDIR /app

COPY apps/voice/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY apps/voice/app /app/app

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7000"]
