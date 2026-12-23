"""Schemas for portfolio website chatbot API (re-exported from core.schemas)."""

from core.schemas.portfolio_chat import (
    MAX_CHAT_HISTORY,
    MAX_CHAT_MESSAGE_LENGTH,
    MAX_VOICE_TEXT_LENGTH,
    ChatMessage,
    PortfolioChatRequest,
    PortfolioChatResponse,
    PortfolioVoiceRequest,
)

__all__ = [
    "MAX_CHAT_HISTORY",
    "MAX_CHAT_MESSAGE_LENGTH",
    "MAX_VOICE_TEXT_LENGTH",
    "ChatMessage",
    "PortfolioChatRequest",
    "PortfolioChatResponse",
    "PortfolioVoiceRequest",
]
