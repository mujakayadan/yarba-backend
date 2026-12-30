"""Service for owner-facing portfolio chat conversation views."""

from datetime import UTC, datetime, timedelta

from core.database.record import RecordId
from core.exceptions.base import NotFoundException
from core.models.portfolio_chat_conversation import PortfolioChatConversation
from core.models.portfolio_website import PortfolioWebsite
from core.schemas.portfolio_chat import (
    PortfolioChatConversationDetailResponse,
    PortfolioChatConversationListResponse,
    PortfolioChatConversationSummary,
    PortfolioChatMessageResponse,
    PortfolioChatStats,
)


class PortfolioChatConversationService:
    """List and retrieve stored visitor chat conversations."""

    async def list_conversations(
        self,
        user_id: RecordId,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> PortfolioChatConversationListResponse:
        website = await PortfolioWebsite.find_one(
            PortfolioWebsite.table.c.user_id == user_id
        )
        if not website:
            raise NotFoundException(message="Portfolio website not found")

        query = PortfolioChatConversation.find(
            PortfolioChatConversation.table.c.user_id == user_id
        ).sort([("last_message_at", -1)])
        total = await query.count()
        conversations = await query.skip(offset).limit(limit).to_list()
        stats = await self._build_stats(user_id)

        return PortfolioChatConversationListResponse(
            conversations=[
                self._to_summary(conversation) for conversation in conversations
            ],
            total=total,
            stats=stats,
        )

    async def get_conversation(
        self,
        user_id: RecordId,
        conversation_id: str,
    ) -> PortfolioChatConversationDetailResponse:
        conversation = await PortfolioChatConversation.find_one(
            PortfolioChatConversation.table.c.user_id == user_id,
            PortfolioChatConversation.table.c.conversation_id == conversation_id,
        )
        if not conversation:
            raise NotFoundException(message="Conversation not found")

        return PortfolioChatConversationDetailResponse(
            conversation_id=conversation.conversation_id,
            preview=conversation.preview,
            message_count=conversation.message_count,
            calendly_mentioned=conversation.calendly_mentioned,
            started_at=conversation.started_at,
            last_message_at=conversation.last_message_at,
            subdomain=conversation.subdomain,
            user_agent=conversation.metadata.user_agent,
            referrer=conversation.metadata.referrer,
            messages=[
                PortfolioChatMessageResponse(
                    role=message.role,
                    content=message.content,
                    created_at=message.created_at,
                )
                for message in conversation.messages
            ],
        )

    async def _build_stats(self, user_id: RecordId) -> PortfolioChatStats:
        week_ago = datetime.now(UTC) - timedelta(days=7)
        all_conversations = await PortfolioChatConversation.find(
            PortfolioChatConversation.table.c.user_id == user_id
        ).to_list()

        conversations_this_week = sum(
            1 for item in all_conversations if self._as_utc(item.started_at) >= week_ago
        )
        total_messages = sum(item.message_count for item in all_conversations)

        return PortfolioChatStats(
            total_conversations=len(all_conversations),
            conversations_this_week=conversations_this_week,
            total_messages=total_messages,
        )

    @staticmethod
    def _as_utc(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @staticmethod
    def _to_summary(
        conversation: PortfolioChatConversation,
    ) -> PortfolioChatConversationSummary:
        return PortfolioChatConversationSummary(
            conversation_id=conversation.conversation_id,
            preview=conversation.preview,
            message_count=conversation.message_count,
            calendly_mentioned=conversation.calendly_mentioned,
            started_at=conversation.started_at,
            last_message_at=conversation.last_message_at,
            subdomain=conversation.subdomain,
        )
