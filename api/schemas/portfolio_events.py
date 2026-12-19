"""Schemas for public portfolio/blog event ingestion and owner analytics."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.models.portfolio_event import PortfolioEventType, SiteKind

MAX_BATCH_EVENTS = 25
MAX_METADATA_KEYS = 10
MAX_METADATA_VALUE_LEN = 200


class PortfolioEventInput(BaseModel):
    """Single public activity event sent from a portfolio or blog."""

    subdomain: str = Field(..., min_length=1, max_length=64)
    site: SiteKind = Field(default="portfolio")
    event: PortfolioEventType
    path: str = Field(default="/", min_length=1, max_length=512)
    target: str | None = Field(default=None, max_length=256)
    referrer: str | None = Field(default=None, max_length=512)
    sessionId: str | None = Field(default=None, max_length=128)
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)

    model_config = ConfigDict(extra="ignore")

    @field_validator("subdomain")
    @classmethod
    def normalize_subdomain(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if not cleaned:
            raise ValueError("subdomain must not be empty")
        return cleaned

    @field_validator("path")
    @classmethod
    def normalize_path(cls, v: str) -> str:
        cleaned = v.strip()
        return cleaned[:512] if cleaned else "/"

    @field_validator("target", "referrer", "sessionId")
    @classmethod
    def strip_optional(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned or None

    @field_validator("metadata")
    @classmethod
    def bound_metadata(
        cls, v: dict[str, str | int | float | bool]
    ) -> dict[str, str | int | float | bool]:
        bounded: dict[str, str | int | float | bool] = {}
        for idx, (k, val) in enumerate(v.items()):
            if idx >= MAX_METADATA_KEYS:
                break
            key = str(k).strip()[:64]
            if not key:
                continue
            if isinstance(val, str):
                bounded[key] = val.strip()[:MAX_METADATA_VALUE_LEN]
            else:
                bounded[key] = val
        return bounded


class PortfolioEventBatchInput(BaseModel):
    """Batch wrapper for multiple public events."""

    events: list[PortfolioEventInput] = Field(
        ..., min_length=1, max_length=MAX_BATCH_EVENTS
    )


class PortfolioEventIngestResponse(BaseModel):
    """Fast 202 acknowledgement response."""

    status: Literal["accepted"] = "accepted"
    accepted: int


class TopPageMetric(BaseModel):
    path: str
    site: SiteKind
    views: int
    unique_sessions: int


class TopTargetMetric(BaseModel):
    target: str
    event: PortfolioEventType
    site: SiteKind
    count: int


class DailyViewMetric(BaseModel):
    date: str
    views: int


class RecentActivityItem(BaseModel):
    site: SiteKind
    event: PortfolioEventType
    path: str
    target: str | None = None
    referrer: str | None = None
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)
    created_at: datetime


class PortfolioAnalyticsSummaryResponse(BaseModel):
    """Authenticated owner analytics summary."""

    days: int
    subdomain: str | None = None
    total_views: int = 0
    unique_sessions: int = 0
    pdf_downloads: int = 0
    doi_clicks: int = 0
    repo_clicks: int = 0
    project_clicks: int = 0
    blog_cta_clicks: int = 0
    chat_opens: int = 0
    contact_submits: int = 0
    by_site: dict[str, int] = Field(default_factory=lambda: {"portfolio": 0, "blog": 0})
    by_event: dict[str, int] = Field(default_factory=dict)
    top_pages: list[TopPageMetric] = Field(default_factory=list)
    top_targets: list[TopTargetMetric] = Field(default_factory=list)
    daily_views: list[DailyViewMetric] = Field(default_factory=list)
    recent_activity: list[RecentActivityItem] = Field(default_factory=list)


class PopularEngagementItem(BaseModel):
    """Anonymized per-slug engagement metrics for public sorting."""

    slug: str
    score: int
    views: int = 0
    pdfDownloads: int = 0
    doiClicks: int = 0
    repoClicks: int = 0


class PublicPopularAnalyticsResponse(BaseModel):
    """Public read-only aggregate engagement ranking for a portfolio or blog."""

    subdomain: str
    site: SiteKind
    days: int
    items: list[PopularEngagementItem] = Field(default_factory=list)
