"""Authentication provider identity linked to a Yarba user."""

from datetime import UTC, datetime

from pydantic import Field

from core.auth.types import IdentityProvider
from core.database import tables
from core.database.record import Record, RecordId
from core.models.document_config import DOCUMENT_MODEL_CONFIG


class AuthIdentity(Record):
    """Provider-owned subject associated with an existing PostgreSQL user."""

    user_id: RecordId = Field(description="Linked Yarba user ID")
    provider: IdentityProvider
    provider_subject: str = Field(
        min_length=1,
        max_length=512,
        description="Stable subject identifier asserted by the provider",
    )
    provider_email: str | None = Field(
        default=None,
        description="Provider email snapshot; never used as the identity key",
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    model_config = DOCUMENT_MODEL_CONFIG

    table = tables.auth_identities
