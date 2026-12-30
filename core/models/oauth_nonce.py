"""Single-use state for backend-issued OAuth nonces."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from core.auth.types import IdentityProvider
from core.database import tables
from core.database.record import Record
from core.models.document_config import DOCUMENT_MODEL_CONFIG

Sha256Hex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
OAuthProvider = Literal[IdentityProvider.GOOGLE, IdentityProvider.APPLE]


class OAuthNonce(Record):
    """Hashed nonce state consumed atomically during OAuth exchange."""

    cookie_hash: Sha256Hex
    nonce_hash: Sha256Hex
    provider: OAuthProvider
    expires_at: datetime
    consumed_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    model_config = DOCUMENT_MODEL_CONFIG

    table = tables.oauth_nonces
