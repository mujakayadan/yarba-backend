"""Service for resume content generation and PDF compilation."""

from datetime import UTC, datetime
from traceback import extract_tb
from typing import Any

from config.logging_config import get_logger
from core.database.record import RecordId
from core.models.portfolio import Portfolio
from core.models.profile import Profile
from core.models.resume import Resume
from core.schemas.resume_schemas import InvalidEvidence, ResumeOutputSchema
from core.services.job_service import JobService
from core.services.llm_service import LLMService
from core.services.portfolio_service import PortfolioService
from core.services.profile_service import ProfileService
from core.services.prompt_service import PromptService
from core.services.resume_editorial import EvidenceReferences, prepare_selection
from core.services.resume_page_fit import (
    PageFitResult,
    build_length_guidance,
    fit_resume_to_pages,
)
from core.services.resume_projects import rank_projects
from core.services.typst_service import TypstService
from core.utils.json_helper import convert_to_serializable

logger = get_logger(__name__)


class ClearanceRequiredException(Exception):
    """Raised when a job requires security clearance and user clearance checking is enabled."""

    def __init__(
        self,
        message: str = (
            "This job requires security clearance or US citizenship. "
            "Resume generation has been blocked based on your preferences."
        ),
    ):
        self.message = message
        super().__init__(self.message)


