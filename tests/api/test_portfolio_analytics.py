"""Tests for public portfolio/blog event ingestion, CORS, owner analytics, and hosted blog."""

import pytest

from core.database.record import RecordId
from core.models.portfolio import Portfolio
from core.models.portfolio_event import PortfolioEvent
from core.models.portfolio_website import BlogPost, PortfolioWebsite, WebsiteConfig
from core.services.portfolio_analytics_service import clear_popular_cache
from core.services.website_generator_service import WebsiteGeneratorService


@pytest.mark.asyncio
async def test_public_events_ingest_and_owner_analytics(
    async_client,
    test_user,
    auth_headers,
) -> None:
    user = test_user
    headers = auth_headers
    portfolio = await Portfolio.find_one({"user_id": user.id})
    assert portfolio is not None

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
    stored = await PortfolioEvent.find(
        PortfolioEvent.table.c.subdomain == "muja"
    ).to_list()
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
    portfolio = Portfolio(user_id=RecordId(), sections=[])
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


@pytest.mark.asyncio
async def test_public_popular_analytics_ranking_privacy_and_cors(
    async_client,
    test_user,
) -> None:
    clear_popular_cache()
    portfolio = await Portfolio.find_one({"user_id": test_user.id})
    assert portfolio is not None

    website = PortfolioWebsite(
        user_id=test_user.id,
        portfolio_id=portfolio.id,
        subdomain="muja",
        config=WebsiteConfig(theme="editorial", analytics_enabled=True),
    )
    await website.insert()

    # Ingest mixed blog & portfolio events (including path-derived slugs and root views)
    events = [
        # genoformer: 2 views + 2 pdf + 1 doi + 1 repo = 2 + 4 + 2 + 2 = 10
        {
            "subdomain": "muja",
            "site": "blog",
            "event": "paper_view",
            "path": "/papers/genoformer",
            "target": "genoformer",
            "referrer": "https://secret.example/private",
            "sessionId": "sess-1",
        },
        {
            "subdomain": "muja",
            "site": "blog",
            "event": "page_view",
            "path": "/papers/genoformer",
            "sessionId": "sess-2",
        },
        {
            "subdomain": "muja",
            "site": "blog",
            "event": "pdf_download",
            "path": "/papers/genoformer",
            "target": "genoformer.pdf",
            "sessionId": "sess-1",
        },
        {
            "subdomain": "muja",
            "site": "blog",
            "event": "pdf_download",
            "path": "/papers/genoformer",
            "target": "genoformer",
            "sessionId": "sess-2",
        },
        {
            "subdomain": "muja",
            "site": "blog",
            "event": "doi_click",
            "path": "/papers/genoformer",
            "target": "genoformer",
            "sessionId": "sess-1",
        },
        {
            "subdomain": "muja",
            "site": "blog",
            "event": "repo_click",
            "path": "/papers/genoformer",
            "target": "genoformer",
            "sessionId": "sess-2",
        },
        # second-post: 3 views = score 3 (slug extracted from /posts/<slug>)
        {
            "subdomain": "muja",
            "site": "blog",
            "event": "page_view",
            "path": "/posts/second-post",
        },
        {
            "subdomain": "muja",
            "site": "blog",
            "event": "page_view",
            "path": "/posts/second-post",
        },
        {
            "subdomain": "muja",
            "site": "blog",
            "event": "page_view",
            "path": "/posts/second-post",
        },
        # Root index view (should be excluded because no slug/target)
        {
            "subdomain": "muja",
            "site": "blog",
            "event": "page_view",
            "path": "/",
        },
        # Portfolio site event (should not leak into site=blog)
        {
            "subdomain": "muja",
            "site": "portfolio",
            "event": "page_view",
            "path": "/posts/portfolio-only",
        },
    ]

    ingest_resp = await async_client.post(
        "/api/v1/public/portfolio/events",
        json={"events": events},
    )
    assert ingest_resp.status_code == 202

    # Query with mixed-case subdomain + CORS Origin
    resp = await async_client.get(
        "/api/v1/public/portfolio/analytics/popular?subdomain=Muja&site=blog&days=30",
        headers={"Origin": "https://blog.mujakayadan.com"},
    )
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "public, max-age=300"
    assert (
        resp.headers.get("access-control-allow-origin")
        == "https://blog.mujakayadan.com"
    )

    body = resp.json()
    assert body == {
        "subdomain": "muja",
        "site": "blog",
        "days": 30,
        "items": [
            {
                "slug": "genoformer",
                "score": 10,
                "views": 2,
                "pdfDownloads": 2,
                "doiClicks": 1,
                "repoClicks": 1,
            },
            {
                "slug": "second-post",
                "score": 3,
                "views": 3,
                "pdfDownloads": 0,
                "doiClicks": 0,
                "repoClicks": 0,
            },
        ],
    }

    # Verify unknown subdomain returns 404
    missing_resp = await async_client.get(
        "/api/v1/public/portfolio/analytics/popular?subdomain=does-not-exist"
    )
    assert missing_resp.status_code == 404

    # Verify days bounds validation
    bad_days = await async_client.get(
        "/api/v1/public/portfolio/analytics/popular?subdomain=muja&days=400"
    )
    assert bad_days.status_code == 422

    # Verify CORS also allows www.mujakayadan.com and *.yarba.app
    for origin in (
        "https://mujakayadan.com",
        "https://www.mujakayadan.com",
        "https://muja.yarba.app",
    ):
        cors_resp = await async_client.get(
            "/api/v1/public/portfolio/analytics/popular?subdomain=muja",
            headers={"Origin": origin},
        )
        assert cors_resp.status_code == 200
        assert cors_resp.headers.get("access-control-allow-origin") == origin
