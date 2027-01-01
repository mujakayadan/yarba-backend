# Architecture

This document describes how the YARBA backend is structured, how data flows through the system, and the design decisions behind each major component.

For setup and development commands, see the [README](../README.md).

---

## Design principle: portfolio-first generation

Most AI resume tools treat the job description as the source of truth and generate content to match it — often inventing skills and bullet points the candidate never had.

YARBA inverts that model:

1. The user maintains a **portfolio** — the complete, authoritative record of their career (roles, projects, skills, publications, etc.), with multiple bullet points per job.
2. A **job description** provides context for tailoring (from a URL, pasted text, or parsed email).
3. The **LLM selects and ranks** content from the portfolio according to user **preferences** (tone, emphasis, clearance rules, model preferences).
4. The result is stored as structured resume content, then rendered to **Typst → PDF**.

Every line in the output traces back to portfolio data. The model is constrained by prompts, portfolio injection, and a Pydantic output schema (`ResumeOutputSchema`).

---

## High-level overview

```mermaid
flowchart TB
    subgraph entry [Entry points]
        HTTP[REST API /api/v1]
        WH[Email webhook /webhooks/resend]
    end

    subgraph middleware [Middleware stack]
        EH[Error handler]
        LOG[Request logging]
        RL[Rate limiting]
        AUTH[Yarba JWT and agent tokens]
    end

    subgraph services [Domain services]
        RG[ResumeGenerationService]
        CG[CoverLetterGenerationService]
        PS[PromptService]
        LLM[LLMService]
        LS[TypstService]
        JS[JobService]
        ES[EmailResumeService]
    end

    subgraph persistence [Persistence]
        REPO[Repositories]
        POSTGRES[(PostgreSQL / SQLAlchemy)]
    end

    HTTP --> EH --> LOG --> RL --> AUTH
    WH --> EH
    AUTH --> RG & CG & JS
    RG --> PS & LLM & LS & REPO
    CG --> PS & LLM & LS & REPO
    ES --> RG & JS & REPO
    REPO --> POSTGRES
    LLM --> Providers[Vercel AI Gateway]
    LS --> PDF[typst → PDF bytes]
```

---

## Layered structure

| Layer | Location | Responsibility |
|-------|----------|----------------|
| **API** | `api/` | HTTP routes, request/response schemas, middleware, FastAPI dependencies |
| **Core** | `core/` | Domain models, business logic, repositories, Typst, job extraction |
| **Config** | `config/` | Typed settings (`pydantic-settings`), logging |
| **Utils** | `utils/` | Cross-cutting helpers (storage, validation, file I/O) |
| **Prompts** | `prompts/` | Jinja2 prompt templates loaded by `PromptLoader` |
| **Templates** | `templates/` | Typst document templates and portfolio website themes |
| **Scripts** | `scripts/` | CLI tools, one-off migrations, debugging utilities |

### Dependency direction

```
api/routers  →  api/dependencies  →  core/services  →  core/repositories  →  core/models
                     ↓
              config/settings
```

Routers stay thin: validate input, resolve dependencies, call a service, map the response. Business rules live in services, not in route handlers.

---

## Application bootstrap

`api/main.py` is the entry point.

1. **Environment** — loads `.env.local` (preferred) or `.env` via `python-dotenv`.
2. **Lifespan** — on startup:
   - `init_db()` checks PostgreSQL connectivity.
   - Startup logs how many Google OAuth audiences are configured.
3. **Middleware** — error handling, logging, rate limiting (see below).
4. **Routers** — mounted under `/api/v1` with OpenAPI tag metadata.

Static profile pictures are served from `/static/...` when `storage.provider` is `local`.

---

## Authentication

| Concern | Implementation |
|---------|----------------|
| Identity | Password hashes and direct Google and Apple ID tokens |
| Token verification | `api/middleware/auth.py` — Yarba JWT or agent personal access token |
| User resolution | `AuthenticatedUser` model linked to PostgreSQL `User` document |
| Dependency injection | `CurrentUser` / `CurrentActiveUser` annotations in `api/dependencies/auth.py` |

Unauthenticated routes include health checks, OpenAPI docs, and inbound webhooks (verified separately via Svix).

---

## Middleware stack

Registered in `api/middleware/__init__.py` via `setup_middlewares()`:

| Order | Middleware | Purpose |
|-------|------------|---------|
| 1 | Error handler | Normalizes exceptions to consistent HTTP responses |
| 2 | Request logging | Structured request/response logging (bodies off by default) |
| 3 | Rate limiting | Global and per-route limits; PDF endpoints have stricter caps |

Excluded paths: `/docs`, `/redoc`, `/openapi.json`, `/`, `/api/v1/webhooks`.

---

## Domain model

### Core entities

