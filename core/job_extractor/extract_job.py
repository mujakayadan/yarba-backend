"""Lean HTTP-first + JSON-LD job extractor with SSRF-guarded Playwright fallback."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import aiohttp
from bs4 import BeautifulSoup

from config.logging_config import get_logger
from core.job_extractor.page_extract import (
    extract_description_from_page,
    get_selectors_for_url,
    html_to_markdown,
)
from core.job_extractor.url_utils import (
    job_posting_url_for_extraction,
    validate_safe_external_url,
)
from core.models.job_extractor import JobDetails
from core.utils.url import url_has_domain

logger = get_logger(__name__)

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _find_job_posting_jsonld(node: Any) -> dict[str, Any] | None:
    """Recursively locate a schema.org JobPosting object in parsed JSON-LD."""
    if isinstance(node, list):
        for item in node:
            if found := _find_job_posting_jsonld(item):
                return found
        return None
    if not isinstance(node, dict):
        return None

    node_type = node.get("@type")
    is_job = node_type == "JobPosting" or (
        isinstance(node_type, list) and "JobPosting" in node_type
    )
    if is_job and isinstance(node.get("description"), str):
        return node

    if "@graph" in node:
        return _find_job_posting_jsonld(node["@graph"])
    return None


def _extract_from_html(html: str, url: str) -> tuple[str | None, dict[str, Any]]:
    """Try schema.org JSON-LD first, then prioritized DOM selectors."""
    soup = BeautifulSoup(html, "html.parser")

    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        posting = _find_job_posting_jsonld(parsed)
        if posting:
            desc_md = html_to_markdown(str(posting["description"]))
            if len(desc_md) >= 80:
                org = posting.get("hiringOrganization")
                company = org.get("name") if isinstance(org, dict) else None
                return desc_md, {
                    "source": "json_ld",
                    "title": posting.get("title"),
                    "company": company,
                    "url": url,
                }

    for tag in soup(["script", "style", "noscript", "nav", "footer"]):
        tag.decompose()

    for selector in [*get_selectors_for_url(url), "article", "main", "body"]:
        el = soup.select_one(selector)
        if not el:
            continue
        desc_md = html_to_markdown(str(el))
        if len(desc_md) >= 150:
            title_tag = soup.find("title")
            return desc_md, {
                "source": "http_dom",
                "selector": selector,
                "title": title_tag.get_text(strip=True) if title_tag else None,
                "url": url,
            }

    return None, {}


async def _fetch_html_safe(
    url: str, timeout_seconds: int = 15
) -> tuple[str, str] | None:
    """Fetch HTML over HTTP(S) while validating every redirect target against SSRF."""
    current_url = url
    timeout = aiohttp.ClientTimeout(total=timeout_seconds)
    headers = {"User-Agent": _USER_AGENT, "Accept": "text/html,application/xhtml+xml"}

    async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
        for _ in range(5):
            await asyncio.to_thread(validate_safe_external_url, current_url)
            async with session.get(current_url, allow_redirects=False) as resp:
                if resp.status in {301, 302, 303, 307, 308}:
                    location = resp.headers.get("Location")
                    if not location:
                        return None
                    current_url = urljoin(current_url, location)
                    continue
                if resp.status >= 400:
                    logger.info(
                        "HTTP fetch returned %s for %s; falling back if available",
                        resp.status,
                        current_url,
                    )
                    return None
                content_type = resp.headers.get("Content-Type", "")
                if "html" not in content_type and "text" not in content_type:
                    return None
                return await resp.text(errors="replace"), current_url
    return None


class JobExtractor:
    """Extract job descriptions using fast HTTP + JSON-LD with Playwright fallback."""

    def __init__(self, headless: bool = True, fast_mode: bool = True):
        self.headless = headless
        self.fast_mode = fast_mode

    async def _extract_with_playwright(self, url: str) -> JobDetails | None:
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            logger.warning("Playwright not installed; skipping browser fallback")
            return None

        timeout_ms = 15000 if self.fast_mode else 25000
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=self.headless,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
            try:
                page = await browser.new_page(user_agent=_USER_AGENT)
                await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)

                if url_has_domain(url, "linkedin.com"):
                    for sel in (
                        "button.modal__dismiss",
                        "button[aria-label='Dismiss']",
                        "button[aria-label*='Show more' i]",
                        ".show-more-less-html__button--more",
                    ):
                        try:
                            btn = await page.query_selector(sel)
                            if btn and await btn.is_visible():
                                await btn.click(timeout=2000)
                        except Exception:
                            pass

                desc = await extract_description_from_page(page, url)
                if not desc:
                    desc, meta = _extract_from_html(await page.content(), url)
                    if desc:
                        return JobDetails(
                            description=desc,
                            extraction_metadata={**meta, "source": "playwright_html"},
                        )
                    return None

                return JobDetails(
                    description=desc,
                    extraction_metadata={"source": "playwright", "url": url},
                )
            finally:
                await browser.close()

    async def extract_from_url(self, url: str) -> JobDetails | None:
        """Validate URL (SSRF), try HTTP+JSON-LD, and fall back to Playwright if needed."""
        start = time.monotonic()
        try:
            await asyncio.to_thread(validate_safe_external_url, url)
            target_url = job_posting_url_for_extraction(url)
            if target_url != url:
                await asyncio.to_thread(validate_safe_external_url, target_url)

            fetched = await _fetch_html_safe(target_url)
            if fetched:
                html, final_url = fetched
                desc, meta = _extract_from_html(html, final_url)
                if desc:
                    return JobDetails(
                        description=desc,
                        extraction_time=f"{time.monotonic() - start:.2f} seconds",
                        extraction_metadata=meta,
                    )

            result = await self._extract_with_playwright(target_url)
            if result:
                result.extraction_time = f"{time.monotonic() - start:.2f} seconds"
                return result
            return None
        except Exception as exc:
            logger.error("Error extracting job from %s: %s", url, exc)
            return None

    async def extract_and_save(
        self,
        url: str,
        output_path: str | Path,
        job_details_data: JobDetails | None = None,
    ) -> JobDetails | None:
        """Extract job details and persist them to JSON or text."""
        job_details = job_details_data or await self.extract_from_url(url)
        if not job_details:
            return None

        dest = Path(output_path)
        if dest.suffix.lower() == ".json":
            dest.write_text(
                json.dumps(job_details.model_dump(), indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        else:
            title = (job_details.extraction_metadata or {}).get(
                "title"
            ) or "Not available"
            dest.write_text(
                f"--- Job Title ---\n{title}\n--- End of Title ---\n\n"
                f"--- Job Description ---\n{job_details.description or 'Not available'}\n"
                f"--- End of Description ---\n",
                encoding="utf-8",
            )
        return job_details
