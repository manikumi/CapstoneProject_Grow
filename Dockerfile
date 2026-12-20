FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 FASTEMBED_CACHE_PATH=/opt/models

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
RUN python -c "from app.indexing.embed import FastEmbedder; FastEmbedder()"

# One process only: rate limits are held in memory and the databases are SQLite.
CMD ["sh", "-c", "exec uvicorn app.main:create_default_app --factory --host 0.0.0.0 --port ${PORT:-8000}"]
