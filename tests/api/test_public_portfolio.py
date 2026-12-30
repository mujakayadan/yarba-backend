"""Tests for public portfolio content API."""

from datetime import UTC, datetime

import pytest
from httpx import AsyncClient

from core.models.portfolio import Portfolio, PortfolioSection, SectionEntry, TagGroup
from core.models.portfolio_site_token import PortfolioSiteToken
from core.utils.tokens import PORTFOLIO_SITE_TOKEN_PREFIX, generate_token, hash_token

CONTENT_URL = "/api/v1/public/portfolio/content"
TOKEN_HEADER = "X-Portfolio-Site-Token"


@pytest.fixture
async def portfolio_site_token(test_user, test_portfolio, postgres_db):
    raw_token = generate_token(PORTFOLIO_SITE_TOKEN_PREFIX)
    now = datetime.now(UTC)
    record = PortfolioSiteToken(
        token_hash=hash_token(raw_token),
        user_id=test_user.id,
        portfolio_id=test_portfolio.id,
        label="test-site",
        scopes=["portfolio:read"],
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    await record.insert()
    return raw_token


@pytest.mark.anyio
async def test_public_portfolio_content_success(
    async_client: AsyncClient,
    portfolio_site_token: str,
    test_profile,
    test_portfolio,
):
    test_portfolio.sections = [
        PortfolioSection(
            id="sum-1",
            title="Career Summary",
            layout="summary",
            order=0,
            enabled=True,
            text="ML engineer with 3 years of experience building computer vision systems.",
        ),
        PortfolioSection(
            id="exp-1",
            title="Work Experience",
            layout="timeline",
            order=1,
            enabled=True,
            entries=[
                SectionEntry(
                    title="Newer role",
                    subtitle="Acme AI",
                    location="Remote",
                    period="Jan 2024 - Jan 2025",
                    start_date="2024-01",
                    end_date="2025-01",
                    bullets=["Built vision pipeline"],
                ),
                SectionEntry(
                    title="Older role",
                    subtitle="Beta Corp",
                    start_date="2019-01",
                    end_date="2020-01",
                ),
            ],
        ),
        PortfolioSection(
            id="edu-1",
            title="Education",
            layout="timeline",
            order=2,
            enabled=True,
            entries=[
                SectionEntry(
                    title="Master's in Computer Science",
                    subtitle="MIU",
                    location="Iowa, USA",
                    period="2023 - 2025",
                    meta="GPA: 3.83",
                    bullets=["Algorithms", "Machine Learning"],
                )
            ],
        ),
        PortfolioSection(
            id="skills-1",
            title="Skills",
            layout="grouped_tags",
            order=3,
            enabled=True,
            groups=[TagGroup(label="ML", tags=["PyTorch", "OpenCV"])],
        ),
        PortfolioSection(
            id="proj-1",
            title="Projects",
            layout="bullets",
            order=4,
            enabled=True,
            entries=[
                SectionEntry(
                    title="YARBA",
                    period="2025",
                    url="https://yarba.app",
                    bullets=["Portfolio-first career platform"],
                )
            ],
        ),
        PortfolioSection(
            id="award-1",
            title="Awards",
            layout="bullets",
            order=5,
            enabled=True,
            entries=[
                SectionEntry(
                    title="TUBITAK Regional Award",
                    description="Egg sex classification research",
                )
            ],
        ),
        PortfolioSection(
            id="pub-1",
            title="Publications",
            layout="bullets",
            order=6,
            enabled=True,
            entries=[
                SectionEntry(
                    title="Egg Gender Classification",
                    subtitle="Nature Scientific Reports",
                    period="2023",
                    url="https://doi.org/10.1038/example",
                )
            ],
        ),
    ]
    await test_portfolio.save()

    response = await async_client.get(
        CONTENT_URL,
        headers={TOKEN_HEADER: portfolio_site_token},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["personal"]["full_name"] == test_profile.personal_information.full_name
    assert "sections" in body
    assert body["sections"][1]["title"] == "Work Experience"
    assert [entry["title"] for entry in body["sections"][1]["entries"]] == [
        "Newer role",
        "Older role",
    ]
    assert body["sections"][1]["entries"][0]["start_date"] == "2024-01"
    assert body["sections"][1]["entries"][0]["end_date"] == "2025-01"
    assert body["sections"][1]["entries"][0]["current"] is False

    # Verify projected snake_case public contract fields
    assert body["career_summary"]["default_job_title"] == "Newer role"
    assert body["career_summary"]["job_titles"] == ["Newer role", "Older role"]
    assert "3 years of experience" in body["career_summary"]["default_summary"]
    assert body["career_summary"]["years_of_experience"] == "3"
    assert len(body["work_experience"]) == 2
    assert body["work_experience"][0]["company"] == "Acme AI"
    assert body["work_experience"][0]["responsibilities"] == ["Built vision pipeline"]
    assert body["education"][0]["degree_type"] == "Master's"
    assert body["education"][0]["degree"] == "Computer Science"
    assert body["education"][0]["university_name"] == "MIU"
    assert body["education"][0]["gpa"] == "3.83"
    assert body["education"][0]["transcript"] == ["Algorithms", "Machine Learning"]
    assert body["skills"] == [{"category": "ML", "skills": ["PyTorch", "OpenCV"]}]
    assert body["projects"] == [
        {
            "name": "YARBA",
            "bullet_points": ["Portfolio-first career platform"],
            "date": "2025",
            "link": "https://yarba.app",
        }
    ]
    assert body["awards"] == [
        {
            "name": "TUBITAK Regional Award",
            "explanation": "Egg sex classification research",
        }
    ]
    assert body["publications"] == [
        {
            "name": "Egg Gender Classification",
            "publisher": "Nature Scientific Reports",
            "link": "https://doi.org/10.1038/example",
            "time": "2023",
        }
    ]
    assert "api_keys" not in body
    assert "llm_usage" not in body


@pytest.mark.anyio
async def test_public_portfolio_content_missing_token(async_client: AsyncClient):
    response = await async_client.get(CONTENT_URL)
    assert response.status_code == 401


@pytest.mark.anyio
async def test_public_portfolio_content_invalid_token(async_client: AsyncClient):
    response = await async_client.get(
        CONTENT_URL,
        headers={TOKEN_HEADER: "pst_invalid_token_value"},
    )
    assert response.status_code == 401


@pytest.mark.anyio
async def test_public_portfolio_content_revoked_token(
    async_client: AsyncClient,
    portfolio_site_token: str,
    test_user,
    postgres_db,
):
    record = await PortfolioSiteToken.find_one(
        {"token_hash": hash_token(portfolio_site_token)}
    )
    assert record is not None
    record.is_active = False
    await record.save()

    response = await async_client.get(
        CONTENT_URL,
        headers={TOKEN_HEADER: portfolio_site_token},
    )
    assert response.status_code == 401


@pytest.mark.anyio
async def test_public_portfolio_content_no_portfolio(
    async_client: AsyncClient,
    test_user,
    postgres_db,
):
    raw_token = generate_token(PORTFOLIO_SITE_TOKEN_PREFIX)
    now = datetime.now(UTC)
    record = PortfolioSiteToken(
        token_hash=hash_token(raw_token),
        user_id=test_user.id,
        portfolio_id=None,
        label="no-portfolio",
        scopes=["portfolio:read"],
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    await record.insert()

    await Portfolio.find(Portfolio.table.c.user_id == test_user.id).delete()

    response = await async_client.get(
        CONTENT_URL,
        headers={TOKEN_HEADER: raw_token},
    )
    assert response.status_code == 404
