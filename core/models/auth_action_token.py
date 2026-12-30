"""Single-use native authentication action tokens."""

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import Field

from core.database import tables
from core.database.record import Record, RecordId
from core.models.document_config import DOCUMENT_MODEL_CONFIG


class AuthActionPurpose(StrEnum):
    """Supported one-time authentication actions."""

    PASSWORD_RESET = "password_reset"
    EMAIL_VERIFICATION = "email_verification"


class AuthActionToken(Record):
    """Hashed opaque token for one password or verification action."""

    token_hash: str = Field(
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )
    purpose: AuthActionPurpose
    user_id: RecordId
    expires_at: datetime
    consumed_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    model_config = DOCUMENT_MODEL_CONFIG

    table = tables.auth_action_tokens
