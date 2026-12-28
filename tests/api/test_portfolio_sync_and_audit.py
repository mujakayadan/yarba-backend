"""API tests for portfolio bullet audit, polish preview, idempotent upsert, and GitHub import."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import AsyncClient

from api.deps import get_portfolio_bullet_service, get_portfolio_sync_service
from api.main import app as fastapi_app
from api.middleware.auth import get_current_active_user, get_current_user
from core.models.agent_access_token import AgentAccessToken
from core.models.portfolio import Portfolio, PortfolioSection, SectionEntry
from core.services.github_repo_context_service import GitHubRepoContextService
from core.services.portfolio_bullet_service import (
    PortfolioBulletService,
    _BulletsLLMOutput,
)
from core.services.portfolio_sync_service import PortfolioSyncService
from core.utils.tokens import AGENT_TOKEN_PREFIX, generate_token, hash_token


@pytest.mark.asyncio
async def test_audit_bullets_saved_portfolio_and_override(
    async_client: AsyncClient,
    test_portfolio: Portfolio,
    auth_headers: dict[str, str],
) -> None:
    test_portfolio.sections = [
        PortfolioSection(
            id="proj-1",
            title="Projects",
            layout="bullets",
            order=0,
            enabled=True,
            entries=[
                SectionEntry(
                    title="YARBA",
                    source_key="github:alice/yarba",
                    bullets=[
                        "Utilized a AI/ML model for optimal performance.",
                        "Architected an async FastAPI ingestion pipeline with Redis queues, cutting latency by 42% across 15,000 daily uploads.",
                    ],
                )
            ],
        )
    ]
    await test_portfolio.save()

    # 1. Default: audits user's saved portfolio
    resp = await async_client.post(
        "/api/v1/portfolios/audit-bullets",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_bullets"] == 2
    assert data["issue_counts"]["weak_verb"] == 1
    assert data["issue_counts"]["fluff"] == 1
    assert data["issue_counts"]["broken_grammar"] == 1
    assert data["sections"][0]["entries"][0]["source_key"] == "github:alice/yarba"

    # 2. Override sections payload without saving
    override_resp = await async_client.post(
        "/api/v1/portfolios/audit-bullets",
        headers=auth_headers,
        json={
            "sections": [
                {
                    "id": "custom-1",
                    "title": "Projects",
                    "layout": "bullets",
                    "order": 0,
                    "enabled": True,
                    "entries": [
                        {
                            "title": "Clean Project",
                            "bullets": [
                                "Built a deterministic Python rubric engine with Pydantic validation, scoring 100% of portfolio bullets in 4ms."
                            ],
                        }
                    ],
                }
            ]
        },
    )
    assert override_resp.status_code == 200
    override_data = override_resp.json()
    assert override_data["overall_score"] == 100
    assert override_data["total_issues"] == 0


@pytest.mark.asyncio
async def test_polish_bullets_preview_never_mutates_db(
    async_client: AsyncClient,
    test_portfolio: Portfolio,
    auth_headers: dict[str, str],
) -> None:
    original_bullet = "Worked on FastAPI backend for optimal performance."
    test_portfolio.sections = [
        PortfolioSection(
            id="proj-1",
            title="Projects",
            layout="bullets",
            order=0,
            enabled=True,
            entries=[SectionEntry(title="YARBA", bullets=[original_bullet])],
        )
    ]
    await test_portfolio.save()

    polished_text = (
        "Engineered an async FastAPI backend with Pydantic validation and Redis caching, "
        "serving portfolio audits with sub-50ms p95 latency."
    )
    fake_llm = MagicMock()
    fake_llm.get_structured_completion = AsyncMock(
        return_value=(_BulletsLLMOutput(bullets=[polished_text]), None)
    )
    fastapi_app.dependency_overrides[get_portfolio_bullet_service] = lambda: (
        PortfolioBulletService(llm_service=fake_llm)
    )
    try:
        resp = await async_client.post(
            "/api/v1/portfolios/polish-bullets",
            headers=auth_headers,
            json={
                "entry_title": "YARBA",
                "bullets": [original_bullet],
                "context": "Uses FastAPI, Pydantic, Redis, sub-50ms p95 latency.",
            },
        )
    finally:
        fastapi_app.dependency_overrides.pop(get_portfolio_bullet_service, None)

    assert resp.status_code == 200
    body = resp.json()
    assert body["original_bullets"] == [original_bullet]
    assert body["polished_bullets"] == [polished_text]
    assert body["after_score"] > body["before_score"]
    assert body["after_score"] == 100

    # Verify DB was NOT mutated
    refreshed = await Portfolio.get(test_portfolio.id)
    assert refreshed is not None
    assert refreshed.sections[0].entries[0].bullets == [original_bullet]


@pytest.mark.asyncio
async def test_upsert_entry_idempotent_and_raw_context_drafting(
    async_client: AsyncClient,
    test_portfolio: Portfolio,
    auth_headers: dict[str, str],
) -> None:
    test_portfolio.sections = []
    await test_portfolio.save()

    drafted = [
        "Built a Python CLI tool with Typer and Rich that syncs GitHub repositories into structured portfolio entries.",
        "Implemented deterministic rubric scoring in Python to flag weak action verbs and cliches across resume bullets.",
        "Added idempotent upsert matching by source key and normalized URL to prevent duplicate project records.",
    ]
    fake_llm = MagicMock()
    fake_llm.get_structured_completion = AsyncMock(
        return_value=(_BulletsLLMOutput(bullets=drafted), None)
    )
    bullet_svc = PortfolioBulletService(llm_service=fake_llm)
    sync_svc = PortfolioSyncService(
        bullet_service=bullet_svc,
        github_service=GitHubRepoContextService(),
    )
    fastapi_app.dependency_overrides[get_portfolio_sync_service] = lambda: sync_svc

    try:
        # 1. Create missing Projects section + draft bullets from raw_context
        create_resp = await async_client.post(
            "/api/v1/portfolios/entries/upsert",
            headers=auth_headers,
            json={
                "source_key": "github:alice/yarba-cli",
                "title": "yarba-cli",
                "url": "https://github.com/alice/yarba-cli",
                "period": "Mar 2026",
                "meta": "Python, Typer",
                "raw_context": "Python CLI built with Typer and Rich to sync GitHub repos and audit bullets.",
            },
        )
        assert create_resp.status_code == 200
        created = create_resp.json()
        assert created["action"] == "created"
        assert created["section_title"] == "Projects"
        assert created["entry"]["source_key"] == "github:alice/yarba-cli"
        assert len(created["entry"]["bullets"]) == 3
        assert created["bullet_audit"]["score"] >= 85

        # 2. Update idempotently by source_key
        update_key_resp = await async_client.post(
            "/api/v1/portfolios/entries/upsert",
            headers=auth_headers,
            json={
                "source_key": "github:alice/yarba-cli",
                "title": "YARBA CLI",
                "bullets": [
                    "Built a Python CLI tool with Typer and Rich that syncs 15 GitHub repositories into structured portfolio entries."
                ],
            },
        )
        assert update_key_resp.status_code == 200
        updated = update_key_resp.json()
        assert updated["action"] == "updated"
        assert updated["entry"]["title"] == "YARBA CLI"

        # 3. Update idempotently by normalized URL (trailing .git and www.)
        update_url_resp = await async_client.post(
            "/api/v1/portfolios/entries/upsert",
            headers=auth_headers,
            json={
                "title": "YARBA CLI v2",
                "url": "https://www.github.com/alice/yarba-cli.git/",
                "bullets": [
                    "Built a Python CLI tool with Typer and Rich that syncs 20 GitHub repositories into structured portfolio entries."
                ],
            },
        )
        assert update_url_resp.status_code == 200
        assert update_url_resp.json()["action"] == "updated"

        # Verify still only 1 Projects section with 1 entry
        refreshed = await Portfolio.get(test_portfolio.id)
        assert refreshed is not None
        assert len(refreshed.sections) == 1
        assert refreshed.sections[0].layout == "bullets"
        assert len(refreshed.sections[0].entries) == 1
        assert refreshed.sections[0].entries[0].source_key == "github:alice/yarba-cli"
    finally:
        fastapi_app.dependency_overrides.pop(get_portfolio_sync_service, None)


@pytest.mark.asyncio
async def test_upsert_entry_pat_scope_enforcement(
    async_client: AsyncClient,
    test_user,
    test_portfolio: Portfolio,
) -> None:
    fastapi_app.dependency_overrides.pop(get_current_user, None)
    fastapi_app.dependency_overrides.pop(get_current_active_user, None)

    now = datetime.now(UTC)
    read_pat = generate_token(AGENT_TOKEN_PREFIX)
    await AgentAccessToken(
        token_hash=hash_token(read_pat),
        user_id=test_user.id,
        label="read-only",
        scopes=["profiles:read"],
        is_active=True,
        created_at=now,
        updated_at=now,
    ).insert()

    write_pat = generate_token(AGENT_TOKEN_PREFIX)
    await AgentAccessToken(
        token_hash=hash_token(write_pat),
        user_id=test_user.id,
        label="portfolio-writer",
        scopes=["portfolios:write"],
        is_active=True,
        created_at=now,
        updated_at=now,
    ).insert()

    payload = {
        "source_key": "github:alice/demo",
        "title": "Demo Project",
        "bullets": [
            "Engineered a FastAPI demo service with Pytest coverage achieving 98% line coverage across 40 endpoints."
        ],
    }

    denied = await async_client.post(
        "/api/v1/portfolios/entries/upsert",
        headers={"Authorization": f"Bearer {read_pat}"},
        json=payload,
    )
    assert denied.status_code == 403

    allowed = await async_client.post(
        "/api/v1/portfolios/entries/upsert",
        headers={"Authorization": f"Bearer {write_pat}"},
        json=payload,
    )
    assert allowed.status_code == 200
    assert allowed.json()["action"] == "created"


def test_find_matching_entry_rejects_conflicting_source_key_on_same_title() -> None:
    from core.services.portfolio_sync_service import _find_matching_entry_index

    entries = [
        SectionEntry(
            title="api",
            source_key="github:org-a/api",
            url="https://github.com/org-a/api",
            bullets=["Org A bullet."],
        ),
        SectionEntry(
            title="api",
            source_key="github:org-b/api",
            url="https://github.com/org-b/api",
            bullets=["Org B bullet."],
        ),
    ]

    # Exact source_key match at index 1 must beat same-title entry at index 0
    assert (
        _find_matching_entry_index(
            entries,
            source_key="github:org-b/api",
            url="https://github.com/org-b/api",
            title="api",
        )
        == 1
    )

    # Distinct repo with same name must NOT overwrite org-a/api or org-b/api
    assert (
        _find_matching_entry_index(
            entries,
            source_key="github:org-c/api",
            url="https://github.com/org-c/api",
            title="api",
        )
        is None
    )

    # Legacy manual entry without source_key/url still matches by title
    legacy = [SectionEntry(title="api", bullets=["Manual bullet."])]
    assert (
        _find_matching_entry_index(
            legacy,
            source_key="github:org-c/api",
            url="https://github.com/org-c/api",
            title="api",
        )
        == 0
    )


@pytest.mark.asyncio
async def test_github_import_preview_apply_and_url_validation(
    async_client: AsyncClient,
    test_portfolio: Portfolio,
    auth_headers: dict[str, str],
) -> None:
    test_portfolio.sections = [
        PortfolioSection(
            id="proj-1",
            title="Projects",
            layout="bullets",
            order=0,
            enabled=True,
            entries=[
                SectionEntry(
                    title="existing-repo",
                    source_key="github:octocat/existing-repo",
                    url="https://github.com/octocat/existing-repo",
                    bullets=[
                        "Built a Python FastAPI service with Redis queues serving 1,000 daily requests reliably."
                    ],
                )
            ],
        )
    ]
    await test_portfolio.save()

    fake_llm = MagicMock()
    fake_llm.get_structured_completion = AsyncMock(
        return_value=(
            _BulletsLLMOutput(
                bullets=[
                    "Built an open-source Python FastAPI toolkit with Pydantic models for automated portfolio synchronization.",
                    "Implemented deterministic rubric scoring across 10 quality rules with zero external runtime dependencies.",
                    "Added async HTTP caching with httpx to fetch public GitHub repositories and README excerpts safely.",
                ]
            ),
            None,
        )
    )
    fake_github = GitHubRepoContextService()
    fake_github.get_repo_digest = AsyncMock(
        return_value=[
            {
                "name": "existing-repo",
                "description": "Already synced repo",
                "topics": ["python", "fastapi"],
                "language": "Python",
                "stargazers_count": 12,
                "pushed_at": "2026-03-15T10:00:00Z",
                "html_url": "https://github.com/octocat/existing-repo",
                "readme_excerpt": "# Existing Repo\nBuilt with FastAPI and Redis.",
            },
            {
                "name": "new-toolkit",
                "description": "Portfolio sync toolkit",
                "topics": ["python", "pydantic"],
                "language": "Python",
                "stargazers_count": 5,
                "pushed_at": "2026-04-01T12:00:00Z",
                "html_url": "https://github.com/octocat/new-toolkit",
                "readme_excerpt": "# New Toolkit\nAutomates portfolio sync with FastAPI.",
            },
        ]
    )

    sync_svc = PortfolioSyncService(
        bullet_service=PortfolioBulletService(llm_service=fake_llm),
        github_service=fake_github,
    )
    fastapi_app.dependency_overrides[get_portfolio_sync_service] = lambda: sync_svc

    try:
        # 1. Reject spoofed GitHub hostname
        bad_url_resp = await async_client.post(
            "/api/v1/portfolios/import/github",
            headers=auth_headers,
            json={"github_username_or_url": "https://github.com.evil.example/octocat"},
        )
        assert bad_url_resp.status_code == 400

        # 2. Preview (apply=False) does not mutate portfolio
        preview_resp = await async_client.post(
            "/api/v1/portfolios/import/github",
            headers=auth_headers,
            json={
                "github_username_or_url": "https://github.com/octocat",
                "max_repos": 6,
                "apply": False,
            },
        )
        assert preview_resp.status_code == 200
        preview = preview_resp.json()
        assert preview["login"] == "octocat"
        assert preview["applied_count"] == 0
        assert len(preview["candidates"]) == 2
        by_key = {c["source_key"]: c for c in preview["candidates"]}
        assert by_key["github:octocat/existing-repo"]["already_exists"] is True
        assert by_key["github:octocat/new-toolkit"]["already_exists"] is False
        assert by_key["github:octocat/new-toolkit"]["period"] == "Apr 2026"

        refreshed = await Portfolio.get(test_portfolio.id)
        assert refreshed is not None
        assert len(refreshed.sections[0].entries) == 1

        # 3. Apply (apply=True) upserts idempotently
        apply_resp = await async_client.post(
            "/api/v1/portfolios/import/github",
            headers=auth_headers,
            json={
                "github_username_or_url": "octocat",
                "max_repos": 6,
                "apply": True,
            },
        )
        assert apply_resp.status_code == 200
        applied = apply_resp.json()
        assert applied["applied_count"] == 2

        refreshed_after = await Portfolio.get(test_portfolio.id)
        assert refreshed_after is not None
        assert len(refreshed_after.sections[0].entries) == 2
        keys = {e.source_key for e in refreshed_after.sections[0].entries}
        assert keys == {
            "github:octocat/existing-repo",
            "github:octocat/new-toolkit",
        }
    finally:
        fastapi_app.dependency_overrides.pop(get_portfolio_sync_service, None)
