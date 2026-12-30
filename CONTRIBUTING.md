# Contributing

## Prerequisites

- Python 3.14 ([uv](https://docs.astral.sh/uv/) recommended)
- Docker (for isolated local PostgreSQL 18 + Mailpit via `docker-compose.yml`)

## Setup

```bash
uv python pin 3.14
uv sync --locked
uv run playwright install chromium
docker compose up -d
cp .env.example .env
# edit .env
```

## Git hooks

```bash
uv run pre-commit install
```

On `git commit`: Ruff, ty, and generic file checks (same quality bar as CI).

If you previously installed a pre-push hook, remove it:

```bash
uv run pre-commit uninstall --hook-type pre-push
```

Manual run: `uv run pre-commit run --all-files`

## Quality checks

```bash
uv run ruff check .
uv run ruff format .
uv run ty check
uv run python scripts/export_openapi.py --check
uv run pytest
uv run pre-commit run --all-files
```

CI runs the same steps on push and pull requests.

## Migrations

```bash
uv run python scripts/run_migrations.py status
uv run python scripts/run_migrations.py migrate
```

For tests, run `docker compose exec postgres createdb -U postgres yarba_test` once. Set TEST_DATABASE_URL to `postgresql://postgres@localhost/yarba_test`. Each session uses a separate schema.

For a PostgreSQL import, configure MONGODB_URI and MONGODB_DATABASE for the source and DATABASE_URL for an empty migrated target. Run `uv run python -m scripts.import_postgres` for a transactional rehearsal. Freeze writes, drain jobs and repeat with `--commit`. The importer checks each record, including unmodeled BSON in the private source_archive schema, and checks the source again before commit. Preserve the original database through verification. If writes resume, reconcile changes before switching databases.

## Community and security

By participating, you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md);
do not open a public issue for security-sensitive findings.

Contributions are accepted under the repository's
[Elastic License 2.0](LICENSE).
