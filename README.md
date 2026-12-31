<div align="center">

# YARBA Backend

**Y**et **A**nother **R**esume **B**uilder **A**pp

*Portfolio-first AI for resumes, cover letters, portfolio sites, and job applications — the LLM selects from your real experience, it never invents it.*

[![CI](https://github.com/mujakayadan/yarba-backend/actions/workflows/ci.yml/badge.svg)](https://github.com/mujakayadan/yarba-backend/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.14-blue?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-async%20API-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-18-blue)](https://www.postgresql.org/)
[![Tests](https://img.shields.io/badge/tests-257-brightgreen?logo=pytest&logoColor=white)](tests/)
[![Ruff](https://img.shields.io/badge/lint-Ruff-D7FF64?logo=ruff&logoColor=black)](https://docs.astral.sh/ruff/)
[![ty](https://img.shields.io/badge/types-ty-E67E22)](https://docs.astral.sh/ty/)
[![License](https://img.shields.io/badge/License-Elastic%202.0-005571)](LICENSE)

<br/>

![LiteLLM](https://img.shields.io/badge/LiteLLM-OpenAI%20%7C%20Anthropic%20%7C%20Gemini-black)
![AWS](https://img.shields.io/badge/AWS-S3%20%26%20CloudFront-232F3E?logo=amazonaws&logoColor=white)
![Playwright](https://img.shields.io/badge/Playwright-job%20scraping-2EAD33?logo=playwright&logoColor=white)
![Typst](https://img.shields.io/badge/Typst-PDF%20pipeline-008080?logo=typst&logoColor=white)
![Resend](https://img.shields.io/badge/Resend-email%20delivery-black)
![Docker](https://img.shields.io/badge/Docker-multi--stage-2496ED?logo=docker&logoColor=white)
![DigitalOcean](https://img.shields.io/badge/DigitalOcean-deploy-0080FF?logo=digitalocean&logoColor=white)

</div>

---

## The idea

Most AI resume builders read a job description and **hallucinate** skills and bullet points to match it. You end up with a resume that sounds perfect on paper but doesn't reflect what you actually did.

**YARBA takes a different path.**

You maintain a **portfolio** — your full career dataset: every role, project, skill, publication, and achievement, with multiple bullet points per job. When you apply, the LLM **selects and tailors** content from *your* data based on the job posting and *your* preferences. Nothing is fabricated; every line traces back to something you entered.

```
  Typical AI builder                    YARBA
  ──────────────────                    ─────
  Job posting  ──►  Invent skills       Portfolio (all your data)
                    & bullet points            │
                                               ▼
  Job posting  ──►  Generic output       LLM selects & ranks
                    that may be false          │
                                               ▼
                                         Tailored resume
                                         (truthful, preference-aware)
```

---

## What this demonstrates

| Capability | Implementation |
|------------|----------------|
| **Truthful AI** | LLM constrained to portfolio + profile data via structured prompts and JSON schema validation |
| **Layered architecture** | `api` routers → service layer → repositories → SQLAlchemy models, wired with FastAPI DI |
| **Multi-provider LLM** | Vercel AI Gateway through LiteLLM with automatic model fallback |
| **Typst pipeline** | Structured JSON and shared document styles for PDF resumes and cover letters |
| **Job scraping** | Playwright + site-specific and generic extractors for career pages |
| **Browser auto-apply** | CLI agent (`scripts/apply.py`) — scrape job → prepare autofill payload → Playwright form fill; human-in-the-loop for CAPTCHA/verification |
| **One-click portfolio sites** | Jinja2 themes → S3 + CloudFront at `{subdomain}.yarba.app`; theme, subdomain, deploy in one flow |
| **Portfolio chatbot** | Public chat API grounded in portfolio + life story; embedded widget on static sites (profile picture avatar) |
| **Application tracking** | Job applications API — prepare autofill payloads, track status, PAT-scoped agent access |
| **Email automation** | Inbound webhooks → parse job from email → generate PDF → deliver via Resend |
| **Storage abstraction** | Local filesystem or S3 with CloudFront signed URLs; image/PDF validation |
| **Production hygiene** | GitHub Actions CI, Ruff, ty, OpenAPI schema drift gate, 257 pytest tests, pre-commit hooks, typed Pydantic v2 settings |

---

## Architecture

```mermaid
flowchart TB
    subgraph clients [Clients]
        Web[Web app]
        Email[Email webhook]
    end

    subgraph api [API layer]
        Routers[FastAPI routers]
        MW[Auth · rate limit · errors]
    end

    subgraph core [Core services]
        ResumeGen[Resume generation]
        CoverGen[Cover letter generation]
        JobExt[Job extraction]
        ApplySvc[Applications & autofill]
        SiteGen[Portfolio website generator]
        ChatSvc[Portfolio chatbot]
        EmailSvc[Email resume service]
        LLM[LLM service]
        Typst[Typst service]
        Storage[Storage provider]
    end

    subgraph hosting [Static hosting]
        S3Host[S3 + CloudFront]
    end

    subgraph data [Data & integrations]
        Postgres[(PostgreSQL / SQLAlchemy)]
        S3[AWS S3 / CloudFront]
        Providers[Vercel AI Gateway]
    end

    Web --> Routers
    Email --> Routers
    Routers --> MW --> ResumeGen & CoverGen & JobExt & ApplySvc & EmailSvc
    Routers --> SiteGen & ChatSvc
    SiteGen --> S3Host
    ChatSvc --> LLM
    ResumeGen --> LLM & Typst
    ResumeGen --> Postgres
    CoverGen --> LLM & Typst
    JobExt --> Playwright[Playwright]
    ApplySvc --> JobExt
    ApplySvc --> Postgres
    EmailSvc --> ResumeGen
    LLM --> Providers
    Typst --> PDF[PDF output]
    Storage --> S3
```

---

## Features

### Core — portfolio-first documents

- **Portfolio management** — store complete career history with rich bullet points per role, plus life story for AI context
- **Preference-aware selection** — LLM ranks and picks content aligned with your rules (clearance filters, tone, emphasis)
- **Typst PDF output** — publication-quality resumes and cover letters, not HTML templates
- **Document parsing** — import existing resumes from PDF and DOCX into your portfolio
- **Multi-channel delivery** — API, email-to-resume workflow, cloud storage for assets

### Job discovery & apply

- **Job URL scraping** — paste a careers URL; Playwright extractors capture title and description for tailoring
- **Email job intake** — forward a job email; webhook pipeline extracts requirements and can trigger resume generation
- **Application autofill** — `prepare` API builds form-ready payloads from portfolio + profile + eligibility answers
- **Browser auto-apply CLI** — `scripts/apply.py` drives Playwright + LLM to fill application forms (dry-run by default); pauses for CAPTCHA and email/SMS verification. See [AGENTS.md](AGENTS.md)
- **Application tracking** — record job URLs, status, and linked resume/cover letter per application
- **Agent tokens (PATs)** — scoped personal access tokens for automation scripts (`jobs:extract`, `applications:*`, etc.)

### Portfolio websites

- **One-click site creation** — pick a theme, choose a subdomain, and deploy; static site goes live at `https://{subdomain}.yarba.app`
- **Managed hosting** — generated HTML/CSS/JS uploaded to S3 with CloudFront; redeploy on portfolio or config changes
- **Portfolio chatbot** — optional AI assistant on live sites; answers from portfolio data and life story in first person; profile picture as avatar; optional Calendly link for scheduling (`POST /api/v1/public/portfolio/chat`)
- **Public portfolio API** — token-authenticated JSON feed for external SPAs (`GET /api/v1/public/portfolio/content`)

---

## Tech stack

| Layer | Technologies |
|-------|--------------|
| **Runtime** | Python 3.14, [uv 0.14.0](https://docs.astral.sh/uv/) |
| **API** | FastAPI, Uvicorn, Pydantic v2, python-multipart |
| **Database** | PostgreSQL 18, SQLAlchemy Core, psycopg, Alembic |
| **Auth** | PyJWT, password sessions, Google and Apple OAuth |
| **AI** | LiteLLM, structured JSON output, Jinja2 prompts |
| **Documents** | Typst, pdfminer-six, python-docx, Pillow |
| **Scraping** | Playwright, BeautifulSoup |
| **Cloud** | boto3 (S3), CloudFront signing, AWS deployment service |
| **Email** | Resend, Svix webhook verification |
| **Quality** | pytest, pytest-asyncio, Ruff, ty, OpenAPI drift check, pre-commit, vulture |

---

## Project layout

```
api/          # Routes, schemas, middleware, dependencies
core/         # Models, services, repositories, Typst, job extraction
config/       # Typed settings (pydantic-settings)
utils/        # Storage, validation, file helpers
scripts/      # CLI utilities and migration runner
tests/        # API, service, and integration tests
templates/    # Typst and portfolio website themes
```

---

## Quick start

**Prerequisites:** Python 3.14, [uv 0.14.0](https://docs.astral.sh/uv/), Docker (for local PostgreSQL 18 + Mailpit via `docker-compose.yml`). The locked Python dependencies include Typst. Install DejaVu Sans for the same sans-serif typography as the container.

```bash
uv python pin 3.14
uv sync --locked
uv run playwright install chromium   # required for job scraping and auto-apply
docker compose up -d                 # isolated local PostgreSQL (5432) + Mailpit (1025 / 8025)
cp .env.example .env                 # defaults to APP_ENV=local and DATABASE_URL targeting yarba_local
uv run alembic upgrade head
uv run uvicorn api.main:app --reload --reload-dir api --reload-dir config --reload-dir core --reload-dir utils
```

Open **http://127.0.0.1:8000/docs** for interactive API documentation.

### Career Graph

Portfolio entries carry `entry_id`, `source_key`, `synced_at` and a list of `bullet_ids` aligned with `bullets`. MCP clients can use `entry_id` and `bullet_id` in update_portfolio patches to keep edits stable across reordering. Résumé generation and page fitting use short request-local references. The server resolves selections against the original portfolio IDs before saving the document. Regenerate to apply portfolio edits to a résumé. Existing exports keep their original text.

## Resume generation jobs

Send an authenticated `POST /api/v1/resumes` with `job_description`, optional `template_id`, `job_description_url`, `target_pages` (1 or 2) and `compile_pdf` (defaults to true). Send an `Idempotency-Key` of up to 128 characters and reuse it for transport retries. HTTP 202 returns `job_id`, `state`, `sequence` and `message`. Personal access tokens need `resumes:write` for job operations.

| Endpoint under `/api/v1` | Result |
| --- | --- |
| `GET /jobs` | Latest 30 jobs for the caller |
| `GET /jobs/{job_id}` | Current status, including `resume_id` on completion |
| `GET /jobs/{job_id}/events` | SSE progress with JSON data. Pass `Last-Event-ID` to resume |
| `POST /jobs/{job_id}/cancel` | Stop before finalization |
| `POST /jobs/{job_id}/dismiss` | Hide a failed job from the dashboard. Its link and retry remain available until expiration. |
| `POST /jobs/{job_id}/retry` | Requeue a retryable failed job |
| `GET /resumes/{resume_id}` | Published résumé |

Generation and regeneration open the summary with the latest dated job title, spelling out “Sr.” as “Senior” without changing employment entries. Total professional experience counts completed years across enabled employment timelines, including omitted roles. Use month and year for each start and end date, or mark a current job as present. Overlapping months count once. Gaps, education and undated roles do not count. Generation and regeneration prioritize verified outcomes and role-specific skills. Yarba ranks enabled projects against the job before selecting content. Projects need direct relevance to the role. A preferred qualification alone cannot qualify a project. Dynamic mode considers up to two projects for one page and four for two pages. Dynamic mode reserves space for up to three strong matches on two pages or one on a single page. When multiple projects earn reserved space, each gets up to three bullets. Manual mode uses your project limit. Page fitting preserves the highest-ranked matches. The MCP get_resume result includes scores and selected entry IDs in content.project_ranking when projects were assessed. With work experience, the default order is summary, experience, skills, projects and other supporting sections, then education. Dynamic mode aims for 30-40 relevant skills in 5-7 rows for two pages (45 maximum), or 15-20 in 3-4 rows for one page (25 maximum). Typst measures ranked skill candidates before applying the final limit and favors filling shorter rows. Related categories can share a row. Skills must come from your portfolio. Sparse portfolios can yield fewer skills. Manual mode keeps your category names and limits. The fitter tries larger body type and spacing on underfilled pages while keeping skills at their measured size. Regeneration and fitting can reuse a concise bullet when its ID and wording still match the portfolio. Long migration bullets can omit implementation details while keeping scale and outcomes. Roles that fit a page stay together. When importing documents, put each achievement on its own marked line and keep qualifications and metrics together. Review the tailoring notes for gaps and overlapping dates. Confirm any employment arrangement in your portfolio.

Regenerate with `POST /api/v1/resumes/{resume_id}/regenerate?generate_pdf=true`. HTTP 202 returns a separate job ID. Use the completed event’s `resume_id` to reload the original document. Content-only regeneration clears the outdated PDF.

Invalid portfolio references trigger one automatic correction attempt. Failed jobs explain which step failed and how to recover.

For MCP production checks, pass `verification: true` on create or regenerate. These jobs run the same pipeline without publishing a résumé, changing the source or appearing in dashboard history. The job holds its PDF for one hour. Use the job ID with `get_resume_job` and `include_pdf_base64: true`.

With MCP, call `create_resume` or `regenerate_resume` (with `resume_id` and optional `generate_pdf`) and then `get_resume_job` with the returned job ID. To stream a call, send `Accept: application/json, text/event-stream` and a string or integer `params._meta.progressToken`. The server emits `notifications/progress` until the result. Use `include_pdf_base64` on the call that retrieves the completed document.

Set `AI_GATEWAY_API_KEY` on the server, separate workers and local apply CLI. Generation requires a Vercel team eligible for zero data retention. Keep `OPENAI_API_KEY` for safety moderation only. Never expose either key in the frontend. See [AI routing](docs/ARCHITECTURE.md#ai-routing).

The API runs one worker per process by default. Set `RESUME_WORKERS` from 0 to 8. For separate workers, set it to 0 on the API and run `uv run python -m core.services.resume_worker` per worker with the same database, storage, and provider configuration. Use shared storage across hosts. Disable proxy buffering for event streams. See [job lifecycle](docs/ARCHITECTURE.md#job-lifecycle).

---

## Development

| Task | Command |
|------|---------|
| Tests | `uv run pytest` |
| Lint | `uv run ruff check .` |
| Format | `uv run ruff format .` |
| Types | `uv run ty check` |
| OpenAPI | `uv run python scripts/export_openapi.py --check` |
| Dead code | `uv run vulture` |
| Migrations | `uv run python scripts/run_migrations.py migrate` |
| Git hooks | `uv run pre-commit install` |

See [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md).

---

## Deploy

**Docker (local):**

```bash
docker build -t yarba-backend .
```

**DigitalOcean App Platform** builds the root `Dockerfile`. The Python 3.14 base stage installs dependencies before the application source is copied, so Docker can reuse cached layers for source-only changes.

---

## Documentation

- [Architecture overview](docs/ARCHITECTURE.md)
- [Backend API reference](docs/api_documentation.md)
- [Authentication guide](docs/authentication_guide.md)
- [Portfolio hosting architecture](docs/portfolio_hosting_architecture.md)
- [Agent guide & apply CLI](AGENTS.md) — local auto-apply, PATs, human-in-the-loop rules
- [Database migrations](core/database/migrations/README.md)
- [Typst templates](docs/typst_templates.md)
- [Security policy](SECURITY.md)
- [Frontend integration reference](https://github.com/mujakayadan/yarba-frontend/blob/main/docs/api_documentation.md)

---

## License

Source is available under the [Elastic License 2.0](LICENSE). You may use, modify, and self-host the software. You may **not** offer it as a hosted or managed service where users access a substantial portion of its features — see the license for full terms.

---

<div align="center">

Built by [Muja Kayadan](https://github.com/mujakayadan)

</div>