class ResumeGenerationService:
    """Generate tailored resume JSON via LLM and compile PDFs via TypstService."""

    def __init__(
        self,
        prompt_service: PromptService,
        profile_service: ProfileService,
        portfolio_service: PortfolioService,
        llm_service: LLMService,
        typst_service: TypstService,
        job_service: JobService,
    ):
        self.prompt_service = prompt_service
        self.profile_service = profile_service
        self.portfolio_service = portfolio_service
        self.llm_service = llm_service
        self.typst_service = typst_service
        self.job_service = job_service
        self.logger = logger

    async def configure_for_user(self, user_id: RecordId) -> None:
        await self.llm_service.configure_for_user(user_id)

    async def get_resume_data(
        self, resume_id: RecordId
    ) -> tuple[Resume, Profile, Portfolio]:
        """Fetch Resume, Profile, and Portfolio once for a generation run."""
        resume = await Resume.get(resume_id)
        if not resume:
            raise ValueError(f"Resume with ID {resume_id} not found")

        profile = await Profile.get(resume.profile_id)
        if not profile:
            raise ValueError(f"Profile with ID {resume.profile_id} not found")

        try:
            portfolio = await self.portfolio_service.get_portfolio_by_id(
                resume.portfolio_id
            )
        except Exception as exc:
            raise ValueError(
                f"Portfolio with ID {resume.portfolio_id} not found or could not be retrieved"
            ) from exc

        return resume, profile, portfolio

    def _check_clearance_requirements(
        self, job_description: str, profile: Profile
    ) -> None:
        user_setting: bool | None = None
        if profile.system_preferences and profile.system_preferences.features:
            user_setting = profile.system_preferences.features.get("check_clearance")
        try:
            requires_clearance = self.job_service.check_job_restrictions(
                job_description=job_description,
                user_has_clearance_check_enabled=user_setting,
            )
        except Exception as exc:
            self.logger.warning(f"Clearance check failed, failing open: {exc}")
            return
        if requires_clearance:
            raise ClearanceRequiredException()

    @staticmethod
    def _prepare_portfolio_data(
        profile: Profile, portfolio: Portfolio | None
    ) -> dict[str, Any]:
        result: dict[str, Any] = {}
        if profile.personal_information:
            result["personal_information"] = profile.personal_information.model_dump()
        if not portfolio:
            return result

        result["sections"] = [
            section.model_dump(mode="json")
            for section in portfolio.sections
            if section.enabled
        ]
        return result

    async def generate_typst(self, resume: Resume, profile: Profile) -> str:
        """Generate Typst for a resume, generating content first if missing."""
        if not resume.content:
            if not resume.id:
                raise ValueError("Resume object missing ID and content is empty.")
            await self.generate_resume_textual_content(resume.id)
            reloaded = await Resume.get(resume.id)
            if not reloaded:
                raise ValueError(
                    f"Failed to fetch updated resume {resume.id} after content generation."
                )
            resume = reloaded

        try:
            return await self.typst_service.generate_resume_typst(
                resume=resume, profile=profile
            )
        except Exception as exc:
            raise ValueError(f"Failed to generate Typst: {exc}") from exc

    async def compile_pdf(self, resume: Resume, profile: Profile) -> bytes:
        """Compile resume content into PDF bytes."""
        try:
            resume_document = await self.generate_typst(resume, profile)
            pdf_bytes = await self.typst_service.compile_typst_to_pdf(resume_document)
            if not pdf_bytes:
                raise ValueError("PDF compilation failed - empty result")
            return pdf_bytes
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Failed to compile PDF: {exc}") from exc

    async def generate_resume_textual_content(
        self, resume_id: RecordId
    ) -> dict[str, Any]:
        """Generate tailored structured resume content and save it on the Resume."""
        resume, profile, portfolio = await self.get_resume_data(resume_id)
        return await self.tailor(resume, profile, portfolio, persist=True)

    async def tailor(
        self, resume: Resume, profile: Profile, portfolio: Portfolio, *, persist: bool
    ) -> dict[str, Any]:
        resume_id = resume.id
        if not resume.job_description:
            raise ValueError("Job description is required for resume generation")

        self._check_clearance_requirements(resume.job_description, profile)

        user_llm = await self.llm_service.configure_for_user(resume.user_id)
        if isinstance(user_llm, dict):
            resume.llm_settings.model_name = user_llm.get(
                "model", self.llm_service.model
            )
            resume.llm_settings.temperature = user_llm.get(
                "temperature", self.llm_service.temperature
            )
        else:
            resume.llm_settings.model_name = self.llm_service.model
            resume.llm_settings.temperature = self.llm_service.temperature
        resume.llm_settings.max_tokens = self.llm_service.max_tokens

        try:
            self.prompt_service.set_user_id(resume.user_id)
            system_prompt = await self.prompt_service.get_system_prompt()
            base_variables = await self.prompt_service._get_prompt_variables()
            portfolio_data = convert_to_serializable(
                self._prepare_portfolio_data(profile, portfolio)
            )
            ranking = await rank_projects(
                resume,
                portfolio_data,
                profile.prompt_preferences,
                self.llm_service,
                resume.target_pages,
            )
            portfolio_data = ranking.portfolio
            references = EvidenceReferences(portfolio_data)
            resume_prompt_text = await self.prompt_service.format_prompt(
                "resume",
                {
                    **base_variables,
                    "job_description": resume.job_description,
                    "portfolio_data": references.encode(portfolio_data),
                    "length_guidance": build_length_guidance(resume.target_pages),
                },
            )
            if not resume_prompt_text:
                raise ValueError("Could not format the resume prompt.")

            for attempt in range(2):
                parsed_output, _ = await self.llm_service.get_structured_completion(
                    prompt=resume_prompt_text,
                    schema_model=ResumeOutputSchema,
                    system_prompt=system_prompt,
                    user_id=str(resume.user_id),
                    tags=["operation:generate_resume", f"resume_id:{resume_id}"],
                    fallback_to_text=False,
                )
                if not isinstance(parsed_output, ResumeOutputSchema):
                    raise ValueError("LLM output schema mismatch.")

                match_analysis = (
                    parsed_output.match_analysis
                    if resume.job_description and resume.job_description.strip()
                    else None
                )
                try:
                    generated_dict = await prepare_selection(
                        references.decode(parsed_output),
                        portfolio_data,
                        resume.job_description,
                        resume.target_pages,
                        profile.prompt_preferences,
                        resume.template_id,
                        previous=resume.content
                        if isinstance(resume.content, dict)
                        else None,
                    )
                    break
                except InvalidEvidence:
                    if attempt:
                        raise
                    resume_prompt_text += (
                        "\nYour selection failed evidence validation. Return a complete corrected selection. "
                        "Copy selected IDs exactly, at most once, from its parent in the supplied portfolio. "
                        "Omit uncertain references. Only include a summary in the summary field."
                    )
            resume.layout_density = "normal"
            if not resume.content or not isinstance(resume.content, dict):
                resume.content = {}
            resume.content.pop("spacious", None)
            resume.content.pop("compression", None)
            resume.content.pop("relaxed_page", None)
            resume.content.update(generated_dict)
            ranking.apply(resume.content)
            resume.match_analysis = match_analysis
            resume.updated_at = datetime.now(UTC)

            if not persist:
                return resume.content
            # Update only generated fields so usage stats persisted by LLMService._track_usage are preserved.
            await resume.set(
                {
                    "content": resume.content,
                    "layout_density": resume.layout_density,
                    "match_analysis": (
                        match_analysis.model_dump(mode="json")
                        if match_analysis is not None
                        else None
                    ),
                    "llm_settings": resume.llm_settings,
                    "updated_at": resume.updated_at,
                }
            )
            return resume.content
        except ClearanceRequiredException, InvalidEvidence:
            raise
        except Exception as exc:
            frame = extract_tb(exc.__traceback__)[-1]
            self.logger.error(
                "Error generating content for %s: %s in %s line %d",
                resume_id,
                type(exc).__name__,
                frame.name,
                frame.lineno,
            )
            raise ValueError(f"Failed to generate resume content: {exc}") from exc

    async def fit_resume_pages(
        self,
        resume_id: RecordId,
        target_pages: int,
    ) -> tuple[bytes, PageFitResult]:
        """Compile, measure, and iteratively adjust a resume to fit target_pages."""
        resume, profile, portfolio = await self.get_resume_data(resume_id)
        portfolio_data = self._prepare_portfolio_data(profile, portfolio)
        return await fit_resume_to_pages(
            resume=resume,
            profile=profile,
            target_pages=target_pages,
            typst_service=self.typst_service,
            llm_service=self.llm_service,
            prompt_service=self.prompt_service,
            portfolio_data=portfolio_data,
        )
