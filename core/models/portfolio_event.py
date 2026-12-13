"""Privacy-friendly portfolio & hosted blog analytics event model."""

from datetime import UTC, datetime
from typing import Literal

from beanie import Document, PydanticObjectId
from pydantic import Field
from pymongo import ASCENDING, DESCENDING, IndexModel

from core.models.document_config import BSON_DATETIME_ENCODERS

SiteKind = Literal["portfolio", "blog"]
PortfolioEventType = Literal[
    "page_view",
    "paper_view",
    "pdf_download",
    "doi_click",
    "repo_click",
    "project_click",
    "blog_cta_click",
    "chat_open",
    "contact_submit",
]


class PortfolioEvent(Document):
    """Anonymized public visitor event for a user's portfolio or blog."""

    user_id: PydanticObjectId = Field(..., description="Owner user ID")
    subdomain: str = Field(
        ..., max_length=64, description="Normalized website subdomain"
    )
    site: SiteKind = Field(default="portfolio", description="Originating site surface")
    event: PortfolioEventType = Field(..., description="Event type")
    path: str = Field(..., max_length=512, description="Page path")
    target: str | None = Field(default=None, max_length=256)
    referrer: str | None = Field(default=None, max_length=512)
    session_id: str | None = Field(default=None, max_length=128)
    ip_hash: str | None = Field(
        default=None,
        max_length=64,
        description="Salted one-way hash of visitor IP (never raw IP)",
    )
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "portfolio_events"
        indexes = [
            IndexModel(
                [
                    ("user_id", ASCENDING),
                    ("site", ASCENDING),
                    ("event", ASCENDING),
                    ("created_at", DESCENDING),
                ],
                name="idx_user_site_event_created",
            ),
            IndexModel(
                [
                    ("subdomain", ASCENDING),
                    ("site", ASCENDING),
                    ("event", ASCENDING),
                    ("created_at", DESCENDING),
                ],
                name="idx_subdomain_site_event_created",
            ),
            IndexModel([("created_at", DESCENDING)], name="idx_created_at_desc"),
        ]
        bson_encoders = BSON_DATETIME_ENCODERS
