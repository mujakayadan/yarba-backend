"""Stored portfolio chatbot conversations for owner review."""

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

from core.database import tables
from core.database.record import Record, RecordId
from core.models.document_config import NESTED_MODEL_CONFIG

CONVERSATION_RETENTION_DAYS = 90
MAX_STORED_MESSAGES = 100
PREVIEW_MAX_LENGTH = 120


class PortfolioChatMessageEntry(BaseModel):
    """A single message in a stored conversation."""

    role: Literal["user", "assistant"]
    content: str = Field(..., max_length=4000)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    model_config = NESTED_MODEL_CONFIG


class PortfolioChatVisitorMetadata(BaseModel):
    """Non-sensitive visitor metadata captured on first message."""

    user_agent: str | None = Field(default=None, max_length=512)
    referrer: str | None = Field(default=None, max_length=2048)

    model_config = NESTED_MODEL_CONFIG


class PortfolioChatConversation(Record):
    """Visitor chat session for a published portfolio website."""

    conversation_id: str = Field(
        description="Public session id returned to the chat widget"
    )
    user_id: RecordId = Field(description="Portfolio owner user id")
    website_id: RecordId
    portfolio_id: RecordId
    subdomain: str

    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    last_message_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime = Field(
        description="TTL anchor; document removed after this instant"
    )
    message_count: int = Field(default=0, ge=0)
    preview: str = Field(
        default="",
        max_length=PREVIEW_MAX_LENGTH,
        description="Truncated first visitor message for list views",
    )
    calendly_mentioned: bool = Field(default=False)
    metadata: PortfolioChatVisitorMetadata = Field(
        default_factory=PortfolioChatVisitorMetadata
    )
    messages: list[PortfolioChatMessageEntry] = Field(default_factory=list)

    table = tables.portfolio_chat_conversations
