FROM node:24-bookworm-slim AS ui
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM python:3.13-slim-bookworm AS runtime
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /uvx /usr/local/bin/
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
COPY backend/src ./src
RUN uv sync --locked --no-default-groups
COPY --from=ui /build/out /app/frontend/out
ENV STATIC_DIR=/app/frontend/out PYTHONUNBUFFERED=1
RUN useradd --create-home --uid 10001 eventflow && chown -R eventflow:eventflow /app
USER eventflow
EXPOSE 8000
CMD ["sh","-c","exec .venv/bin/uvicorn eventflow.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