```mermaid
erDiagram
    User ||--o| Profile : has
    User ||--o{ Portfolio : owns
    User ||--o{ Resume : creates
    User ||--o{ CoverLetter : creates
    Portfolio ||--o{ PortfolioWebsite : generates
    Resume }o--|| Profile : uses
    Resume }o--|| Portfolio : selects_from
    Resume {
        string job_description
        object content
        object llm_usage
    }
    Portfolio {
        list work_experience
        list projects
        list skills
        object career_summary
    }
```

**Portfolio** is the canonical career dataset. Each `WorkExperience` entry carries
month-level `start_date` / `end_date` fields, a `current` flag, and a
`responsibilities` list. Date ranges are validated and work history is normalized
newest-to-oldest. The LLM chooses which responsibility bullets to include — it
does not author new ones from scratch.

**Resume** is a job-specific artifact: it references a portfolio and profile, stores the job description, holds LLM-generated structured content, and tracks per-generation LLM usage/cost.

**Profile** holds personal information, system preferences (clearance checks, feature flags), and per-user LLM provider settings.

---

## Resume generation pipeline

REST and MCP submit work to the same PostgreSQL job table. The email and application preparation services wait for a result from that queue because they need a completed attachment or résumé ID.

### Job lifecycle

1. The API validates input and stores an owner-scoped request. A unique index on user and idempotency key prevents duplicate submissions. Reusing a key with different content returns HTTP 409.
2. Each worker atomically claims one available job for 60 seconds and renews the lease every 10 seconds. A new claim changes the lease token. Updates from a superseded runner cannot advance the job. Work interrupted during an external call can repeat.
3. The worker loads the profile and portfolio, checks eligibility, extracts the role and tailors a private draft. Selection and summary writing share one model call. GPT-6 requests omit temperature to preserve reasoning defaults. Successful tailoring is checkpointed before PDF compilation.
4. Typst compiles the draft. For a one- or two-page target, pdfminer measures each candidate. The fitter tries larger type and spacing on an underfilled final page before adding evidence. It discards layouts that spill or fail to improve coverage. For a two-page target with up to 14% of a third page filled, the fitter tries halfway between normal and compact spacing. If needed, it tests a quarter step toward normal for underfill or toward compact for overflow. Full compact spacing remains available if the document still spills. One-page targets use full compact spacing for small overflows. When a two-page result has a page below 90% fill and the pages differ by at least five percentage points, the fitter tests wider entry spacing on the shorter page. It keeps the change only if both pages still fit, the shorter page gains coverage, the gap shrinks and page two stays above its minimum or improves. At most two model revisions run, each subject to the same editorial checks as the initial draft. The final result includes actual page count, last-page fill and fit status. A best-effort fit can miss the target.
5. The worker saves the PDF when requested, records the winning draft and storage key, then inserts the complete résumé at the reserved job ID. Recovery can repeat publication without inserting a second résumé. Regeneration publishes to the existing ID only if the owner and original update timestamp still match. Failed or cancelled regeneration leaves the saved résumé intact. Completion clears the draft.
6. Cancellation invalidates the lease before finalization. A provider call already in progress can still incur cost. Failed jobs can be retried within a four-claim budget. A claim times out after ten minutes. The worker expires terminal job records after seven days. Account deletion also removes the user's jobs.

### Progress delivery

Each state transition appends an event and updates the job in one SQL update. Event IDs start at 1. The REST stream replays events after the supplied cursor and sends idle comments roughly every 12 seconds. Disconnecting leaves generation running. Responses exclude request and draft data. The MCP stream uses the same ordered events and returns a single terminal JSON-RPC result.


Cover letters use the same compiler through `CoverLetterGenerationService`.

## Typst subsystem

`core/typst/renderer.py` normalizes structured content and starts `compile_pdf.py` with a 60-second timeout. Each document type maps to a fixed template under `templates/typst/`. The compiler reads user data through `sys.inputs` and restricts file access to the template directory. See [Typst templates](typst_templates.md).

## LLM integration

