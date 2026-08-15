ARG NODE_IMAGE=node:22-alpine
ARG PYTHON_IMAGE=python:3.12-slim

FROM ${NODE_IMAGE} AS frontend-build

WORKDIR /workspace/frontend

RUN corepack enable \
    && corepack prepare pnpm@11.9.0 --activate

COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm build


FROM ghcr.io/astral-sh/uv:0.11.32 AS uv


FROM ${PYTHON_IMAGE} AS python-dependencies

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

COPY --from=uv /uv /uvx /bin/
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project


FROM ${PYTHON_IMAGE} AS runtime

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONPATH="/app" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app --no-create-home app

COPY --from=python-dependencies --chown=app:app /app/.venv /app/.venv
COPY --chown=app:app backend/alembic.ini backend/alembic.ini
COPY --chown=app:app backend/config.example.yaml backend/config.yaml
COPY --chown=app:app backend/app backend/app
COPY --from=frontend-build --chown=app:app /workspace/frontend/dist backend/app/web/static

EXPOSE 8000

USER app

CMD ["sh", "-ec", "alembic -c backend/alembic.ini upgrade head && if [ \"${PILOT_AUTH__MODE:-development}\" = \"development\" ]; then python -m backend.app.web.initialize; fi && exec uvicorn backend.app.main:create_app --factory --host 0.0.0.0 --port 8000 --workers 1"]
