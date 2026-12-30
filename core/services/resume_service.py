"""Resume service for resume management and generation."""

import copy
from datetime import UTC, datetime
from typing import Any

from config.logging_config import get_logger
from core.database.record import RecordId
from core.schemas.resume_schemas import ResumeFilter as ApiResumeFilter
from core.schemas.resume_schemas import ResumeSelectionItem, SortOptions

from ..exceptions.base import NotFoundException
from ..models.resume import LLMUsageStats, Resume
from ..models.user import User
from ..services.job_service import JobService
from ..utils.resume_title import build_copy_title, generate_resume_title

logger = get_logger(__name__)


class ResumeService:
    """Service for resume operations."""

    MUTABLE_RESUME_FIELDS: frozenset[str] = frozenset(
        {
            "title",
            "company_name",
            "job_title",
            "job_description",
            "job_description_url",
            "template_id",
            "target_pages",
            "layout_density",
            "content",
        }
    )

    def __init__(self, job_service: JobService | None = None) -> None:
        self.job_service = job_service
        self.logger = get_logger(self.__class__.__name__)

    def _parse_sort_option(self, sort_by: str | None) -> tuple[str, int]:
        if not sort_by or not isinstance(sort_by, str):
            return "updated_at", -1
        parts = sort_by.lower().split("_")
        if len(parts) != 2:
            raise ValueError(f"Invalid sort_by format: {sort_by}")
        field_part, direction_part = parts
        field_mapping = {
            "updated": "updated_at",
            "created": "created_at",
            "title": "title",
        }
        if field_part not in field_mapping:
            raise ValueError(f"Invalid sort field: {field_part} in {sort_by}")
        if direction_part not in {"asc", "desc"}:
            raise ValueError(f"Invalid sort direction: {direction_part} in {sort_by}")
        return field_mapping[field_part], 1 if direction_part == "asc" else -1

    async def get_resume_by_id(self, resume_id: RecordId, user_id: RecordId) -> Resume:
        resume = await Resume.get(resume_id)
        if not resume or resume.user_id != user_id:
            raise NotFoundException("Resume not found")
        return resume

    async def get_resumes_by_user(self, user_id: RecordId) -> list[Resume]:
        return await Resume.find(Resume.table.c.user_id == user_id).to_list()

    async def get_latest_resume(self, user_id: RecordId) -> Resume | None:
        resumes = (
            await Resume.find(Resume.table.c.user_id == user_id)
            .sort([("created_at", -1)])
            .limit(1)
            .to_list()
        )
        return resumes[0] if resumes else None

    async def create_resume(
        self,
        user_id: RecordId,
        profile_id: RecordId | None = None,
        portfolio_id: RecordId | None = None,
        company_name: str | None = None,
        job_title: str | None = None,
        job_description: str | None = None,
        job_description_url: str | None = None,
        template_id: str | None = None,
        target_pages: int | None = None,
        draft_id: RecordId | None = None,
    ) -> Resume:
        user = await User.get(user_id)
        if not user:
            raise NotFoundException("User not found")

        if job_description and self.job_service and (not company_name or not job_title):
            try:
                job_info = await self.job_service.extract_job_info(job_description)
                if not company_name and job_info.get("company_name"):
                    company_name = job_info["company_name"]
                if not job_title and job_info.get("job_title"):
                    job_title = job_info["job_title"]
            except Exception as e:
                self.logger.error("Error extracting job info: %s", e)

        title = generate_resume_title(company_name or "", job_title or "")
        resume = Resume(
            user_id=user_id,
            profile_id=profile_id,
            portfolio_id=portfolio_id,
            title=title,
            version=1,
            template_id=template_id or "default",
            target_pages=target_pages,
            layout_density="normal",
            company_name=company_name or "",
            job_title=job_title or "",
            job_description=job_description or "",
            job_description_url=job_description_url,
            content={},
        )
        if draft_id is not None:
            resume.id = draft_id
            return resume
        await resume.insert()
        self.logger.info("Resume created: %s for user %s", resume.id, user_id)
        return resume

    async def update_resume(
        self, resume_id: RecordId, user_id: RecordId, update_data: dict
    ) -> Resume:
        resume = await self.get_resume_by_id(resume_id, user_id)
        updated_fields = False
        invalidate_pdf = False
        for key, value in update_data.items():
            if key not in self.MUTABLE_RESUME_FIELDS:
                self.logger.warning(
                    "Rejected non-mutable field '%s' on resume %s", key, resume_id
                )
                continue
            if key in {"title", "company_name", "job_title"} and value is None:
                continue
            if getattr(resume, key) != value:
                setattr(resume, key, value)
                updated_fields = True
                if key in {"template_id", "content"}:
                    invalidate_pdf = True
        if updated_fields:
            if invalidate_pdf:
                resume.version += 1
                resume.resume_pdf_key = None
            resume.updated_at = datetime.now(UTC)
            await resume.save()
        return resume

    async def set_resume_pdf_key(
        self,
        resume_id: RecordId,
        user_id: RecordId,
        pdf_key: str | None,
    ) -> Resume:
        resume = await self.get_resume_by_id(resume_id, user_id)
        if resume.resume_pdf_key != pdf_key:
            resume.resume_pdf_key = pdf_key
            resume.updated_at = datetime.now(UTC)
            await resume.save()
        return resume

    async def delete_resume(self, resume_id: RecordId, user_id: RecordId) -> bool:
        resume = await self.get_resume_by_id(resume_id, user_id)
        await resume.delete()
        return True

    async def duplicate_resume(self, resume_id: RecordId, user_id: RecordId) -> Resume:
        """Clone an owned resume without copying its stored PDF key."""
        source = await self.get_resume_by_id(resume_id, user_id)
        now = datetime.now(UTC)
        duplicated = Resume(
            user_id=source.user_id,
            profile_id=source.profile_id,
            portfolio_id=source.portfolio_id,
            title=build_copy_title(source.title, fallback="My Resume"),
            version=source.version,
            template_id=source.template_id,
            company_name=source.company_name,
            job_title=source.job_title,
            job_description=source.job_description,
            job_description_url=source.job_description_url,
            content=copy.deepcopy(source.content),
            match_analysis=(
                source.match_analysis.model_copy(deep=True)
                if source.match_analysis is not None
                else None
            ),
            resume_pdf_key=None,
            cover_letter_ids=[],
            llm_settings=source.llm_settings.model_copy(deep=True),
            llm_usage=LLMUsageStats(),
            created_at=now,
            updated_at=now,
        )
        await duplicated.insert()
        return duplicated

    def _build_filter_query(
        self, user_id: RecordId, filter_params: ApiResumeFilter
    ) -> dict[str, Any]:
        query: dict[str, Any] = {"user_id": user_id}
        if filter_params.title:
            query["title"] = filter_params.title
        if filter_params.template_id:
            query["template_id"] = filter_params.template_id
        if filter_params.is_cover_letter:
            query["id"] = None
        return query

    def _filtered(self, user_id: RecordId, params: ApiResumeFilter):
        query = Resume.find(self._build_filter_query(user_id, params))
        if params.search_term:
            from sqlalchemy import case, or_

            c = Resume.table.c
            matches = [
                col.icontains(params.search_term, autoescape=True)
                for col in (c.company_name, c.job_title, c.job_description, c.title)
            ]
            query.statement = query.statement.where(or_(*matches)).order_by(
                case(*[(expr, i) for i, expr in enumerate(matches)], else_=4)
            )
        return query

    async def filter_resumes(
        self, user_id: RecordId, filter_params: ApiResumeFilter
    ) -> list[Resume]:
        sort = self._parse_sort_option(filter_params.sort_by)
        return (
            await self._filtered(user_id, filter_params)
            .sort(sort)
            .skip(filter_params.skip)
            .limit(filter_params.limit)
            .to_list()
        )

    async def count_resumes(
        self, user_id: RecordId, filter_params: ApiResumeFilter
    ) -> int:
        return await self._filtered(user_id, filter_params).count()

    async def list_resumes_for_selection(
        self, user_id: RecordId, sort_by: str = SortOptions.UPDATED_DESC
    ) -> list[ResumeSelectionItem]:
        sort_map = {
            SortOptions.UPDATED_DESC: ("updated_at", -1),
            SortOptions.UPDATED_ASC: ("updated_at", 1),
            SortOptions.CREATED_DESC: ("created_at", -1),
            SortOptions.CREATED_ASC: ("created_at", 1),
            SortOptions.TITLE_ASC: ("title", 1),
            SortOptions.TITLE_DESC: ("title", -1),
        }
        sort_criteria = [sort_map.get(sort_by, ("updated_at", -1))]
        resumes_data = (
            await Resume.find(Resume.table.c.user_id == user_id)
            .sort(*sort_criteria)
            .to_list()
        )
        return [
            ResumeSelectionItem(
                id=proj.id,
                resume_name=proj.title or "Untitled Resume",
            )
            for proj in resumes_data
        ]
