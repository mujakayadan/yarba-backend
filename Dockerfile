# App image: copies source on top of the pre-built base (deps + Playwright).
# Rebuild the base when pyproject.toml, uv.lock, or Dockerfile.base changes.
#
# Local build (no registry):
#   docker build -f Dockerfile.base -t yarba-base .
#   docker build --build-arg BASE_IMAGE=yarba-base -t yarba-backend .
#
# DigitalOcean pulls the published base from GHCR (public package, or add GHCR credentials in App settings).

# ghcr.io/mujakayadan/yarba-backend-base:7f6ce55bfcef076b8170ab9bf99c109d6543b7a9
ARG BASE_IMAGE=ghcr.io/mujakayadan/yarba-backend-base@sha256:422ca6f62885dfd180cf31be1506a53e6bde0a508901def632b24522ac3201af
FROM ${BASE_IMAGE}

WORKDIR /app

# ghcr.io/astral-sh/uv:0.14.0
COPY --from=ghcr.io/astral-sh/uv@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /uvx /bin/
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev && .venv/bin/python -m playwright install chromium

COPY . .

# Production DigitalOcean runtime artifact; DO app spec does not set APP_ENV.
ENV APP_ENV=production
ENV UV_NO_SYNC=1

EXPOSE 8000

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--loop", "uvloop", "--http", "httptools", "--proxy-headers", "--forwarded-allow-ips", "*"]
