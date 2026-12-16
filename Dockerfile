FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements-lock.txt .
RUN pip install --no-cache-dir -r requirements-lock.txt

COPY app ./app
COPY web ./web
COPY eval ./eval
COPY scripts ./scripts
COPY data/seed-manifest.json ./data/seed-manifest.json

RUN mkdir -p /app/data /app/logs /app/mlruns

ENV MLFLOW_TRACKING_URI=file:///app/mlruns

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" || exit 1

CMD ["sh", "-c", "if [ \"${FLOATCHAT_AUTO_SEED:-1}\" = \"1\" ] && [ ! -f data/argo.sqlite3 ]; then python -m app.cli seed; fi && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
