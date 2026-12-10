"""Legal document and acceptance API schemas (re-exported from core.schemas.legal)."""

from core.models.legal import LegalDocumentType
from core.schemas.legal import (
    LegalAcceptanceRequest,
    LegalAcceptanceStatus,
    LegalDocumentResponse,
)

__all__ = [
    "LegalAcceptanceRequest",
    "LegalAcceptanceStatus",
    "LegalDocumentResponse",
    "LegalDocumentType",
]
