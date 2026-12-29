"""Job application logging and prepare orchestration."""

from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from beanie import PydanticObjectId, SortDirection

from config.logging_config import get_logger
from core.exceptions.base import NotFoundException
from core.models.cover_letter import CoverLetter
from core.models.job_application import APPLICATION_STATUSES, JobApplication
from core.models.portfolio import Portfolio
from core.models.profile import Profile
from core.models.resume import Resume
from core.schemas.application_schemas import ApplicationProfile
from core.services.application_profile_service import ApplicationProfileService
from core.services.cover_letter_generation_service import CoverLetterGenerationService
from core.services.cover_letter_service import CoverLetterService
from core.services.job_service import JobService
from core.services.resume_generation_service import ResumeGenerationService
from core.services.resume_service import ResumeService
from core.services.resume_with_pdf_orchestrator import create_resume_with_pdf
from core.utils.object_id import require_object_id

logger = get_logger(__name__)


def detect_platform(job_url: str | None) -> str | None:
    if not job_url:
        return None
    domain = urlparse(job_url).netloc.lower()
    if domain.startswith("www."):
        domain = domain[4:]
    return domain or None


class JobApplicationService:
    """CRUD and prepare flow for job application records."""

    def __init__(
        self,
        application_profile_service: ApplicationProfileService,
        resume_service: ResumeService,
        resume_generation_service: ResumeGenerationService,
        job_service: JobService,
        cover_letter_service: CoverLetterService | None = None,
        cover_letter_generation_service: CoverLetterGenerationService | None = None,
    ) -> None:
        self.application_profile_service = application_profile_service
        self.resume_service = resume_service
        self.resume_generation_service = resume_generation_service
        self.job_service = job_service
        self.cover_letter_service = cover_letter_service
        self.cover_letter_generation_service = cover_letter_generation_service
        self.logger = get_logger(self.__class__.__name__)

    async def _verify_owned_attachments(
        self,
        user_id: PydanticObjectId,
        resume_id: PydanticObjectId | None = None,
        cover_letter_id: PydanticObjectId | None = None,
    ) -> None:
        if resume_id is not None:
            resume = await Resume.get(resume_id)
            if not resume or resume.user_id != user_id:
                raise NotFoundException(f"Resume {resume_id} not found")
        if cover_letter_id is not None:
            cover_letter = await CoverLetter.get(cover_letter_id)
            if not cover_letter or cover_letter.user_id != user_id:
                raise NotFoundException(f"Cover letter {cover_letter_id} not found")

    async def create(
        self,
        *,
        user_id: PydanticObjectId,
        job_url: str | None = None,
        company_name: str | None = None,
        job_title: str | None = None,
        resume_id: PydanticObjectId | None = None,
        cover_letter_id: PydanticObjectId | None = None,
        status: str = "draft",
        notes: str | None = None,
        metadata: dict | None = None,
    ) -> JobApplication:
        if status not in APPLICATION_STATUSES:
            raise ValueError(f"Invalid status: {status}")
        await self._verify_owned_attachments(user_id, resume_id, cover_letter_id)
        merged_metadata = dict(metadata or {})
        if notes is not None:
            merged_metadata["notes"] = notes
        submitted_at = datetime.now(UTC) if status in {"submitted", "applied"} else None
        record = JobApplication(
            user_id=user_id,
            job_url=job_url,
            company_name=company_name,
            job_title=job_title,
            platform=detect_platform(job_url),
            resume_id=resume_id,
            cover_letter_id=cover_letter_id,
            status=status,
            submitted_at=submitted_at,
            metadata=merged_metadata,
        )
        await record.insert()
        return record

    async def get(
        self, application_id: PydanticObjectId, user_id: PydanticObjectId
    ) -> JobApplication:
        record = await JobApplication.get(application_id)
        if not record or record.user_id != user_id:
            raise NotFoundException(f"Application {application_id} not found")
        return record

    async def list_applications(
        self,
        user_id: PydanticObjectId,
        *,
        status: str | None = None,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[list[JobApplication], int]:
        query: dict = {"user_id": user_id}
        if status:
            query["status"] = status
        cursor = JobApplication.find(query).sort(
            [("created_at", SortDirection.DESCENDING)]
        )
        total = await JobApplication.find(query).count()
        items = await cursor.skip(skip).limit(limit).to_list()
        return items, total

    async def update(
        self,
        application_id: PydanticObjectId,
        user_id: PydanticObjectId,
        *,
        updates: dict[str, Any],
    ) -> JobApplication:
        record = await self.get(application_id, user_id)

        if "status" in updates:
            new_status = updates["status"]
            if new_status not in APPLICATION_STATUSES:
                raise ValueError(f"Invalid status: {new_status}")
            record.status = new_status
            if new_status == "submitted" or (
                new_status == "applied" and record.submitted_at is None
            ):
                record.submitted_at = datetime.now(UTC)

        await self._verify_owned_attachments(
            user_id,
            updates.get("resume_id"),
            updates.get("cover_letter_id"),
        )

        for field in (
            "company_name",
            "job_title",
            "resume_id",
            "cover_letter_id",
            "error_message",
        ):
            if field in updates:
                setattr(record, field, updates[field])

        if "job_url" in updates:
            record.job_url = updates["job_url"]
            record.platform = detect_platform(updates["job_url"])

        if "metadata" in updates and updates["metadata"] is not None:
            record.metadata = {**record.metadata, **updates["metadata"]}

        if "notes" in updates:
            if updates["notes"] is None:
                record.metadata = {
                    k: v for k, v in record.metadata.items() if k != "notes"
                }
            else:
                record.metadata = {**record.metadata, "notes": updates["notes"]}

        record.updated_at = datetime.now(UTC)
        await record.save()
        return record

    async def update_status(
        self,
        application_id: PydanticObjectId,
        user_id: PydanticObjectId,
        *,
        status: str,
        error_message: str | None = None,
        metadata: dict | None = None,
    ) -> JobApplication:
        updates: dict[str, Any] = {"status": status, "error_message": error_message}
        if metadata is not None:
            updates["metadata"] = metadata
        return await self.update(application_id, user_id, updates=updates)

    async def prepare(
        self,
        *,
        user_id: PydanticObjectId,
        job_url: str | None,
        job_description: str | None,
        compile_pdf: bool = True,
        generate_cover_letter: bool = False,
        scopes: set[str] | None = None,
    ) -> tuple[JobApplication, ApplicationProfile, Resume]:
        if not job_url and not job_description:
            raise ValueError("job_url or job_description is required")

        profile = await Profile.find_one(Profile.user_id == user_id)
        if not profile:
            raise NotFoundException("Profile not found")
        portfolio = await Portfolio.find_one(Portfolio.user_id == user_id)
        if not portfolio:
            raise NotFoundException("Portfolio not found")

        description = job_description or ""
        if job_url and not description:
            job_details = await self.job_service.extract_job_details_from_url(job_url)
            if job_details and job_details.description:
                description = job_details.description

        if not description.strip():
            raise NotFoundException("Could not resolve job description")

        resume, _pdf_bytes = await create_resume_with_pdf(
            user_id=user_id,
            profile_id=require_object_id(profile.id),
            portfolio_id=require_object_id(portfolio.id),
            job_description=description,
            job_description_url=job_url,
            profile=profile,
            resume_service=self.resume_service,
            resume_generation_service=self.resume_generation_service,
            compile_pdf=compile_pdf,
        )

        cover_letter_id = None
        if (
            generate_cover_letter
            and self.cover_letter_service
            and self.cover_letter_generation_service
        ):
            cover_letter = await self.cover_letter_service.create_cover_letter(
                user_id=user_id,
                resume_id=require_object_id(resume.id),
                profile_id=resume.profile_id,
                portfolio_id=resume.portfolio_id,
            )
            await self.cover_letter_generation_service.generate_cover_letter_content(
                cover_letter_id=require_object_id(cover_letter.id)
            )
            cover_letter_id = require_object_id(cover_letter.id)

        application = await self.create(
            user_id=user_id,
            job_url=job_url,
            company_name=resume.company_name,
            job_title=resume.job_title,
            resume_id=require_object_id(resume.id),
            cover_letter_id=cover_letter_id,
            status="preview_ready",
        )

        app_profile = await self.application_profile_service.build(
            user_id=user_id,
            resume_id=require_object_id(resume.id),
            cover_letter_id=cover_letter_id,
            job_url=job_url,
            scopes=scopes,
        )
        return application, app_profile, resume
