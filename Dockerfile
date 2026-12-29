# syntax=docker/dockerfile:1.7

# ---- Stage 1: build the SPA -------------------------------------------------
FROM node:22-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400 AS frontend-build
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- Stage 2: install Python deps --------------------------------------------
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS backend-build
WORKDIR /build
COPY backend/pyproject.toml backend/uv.lock ./
COPY --from=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /usr/local/bin/uv
# The venv must live at its final path so console-script shebangs resolve in the runtime stage.
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv
RUN uv sync --frozen --no-dev --no-install-project --extra postgres

# ---- Stage 3: runtime --------------------------------------------------------
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS runtime
LABEL org.opencontainers.image.title="Simplified-IAM" \
      org.opencontainers.image.description="Self-hosted identity governance & administration" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    SIA_FRONTEND_DIST=/app/frontend/dist \
    SIA_DATABASE_URL=sqlite+aiosqlite:////app/data/simplified-iam.db

RUN groupadd --system --gid 10001 sia && useradd --system --uid 10001 --gid sia --home-dir /app sia

WORKDIR /app
COPY --from=backend-build /app/.venv /app/.venv
COPY backend/alembic.ini backend/pyproject.toml ./
COPY backend/alembic ./alembic
COPY backend/app ./app
COPY --from=frontend-build /build/dist /app/frontend/dist
RUN mkdir -p /app/data && chown -R sia:sia /app

USER sia
VOLUME ["/app/data"]
EXPOSE 8095
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8095/api/health', timeout=4).status == 200 else 1)"

CMD ["/app/.venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8095", "--proxy-headers"]
