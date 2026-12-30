"""Opt-in voice synthesis service for public portfolio websites (ElevenLabs)."""

import re
import secrets
import time
from dataclasses import dataclass

import httpx

from config.logging_config import get_logger
from config.settings import settings
from core.exceptions.base import (
    AppException,
    BadRequestException,
    ForbiddenException,
    NotFoundException,
)
from core.models.portfolio_website import PortfolioWebsite
from core.services.content_policy_service import ContentPolicyService, PolicyDecision

_SUBDOMAIN_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
_VOICE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_CLIP_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")

MAX_VOICE_TEXT_LENGTH = 600
VOICE_CLIP_TTL_SECONDS = 300
VOICE_CLIP_MAX_ENTRIES = 64
VOICE_CLIP_MAX_BYTES = 2 * 1024 * 1024  # 2 MB
ELEVENLABS_TIMEOUT_SECONDS = 20.0


@dataclass
class _AudioClip:
    audio_bytes: bytes
    expires_at: float


class PortfolioVoiceService:
    """Synthesize opt-in voice audio for published portfolio websites."""

    _clips: dict[str, _AudioClip] = {}

    def __init__(
        self,
        content_policy_service: ContentPolicyService | None = None,
    ) -> None:
        self.content_policy = content_policy_service or ContentPolicyService()
        self.logger = get_logger(self.__class__.__name__)

    @classmethod
    def clear_clips(cls) -> None:
        cls._clips.clear()

    @classmethod
    def store_clip(cls, audio_bytes: bytes) -> str:
        """Store synthesized MP3 bytes in a bounded 5-minute clip cache."""
        if not audio_bytes or len(audio_bytes) > VOICE_CLIP_MAX_BYTES:
            raise ValueError("Audio clip is empty or exceeds maximum size")
        now = time.monotonic()
        expired = [k for k, v in cls._clips.items() if now >= v.expires_at]
        for key in expired:
            cls._clips.pop(key, None)
        if len(cls._clips) >= VOICE_CLIP_MAX_ENTRIES:
            oldest = min(cls._clips, key=lambda k: cls._clips[k].expires_at)
            cls._clips.pop(oldest, None)
        clip_id = secrets.token_urlsafe(24)
        cls._clips[clip_id] = _AudioClip(
            audio_bytes=audio_bytes,
            expires_at=now + VOICE_CLIP_TTL_SECONDS,
        )
        return clip_id

    @classmethod
    def get_clip(cls, clip_id: str) -> bytes | None:
        """Retrieve a cached audio clip if valid and unexpired."""
        if not _CLIP_ID_PATTERN.match(clip_id):
            return None
        entry = cls._clips.get(clip_id)
        if entry is None:
            return None
        if time.monotonic() >= entry.expires_at:
            cls._clips.pop(clip_id, None)
            return None
        return entry.audio_bytes

    def is_voice_configured(self, website: PortfolioWebsite) -> bool:
        """Return True when both owner opt-in voice_id and server API key are present."""
        api_key = settings.integrations.elevenlabs_api_key
        voice_id = (website.config.voice_provider_voice_id or "").strip()
        return bool(
            website.config.voice_enabled
            and voice_id
            and _VOICE_ID_PATTERN.match(voice_id)
            and api_key
            and api_key.get_secret_value()
        )

    async def synthesize_for_subdomain(self, subdomain: str, text: str) -> bytes:
        """Validate owner opt-in and synthesize MP3 audio for a published subdomain."""
        normalized = subdomain.strip().lower()
        if not _SUBDOMAIN_PATTERN.match(normalized) or "--" in normalized:
            raise BadRequestException(message="Invalid subdomain format")

        cleaned_text = text.strip()
        if not cleaned_text or len(cleaned_text) > MAX_VOICE_TEXT_LENGTH:
            raise BadRequestException(
                message=f"Text must be between 1 and {MAX_VOICE_TEXT_LENGTH} characters"
            )

        website = await PortfolioWebsite.find_one(
            PortfolioWebsite.table.c.subdomain == normalized
        )
        if (
            not website
            or not website.is_published
            or website.moderation_status.value != "active"
        ):
            raise NotFoundException(message="Portfolio website not found")

        if (
            not website.config.voice_enabled
            or not website.config.voice_provider_voice_id
        ):
            raise ForbiddenException(
                message="Voice synthesis is not enabled for this portfolio"
            )

        voice_id = website.config.voice_provider_voice_id.strip()
        if not _VOICE_ID_PATTERN.match(voice_id):
            raise ForbiddenException(
                message="Voice synthesis is not configured for this portfolio"
            )

        policy = await self.content_policy.review_text(cleaned_text, publication=False)
        if policy.decision == PolicyDecision.REJECT:
            raise ForbiddenException(message="Text cannot be synthesized safely")

        return await self.synthesize_with_voice_id(voice_id=voice_id, text=cleaned_text)

    async def synthesize_with_voice_id(self, *, voice_id: str, text: str) -> bytes:
        """Call ElevenLabs TTS API server-side and return MP3 bytes."""
        api_key_secret = settings.integrations.elevenlabs_api_key
        if not api_key_secret or not api_key_secret.get_secret_value():
            raise AppException(
                message="Voice synthesis is temporarily unavailable",
                status_code=503,
            )

        if not _VOICE_ID_PATTERN.match(voice_id):
            raise ForbiddenException(message="Invalid voice configuration")

        url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
        headers = {
            "xi-api-key": api_key_secret.get_secret_value(),
            "Accept": "audio/mpeg",
            "Content-Type": "application/json",
        }
        payload = {
            "text": text[:MAX_VOICE_TEXT_LENGTH],
            "model_id": settings.integrations.elevenlabs_model_id,
        }

        try:
            async with httpx.AsyncClient(
                timeout=ELEVENLABS_TIMEOUT_SECONDS,
                follow_redirects=False,
            ) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                if not resp.content:
                    raise AppException(
                        message="Voice synthesis returned empty audio",
                        status_code=502,
                    )
                return resp.content
        except httpx.HTTPStatusError as exc:
            self.logger.warning(
                "ElevenLabs synthesis failed (HTTP %s)", exc.response.status_code
            )
            raise AppException(
                message="Voice synthesis provider returned an error",
                status_code=502,
            ) from exc
        except httpx.HTTPError as exc:
            self.logger.warning(
                "ElevenLabs synthesis network error (%s)", type(exc).__name__
            )
            raise AppException(
                message="Voice synthesis provider is unreachable",
                status_code=502,
            ) from exc
