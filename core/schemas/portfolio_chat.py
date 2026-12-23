"""Schemas for portfolio chatbot and conversation transcripts."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_CHAT_HISTORY = 20
MAX_CHAT_MESSAGE_LENGTH = 2000
MAX_VOICE_TEXT_LENGTH = 600


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., max_length=MAX_CHAT_MESSAGE_LENGTH)


class PortfolioChatRequest(BaseModel):
    subdomain: str = Field(..., min_length=3, max_length=63)
    message: str = Field(..., min_length=1, max_length=MAX_CHAT_MESSAGE_LENGTH)
    conversation_id: str | None = None
    history: list[ChatMessage] = Field(
        default_factory=list, max_length=MAX_CHAT_HISTORY
    )
    mode: Literal["chat", "conversation"] = "chat"

    model_config = ConfigDict(extra="forbid")


class PortfolioChatResponse(BaseModel):
    response: str
    conversation_id: str
    audio_url: str | None = None


class PortfolioVoiceRequest(BaseModel):
    subdomain: str = Field(..., min_length=3, max_length=63)
    text: str = Field(..., min_length=1, max_length=MAX_VOICE_TEXT_LENGTH)

    model_config = ConfigDict(extra="forbid")


class PortfolioChatMessageResponse(BaseModel):
    role: str
    content: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PortfolioChatConversationSummary(BaseModel):
    conversation_id: str
    preview: str
    message_count: int
    calendly_mentioned: bool
    started_at: datetime
    last_message_at: datetime
    subdomain: str


class PortfolioChatStats(BaseModel):
    total_conversations: int
    conversations_this_week: int
    total_messages: int


class PortfolioChatConversationListResponse(BaseModel):
    conversations: list[PortfolioChatConversationSummary]
    total: int
    stats: PortfolioChatStats


class PortfolioChatConversationDetailResponse(BaseModel):
    conversation_id: str
    preview: str
    message_count: int
    calendly_mentioned: bool
    started_at: datetime
    last_message_at: datetime
    subdomain: str
    user_agent: str | None = None
    referrer: str | None = None
    messages: list[PortfolioChatMessageResponse]
