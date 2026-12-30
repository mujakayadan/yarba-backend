"""Inbound email tracking for idempotent webhook processing."""

from datetime import UTC, datetime

from pydantic import Field

from core.database import tables
from core.database.record import Record
from core.models.document_config import DOCUMENT_MODEL_CONFIG


class InboundEmail(Record):
    """Record of a processed inbound email to prevent duplicate resume generation."""

    email_id: str
    sender_email: str = Field(default="", description="Normalized sender email")
    status: str = Field(
        default="accepted",
        description="Processing status: accepted, completed, failed",
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    model_config = DOCUMENT_MODEL_CONFIG

    table = tables.inbound_emails
