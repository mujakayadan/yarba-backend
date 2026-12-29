"""Service for deterministic portfolio bullet auditing and LLM-assisted XYZ polishing."""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, Field

from api.schemas.portfolio_quality import (
    EntryAuditResult,
    PolishBulletsResponse,
    PortfolioBulletAuditResponse,
)
from config.logging_config import get_logger
from core.models.portfolio import PortfolioSection
from core.services.llm_service import LLMService
from core.utils.bullet_quality import audit_entry, audit_sections

logger = get_logger(__name__)

_LEADING_MARKER_RE = re.compile(r"^\s*(?:[-*•▪◦‣–—]+|\d+[.)])\s+")
_MULTI_SPACE_RE = re.compile(r"\s+")

_XYZ_POLISH_SYSTEM_PROMPT = """You are a precise technical resume editor enforcing the XYZ Bullet Rubric.

STRICT RULES:
1. Length: Every bullet MUST be a single concise sentence of 14 to 28 words.
2. Structure (XYZ): Lead with a strong action verb (Action), name the concrete tool/architecture/method (Mechanism), and state the real result/purpose (Outcome).
3. Action Verbs: NEVER open with weak verbs or phrases (utilized, employed, leveraged, responsible for, worked on, helped, assisted, participated in, handled, used, made, did, I, my, we).
4. Zero Fluff: NEVER use cliches or filler (seamless, robust, cutting-edge, user-friendly, for optimal performance, for scalability and maintainability, streamlining workflows, state-of-the-art, best-in-class, synergy, holistic).
5. Formatting & Grammar: Start with a capitalized action verb, end with a trailing period, use proper articles ("an AI", "an API", not "a AI"), and avoid awkward phrasing like "and with".
6. ZERO FABRICATION (CRITICAL): Preserve ONLY facts, metrics, numbers, tools, and claims explicitly present in the user's input bullets and optional context. NEVER invent percentages, latency numbers, user counts, revenue, or technologies not mentioned in the input. If no metric exists in the input, state the concrete technical outcome without inventing numbers.
7. Return the exact same number of bullets as the input (1-to-1 rewrite) unless an input bullet is completely blank."""

_XYZ_DRAFT_SYSTEM_PROMPT = """You are a precise technical resume writer drafting portfolio project bullets using the XYZ Bullet Rubric.

STRICT RULES:
1. Draft 3 to 5 distinct, non-duplicate bullets summarizing the provided project context.
2. Length: Every bullet MUST be a single concise sentence of 14 to 28 words.
3. Structure (XYZ): Lead with a strong past-tense action verb (Action), name concrete tools/libraries/architectures from the context (Mechanism), and state the real capability or outcome (Outcome).
4. Action Verbs: NEVER open with weak verbs (utilized, employed, leveraged, responsible for, worked on, helped, assisted, used, made, did).
5. Zero Fluff: NEVER use cliches (seamless, robust, cutting-edge, user-friendly, for optimal performance, for scalability and maintainability, streamlining workflows, state-of-the-art).
6. Formatting & Grammar: Capitalize the first word, end each bullet with a period, use correct articles ("an AI", "an API"), and no leading bullet characters.
7. ZERO FABRICATION (CRITICAL): Use ONLY real facts, tools, features, and metrics present in the provided context. NEVER invent numbers, benchmarks, users, or technologies not explicitly mentioned."""


class _BulletsLLMOutput(BaseModel):
    bullets: list[str] = Field(default_factory=list)


def normalize_bullet_text(text: str) -> str:
    """Clean leading bullet markers and excess whitespace without altering factual content."""
    cleaned = _LEADING_MARKER_RE.sub("", text.strip())
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    return cleaned


