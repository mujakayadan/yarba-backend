"""Dynamic section-based Portfolio models."""

import re
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator

from core.database import tables
from core.database.record import Record, RecordId
from core.models.document_config import NESTED_MODEL_CONFIG

SectionLayout = Literal["summary", "grouped_tags", "timeline", "bullets"]

MONTH_VALUE_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _format_month_value(value: str) -> str:
    return datetime.strptime(value, "%Y-%m").strftime("%b %Y")


class TagGroup(BaseModel):
    """Named group of tags or skills (e.g. Computer, Work Skills, Languages)."""

    label: str = Field(default="")
    tags: list[str] = Field(default_factory=list)

    model_config = NESTED_MODEL_CONFIG


class SectionEntry(BaseModel):
    """Unified item for timeline and bullet-list sections."""

    title: str = Field(default="")
    subtitle: str = Field(default="")
    location: str = Field(default="")
    period: str = Field(default="")
    start_date: str | None = Field(
        default=None,
        description="Optional start month in YYYY-MM format.",
    )
    end_date: str | None = Field(
        default=None,
        description="Optional end month in YYYY-MM format.",
    )
    current: bool = Field(default=False)
    url: str | None = Field(default=None)
    synced_at: datetime | None = None
    source_key: str | None = Field(
        default=None,
        description="Optional stable external identifier for idempotent sync (e.g. github:owner/repo).",
    )
    meta: str = Field(default="")
    description: str = Field(default="")
    entry_id: str = Field(default_factory=lambda: uuid4().hex, pattern="^[0-9a-f]{32}$")
    bullet_ids: list[str] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)

    model_config = NESTED_MODEL_CONFIG

    @model_validator(mode="after")
    def populate_period_from_structured_dates(self) -> SectionEntry:
        """Keep identifiers aligned with the ordered bullet text."""
        ids = self.bullet_ids[: len(self.bullets)]
        if len(set(ids)) != len(ids) or any(
            not re.fullmatch("[0-9a-f]{32}", key) for key in ids
        ):
            raise ValueError("Invalid or duplicate bullet identifiers")
        ids.extend(uuid4().hex for _ in range(len(self.bullets) - len(ids)))
        object.__setattr__(self, "bullet_ids", ids)
        if (
            self.start_date
            and MONTH_VALUE_PATTERN.fullmatch(self.start_date)
            and not self.period
        ):
            start_label = _format_month_value(self.start_date)
            if self.current:
                object.__setattr__(self, "period", f"{start_label} - Present")
            elif self.end_date and MONTH_VALUE_PATTERN.fullmatch(self.end_date):
                end_label = _format_month_value(self.end_date)
                object.__setattr__(self, "period", f"{start_label} - {end_label}")
        return self


class PortfolioSection(BaseModel):
    """User- or document-defined portfolio section rendered by layout."""

    id: str = Field(default_factory=lambda: uuid4().hex[:12])
    title: str = Field(..., min_length=1)
    layout: SectionLayout
    order: int = Field(default=0)
    enabled: bool = Field(default=True)
    text: str = Field(default="")
    groups: list[TagGroup] = Field(default_factory=list)
    entries: list[SectionEntry] = Field(default_factory=list)

    model_config = NESTED_MODEL_CONFIG


def normalize_sections(sections: list[PortfolioSection]) -> list[PortfolioSection]:
    """Ensure unique IDs and canonical sequential ordering on a sections list."""
    ordered = sorted(
        enumerate(sections),
        key=lambda pair: (pair[1].order, pair[0]),
    )
    seen_ids: set[str] = set()
    normalized: list[PortfolioSection] = []
    for idx, (_, section) in enumerate(ordered):
        section_id = section.id.strip() if section.id else ""
        if not section_id or section_id in seen_ids:
            section_id = uuid4().hex[:12]
        seen_ids.add(section_id)
        normalized.append(section.model_copy(update={"id": section_id, "order": idx}))
    return normalized


class Portfolio(Record):
    """Portfolio document holding ordered, domain-agnostic sections."""

    user_id: RecordId = Field(description="ID of the user who owns this portfolio.")
    profile_id: RecordId | None = Field(
        default=None, description="ID of the profile associated with this portfolio."
    )
    sections: list[PortfolioSection] = Field(
        default_factory=list,
        description="Ordered dynamic sections comprising the user's portfolio.",
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        description="When the portfolio was created.",
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        description="When the portfolio was last updated.",
    )

    table = tables.portfolios

    @model_validator(mode="after")
    def normalize_section_order(self) -> Portfolio:
        """Keep sections uniquely identified and ordered."""
        self.sections = normalize_sections(self.sections)
        return self
