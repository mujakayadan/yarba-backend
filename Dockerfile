# python:3.14-slim
FROM python@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS base

WORKDIR /app

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    build-essential \
    fonts-dejavu-core \
    git \
    ca-certificates \
    && apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# ghcr.io/astral-sh/uv:0.14.0
COPY --from=ghcr.io/astral-sh/uv@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /uvx /bin/

RUN mkdir -p logs && chmod 755 logs

COPY .python-version pyproject.toml uv.lock ./

RUN uv sync --frozen --no-dev \
    && .venv/bin/python -m playwright install --with-deps

ENV PATH="/app/.venv/bin:${PATH}"
ENV PYTHONUNBUFFERED=1
ENV PYTHON_PATH=/app
ENV PORT=8000
ENV LOG_LEVEL=INFO

FROM base AS app

COPY . .

# Production DigitalOcean runtime artifact; DO app spec does not set APP_ENV.
ENV APP_ENV=production
ENV UV_NO_SYNC=1

EXPOSE 8000

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--loop", "uvloop", "--http", "httptools", "--proxy-headers", "--forwarded-allow-ips", "*"]
