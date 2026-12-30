"""CoverLetter model."""

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from core.database import tables
from core.database.record import Record, RecordId
from core.models.document_config import (
    DOCUMENT_MODEL_CONFIG,
    NESTED_MODEL_CONFIG,
)

from .resume import LLMUsageStats


class CoverLetterSection(BaseModel):
    """Base class for cover letter sections."""

    title: str
    content: str
    order: int = 0
    is_visible: bool = True

    model_config = NESTED_MODEL_CONFIG


class CoverLetter(Record):
    """CoverLetter model."""

    user_id: RecordId
    profile_id: RecordId | None = None
    portfolio_id: RecordId | None = None
    resume_id: RecordId

    title: str | None = None
    template_id: str | None = "default"

    # Content - use a single field for the content
    content: str | None = None  # Changed from Dict[str, Any] to Optional[str]

    # Generated PDFs
    cover_letter_pdf_key: str | None = Field(
        default=None, description="S3 key for the cover letter PDF"
    )

    # LLM usage statistics for this specific cover letter
    llm_usage: LLMUsageStats = Field(
        default_factory=LLMUsageStats,
        description="LLM usage statistics for this cover letter",
    )

    # Metadata
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    model_config = DOCUMENT_MODEL_CONFIG

    table = tables.cover_letters
