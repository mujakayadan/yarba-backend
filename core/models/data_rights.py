"""Account export and deletion request models."""

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import Field

from core.database import tables
from core.database.record import Record, RecordId
from core.models.document_config import DOCUMENT_MODEL_CONFIG


class ExportStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"
    EXPIRED = "expired"


class AccountExportRequest(Record):
    user_id: RecordId
    status: ExportStatus = ExportStatus.PENDING
    archive_key: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = None
    expires_at: datetime | None = None
    error_message: str | None = None

    model_config = DOCUMENT_MODEL_CONFIG

    table = tables.account_export_requests


class DeletionStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class AccountDeletionRequest(Record):
    user_id: RecordId
    status: DeletionStatus = DeletionStatus.PENDING
    requested_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    scheduled_for: datetime
    was_active: bool = True
    cancelled_at: datetime | None = None
    completed_at: datetime | None = None

    model_config = DOCUMENT_MODEL_CONFIG

    table = tables.account_deletion_requests
