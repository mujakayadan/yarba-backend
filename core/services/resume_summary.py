"""Ground a resume opening in employment dates and the latest verified title."""

import re
from datetime import UTC, date, datetime
from typing import Any

from core.models.portfolio import MONTH_VALUE_PATTERN

_WORK = re.compile(
    r"(?:(?:professional|industry|relevant|career|job|technical) )?"
    r"(?:(?:work|employment) )?(?:experience|employment|work|positions|roles)"
    r"|(?:work|employment|career|job|professional) history",
    re.I,
)
_TENURE = re.compile(
    r"\b\d+(?:\.\d+)?\+?\s+years?\s+(?:in\b|(?:of\s+)?(?:[\w/-]+\s+){0,4}experience\b)",
    re.I,
)


def _month(value: str) -> int | None:
    value = value.strip()
    if MONTH_VALUE_PATTERN.fullmatch(value) and not value.startswith("0000"):
        return int(value[:4]) * 12 + int(value[5:])
    for fmt in ("%b %Y", "%B %Y"):
        try:
            parsed = datetime.strptime(value, fmt)
            return parsed.year * 12 + parsed.month
        except ValueError:
            continue
    return None


def summary_opening(portfolio: dict[str, Any], *, today: date | None = None) -> str:
    today = today or datetime.now(UTC).date()
    now = today.year * 12 + today.month
    intervals: list[tuple[int, int]] = []
    latest = (0, 0)
    title = ""
    for section in portfolio.get("sections", []):
        if (
            not section.get("enabled", True)
            or section.get("layout") != "timeline"
            or not _WORK.fullmatch(section["title"].strip())
        ):
            continue
        for entry in section.get("entries", []):
            start = entry.get("start_date")
            end = entry.get("end_date")
            current = entry.get("current", False)
            if not start and not end:
                parts = re.split(
                    r"\s+(?:-|to)\s+|\s*[–—]\s*|(?<=\d{4})-(?=[A-Za-z])",
                    entry.get("period", ""),
                    maxsplit=1,
                    flags=re.I,
                )
                if len(parts) != 2:
                    continue
                start, end = (part.strip() for part in parts)
                current = current or end.casefold() in {"present", "current", "now"}
            first = _month(start or "")
            last = now if current else _month(end or "")
            if first is None or last is None or first > last or first > now:
                continue
            # Dated end months are inclusive. Only completed months count toward tenure.
            intervals.append((first, min(last + 1, now)))
            role = entry.get("title", "").strip()
            if role and (last, first) > latest and (current or last <= now):
                latest = (last, first)
                title = role

    if not title:
        return ""
    months = through = 0
    for start, stop in sorted(intervals):
        months += max(0, stop - max(through, start))
        through = max(through, stop)
    title = re.sub(r"^Sr\.?\s+", "Senior ", title, flags=re.I).rstrip(".")
    years = months // 12
    if not years:
        return f"{title}."
    unit = "year" if years == 1 else "years"
    return f"{title} with {years}+ {unit} of professional experience."


def compose_summary(opening: str, body: str) -> str:
    """A fitting pass may echo the existing opening or invent a duration."""
    body = body.strip().removeprefix(opening).strip()
    sentences = re.split(r"(?<!Sr\.)(?<!Jr\.)(?<=[.!?])\s+", body)
    verified = " ".join(part for part in sentences if not _TENURE.search(part))
    return f"{opening} {verified}".strip()
