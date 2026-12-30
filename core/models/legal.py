"""Immutable legal document versions and append-only acceptance evidence."""

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import Field

from core.database import tables
from core.database.record import Record, RecordId
from core.models.document_config import DOCUMENT_MODEL_CONFIG


class LegalDocumentType(StrEnum):
    """Legal documents published by Yarba."""

    TERMS = "terms"
    PRIVACY = "privacy"
    ACCEPTABLE_USE = "acceptable_use"
    COPYRIGHT_DMCA = "copyright_dmca"
    AI_DATA_USE = "ai_data_use"
    SITE_VISITOR_PRIVACY = "site_visitor_privacy"


class LegalDocumentVersion(Record):
    """An immutable, content-addressed legal document."""

    document_type: LegalDocumentType
    version: str
    title: str
    content: str
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    effective_at: datetime
    published_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    is_current: bool = True

    model_config = DOCUMENT_MODEL_CONFIG

    table = tables.legal_document_versions


class LegalAcceptance(Record):
    """Append-only evidence of a user's agreement, notice acknowledgement, or age claim."""

    user_id: RecordId
    document_type: LegalDocumentType
    document_version: str
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    accepted_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    acceptance_kind: str
    source: str
    ip_address: str | None = None
    user_agent: str | None = None
    age_13_or_older: bool = True

    model_config = DOCUMENT_MODEL_CONFIG

    table = tables.legal_acceptances
