# One image for every Python service; compose picks the command.
FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev
COPY src ./src
RUN uv sync --frozen --no-dev
RUN useradd --system --uid 10001 app
USER app
LABEL project=voice-banking-agent

# make test: same image plus dev tools
FROM base AS test
USER root
RUN uv sync --frozen
COPY tests ./tests
COPY .env.example ./
USER app
