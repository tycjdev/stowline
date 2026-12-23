# syntax=docker/dockerfile:1.7
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    STOWLINE_STATIC_DIR=/app/web
RUN useradd --create-home --uid 10001 stowline
WORKDIR /app
COPY backend/pyproject.toml backend/alembic.ini ./
COPY backend/stowline ./stowline
COPY backend/migrations ./migrations
RUN pip install .
COPY frontend/ /app/web/
USER stowline
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=4).status==200 else 1)"
ENTRYPOINT ["python", "-m", "stowline.cli"]
CMD ["web"]
