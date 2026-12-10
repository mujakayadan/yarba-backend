"""Tests for HTTP + JSON-LD job extraction and SSRF protection."""

from unittest.mock import AsyncMock, patch

import pytest

from core.job_extractor.extract_job import JobExtractor, _extract_from_html
from core.models.job_extractor import JobDetails


def test_extract_from_html_prefers_json_ld() -> None:
    html = """
    <html><head>
    <script type="application/ld+json">
    {
      "@context": "https://schema.org",
      "@type": "JobPosting",
      "title": "Staff Backend Engineer",
      "hiringOrganization": {"@type": "Organization", "name": "Acme Corp"},
      "description": "<p>Build distributed Python and FastAPI microservices at scale with strong reliability and observability across cloud infrastructure.</p>"
    }
    </script>
    </head><body><div>Noise</div></body></html>
    """
    desc, meta = _extract_from_html(html, "https://example.com/jobs/1")
    assert desc is not None
    assert "distributed Python and FastAPI microservices" in desc
    assert meta["source"] == "json_ld"
    assert meta["title"] == "Staff Backend Engineer"
    assert meta["company"] == "Acme Corp"


def test_extract_from_html_uses_domain_selectors() -> None:
    html = """
    <html><body>
      <div class="job__description body">
        <h2>About the Role</h2>
        <p>We are seeking an experienced software engineer to design scalable APIs, collaborate across product teams, mentor junior developers, and ship high-quality production code.</p>
      </div>
    </body></html>
    """
    desc, meta = _extract_from_html(html, "https://boards.greenhouse.io/acme/jobs/1")
    assert desc is not None
    assert "scalable APIs" in desc
    assert meta["source"] == "http_dom"


@pytest.mark.asyncio
async def test_job_extractor_blocks_ssrf_before_network() -> None:
    extractor = JobExtractor()
    result = await extractor.extract_from_url("http://127.0.0.1:8080/internal-job")
    assert result is None


@pytest.mark.asyncio
async def test_job_extractor_falls_back_to_playwright_when_http_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "core.job_extractor.extract_job.validate_safe_external_url", lambda url: url
    )
    fallback = JobDetails(
        description="Dynamic JS job description content.",
        extraction_metadata={"source": "playwright"},
    )
    extractor = JobExtractor()
    with (
        patch(
            "core.job_extractor.extract_job._fetch_html_safe",
            new_callable=AsyncMock,
            return_value=(
                "<html><body>loading...</body></html>",
                "https://example.com",
            ),
        ),
        patch.object(
            extractor,
            "_extract_with_playwright",
            new_callable=AsyncMock,
            return_value=fallback,
        ) as mock_pw,
    ):
        result = await extractor.extract_from_url("https://example.com/job/123")

    mock_pw.assert_awaited_once()
    assert result is not None
    assert result.description == "Dynamic JS job description content."