`LLMService` (`core/services/llm_service.py`) wraps [LiteLLM](https://github.com/BerriAI/litellm).

| Feature | Detail |
|---------|--------|
| Multi-provider | Vercel AI Gateway using OpenAI, Anthropic and Google models |
| Preferences | A supported profile model selects the primary model. Credentials stay on the server. |
| Structured output | `get_structured_completion()` with Pydantic schema validation |
| Cost tracking | Token counts and estimated cost stored per resume/cover letter |
| JSON repair | `json-repair` fallback when model output is malformed |

### AI routing

The API, workers and local apply agent use `AI_GATEWAY_API_KEY` for the Vercel Chat Completions API. Standard requests use `LLM_DEFAULT_MODEL` (GPT-6.2 Sol) with Claude Sonnet 5.5 and Gemini 3.8 Flash as alternatives. Fast requests use `LLM_FAST_MODEL` (GPT-6 Luna), then Gemini 3.1 Flash Lite and Claude Haiku 5.5. Yarba excludes the primary from the list of alternatives. All routes require zero data retention. Account-wide funding and eligibility errors can block every route.

Creation and regeneration share the same worker. Model attempts stay within one job. Both the browser and MCP receive the job outcome. Usage records identify the serving model. The separate OpenAI moderation API uses `OPENAI_API_KEY`.

Prompts are **not** embedded in the service. `PromptService` + `PromptLoader` keep templates in `prompts/` as versionable, testable files.

---

## Job extraction

`core/job_extractor/` handles turning a job posting URL into structured text for resume tailoring.

```mermaid
flowchart LR
    URL[Job URL] --> EM[ExtractorManager]
    EM -->|linkedin.com| LI[LinkedInExtractor]
    EM -->|other domains| GE[GenericExtractor]
    GE -->|on failure| C4[Crawl4AIExtractor optional]
    LI & GE & C4 --> JD[JobDetails model]
```

- **LinkedInExtractor** — specialized scraper for LinkedIn job pages (Playwright).
- **GenericExtractor** — domain-specific CSS selectors with Playwright; optimized for common job boards.
- **Crawl4AIExtractor** — optional fallback when generic extraction fails.

Job text can also arrive via **email body parsing** (`core/utils/email_body_parser.py`) when users forward postings to the email-to-resume address.

---

## Email-to-resume flow

Enabled when `features.enable_email_to_resume` is true.

```mermaid
sequenceDiagram
    participant Resend
    participant WH as /webhooks/resend
    participant ES as EmailResumeService
    participant RGS as ResumeGenerationService
    participant Out as Resend outbound

    Resend->>WH: email.received (Svix-signed)
    WH->>WH: verify signature
    WH->>ES: background task process_inbound_email()
    ES->>ES: match sender to User
    ES->>ES: parse job description from email body
    ES->>RGS: create resume + generate content + compile PDF
    ES->>Out: send PDF attachment to sender
```

Webhook verification uses Svix headers (`core/utils/svix_verify.py`). Processing runs in a FastAPI `BackgroundTasks` handler so the webhook responds immediately.

---

## Storage

`utils/storage.py` defines a `StorageProvider` abstraction:

| Provider | Use case |
|----------|----------|
| **Local** | Development; files under configurable paths; served via FastAPI `StaticFiles` |
| **S3** | Production file storage (profile pictures, generated assets) |
| **CloudFront** | Signed URLs for time-limited private access |

All uploads pass validation (image type/size via Pillow, PDF magic-byte check) before persistence.

---

## Career Graph

A profile owns contact information. Each portfolio stores its ordered section layouts. A source identifies a manual entry, a CV or transcript import, or an external key such as a GitHub repository. Entries point to sources and bullets point to entries. The API returns ordered bullet text and aligned stable IDs. A portfolio update commits the section layout and evidence rows together.

Project selection scores all enabled project entries in batches of up to 50. The model grades core domain, required qualifications, depth, outcomes and preferred qualifications on a 0-4 scale. The server computes recency from the project year (4 for current, minus one per year down to zero). The respective weights are 35%, 25%, 15%, 10%, 10% and 5%. A domain grade below 3 excludes the project. Dynamic mode shortlists two projects for one page or four otherwise. Manual caps apply across project sections. The server keeps the highest-ranked projects for the available slots. Dynamic mode reserves up to three slots on two pages or one on a single page for eligible projects scoring at least 75/100. When several slots are reserved, the server keeps up to three bullets per project in the writer's domain relevance order. The snapshot stores component grades, eligibility, weighted scores and selected IDs in content.project_ranking. Regeneration and page fitting reuse the scores for an identical job, project evidence, rubric and calendar year. Ranking details stay out of the PDF and cover letter prompt.

Generation, regeneration and page fitting accept a summary body, ordered evidence IDs and ranked groups of exact skill tags. The server builds the opening from the most recent dated employment title and the union of employment months across the enabled portfolio before selection. It counts through the last complete UTC month, includes completed end months and omits the number below one year. Structured dates take precedence over month-level period text. A role title supplies seniority independently of tenure and the target job. The editorial review verifies tags within each source section, removes duplicates and ranks job matches and evidence in selected bullets. Dynamic mode consolidates related skills into up to seven groups and 45 tags, or four groups and 25 tags for one page. A single isolated Typst query measures up to 12 ranked candidates per group in the selected font. The measurement and PDF share a fixed skill font size for each template, including spacious layouts. Rows retain the leading skill and fit subsequent tags within 95% of printable width. Below 85%, a longer alternative can replace the last tag. The document cap removes trailing skills from rows that would remain fullest. The saved selection feeds both MCP and the PDF. Short adjacent groups can share a line. Manual mode uses the configured category and per-group limits. Each bullet is scored for job overlap, outcome language, measurements, ownership and length. Selected roles reserve space for a strong result. In dynamic mode a work section can recover relevant high-scoring roles even when a fitting pass omits them. The model proposes one excerpt per selected bullet during tailoring and fitting. Prior excerpts from regeneration or fitting must pass the same validation against the current bullet ID and text. The editor can omit migration details between an action and its outcome. The server checks source word order, the opening word, qualifiers, key measurements and links. It uses a supported excerpt or retains source wording when a shorter extract would lose evidence. Bullet IDs stay aligned. Imports separate marked lists, join wrapped lines and deduplicate within each entry. The portfolio stays unchanged.

The server resolves IDs against the enabled portfolio, rejects unknown and duplicate IDs, and compiles a frozen snapshot. Regeneration creates another version. Submitting an application records the selected version. An existing export without known evidence is preserved without inferring provenance.

## Persistence

SQLAlchemy Core maps Pydantic records to PostgreSQL. The embedded worker wakes at submission and retry, checks expired leases on startup, and runs hourly cleanup. Standalone workers poll every second and require always-on database capacity.

## Settings

All configuration is centralized in `config/settings.py` using **Pydantic Settings v2**:

- Nested settings groups: `database`, `llm`, `storage`, `api`, `resend`, `features`, …
- Environment variables mapped via `validation_alias` (not deprecated `env=` on `Field`)
- Secrets use `SecretStr` where appropriate
- Single `settings` singleton imported across the app

This keeps services testable: tests override env vars or inject mocks via FastAPI dependency overrides.

---

## Database migrations

Run `uv run alembic upgrade head` with DATABASE_URL configured. Alembic compares the live schema with SQLAlchemy metadata using `uv run alembic check`. DigitalOcean runs the same upgrade before deployment.

## API surface

Routers mounted in `api/main.py`:

| Prefix | Router | Domain |
|--------|--------|--------|
| `/api/v1/auth` | `auth` | Registration, token exchange |
| `/api/v1/profiles` | `profiles` | User profile and preferences |
| `/api/v1/resumes` | `resumes` | Resume CRUD, generation, PDF |
| `/api/v1/cover-letters` | `cover-letters` | Cover letter CRUD, generation, PDF |
| `/api/v1/portfolios` | `portfolios` | Portfolio CRUD, parsing, import |
| `/api/v1` | `portfolio-websites` | Website generation and deployment |
| `/api/v1/jobs` | `job_router` | Job URL extraction and résumé job progress, replay and control |
| `/api/v1/webhooks` | `webhooks` | Inbound email (Resend) |

OpenAPI documentation is auto-generated at `/docs` and `/redoc`.

---

## Testing strategy

| Layer | Location | Approach |
|-------|----------|----------|
| API | `tests/api/` | Route and schema tests with dependency overrides |
| Services | `tests/core/` | Service logic, parsers, repositories |
| LLM format | `tests/test_resume_llm_format.py` | Schema validation without live API calls |
| Fixtures | `tests/conftest.py` | Isolated PostgreSQL test schemas |

CI runs Ruff, ty, OpenAPI checks and pytest on Python 3.14.

---

## Deployment

### Docker

The root `Dockerfile` uses a pinned Python 3.14 slim image. Its `base` stage installs uv, locked dependencies, DejaVu fonts and Playwright browsers. The application stage copies the source and starts Uvicorn.

The `build-base-image.yml` workflow builds the same `base` target and publishes it to `ghcr.io/mujakayadan/yarba-backend-base` on pushes to dev and main.

### DigitalOcean App Platform

Production deploys use the slim `Dockerfile` with the pre-built GHCR base image.

---

## Key design decisions

| Decision | Rationale |
|----------|-----------|
| Portfolio as source of truth | Prevents LLM hallucination; output is auditable against user data |
| Structured LLM output (Pydantic schema) | Type-safe content pipeline; Typst templates consume known shapes |
| LiteLLM abstraction | One gateway credential and provider-independent model fallback |
| Typst over HTML templates | Professional typography; user-controlled templates |
| Repository + service layers | Testable business logic; routers stay thin |
| Typed settings singleton | One config source; env-driven without magic strings |
| Background email processing | Webhook ACK is fast; generation can take 30s+ |
| Rate limits on PDF endpoints | Typst compilation is CPU-heavy; protects against abuse |
| Elastic License 2.0 | Source-open for learning and self-hosting; restricts commercial SaaS re-hosting |

---

## Related documentation

- [README](../README.md) — overview, quick start, badges
- [CONTRIBUTING.md](../CONTRIBUTING.md) — contributor setup
- [SECURITY.md](../SECURITY.md) — vulnerability reporting

- [AGENTS.md](../AGENTS.md) — conventions for AI-assisted development
