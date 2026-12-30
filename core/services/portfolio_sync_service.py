"""Service for idempotent portfolio entry upserts and GitHub repository imports."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlparse

from api.schemas.portfolio_quality import (
    EntryAuditResult,
    GitHubImportCandidate,
    GitHubImportRequest,
    GitHubImportResponse,
    UpsertPortfolioEntryRequest,
    UpsertPortfolioEntryResponse,
)
from config.logging_config import get_logger
from core.database.record import RecordId
from core.exceptions.base import NotFoundException
from core.models.portfolio import (
    Portfolio,
    PortfolioSection,
    SectionEntry,
    normalize_sections,
)
from core.services.github_repo_context_service import GitHubRepoContextService
from core.services.portfolio_bullet_service import (
    PortfolioBulletService,
    normalize_bullet_text,
)
from core.utils.bullet_quality import audit_entry

logger = get_logger(__name__)

_WHITESPACE_RE = re.compile(r"\s+")


def _normalize_title(value: str | None) -> str:
    if not value:
        return ""
    return _WHITESPACE_RE.sub(" ", value.strip().lower())


def _normalize_source_key(value: str | None) -> str:
    if not value:
        return ""
    return value.strip().lower()


def _normalize_url(value: str | None) -> str:
    if not value:
        return ""
    raw = value.strip()
    if not raw:
        return ""
    normalized = raw if "://" in raw else f"https://{raw}"
    parsed = urlparse(normalized)
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path.rstrip("/")
    if path.endswith(".git"):
        path = path[:-4]
    if not host:
        return raw.lower().rstrip("/")
    return f"{host}{path.lower()}"


def _format_repo_period(pushed_at: str | None) -> str:
    if not pushed_at:
        return ""
    try:
        dt = datetime.fromisoformat(pushed_at.replace("Z", "+00:00"))
        return dt.strftime("%b %Y")
    except ValueError:
        return ""


def _find_matching_entry_index(
    entries: list[SectionEntry],
    *,
    source_key: str | None,
    url: str | None,
    title: str,
) -> int | None:
    norm_key = _normalize_source_key(source_key)
    norm_url = _normalize_url(url)
    norm_title = _normalize_title(title)

    # 1. Exact source_key match always wins.
    if norm_key:
        for idx, existing in enumerate(entries):
            if _normalize_source_key(existing.source_key) == norm_key:
                return idx

    # 2. URL match only when source keys do not conflict.
    if norm_url:
        for idx, existing in enumerate(entries):
            existing_key = _normalize_source_key(existing.source_key)
            if norm_key and existing_key and existing_key != norm_key:
                continue
            if _normalize_url(existing.url) == norm_url:
                return idx

    # 3. Title fallback only when neither source_key nor url conflicts.
    if norm_title:
        for idx, existing in enumerate(entries):
            existing_key = _normalize_source_key(existing.source_key)
            if norm_key and existing_key and existing_key != norm_key:
                continue
            existing_url = _normalize_url(existing.url)
            if norm_url and existing_url and existing_url != norm_url:
                continue
            if _normalize_title(existing.title) == norm_title:
                return idx

    return None


def _build_repo_raw_context(repo: dict) -> str:
    parts = [f"Repository: {repo.get('name', '')}"]
    if repo.get("description"):
        parts.append(f"Description: {repo['description']}")
    if repo.get("language"):
        parts.append(f"Primary language: {repo['language']}")
    topics = repo.get("topics") or []
    if topics:
        parts.append(f"Topics: {', '.join(str(t) for t in topics)}")
    stars = int(repo.get("stargazers_count") or 0)
    if stars > 0:
        parts.append(f"GitHub stars: {stars}")
    if repo.get("readme_excerpt"):
        parts.append(f"README excerpt:\n{repo['readme_excerpt']}")
    return "\n".join(parts)


def _build_repo_meta(repo: dict) -> str:
    items: list[str] = []
    language = repo.get("language")
    if isinstance(language, str) and language.strip():
        items.append(language.strip())
    for topic in (repo.get("topics") or [])[:4]:
        topic_str = str(topic).strip()
        if topic_str and topic_str.lower() not in {i.lower() for i in items}:
            items.append(topic_str)
    return ", ".join(items)


class PortfolioSyncService:
    """Idempotent portfolio entry upsert and GitHub repository import workflows."""

    def __init__(
        self,
        bullet_service: PortfolioBulletService,
        github_service: GitHubRepoContextService,
    ) -> None:
        self.bullet_service = bullet_service
        self.github_service = github_service
        self.logger = get_logger(self.__class__.__name__)

    async def upsert_entry(
        self,
        *,
        user_id: RecordId,
        request: UpsertPortfolioEntryRequest,
    ) -> UpsertPortfolioEntryResponse:
        """Idempotently upsert an entry into the user's target portfolio section."""
        portfolio = await Portfolio.find_one(Portfolio.table.c.user_id == user_id)
        if not portfolio:
            raise NotFoundException("Portfolio not found")

        resolved_bullets = [
            normalize_bullet_text(b) if request.auto_format else b.strip()
            for b in request.bullets
            if b and b.strip()
        ]

        if not resolved_bullets and request.raw_context and request.raw_context.strip():
            resolved_bullets = await self.bullet_service.draft_bullets_from_context(
                entry_title=request.title,
                raw_context=request.raw_context,
                min_bullets=3,
                max_bullets=5,
                user_id=str(user_id),
            )

        target_title = request.section_title.strip()
        target_title_lower = target_title.lower()

        sections = list(portfolio.sections)
        section_idx: int | None = None
        for idx, sec in enumerate(sections):
            if sec.title.strip().lower() == target_title_lower:
                section_idx = idx
                break

        if section_idx is None:
            new_section = PortfolioSection(
                title=target_title,
                layout="bullets",
                order=len(sections),
                enabled=True,
                entries=[],
            )
            sections.append(new_section)
            section_idx = len(sections) - 1

        target_section = sections[section_idx]
        entries = list(target_section.entries)

        match_idx = _find_matching_entry_index(
            entries,
            source_key=request.source_key,
            url=request.url,
            title=request.title,
        )

        action: Literal["created", "updated"]
        if match_idx is not None:
            existing = entries[match_idx]
            updated_entry = existing.model_copy(
                update={
                    "title": request.title.strip(),
                    "subtitle": request.subtitle.strip()
                    if request.subtitle
                    else existing.subtitle,
                    "period": request.period.strip()
                    if request.period
                    else existing.period,
                    "url": request.url.strip() if request.url else existing.url,
                    "source_key": (
                        request.source_key.strip()
                        if request.source_key
                        else existing.source_key
                    ),
                    "meta": request.meta.strip() if request.meta else existing.meta,
                    "description": (
                        request.description.strip()
                        if request.description
                        else existing.description
                    ),
                    "bullets": resolved_bullets
                    if resolved_bullets
                    else existing.bullets,
                }
            )
            entries[match_idx] = SectionEntry.model_validate(updated_entry.model_dump())
            final_entry = entries[match_idx]
            final_entry_idx = match_idx
            action = "updated"
        else:
            final_entry = SectionEntry(
                title=request.title.strip(),
                subtitle=request.subtitle.strip(),
                period=request.period.strip(),
                url=request.url.strip() if request.url else None,
                source_key=request.source_key.strip() if request.source_key else None,
                meta=request.meta.strip(),
                description=request.description.strip(),
                bullets=resolved_bullets,
            )
            entries.append(final_entry)
            final_entry_idx = len(entries) - 1
            action = "created"

        if final_entry.source_key:
            final_entry.synced_at = datetime.now(UTC)
        sections[section_idx] = target_section.model_copy(update={"entries": entries})
        portfolio.sections = normalize_sections(sections)
        portfolio.updated_at = datetime.now(UTC)
        await portfolio.save()

        # Re-resolve section after normalize_sections (preserves ID or assigns canonical ID)
        saved_section = next(
            (
                s
                for s in portfolio.sections
                if s.title.strip().lower() == target_title_lower
            ),
            portfolio.sections[section_idx],
        )
        entry_audit_dict = audit_entry(
            final_entry.model_dump(),
            entry_index=final_entry_idx,
            section_title=saved_section.title,
            layout=saved_section.layout,
        )

        return UpsertPortfolioEntryResponse(
            action=action,
            section_id=saved_section.id,
            section_title=saved_section.title,
            entry=final_entry,
            bullet_audit=EntryAuditResult.model_validate(entry_audit_dict),
        )

    async def import_from_github(
        self,
        *,
        user_id: RecordId,
        request: GitHubImportRequest,
    ) -> GitHubImportResponse:
        """Fetch public non-fork GitHub repos, draft Projects entries, and optionally upsert them."""
        portfolio = await Portfolio.find_one(Portfolio.table.c.user_id == user_id)
        if not portfolio:
            raise NotFoundException("Portfolio not found")

        login, repos = await self.github_service.get_repos_for_import(
            request.github_username_or_url,
            repo_names=request.repo_names,
            max_repos=request.max_repos,
        )

        existing_project_entries: list[SectionEntry] = []
        for sec in portfolio.sections:
            if sec.title.strip().lower() == "projects":
                existing_project_entries = list(sec.entries)
                break

        candidates: list[GitHubImportCandidate] = []
        applied_count = 0

        for idx, repo in enumerate(repos):
            repo_name = str(repo.get("name") or "").strip()
            if not repo_name:
                continue
            source_key = f"github:{login}/{repo_name}"
            repo_url = repo.get("html_url")
            period = _format_repo_period(repo.get("pushed_at"))
            meta = _build_repo_meta(repo)
            description = str(repo.get("description") or "").strip()
            raw_context = _build_repo_raw_context(repo)

            already_exists = (
                _find_matching_entry_index(
                    existing_project_entries,
                    source_key=source_key,
                    url=repo_url,
                    title=repo_name,
                )
                is not None
            )

            bullets = await self.bullet_service.draft_bullets_from_context(
                entry_title=repo_name,
                raw_context=raw_context,
                min_bullets=3,
                max_bullets=4,
                user_id=str(user_id),
            )

            audit_dict = audit_entry(
                {
                    "title": repo_name,
                    "source_key": source_key,
                    "bullets": bullets,
                },
                entry_index=idx,
                section_title="Projects",
                layout="bullets",
            )

            candidate = GitHubImportCandidate(
                source_key=source_key,
                title=repo_name,
                subtitle="",
                period=period,
                url=repo_url,
                meta=meta,
                description=description,
                bullets=bullets,
                already_exists=already_exists,
                bullet_audit=EntryAuditResult.model_validate(audit_dict),
            )
            candidates.append(candidate)

            if request.apply:
                await self.upsert_entry(
                    user_id=user_id,
                    request=UpsertPortfolioEntryRequest(
                        section_title="Projects",
                        source_key=candidate.source_key,
                        title=candidate.title,
                        subtitle=candidate.subtitle,
                        period=candidate.period,
                        url=candidate.url,
                        meta=candidate.meta,
                        description=candidate.description,
                        bullets=candidate.bullets,
                        auto_format=False,
                    ),
                )
                applied_count += 1

        return GitHubImportResponse(
            login=login,
            candidates=candidates,
            applied_count=applied_count,
        )
