"""Service for portfolio website chatbot."""

import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from config.logging_config import get_logger
from core.database.record import RecordId
from core.exceptions.base import (
    BadRequestException,
    ForbiddenException,
    NotFoundException,
)
from core.models.portfolio import Portfolio
from core.models.portfolio_chat_conversation import (
    CONVERSATION_RETENTION_DAYS,
    MAX_STORED_MESSAGES,
    PREVIEW_MAX_LENGTH,
    PortfolioChatConversation,
    PortfolioChatMessageEntry,
    PortfolioChatVisitorMetadata,
)
from core.models.portfolio_website import PortfolioWebsite
from core.models.profile import Profile
from core.schemas.portfolio_chat import (
    MAX_CHAT_HISTORY,
    ChatMessage,
    PortfolioChatRequest,
    PortfolioChatResponse,
)
from core.services.content_policy_service import ContentPolicyService, PolicyDecision
from core.services.github_repo_context_service import GitHubRepoContextService
from core.services.llm_service import LLMService
from core.services.portfolio_voice_service import PortfolioVoiceService
from core.utils.object_id import require_object_id
from prompts.portfolio_chat_prompts import PortfolioChatSystemPrompt

_SUBDOMAIN_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
_URL_PATTERN = re.compile(r"https?://[^\s<>()]+", re.IGNORECASE)
_TRAILING_URL_PUNCTUATION = ".,;:!?)]}\"'"
_SCHEDULING_KEYWORDS = (
    "calendly",
    "schedule",
    "appointment",
    "book a call",
    "book a meeting",
    "meeting link",
)


@dataclass(frozen=True)
class ChatVisitorMetadata:
    """Optional request metadata from the public chat widget."""

    user_agent: str | None = None
    referrer: str | None = None


