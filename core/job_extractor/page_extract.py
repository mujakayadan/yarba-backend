"""HTML cleanup, markdown conversion, domain selectors, and Playwright page extraction."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from markdownify import markdownify as md
from playwright.async_api import Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from config.logging_config import get_logger
from core.job_extractor.url_utils import job_posting_url_for_extraction
from core.utils.url import url_has_domain

logger = get_logger(__name__)

WORKDAY_DESCRIPTION_SELECTOR = '[data-automation-id="jobPostingDescription"]'

DOMAIN_SELECTORS: dict[str, list[str]] = {
    "linkedin.com": [
        ".jobs-description__content",
        ".show-more-less-html__markup",
        ".jobs-box__html-content",
        ".job-description",
    ],
    "indeed.com": [
        "#jobDescriptionText",
        ".jobsearch-JobComponent-description",
        "[data-testid='job-description']",
    ],
    "lever.co": [
        "div.content-wrapper.posting-page > div.content",
        "div[data-qa='job-description']",
        "section[data-qa='job-description']",
        ".posting-content",
    ],
    "greenhouse.io": [
        "div.job__description.body",
        "#job-description",
        ".job-description",
        ".content",
    ],
    "myworkdayjobs.com": [
        WORKDAY_DESCRIPTION_SELECTOR,
        '[data-automation-id="jobPostingPage"]',
        '[data-automation-id="jobDescriptionText"]',
    ],
    "icims.com": [
        "div.iCIMS_InfoMsg.iCIMS_InfoMsg_Job div.iCIMS_Expandable_Text",
        "div.iCIMS_Expandable_Text",
        "div.iCIMS_InfoMsg_Job",
    ],
    "glassdoor.com": [
        ".jobDetailText",
        "[data-test='job-description']",
        ".jobDescription",
    ],
    "taleo.net": [
        "div[name='cwsJobDescription']",
        ".jobDescription",
        "#job-description",
    ],
}

GENERIC_SELECTORS: list[str] = [
    "#job-description",
    "#jobDescription",
    ".job-description",
    ".jobDescription",
    ".job-desc",
    ".job-details",
    ".job-content",
    "[data-testid='job-description']",
    "[data-automation='jobDescription']",
    "#content",
    "#main-content",
    "article",
    "main",
]


def get_selectors_for_url(url: str) -> list[str]:
    """Return prioritized CSS selectors for a job posting URL."""
    host = (urlparse(url).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    for domain, selectors in DOMAIN_SELECTORS.items():
        if host == domain or host.endswith(f".{domain}"):
            return selectors
    return GENERIC_SELECTORS


def html_to_markdown(html_content: str) -> str:
    """Convert HTML fragment to clean Markdown."""
    if not html_content:
        return ""
    try:
        soup = BeautifulSoup(html_content, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        text = md(str(soup))
    except Exception:
        text = BeautifulSoup(html_content, "html.parser").get_text(
            separator=" ", strip=True
        )
    text = re.sub(r"show more|show less", "", text, flags=re.IGNORECASE)
    return re.sub(r"\n\s*\n", "\n", text.strip())


async def extract_description_from_page(page: Page, job_url: str) -> str | None:
    """Scrape a job description from an already-open Playwright page."""
    posting_url = job_posting_url_for_extraction(job_url)

    if url_has_domain(posting_url, "myworkdayjobs.com"):
        try:
            await page.wait_for_selector(
                WORKDAY_DESCRIPTION_SELECTOR, timeout=30000, state="visible"
            )
            await page.wait_for_timeout(1500)
        except PlaywrightTimeoutError:
            logger.warning("Workday description selector not visible on %s", page.url)

    selectors = [*get_selectors_for_url(posting_url), "body"]
    for selector in selectors:
        try:
            element = await page.query_selector(selector)
            if not element:
                continue
            html = (await element.inner_html()).strip()
            if len(html) < 150:
                continue
            markdown = html_to_markdown(html)
            if markdown and len(markdown.strip()) >= 100:
                return markdown
        except Exception:
            continue
    return None
