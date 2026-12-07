# Backend image: FastAPI served by uvicorn. Database migrations run automatically at startup.
FROM python:3.12-slim

# PYTHONPATH: import the app from /app (next to alembic.ini), not from the installed copy.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app

WORKDIR /app

# Install dependencies first (only pyproject.toml and the package), so code-only changes
# reuse this cached layer.
COPY pyproject.toml ./
COPY app ./app
RUN pip install ".[postgres]"

COPY alembic.ini ./
COPY alembic ./alembic

# Run as an unprivileged user, not root.
RUN useradd --create-home --uid 10001 nova && chown -R nova /app
USER nova

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/api/health', timeout=4)"

# One worker: document indexing runs as in-process background tasks.
# PORT: hosts like Render choose the port through this variable; 8000 otherwise.
# --proxy-headers: trust X-Forwarded-* from the proxy in front of us (nginx, Render).
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips '*'"]
