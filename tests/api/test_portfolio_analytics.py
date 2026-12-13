"""Tests for public portfolio/blog event ingestion, CORS, owner analytics, and hosted blog."""

import pytest
from beanie import PydanticObjectId

from core.models.portfolio import Portfolio
from core.models.portfolio_event import PortfolioEvent
from core.models.portfolio_website import BlogPost, PortfolioWebsite, WebsiteConfig
from core.services.website_generator_service import WebsiteGeneratorService


@pytest.mark.asyncio
async def test_public_events_ingest_and_owner_analytics(
    async_client,
    test_user,
    auth_headers,
) -> None:
    user = test_user
    headers = auth_headers
    portfolio = Portfolio(user_id=user.id, sections=[])
    await portfolio.insert()

    website = PortfolioWebsite(
        user_id=user.id,
        portfolio_id=portfolio.id,
        subdomain="muja",
        config=WebsiteConfig(theme="editorial", analytics_enabled=True),
    )
    await website.insert()

    # 1. Single event with application/json + CORS origin header
    resp1 = await async_client.post(
        "/api/v1/public/portfolio/events",
        json={
            "subdomain": "muja",
            "site": "blog",
            "event": "paper_view",
            "path": "/papers/genoformer",
            "target": "genoformer",
            "referrer": "https://mujakayadan.com/",
            "sessionId": "sess-aaa",
            "metadata": {"lang": "en", "title": "GenoFormer"},
        },
        headers={"Origin": "https://blog.mujakayadan.com"},
    )
    assert resp1.status_code == 202
    assert resp1.json() == {"status": "accepted", "accepted": 1}
    assert (
        resp1.headers.get("access-control-allow-origin")
        == "https://blog.mujakayadan.com"
    )

    # 2. Batch sent as text/plain (navigator.sendBeacon zero-preflight style)
    import json

    beacon_body = json.dumps(
        {
            "events": [
                {
                    "subdomain": "muja",
                    "site": "blog",
                    "event": "pdf_download",
                    "path": "/papers/genoformer",
                    "target": "genoformer.pdf",
                    "sessionId": "sess-aaa",
                },
                {
                    "subdomain": "muja",
                    "site": "portfolio",
                    "event": "page_view",
                    "path": "/",
                    "sessionId": "sess-bbb",
                },
                {
                    "subdomain": "muja",
                    "site": "portfolio",
                    "event": "chat_open",
                    "path": "/",
                    "target": "widget",
                    "sessionId": "sess-bbb",
                },
            ]
        }
    )
    resp2 = await async_client.post(
        "/api/v1/public/portfolio/events",
        content=beacon_body.encode("utf-8"),
        headers={
            "Content-Type": "text/plain;charset=UTF-8",
            "Origin": "https://mujakayadan.com",
            "X-Forwarded-For": "203.0.113.42",
        },
    )
    assert resp2.status_code == 202
    assert resp2.json() == {"status": "accepted", "accepted": 3}
    assert resp2.headers.get("access-control-allow-origin") == "https://mujakayadan.com"

    # 3. Verify raw IP is never stored
    stored = await PortfolioEvent.find(PortfolioEvent.subdomain == "muja").to_list()
    assert len(stored) == 4
    assert all(ev.ip_hash != "203.0.113.42" for ev in stored)

    # 4. Unknown subdomain rejected with 404
    resp_missing = await async_client.post(
        "/api/v1/public/portfolio/events",
        json={
            "subdomain": "nonexistent-site",
            "site": "portfolio",
            "event": "page_view",
            "path": "/",
        },
    )
    assert resp_missing.status_code == 404

    # 5. Authenticated owner analytics summary
    summary_resp = await async_client.get(
        "/api/v1/portfolio/analytics?days=30",
        headers=headers,
    )
    assert summary_resp.status_code == 200
    summary = summary_resp.json()
    assert summary["subdomain"] == "muja"
    assert summary["total_views"] == 2
    assert summary["unique_sessions"] == 2
    assert summary["pdf_downloads"] == 1
    assert summary["chat_opens"] == 1
    assert summary["by_site"] == {"portfolio": 2, "blog": 2}
    assert len(summary["top_pages"]) == 2
    assert len(summary["recent_activity"]) == 4


@pytest.mark.asyncio
async def test_hosted_blog_generator_wires_analytics_and_chat() -> None:
    portfolio = Portfolio(user_id=PydanticObjectId(), sections=[])
    config = WebsiteConfig(
        theme="editorial",
        analytics_enabled=True,
        chatbot_enabled=True,
        blog_enabled=True,
        blog_theme="editorial",
        blog_title="Muja's Notes",
        blog_tagline="Systems and research writing.",
        blog_posts=[
            BlogPost(
                slug="genoformer",
                title="GenoFormer Architecture",
                summary="Notes on long-context genomic transformers.",
                content="First paragraph.\n\nSecond paragraph.",
                tags=["genomics", "ml"],
            )
        ],
    )

    generator = WebsiteGeneratorService()
    files = await generator.generate_website(
        portfolio=portfolio,
        subdomain="muja",
        config=config,
    )

    assert "analytics.js" in files
    assert "YARBA_ANALYTICS_CONFIG" in files["index.html"]
    assert "/api/v1/public/portfolio/events" in files["index.html"]
    assert "blog/index.html" in files
    assert "blog/style.css" in files
    assert "blog/genoformer/index.html" in files
    assert 'data-blog-theme="editorial"' in files["blog/index.html"]
    assert "YARBA_ANALYTICS_CONFIG" in files["blog/genoformer/index.html"]
    assert "YARBA_CHAT_CONFIG" in files["blog/genoformer/index.html"]
