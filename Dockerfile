FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TIKTOKEN_CACHE_DIR=/opt/tiktoken

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')" \
    && mkdir /app/articles \
    && chown 10001:10001 /app/articles

COPY main.py scraper.py vector_sync.py ./
USER 10001:10001
ENTRYPOINT ["python", "main.py"]