class PortfolioBulletService:
    """Provides deterministic bullet auditing and strict XYZ LLM bullet polishing/drafting."""

    def __init__(self, llm_service: LLMService) -> None:
        self.llm_service = llm_service
        self.logger = get_logger(self.__class__.__name__)

    def audit_sections(
        self, sections: list[PortfolioSection] | list[dict[str, Any]]
    ) -> PortfolioBulletAuditResponse:
        """Run the deterministic bullet quality rubric across portfolio sections."""
        raw_sections = [
            s.model_dump() if isinstance(s, PortfolioSection) else dict(s)
            for s in sections
        ]
        report = audit_sections(raw_sections)
        return PortfolioBulletAuditResponse.model_validate(report)

    def _extract_bullets_from_llm_result(self, parsed: BaseModel | str) -> list[str]:
        if isinstance(parsed, _BulletsLLMOutput):
            return [normalize_bullet_text(b) for b in parsed.bullets if b and b.strip()]
        if isinstance(parsed, str):
            text = parsed.strip()
            if text.startswith("```"):
                text = re.sub(
                    r"^```(?:json)?\s*|\s*```$", "", text, flags=re.DOTALL
                ).strip()
            try:
                data = json.loads(text)
                if isinstance(data, dict) and isinstance(data.get("bullets"), list):
                    return [
                        normalize_bullet_text(str(b))
                        for b in data["bullets"]
                        if str(b).strip()
                    ]
                if isinstance(data, list):
                    return [
                        normalize_bullet_text(str(b)) for b in data if str(b).strip()
                    ]
            except json.JSONDecodeError:
                pass
        raise ValueError("Failed to parse structured bullets from LLM output.")

    async def polish_bullets(
        self,
        *,
        entry_title: str,
        bullets: list[str],
        context: str | None = None,
        user_id: str | None = None,
    ) -> PolishBulletsResponse:
        """Polish an entry's bullets using the strict XYZ rubric (preview only; never mutates DB)."""
        original_bullets = [b.strip() for b in bullets if b and b.strip()]
        if not original_bullets:
            raise ValueError("At least one non-empty bullet is required.")

        before_raw = audit_entry(
            {"title": entry_title, "bullets": original_bullets},
            entry_index=0,
        )
        before_audit = EntryAuditResult.model_validate(before_raw)

        bullet_lines = "\n".join(
            f"{idx + 1}. {text}" for idx, text in enumerate(original_bullets)
        )
        prompt_parts = [
            f"Entry title: {entry_title.strip()}",
            f"Original bullets ({len(original_bullets)} total):\n{bullet_lines}",
        ]
        if context and context.strip():
            prompt_parts.append(f"Additional grounded context:\n{context.strip()}")
        prompt_parts.append(
            "Rewrite each bullet to satisfy the XYZ Bullet Rubric while preserving ONLY "
            'verified facts from the input. Return JSON matching {"bullets": ["..."]}.'
        )

        parsed, _ = await self.llm_service.get_structured_completion(
            prompt="\n\n".join(prompt_parts),
            schema_model=_BulletsLLMOutput,
            system_prompt=_XYZ_POLISH_SYSTEM_PROMPT,
            tier="fast",
            temperature=0.1,
            fallback_to_text=True,
            user_id=user_id,
            tags=["portfolio_polish_bullets"],
            cache_system_prompt=True,
        )
        polished_bullets = self._extract_bullets_from_llm_result(parsed)
        if not polished_bullets:
            raise ValueError("LLM returned no polished bullets.")

        after_raw = audit_entry(
            {"title": entry_title, "bullets": polished_bullets},
            entry_index=0,
        )
        after_audit = EntryAuditResult.model_validate(after_raw)

        return PolishBulletsResponse(
            original_bullets=original_bullets,
            polished_bullets=polished_bullets,
            before_score=before_audit.score,
            after_score=after_audit.score,
            before_audit=before_audit,
            after_audit=after_audit,
        )

    async def draft_bullets_from_context(
        self,
        *,
        entry_title: str,
        raw_context: str,
        min_bullets: int = 3,
        max_bullets: int = 5,
        user_id: str | None = None,
    ) -> list[str]:
        """Draft 3-5 rubric-compliant XYZ bullets strictly from raw_context."""
        cleaned_context = raw_context.strip()
        if not cleaned_context:
            return []

        prompt = (
            f"Project/Entry title: {entry_title.strip()}\n\n"
            f"Source context (use ONLY facts from this text):\n{cleaned_context}\n\n"
            f"Draft {min_bullets} to {max_bullets} rubric-compliant XYZ bullets. "
            'Return JSON matching {"bullets": ["..."]}.'
        )
        parsed, _ = await self.llm_service.get_structured_completion(
            prompt=prompt,
            schema_model=_BulletsLLMOutput,
            system_prompt=_XYZ_DRAFT_SYSTEM_PROMPT,
            tier="fast",
            temperature=0.1,
            fallback_to_text=True,
            user_id=user_id,
            tags=["portfolio_draft_bullets"],
            cache_system_prompt=True,
        )
        bullets = self._extract_bullets_from_llm_result(parsed)
        return bullets[:max_bullets]
