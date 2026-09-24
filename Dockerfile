# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /usr/local/bin/uv

WORKDIR /app

# dependencies first for layer caching
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY app ./app

# UID/GID must match the owner of /data (NFS!); override at build time or via compose `user:`
ARG UID=1000
ARG GID=1000
RUN groupadd --gid "$GID" pathifier \
    && useradd --uid "$UID" --gid "$GID" --no-create-home --shell /usr/sbin/nologin pathifier \
    && mkdir -p /data \
    && chown pathifier:pathifier /data

ENV PATH="/app/.venv/bin:$PATH" \
    PATHIFIER_DATA_DIR=/data \
    PATHIFIER_PORT=8080 \
    NICEGUI_STORAGE_PATH=/data/.nicegui

USER pathifier
VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f\"http://127.0.0.1:{os.environ.get('PATHIFIER_PORT', '8080')}/healthz\", timeout=4)"]

CMD ["python", "-m", "app.main"]
