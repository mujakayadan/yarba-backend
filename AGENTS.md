# Agent guide (YARBA backend)

## Stack

- Python 3.13 (production) and 3.14 (CI), FastAPI, Beanie/MongoDB, uv 0.14.0, Ruff, ty, pytest

## Local Services

Start isolated local MongoDB 7 (`localhost:27017`) and Mailpit (`localhost:1025` SMTP, `http://localhost:8025` web UI):

```bash
docker compose up -d
```

## Commands

```bash
uv sync --locked
uv run pre-commit install
uv run ruff check . && uv run ruff format .
uv run vulture
uv run ty check
uv run pytest
uv run python scripts/export_openapi.py --check
uv run uvicorn api.main:app --reload --reload-dir api --reload-dir config --reload-dir core --reload-dir utils
```

## Apply CLI (Phase 3)

Local browser auto-apply using your PAT (dry-run by default — fills the form but does not submit):

**PowerShell (Windows):**

```powershell
$env:YARBA_PAT = "yarba_pat_..."
$env:YARBA_API_URL = "http://localhost:8000/api/v1"

uv run python scripts/apply.py --url "https://example.com/jobs/123"
uv run python scripts/apply.py --url "..." --submit   # actually submit (use with care)
```

The CLI uses `JobExtractor` locally, then calls `prepare` on the API. A Playwright + LLM agent drives apply; CAPTCHA and email/SMS verification pause for human input (`need_human`). Store a careers-site password under **Profile → Application Settings**; PATs need `applications:credentials:read`. Flags: `--manual-wait`, `--keep-open`, `--submit`. Browser session: `%USERPROFILE%\\.yarba\\apply-browser`.

Or pass the token inline (avoids persisting it in the shell session):

```powershell
uv run python scripts/apply.py --token "yarba_pat_..." --url "https://example.com/jobs/123"
```

**bash:**

```bash
export YARBA_PAT=yarba_pat_...
export YARBA_API_URL=http://localhost:8000/api/v1
uv run python scripts/apply.py --url "https://example.com/jobs/123"
```

Requires Playwright browsers (`playwright install chromium`) and an LLM key (`OPENAI_API_KEY`, etc.).
Fill **Profile → Application Settings** before running so eligibility answers are available.

## Layout

- `api/` — routes, schemas, middleware
- `core/` — domain models, services, repositories
- `config/` — settings (`config/settings.py`)
- `scripts/` — CLI utilities (see **Scripts** below)

## Scripts

| Script | Purpose |
|--------|---------|
| `run_migrations.py` | Database migrations (also used in CI and DigitalOcean pre-deploy) |
| `export_openapi.py` | Export `openapi.json` from the FastAPI app or verify it matches with `--check` |
| `process_data_retention.py` | Process due account deletions and expire export archives (DigitalOcean scheduled job `data-retention`, daily 07:00 UTC) |
| `apply.py` | Browser auto-apply CLI (see **Apply CLI** above) |
| `create_portfolio_site_token.py` | Issue a read-only token for an external portfolio SPA |
| `setup_s3_bucket.py` | One-time AWS S3 bucket setup for storage |
| `setup_cloudfront.py` | One-time CloudFront distribution setup for S3 |
| `merge_do_app_spec.py` | Merge migration and data-retention jobs into a DigitalOcean app spec (requires `doctl`) |
| `apply_do_app_spec.py` | Push merged spec to DigitalOcean (requires `doctl`) |

## Conventions

- Use `X | None`, `list[X]`, `dict[K, V]` (PEP 604), not `Optional`/`List`/`Dict`
- Pydantic v2: `model_config = ConfigDict(...)`, not nested `class Config`
- Settings fields: `validation_alias` for env names, not deprecated `env=` on `Field`
- Lint/format: Ruff only (no black/isort/flake8)
- Do not commit `.env`, credentials, or generated PDFs

## Architecture

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for system design and data flow.
