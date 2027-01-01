"""Inspect compiled PDF bytes for page count and vertical fill."""

import io
import re
from dataclasses import dataclass

from pdfminer.high_level import extract_pages
from pdfminer.layout import LTPage, LTTextContainer

from config.logging_config import get_logger

logger = get_logger(__name__)

_PAGE_OBJECT_RE = re.compile(rb"/Type\s*/Page\b")
_DEFAULT_MARGIN_PT = 36.0


@dataclass(frozen=True)
class PdfLayoutMetrics:
    """Measure both pages for two-page layouts and the final page otherwise."""

    page_count: int
    last_page_fill_ratio: float
    first_page_fill_ratio: float | None = None


def _fallback_page_count(pdf_bytes: bytes) -> int:
    matches = _PAGE_OBJECT_RE.findall(pdf_bytes)
    return max(len(matches), 1)


def inspect_pdf_layout(pdf_bytes: bytes) -> PdfLayoutMetrics:
    """Measure page count and vertical text coverage."""
    if not pdf_bytes:
        return PdfLayoutMetrics(page_count=0, last_page_fill_ratio=0.0)

    try:
        pages = list(extract_pages(io.BytesIO(pdf_bytes)))
    except Exception as exc:
        logger.warning("pdfminer layout inspection failed, using fallback: %s", exc)
        return PdfLayoutMetrics(
            page_count=_fallback_page_count(pdf_bytes),
            last_page_fill_ratio=0.5,
        )

    if not pages:
        return PdfLayoutMetrics(
            page_count=_fallback_page_count(pdf_bytes),
            last_page_fill_ratio=0.0,
        )

    return PdfLayoutMetrics(
        page_count=len(pages),
        last_page_fill_ratio=_page_fill(pages[-1]),
        first_page_fill_ratio=_page_fill(pages[0]) if len(pages) == 2 else None,
    )


def _page_fill(page: LTPage) -> float:
    height = float(page.height or 792.0)
    printable = max(height - 2 * _DEFAULT_MARGIN_PT, 1.0)
    bottom = min(
        (
            item.y0
            for item in page
            if isinstance(item, LTTextContainer) and item.get_text().strip()
        ),
        default=height,
    )
    occupied = height - _DEFAULT_MARGIN_PT - bottom
    return round(min(1.0, max(0.0, occupied / printable)), 3)
