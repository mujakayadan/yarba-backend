"""Service for resume content generation and PDF compilation."""

from datetime import UTC, datetime
from typing import Any

from beanie import PydanticObjectId
from pydantic import BaseModel

from config.logging_config import get_logger
from core.models.portfolio import Portfolio
from core.models.profile import Profile
from core.models.resume import Resume
from core.schemas.resume_schemas import ResumeOutputSchema
from core.services.job_service import JobService
from core.services.latex_service import LatexService
from core.services.llm_service import LLMService
from core.services.portfolio_service import PortfolioService
from core.services.profile_service import ProfileService
from core.services.prompt_service import PromptService
from core.utils.json_helper import convert_to_serializable

logger = get_logger(__name__)

_PORTFOLIO_SECTIONS = (
    "career_summary",
    "skills",
    "work_experience",
    "education",
    "projects",
    "awards",
    "publications",
    "certifications",
    "custom_sections",
)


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


def _dump_section(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump()
    if isinstance(value, list) and value and isinstance(value[0], BaseModel):
        return [item.model_dump() for item in value]
    return value


class ResumeGenerationService:
    """Generate tailored resume JSON via LLM and compile PDFs via LatexService."""

    def __init__(
        self,
        prompt_service: PromptService,
        profile_service: ProfileService,
        portfolio_service: PortfolioService,
        llm_service: LLMService,
        latex_service: LatexService,
        job_service: JobService,
    ):
        self.prompt_service = prompt_service
        self.profile_service = profile_service
        self.portfolio_service = portfolio_service
        self.llm_service = llm_service
        self.latex_service = latex_service
        self.job_service = job_service
        self.logger = logger

    async def configure_for_user(self, user_id: PydanticObjectId) -> None:
        await self.llm_service.configure_for_user(user_id)

    async def get_resume_data(
        self, resume_id: PydanticObjectId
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

        for field in _PORTFOLIO_SECTIONS:
            data = getattr(portfolio, field, None)
            if data:
                result[field] = _dump_section(data)

        if (
            portfolio.custom_sections
            and portfolio.custom_sections.enabled
            and "custom_sections" not in result
        ):
            enabled_data = {
                name: _dump_section(getattr(portfolio, name))
                for name in portfolio.custom_sections.enabled
                if getattr(portfolio, name, None)
            }
            if enabled_data:
                result["custom_sections"] = enabled_data
        return result

    async def generate_latex(self, resume: Resume, profile: Profile) -> str:
        """Generate LaTeX for a resume, generating content first if missing."""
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
            return await self.latex_service.generate_resume_latex(
                resume=resume, profile=profile
            )
        except Exception as exc:
            raise ValueError(f"Failed to generate LaTeX: {exc}") from exc

    async def compile_pdf(self, resume: Resume, profile: Profile) -> bytes:
        """Compile resume content into PDF bytes."""
        try:
            resume_latex = await self.generate_latex(resume, profile)
            pdf_bytes = await self.latex_service.compile_latex_to_pdf(
                resume_latex,
                is_cover_letter=False,
                company_name=resume.company_name,
                job_title=resume.job_title,
            )
            if not pdf_bytes:
                raise ValueError("PDF compilation failed - empty result")
            return pdf_bytes
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Failed to compile PDF: {exc}") from exc

    async def generate_resume_textual_content(
        self, resume_id: PydanticObjectId
    ) -> dict[str, Any]:
        """Generate tailored structured resume content and save it on the Resume."""
        resume, profile, portfolio = await self.get_resume_data(resume_id)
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
            resume_prompt_text = await self.prompt_service.format_prompt(
                "resume",
                {
                    **base_variables,
                    "job_description": resume.job_description,
                    "portfolio_data": portfolio_data,
                },
            )
            if not resume_prompt_text:
                raise ValueError("Could not format the resume prompt.")

            parsed_output, _ = await self.llm_service.get_structured_completion(
                prompt=resume_prompt_text,
                schema_model=ResumeOutputSchema,
                system_prompt=system_prompt,
                user_id=str(resume.user_id),
                tags=["operation:generate_resume", f"resume_id:{resume_id}"],
                fallback_to_text=False,
                cache_system_prompt=True,
            )
            if not isinstance(parsed_output, ResumeOutputSchema):
                raise ValueError("LLM output schema mismatch.")

            match_analysis = (
                parsed_output.match_analysis
                if resume.job_description and resume.job_description.strip()
                else None
            )
            generated_dict = parsed_output.model_dump(
                mode="json", exclude={"match_analysis"}
            )
            if not resume.content or not isinstance(resume.content, dict):
                resume.content = {}
            resume.content.update(generated_dict)
            resume.match_analysis = match_analysis
            resume.updated_at = datetime.now(UTC)

            # Use partial $set update so usage stats persisted by LLMService._track_usage are preserved.
            await resume.set(
                {
                    "content": resume.content,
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
        except ClearanceRequiredException:
            raise
        except Exception as exc:
            self.logger.error(
                f"Error in generate_resume_textual_content for {resume_id}: {exc}"
            )
            raise ValueError(f"Failed to generate resume content: {exc}") from exc
