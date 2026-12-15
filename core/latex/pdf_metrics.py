"""Inspect compiled PDF bytes for page count and last-page vertical fill."""

import io
import re
from dataclasses import dataclass

from pdfminer.high_level import extract_pages
from pdfminer.layout import LTTextContainer

from config.logging_config import get_logger

logger = get_logger(__name__)

_PAGE_OBJECT_RE = re.compile(rb"/Type\s*/Page\b")
_DEFAULT_MARGIN_PT = 36.0


@dataclass(frozen=True)
class PdfLayoutMetrics:
    """Measured page count and vertical fill ratio of the last page."""

    page_count: int
    last_page_fill_ratio: float


def _fallback_page_count(pdf_bytes: bytes) -> int:
    matches = _PAGE_OBJECT_RE.findall(pdf_bytes)
    return max(len(matches), 1)


def inspect_pdf_layout(pdf_bytes: bytes) -> PdfLayoutMetrics:
    """Measure PDF page count and how much of the final page's vertical height is used."""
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

    last_page = pages[-1]
    page_height = float(getattr(last_page, "height", 792.0) or 792.0)
    printable_height = max(page_height - (2.0 * _DEFAULT_MARGIN_PT), 1.0)
    top_edge = page_height - _DEFAULT_MARGIN_PT

    text_bottoms: list[float] = []
    for element in last_page:
        if isinstance(element, LTTextContainer) and element.get_text().strip():
            text_bottoms.append(float(element.y0))

    if not text_bottoms:
        fill_ratio = 0.0
    else:
        lowest_y = min(text_bottoms)
        occupied = max(0.0, top_edge - lowest_y)
        fill_ratio = min(1.0, max(0.0, occupied / printable_height))

    return PdfLayoutMetrics(
        page_count=len(pages),
        last_page_fill_ratio=round(fill_ratio, 3),
    )
