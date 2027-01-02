# Two images from one file: `server` (default, small) and `crawler` (adds Tesseract OCR).
FROM python:3.15-slim AS base
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py store.py crawler.py alert.py robots.py auth.py vse.py ocr.py sites.py smoke_test.py ./
COPY scripts ./scripts
COPY web ./web
RUN useradd -r -u 10001 app && mkdir /data && chown app /data
ENV HOST=0.0.0.0 PORT=8000 PORYGON_DB=/data/porygon.db

FROM base AS crawler
USER root
RUN apt-get update \
    && apt-get install --no-install-recommends -y \
        tesseract-ocr tesseract-ocr-osd tesseract-ocr-deu tesseract-ocr-fra tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
COPY requirements-ocr.txt .
RUN pip install --no-cache-dir -r requirements-ocr.txt
USER app
CMD ["python", "crawler.py", "--loop"]

FROM base AS server
USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT','8000'))"
CMD ["python", "server.py"]
