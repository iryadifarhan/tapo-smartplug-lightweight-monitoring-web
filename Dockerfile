FROM python:3.12-slim AS dependencies
WORKDIR /build
COPY requirements.txt .
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --only-binary=:all: -r requirements.txt

FROM python:3.12-slim
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WEB_PORT=8080
WORKDIR /app
COPY --from=dependencies /opt/venv /opt/venv
COPY src/ ./src/
COPY config/settings.yaml ./config/settings.yaml
RUN groupadd --gid 10001 monitor \
    && useradd --uid 10001 --gid monitor --no-create-home monitor \
    && mkdir -p /app/data /app/logs \
    && chown monitor:monitor /app/data /app/logs
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ['WEB_PORT'] + '/api/health', timeout=3).close()"]
CMD ["python", "-m", "src.main"]
