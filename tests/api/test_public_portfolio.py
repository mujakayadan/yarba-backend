"""Tests for public portfolio content API."""

from datetime import UTC, datetime

import pytest
from httpx import AsyncClient

from core.models.portfolio import Portfolio, PortfolioSection, SectionEntry
from core.models.portfolio_site_token import PortfolioSiteToken
from core.utils.tokens import PORTFOLIO_SITE_TOKEN_PREFIX, generate_token, hash_token

CONTENT_URL = "/api/v1/public/portfolio/content"
TOKEN_HEADER = "X-Portfolio-Site-Token"


@pytest.fixture
async def portfolio_site_token(test_user, test_portfolio, beanie_db):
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
            id="exp-1",
            title="Work Experience",
            layout="timeline",
            order=0,
            enabled=True,
            entries=[
                SectionEntry(
                    title="Newer role",
                    start_date="2024-01",
                    end_date="2025-01",
                ),
                SectionEntry(
                    title="Older role",
                    start_date="2019-01",
                    end_date="2020-01",
                ),
            ],
        )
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
    assert body["sections"][0]["title"] == "Work Experience"
    assert [entry["title"] for entry in body["sections"][0]["entries"]] == [
        "Newer role",
        "Older role",
    ]
    assert body["sections"][0]["entries"][0]["start_date"] == "2024-01"
    assert body["sections"][0]["entries"][0]["end_date"] == "2025-01"
    assert body["sections"][0]["entries"][0]["current"] is False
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
    beanie_db,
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
    beanie_db,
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

    await Portfolio.find(Portfolio.user_id == test_user.id).delete()

    response = await async_client.get(
        CONTENT_URL,
        headers={TOKEN_HEADER: raw_token},
    )
    assert response.status_code == 404
