# ── CyberLab Forum – Dockerfile ──────────────────────────────────────────
#   src/
#   ├── app/            Flask app (app.py, wsgi.py, templates/, static/)
#   ├── tests/
#   ├── requirements.txt
#   ├── Dockerfile      ← this file
#   └── docker-compose.yml

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    FORUM_DB_PATH=/data/forum.db

RUN useradd -m -u 1000 forum \
    && mkdir -p /data && chown forum:forum /data

WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=forum:forum app ./app

USER forum
VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/health')" || exit 1

CMD ["gunicorn", \
     "--workers", "2", \
     "--bind", "0.0.0.0:8080", \
     "--access-logfile", "-", \
     "--error-logfile", "-", \
     "app.wsgi:application"]
