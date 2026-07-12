# Skool Archiver — cloud image (web service + Playwright/Chromium).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

# Persisted data lives on a Fly volume mounted at /data.
ENV SKOOL_ARCHIVER_DATABASE_PATH=/data/archive.db \
    SKOOL_ARCHIVER_DOWNLOAD_DIR=/data/downloads \
    SKOOL_ARCHIVER_STORAGE_STATE_PATH=/data/state/storage_state.json \
    SKOOL_ARCHIVER_LOG_FILE=/data/archiver.log \
    SKOOL_ARCHIVER_HEADLESS=true \
    PORT=8080

WORKDIR /app

# Install the package first (cached unless deps change).
# Install web + postgres extras so the image can talk to either SQLite (default)
# or a PostgreSQL cluster (set DATABASE_URL) without rebuilding.
COPY pyproject.toml README.md ./
COPY skool_archiver ./skool_archiver
RUN pip install ".[web,postgres]"

# Install Chromium + its system dependencies for the resolved Playwright version.
RUN playwright install --with-deps chromium

# Ship default config; runtime env vars above override the data paths.
COPY config.yaml ./config.yaml

EXPOSE 8080
CMD ["python", "-m", "skool_archiver.web"]
