"""Cover letter service for cover letter management and generation."""

from datetime import UTC, datetime
from typing import Any

from beanie import PydanticObjectId, SortDirection

from config.logging_config import get_logger

from ..exceptions.base import NotFoundException
from ..models.cover_letter import CoverLetter
from ..models.portfolio import Portfolio
from ..models.profile import Profile
from ..models.resume import LLMUsageStats, Resume
from ..models.user import User
from ..services.job_service import JobService
from ..utils.resume_title import build_copy_title

logger = get_logger(__name__)


class CoverLetterService:
    """Service for cover letter operations."""

    MUTABLE_COVER_LETTER_FIELDS: frozenset[str] = frozenset(
        {"title", "template_id", "content", "cover_letter_pdf_key"}
    )

    def __init__(self, job_service: JobService | None = None) -> None:
        self.job_service = job_service
        self.logger = get_logger(self.__class__.__name__)

    async def get_cover_letter_by_id(
        self, cover_letter_id: PydanticObjectId, user_id: PydanticObjectId
    ) -> CoverLetter:
        cover_letter = await CoverLetter.get(cover_letter_id)
        if not cover_letter or cover_letter.user_id != user_id:
            raise NotFoundException("Cover letter not found")
        return cover_letter

    async def get_cover_letters_by_user(
        self, user_id: PydanticObjectId
    ) -> list[CoverLetter]:
        return await CoverLetter.find({"user_id": user_id}).to_list()

    async def get_latest_cover_letter(
        self, user_id: PydanticObjectId
    ) -> CoverLetter | None:
        items = (
            await CoverLetter.find({"user_id": user_id})
            .sort([("created_at", SortDirection.DESCENDING)])
            .limit(1)
            .to_list()
        )
        return items[0] if items else None

    async def create_cover_letter(
        self,
        user_id: PydanticObjectId,
        resume_id: PydanticObjectId,
        profile_id: PydanticObjectId | None = None,
        portfolio_id: PydanticObjectId | None = None,
        template_id: str | None = None,
    ) -> CoverLetter:
        if not await User.get(user_id):
            raise NotFoundException("User not found")

        resume = await Resume.get(resume_id)
        if not resume or resume.user_id != user_id:
            raise NotFoundException("Resume not found")

        if profile_id:
            profile = await Profile.get(profile_id)
            if not profile or profile.user_id != user_id:
                raise NotFoundException("Profile not found")

        if portfolio_id:
            portfolio = await Portfolio.get(portfolio_id)
            if not portfolio or portfolio.user_id != user_id:
                raise NotFoundException("Portfolio not found")

        cover_letter = CoverLetter(
            user_id=user_id,
            profile_id=profile_id,
            portfolio_id=portfolio_id,
            resume_id=resume_id,
            template_id=template_id or "default",
        )
        await cover_letter.insert()

        if cover_letter.id and cover_letter.id not in resume.cover_letter_ids:
            resume.cover_letter_ids.append(cover_letter.id)
            resume.updated_at = datetime.now(UTC)
            await resume.save()

        return cover_letter

    async def update_cover_letter(
        self,
        cover_letter_id: PydanticObjectId,
        user_id: PydanticObjectId,
        **kwargs: Any,
    ) -> CoverLetter:
        cover_letter = await self.get_cover_letter_by_id(cover_letter_id, user_id)
        invalidate_pdf = False
        for key, value in kwargs.items():
            if key in self.MUTABLE_COVER_LETTER_FIELDS and hasattr(cover_letter, key):
                if getattr(cover_letter, key) != value and key in {
                    "template_id",
                    "content",
                }:
                    invalidate_pdf = True
                setattr(cover_letter, key, value)
        if invalidate_pdf and "cover_letter_pdf_key" not in kwargs:
            cover_letter.cover_letter_pdf_key = None
        cover_letter.updated_at = datetime.now(UTC)
        await cover_letter.save()
        return cover_letter

    async def delete_cover_letter(
        self, cover_letter_id: PydanticObjectId, user_id: PydanticObjectId
    ) -> bool:
        cover_letter = await self.get_cover_letter_by_id(cover_letter_id, user_id)
        if cover_letter.resume_id:
            resume = await Resume.get(cover_letter.resume_id)
            if resume and cover_letter_id in resume.cover_letter_ids:
                resume.cover_letter_ids.remove(cover_letter_id)
                resume.updated_at = datetime.now(UTC)
                await resume.save()
        await cover_letter.delete()
        return True

    async def duplicate_cover_letter(
        self, cover_letter_id: PydanticObjectId, user_id: PydanticObjectId
    ) -> CoverLetter:
        """Clone an owned cover letter without copying its stored PDF key."""
        source = await self.get_cover_letter_by_id(cover_letter_id, user_id)
        now = datetime.now(UTC)
        duplicated = CoverLetter(
            user_id=source.user_id,
            profile_id=source.profile_id,
            portfolio_id=source.portfolio_id,
            resume_id=source.resume_id,
            title=build_copy_title(source.title, fallback="Cover Letter"),
            template_id=source.template_id,
            content=source.content,
            cover_letter_pdf_key=None,
            llm_usage=LLMUsageStats(),
            created_at=now,
            updated_at=now,
        )
        await duplicated.insert()

        if duplicated.id and source.resume_id:
            resume = await Resume.get(source.resume_id)
            if resume and duplicated.id not in resume.cover_letter_ids:
                resume.cover_letter_ids.append(duplicated.id)
                resume.updated_at = now
                await resume.save()

        return duplicated

    def _build_filter_query(
        self, user_id: PydanticObjectId, filter_params: Any
    ) -> dict[str, Any]:
        query: dict[str, Any] = {"user_id": user_id}
        for field in ("profile_id", "portfolio_id", "template_id", "resume_id"):
            val = getattr(filter_params, field, None)
            if val is not None:
                query[field] = val
        return query

    async def filter_cover_letters(
        self, user_id: PydanticObjectId, filter_params: Any
    ) -> list[CoverLetter]:
        if not await User.get(user_id):
            raise NotFoundException("User not found")

        query = self._build_filter_query(user_id, filter_params)
        sort_map = {
            "updated_desc": ("updated_at", SortDirection.DESCENDING),
            "updated_asc": ("updated_at", SortDirection.ASCENDING),
            "created_desc": ("created_at", SortDirection.DESCENDING),
            "created_asc": ("created_at", SortDirection.ASCENDING),
            "template_asc": ("template_id", SortDirection.ASCENDING),
            "template_desc": ("template_id", SortDirection.DESCENDING),
        }
        sort_by = getattr(filter_params, "sort_by", None) or "updated_desc"
        cursor = CoverLetter.find(query).sort(
            [sort_map.get(sort_by, ("updated_at", SortDirection.DESCENDING))]
        )
        skip = getattr(filter_params, "skip", None)
        if skip is not None:
            cursor = cursor.skip(skip)
        limit = getattr(filter_params, "limit", None)
        if limit is not None:
            cursor = cursor.limit(limit)
        return await cursor.to_list()

    async def count_cover_letters(
        self, user_id: PydanticObjectId, filter_params: Any
    ) -> int:
        if not await User.get(user_id):
            raise NotFoundException("User not found")
        query = self._build_filter_query(user_id, filter_params)
        return await CoverLetter.find(query).count()
