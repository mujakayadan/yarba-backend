"""Track unknown senders who were sent a one-time registration CTA."""

from datetime import UTC, datetime

from pydantic import Field

from core.database import tables
from core.database.record import Record
from core.models.document_config import DOCUMENT_MODEL_CONFIG


class UnknownEmailSender(Record):
    """Sender address that received the register-by-email CTA at most once."""

    sender_email: str
    notified_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    model_config = DOCUMENT_MODEL_CONFIG

    table = tables.unknown_email_senders
