# syntax=docker/dockerfile:1
# Multi-stage build:
#   base    - common runtime layers (deps + app code), no user switch / CMD.
#   dev     - base + dev tooling (pytest/mypy/ruff) + tests; used ONLY by the
#             `tests` compose service. Never shipped as an app service.
#   runtime - lean app image (LAST stage = default build target) used by
#             api, worker, beat, flower, and migrate.
FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# System deps: build tooling for psycopg/asyncpg, curl for healthchecks.
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential curl libpq5 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY alembic.ini ./alembic.ini
COPY alembic ./alembic
COPY scripts ./scripts
COPY src ./src

# Create the non-root user here; each final stage switches to it.
RUN useradd --create-home --uid 1000 appuser \
    && chown -R appuser:appuser /app


# --- Dev/test image: tooling + tests on top of base (kept OUT of runtime) ---
FROM base AS dev

COPY requirements-dev.txt ./requirements-dev.txt
RUN pip install -r requirements-dev.txt

COPY tests ./tests
COPY tools ./tools
COPY pytest.ini ./pytest.ini
RUN chown -R appuser:appuser /app
USER appuser

CMD ["pytest"]


# --- Runtime image (default target): lean, no test tooling ---
FROM base AS runtime
USER appuser

EXPOSE 8000

# Default command (api). docker-compose overrides for worker/beat/flower.
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
