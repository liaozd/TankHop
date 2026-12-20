# syntax=docker/dockerfile:1

FROM python:3.13-slim AS runtime

ARG PYPI_INDEX_URL=https://pypi.org/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DJANGO_DEBUG=false \
    DJANGO_DB_PATH=/app/data/db.sqlite3 \
    PORT=8000 \
    WEB_CONCURRENCY=2 \
    GUNICORN_THREADS=2 \
    GUNICORN_TIMEOUT=60

WORKDIR /app

# Create non-root runtime user and persistent SQLite data directory
RUN groupadd --system tankhop \
    && useradd --system --gid tankhop --create-home tankhop \
    && mkdir -p /app/data \
    && chown -R tankhop:tankhop /app

COPY pyproject.toml README.md ./
RUN pip install --no-cache-dir --index-url "${PYPI_INDEX_URL}" .

COPY --chown=tankhop:tankhop manage.py ./
COPY --chown=tankhop:tankhop tankhop ./tankhop
COPY --chown=tankhop:tankhop stations ./stations
COPY --chown=tankhop:tankhop routing ./routing
COPY --chown=tankhop:tankhop optimizer ./optimizer
COPY --chown=tankhop:tankhop api ./api
COPY --chown=tankhop:tankhop --chmod=755 docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

USER tankhop

EXPOSE 8000

VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/api/v1/health/', timeout=3)" || exit 1

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["sh", "-c", "exec gunicorn tankhop.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers ${WEB_CONCURRENCY:-2} --threads ${GUNICORN_THREADS:-2} --timeout ${GUNICORN_TIMEOUT:-60} --access-logfile - --error-logfile -"]
