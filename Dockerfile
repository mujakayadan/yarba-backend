# App image: copies source on top of the pre-built base (TeXLive + deps + Playwright).
# Rebuild the base when pyproject.toml, uv.lock, or Dockerfile.base changes.
#
# Local build (no registry):
#   docker build -f Dockerfile.base -t yarba-base .
#   docker build --build-arg BASE_IMAGE=yarba-base -t yarba-backend .
#
# DigitalOcean pulls the published base from GHCR (public package, or add GHCR credentials in App settings).

# ghcr.io/mujakayadan/yarba-backend-base:v1
ARG BASE_IMAGE=ghcr.io/mujakayadan/yarba-backend-base@sha256:86477e1c1e9b7452f1886e72f5085550199430ac14dd5b42acc01eacc6d6d939
FROM ${BASE_IMAGE}

WORKDIR /app

COPY . .

# Production DigitalOcean runtime artifact; DO app spec does not set APP_ENV.
ENV APP_ENV=production
ENV UV_NO_SYNC=1

EXPOSE 8000

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--loop", "uvloop", "--http", "httptools", "--proxy-headers", "--forwarded-allow-ips", "*"]
