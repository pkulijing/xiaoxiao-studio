# Multi-stage slim web control plane image (supports linux/arm64 for ZSpace Z2Pro).
FROM --platform=$BUILDPLATFORM node:22-slim AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:0.11.32 AS uvbin

FROM python:3.12-slim AS runtime
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    UV_PYTHON_PREFERENCE=system \
    UV_LINK_MODE=copy \
    MINIMAX_DATA_DIR=/data \
    MINIMAX_ASSETS_DIR=/data/assets \
    MINIMAX_ENV_FILE=/data/.env.local \
    MOBILE_HOST=0.0.0.0 \
    MOBILE_PORT=8189 \
    MOBILE_PROXY_HEADERS=1 \
    MOBILE_FORWARDED_ALLOW_IPS=*

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=uvbin /uv /uvx /usr/local/bin/

WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY vendor/wheels ./vendor/wheels
COPY src ./src
COPY configs ./configs
COPY productions ./productions
COPY --from=frontend /build/frontend/dist ./frontend/dist

RUN uv sync --frozen --no-default-groups \
    && mkdir -p /data/assets/input /data/assets/output \
    && chmod 700 /data

VOLUME ["/data"]
EXPOSE 8189

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8189/api/session >/dev/null || exit 1

CMD ["/app/.venv/bin/python", "-m", "minimax.mobile_launcher"]