class PortfolioChatService:
    """Handle chat requests for published portfolio websites."""

    def __init__(
        self,
        llm_service: LLMService,
        content_policy_service: ContentPolicyService | None = None,
        github_repo_service: GitHubRepoContextService | None = None,
        voice_service: PortfolioVoiceService | None = None,
    ) -> None:
        self.llm_service = llm_service
        self.content_policy = content_policy_service or ContentPolicyService()
        self.github_repo_service = github_repo_service or GitHubRepoContextService()
        self.voice_service = voice_service or PortfolioVoiceService(
            content_policy_service=self.content_policy
        )
        self.logger = get_logger(self.__class__.__name__)

    async def chat(
        self,
        request: PortfolioChatRequest,
        visitor_metadata: ChatVisitorMetadata | None = None,
        public_base_url: str | None = None,
    ) -> PortfolioChatResponse:
        """Process a chat message for a portfolio subdomain."""
        subdomain = request.subdomain.strip().lower()
        self._validate_subdomain(subdomain)

        website = await PortfolioWebsite.find_one(
            PortfolioWebsite.table.c.subdomain == subdomain
        )
        if (
            not website
            or not website.is_published
            or website.moderation_status.value != "active"
        ):
            raise NotFoundException(message="Portfolio website not found")

        if not website.config.chatbot_enabled:
            raise ForbiddenException(message="Chatbot is not enabled for this website")
        input_policy = await self.content_policy.review_text(
            request.message, publication=False
        )
        if input_policy.decision == PolicyDecision.REJECT:
            raise ForbiddenException(message="Message cannot be processed safely")

        portfolio = await Portfolio.get(website.portfolio_id)
        if not portfolio:
            raise NotFoundException(message="Portfolio not found")

        profile = await Profile.find_one(Profile.table.c.user_id == website.user_id)
        github_repos: list[dict[str, Any]] = []
        if (
            website.config.chatbot_github_context_enabled
            and profile
            and profile.personal_information
            and profile.personal_information.github
        ):
            github_repos = await self.github_repo_service.get_repo_digest(
                profile.personal_information.github
            )

        conversation_mode = request.mode == "conversation"
        system_prompt = self._build_system_prompt(
            portfolio,
            profile,
            github_repos=github_repos,
            conversation_mode=conversation_mode,
        )

        conversation_id = request.conversation_id or str(uuid.uuid4())
        store_conversations = website.config.chatbot_store_conversations
        history = await self._resolve_history(
            request=request,
            conversation_id=conversation_id,
            store_conversations=store_conversations,
            website_user_id=website.user_id,
        )
        messages = self._build_messages(system_prompt, history, request.message)

        result = await self.llm_service.get_chat_completion(
            messages=messages,
            tier="fast",
            user_id=str(website.user_id),
            tags=["operation:portfolio_chat"],
            temperature=0.7,
            cache_system_prompt=True,
        )
        assistant_response = result["llm_output"]
        output_policy = await self.content_policy.review_text(
            assistant_response, publication=False
        )
        if output_policy.decision == PolicyDecision.REJECT:
            raise ForbiddenException(message="Response is pending safety review")

        if store_conversations:
            calendly_url = (
                profile.personal_information.calendly_url if profile else None
            )
            await self._append_exchange(
                conversation_id=conversation_id,
                user_id=website.user_id,
                website_id=require_object_id(website.id),
                portfolio_id=website.portfolio_id,
                subdomain=subdomain,
                user_message=request.message,
                assistant_message=assistant_response,
                visitor_metadata=self._to_visitor_metadata(visitor_metadata),
                calendly_mentioned=self._mentions_scheduling(
                    assistant_response, calendly_url
                ),
            )

        audio_url: str | None = None
        if conversation_mode and self.voice_service.is_voice_configured(website):
            voice_id = (website.config.voice_provider_voice_id or "").strip()
            try:
                audio_bytes = await self.voice_service.synthesize_with_voice_id(
                    voice_id=voice_id,
                    text=assistant_response,
                )
                clip_id = self.voice_service.store_clip(audio_bytes)
                clip_path = f"/api/v1/public/portfolio/voice/clips/{clip_id}"
                audio_url = (
                    f"{public_base_url.rstrip('/')}{clip_path}"
                    if public_base_url
                    else clip_path
                )
            except Exception:
                self.logger.warning(
                    "Conversation-mode voice synthesis failed for subdomain %s; returning text only",
                    subdomain,
                )

        return PortfolioChatResponse(
            response=assistant_response,
            conversation_id=conversation_id,
            audio_url=audio_url,
        )

    async def _append_exchange(
        self,
        *,
        conversation_id: str,
        user_id: RecordId,
        website_id: RecordId,
        portfolio_id: RecordId,
        subdomain: str,
        user_message: str,
        assistant_message: str,
        visitor_metadata: PortfolioChatVisitorMetadata | None = None,
        calendly_mentioned: bool = False,
    ) -> PortfolioChatConversation:
        now = datetime.now(UTC)
        expires_at = now + timedelta(days=CONVERSATION_RETENTION_DAYS)
        conversation = await PortfolioChatConversation.find_one(
            PortfolioChatConversation.table.c.conversation_id == conversation_id
        )
        user_entry = PortfolioChatMessageEntry(
            role="user", content=user_message, created_at=now
        )
        assistant_entry = PortfolioChatMessageEntry(
            role="assistant", content=assistant_message, created_at=now
        )
        if conversation is None:
            preview = user_message.strip()
            if len(preview) > PREVIEW_MAX_LENGTH:
                preview = preview[: PREVIEW_MAX_LENGTH - 3] + "..."
            conversation = PortfolioChatConversation(
                conversation_id=conversation_id,
                user_id=user_id,
                website_id=website_id,
                portfolio_id=portfolio_id,
                subdomain=subdomain,
                started_at=now,
                last_message_at=now,
                expires_at=expires_at,
                message_count=2,
                preview=preview,
                calendly_mentioned=calendly_mentioned,
                metadata=visitor_metadata or PortfolioChatVisitorMetadata(),
                messages=[user_entry, assistant_entry],
            )
            await conversation.insert()
            return conversation

        conversation.messages.extend([user_entry, assistant_entry])
        if len(conversation.messages) > MAX_STORED_MESSAGES:
            conversation.messages = conversation.messages[-MAX_STORED_MESSAGES:]
        conversation.message_count = len(conversation.messages)
        conversation.last_message_at = now
        conversation.expires_at = expires_at
        if calendly_mentioned:
            conversation.calendly_mentioned = True
        if visitor_metadata and not conversation.metadata.user_agent:
            conversation.metadata = visitor_metadata
        await conversation.save()
        return conversation

    async def _resolve_history(
        self,
        *,
        request: PortfolioChatRequest,
        conversation_id: str,
        store_conversations: bool,
        website_user_id: Any,
    ) -> list[ChatMessage]:
        if store_conversations and request.conversation_id:
            stored = await PortfolioChatConversation.find_one(
                PortfolioChatConversation.table.c.conversation_id == conversation_id
            )
            if stored and stored.user_id == website_user_id:
                return [
                    ChatMessage(role=message.role, content=message.content)
                    for message in stored.messages[-MAX_CHAT_HISTORY:]
                ]

        return request.history[-MAX_CHAT_HISTORY:]

    def _validate_subdomain(self, subdomain: str) -> None:
        if not _SUBDOMAIN_PATTERN.match(subdomain) or "--" in subdomain:
            raise BadRequestException(message="Invalid subdomain format")

    def _build_messages(
        self,
        system_prompt: str,
        history: list[ChatMessage],
        message: str,
    ) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        for item in history:
            messages.append({"role": item.role, "content": item.content})
        messages.append({"role": "user", "content": message})
        return messages

    def _build_system_prompt(
        self,
        portfolio: Portfolio,
        profile: Profile | None,
        *,
        github_repos: list[dict[str, Any]] | None = None,
        conversation_mode: bool = False,
    ) -> str:
        personal = profile.personal_information if profile else None
        full_name = (
            personal.full_name
            if personal and personal.full_name
            else "the portfolio owner"
        )
        contact_email = str(personal.email) if personal and personal.email else None
        calendly_url = personal.calendly_url if personal else None
        life_story = profile.life_story if profile else None

        knowledge = self._serialize_portfolio_knowledge(
            portfolio,
            life_story,
            github_repos=github_repos,
        )
        prompt = PortfolioChatSystemPrompt()
        return prompt.format(
            full_name=full_name,
            contact_email=contact_email,
            calendly_url=calendly_url,
            portfolio_knowledge=knowledge,
            conversation_mode=conversation_mode,
        )

    def _serialize_portfolio_knowledge(
        self,
        portfolio: Portfolio,
        life_story: str | None,
        *,
        github_repos: list[dict[str, Any]] | None = None,
    ) -> str:
        payload: dict[str, Any] = {
            "sections": [
                section.model_dump(mode="json")
                for section in portfolio.sections
                if section.enabled
            ]
        }
        if life_story:
            payload["life_story"] = life_story
        if github_repos:
            payload["github_repositories"] = github_repos
        return json.dumps(payload, indent=2, default=str)

    @staticmethod
    def _to_visitor_metadata(
        metadata: ChatVisitorMetadata | None,
    ) -> PortfolioChatVisitorMetadata | None:
        if metadata is None:
            return None
        if not metadata.user_agent and not metadata.referrer:
            return None
        return PortfolioChatVisitorMetadata(
            user_agent=metadata.user_agent,
            referrer=metadata.referrer,
        )

    @staticmethod
    def _normalized_response_urls(response: str) -> set[str]:
        urls: set[str] = set()
        for match in _URL_PATTERN.finditer(response):
            candidate = match.group(0).rstrip(_TRAILING_URL_PUNCTUATION)
            try:
                if urlparse(candidate).hostname:
                    urls.add(candidate.rstrip("/").lower())
            except ValueError:
                continue
        return urls

    @staticmethod
    def _mentions_scheduling(assistant_response: str, calendly_url: str | None) -> bool:
        lowered = assistant_response.lower()
        if calendly_url:
            normalized = calendly_url.lower().rstrip("/")
            response_urls = PortfolioChatService._normalized_response_urls(
                assistant_response
            )
            if normalized in response_urls:
                return True
        return any(keyword in lowered for keyword in _SCHEDULING_KEYWORDS)
