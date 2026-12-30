"""Durable generation jobs and their public event projection."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel

from core.database import tables
from core.database.record import Record, RecordId

Stage = Literal[
    "queued",
    "analyzing",
    "tailoring",
    "compiling",
    "fitting",
    "finalizing",
    "completed",
    "failed",
    "cancelled",
]
TERMINAL = {"completed", "failed", "cancelled"}


class JobStatus(BaseModel):
    job_id: str
    sequence: int
    state: Stage
    message: str
    retryable: bool = False
    reason: Literal["clearance", "generation"] | None = None
    resume_id: str | None = None
    page_fit: dict[str, Any] | None = None


class ResumeJob(Record):
    user_id: RecordId
    key: str
    request: dict[str, Any]
    source_updated: datetime | None = None
    state: Stage
    created: datetime
    available: datetime | None
    events: list[dict[str, Any]]
    attempts: int = 0
    ready: bool = False
    fit: dict[str, Any] | None = None
    draft: dict[str, Any] | None = None
    lease: str | None = None
    expires: datetime | None = None

    table = tables.resume_jobs
