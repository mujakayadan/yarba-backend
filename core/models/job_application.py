"""Job application tracking model."""

from datetime import UTC, datetime
from typing import Any

from pydantic import Field

from core.database import tables
from core.database.record import Record, RecordId

APPLICATION_STATUSES = frozenset(
    {
        "draft",
        "preview_ready",
        "submitted",
        "failed",
        "skipped",
        "saved",
        "applied",
        "interviewing",
        "offer",
        "rejected",
        "withdrawn",
    }
)


class JobApplication(Record):
    """Audit log for a job application attempt."""

    user_id: RecordId
    job_url: str | None = None
    company_name: str | None = None
    job_title: str | None = None
    platform: str | None = None
    resume_version: int | None = None
    resume_id: RecordId | None = None
    cover_letter_id: RecordId | None = None
    status: str = Field(default="draft")
    submitted_at: datetime | None = None
    error_message: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    table = tables.job_applications
