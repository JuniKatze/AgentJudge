# syntax=docker/dockerfile:1.7
# NODE_VERSION 与 frontend/.node-version / frontend/mise.toml 的 node 保持同步(22)。
ARG NODE_VERSION=22
ARG PYTHON_VERSION=3.12

FROM node:${NODE_VERSION}-bookworm-slim AS web-build
WORKDIR /src/frontend
# 前端以 pnpm 严格模式构建:corepack 读取 package.json 的 packageManager 锁定
# pnpm 版本;依赖隔离模式由 pnpm-workspace.yaml 承载。npm 不兼容本项目,勿回退。
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN corepack pnpm install --frozen-lockfile
COPY frontend/ ./
RUN corepack pnpm run build

FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime
COPY --from=ghcr.io/astral-sh/uv:0.11.18 /uv /uvx /bin/

RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    AGENTJUDGE_DATA_DIR=/var/lib/agentjudge \
    AGENTJUDGE_AUDIT_ANCHOR_FILE=/var/lib/agentjudge/audit-anchor
WORKDIR /opt/agentjudge

COPY backend/pyproject.toml backend/uv.lock ./backend/
RUN cd backend && uv sync --frozen --no-dev --no-install-project
COPY backend/ ./backend/
COPY --from=web-build /src/frontend/dist ./frontend/dist

RUN groupadd --system --gid 10001 agentjudge \
    && useradd --system --uid 10001 --gid 10001 --home-dir /var/lib/agentjudge agentjudge \
    && install -d -o agentjudge -g agentjudge -m 0700 /var/lib/agentjudge
USER 10001:10001
WORKDIR /opt/agentjudge/backend

EXPOSE 3001
HEALTHCHECK --interval=30s --timeout=3s --start-period=15s --retries=3 \
  CMD ["/opt/agentjudge/backend/.venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:3001/health/live', timeout=2)"]
CMD ["/opt/agentjudge/backend/.venv/bin/python", "-m", "uvicorn", "server:app", "--host", "0.0.0.0", "--port", "3001"]
