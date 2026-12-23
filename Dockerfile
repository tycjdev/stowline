# syntax=docker/dockerfile:1.7
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HAULBOOK_STATIC_DIR=/app/web
RUN useradd --create-home --uid 10001 haulbook
WORKDIR /app
COPY backend/pyproject.toml backend/alembic.ini ./
COPY backend/haulbook ./haulbook
COPY backend/migrations ./migrations
RUN pip install .
COPY frontend/ /app/web/
USER haulbook
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=4).status==200 else 1)"
ENTRYPOINT ["python", "-m", "haulbook.cli"]
CMD ["web"]
