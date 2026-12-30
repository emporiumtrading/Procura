FROM python:3.11-slim AS base

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt runtime-linux-py311.lock ./
# The reviewed release platform has its own wheel set. Other developer
# architectures still resolve from the portable declarations.
RUN if [ "$(uname -m)" = x86_64 ]; then \
        python -m pip install --no-cache-dir --only-binary=:all: --require-hashes --force-reinstall -r runtime-linux-py311.lock; \
    else \
        python -m pip install --no-cache-dir -r requirements.txt; \
    fi && python -m pip check

# Copy application code
COPY __init__.py api_keys.py config.py database.py dependencies.py main.py model_registry.py models.py readiness.py scanner.py job_monitor.py /app/backend/
COPY ai /app/backend/ai
COPY automation /app/backend/automation
COPY routers /app/backend/routers
COPY scrapers /app/backend/scrapers
COPY security /app/backend/security
COPY tasks /app/backend/tasks
COPY workflows /app/backend/workflows

ARG PROCURA_REVISION
RUN if [ -n "$PROCURA_REVISION" ]; then echo "$PROCURA_REVISION" | grep -Exq '[0-9a-f]{40}' && printf %s "$PROCURA_REVISION" > /app/backend/revision.txt; fi

# Create non-root user
RUN useradd -m -r appuser && chown -R appuser:appuser /app
USER appuser

# Health check
HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD curl -f http://localhost:${PORT:-8001}/health || exit 1

EXPOSE 8001

# Default: run the API server
# Use shell form so $PORT env var is evaluated at runtime (required for Render/Railway)
CMD exec uvicorn backend.main:app --host "${BIND_HOST:-0.0.0.0}" --port "${PORT:-8001}" --workers 2 --no-access-log
