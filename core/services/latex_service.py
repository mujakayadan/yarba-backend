"""LaTeX service for document rendering and PDF compilation."""

import re

from config.logging_config import get_logger
from core.exceptions.base import InternalServerException, NotFoundException
from core.latex.renderer import (
    compile_tex,
    list_cover_letter_templates,
    list_resume_templates,
    render_cover_letter_tex,
    render_resume_tex,
)
from core.models.cover_letter import CoverLetter
from core.models.profile import Profile
from core.models.resume import Resume
from core.services.portfolio_service import PortfolioService

logger = get_logger(__name__)


class LatexService:
    """Service for rendering Jinja2 LaTeX templates and compiling PDFs."""

    def __init__(self, portfolio_service: PortfolioService):
        self.portfolio_service = portfolio_service
        self.logger = logger

    def get_available_resume_templates(self) -> list[dict[str, str]]:
        """Get list of available resume templates."""
        return list_resume_templates()

    def get_available_cover_letter_templates(self) -> list[dict[str, str]]:
        """Get list of available cover letter templates."""
        return list_cover_letter_templates()

    def _sanitize_for_path(
        self, input_string: str | None, default_name: str = "unknown"
    ) -> str:
        """Sanitize a string to be used as a safe path component."""
        if not input_string:
            return default_name
        s = re.sub(r"[_\-]+", "_", str(input_string).lower())
        s = re.sub(r"[\s./\\:*?\"<>|]+", "_", s)
        s = re.sub(r"[^\w_]", "", s).strip("_")[:50]
        return s or default_name

    async def generate_resume_latex(
        self,
        resume: Resume,
        profile: Profile,
        template_id: str | None = None,
    ) -> str:
        """Render LaTeX for a resume."""
        try:
            if not getattr(profile, "user_id", None):
                raise InternalServerException(
                    "Profile lacks user_id for portfolio lookup."
                )

            portfolio_summary: dict | None = None
            try:
                portfolio = await self.portfolio_service.get_portfolio_by_user_id(
                    profile.user_id
                )
                if portfolio and portfolio.career_summary:
                    portfolio_summary = portfolio.career_summary.model_dump()
            except NotFoundException:
                self.logger.warning(
                    f"Portfolio not found for user {profile.user_id}; proceeding without career summary."
                )
            except Exception as e:
                self.logger.error(
                    f"Error fetching portfolio for user {profile.user_id}: {e}"
                )

            if not resume.content or not isinstance(resume.content, dict):
                raise InternalServerException(
                    "Resume content is invalid or missing for LaTeX generation."
                )

            final_template_id = template_id or resume.template_id
            if (
                not final_template_id
                and profile.system_preferences
                and profile.system_preferences.templates
            ):
                final_template_id = profile.system_preferences.templates.get(
                    "default_resume_template_id"
                )

            return render_resume_tex(
                resume_content=resume.content,
                portfolio_career_summary=portfolio_summary,
                template_id=final_template_id,
            )
        except InternalServerException:
            raise
        except Exception as e:
            self.logger.error(f"Error generating resume LaTeX: {e}")
            raise InternalServerException(f"Failed to generate LaTeX: {e}") from e

    async def generate_cover_letter_latex(
        self,
        cover_letter: CoverLetter,
        profile: Profile,
        resume: Resume,
        template_id: str | None = None,
    ) -> str:
        """Render LaTeX for a cover letter."""
        try:
            if not cover_letter.content or not isinstance(cover_letter.content, str):
                raise InternalServerException(
                    "Cover letter content is invalid or missing for LaTeX generation."
                )

            final_template_id = template_id or cover_letter.template_id
            if (
                not final_template_id
                and profile.system_preferences
                and profile.system_preferences.templates
            ):
                final_template_id = profile.system_preferences.templates.get(
                    "default_cover_letter_template_id"
                )

            pi = getattr(profile, "personal_information", None)
            personal_info = {
                "name": getattr(pi, "full_name", "") or "",
                "phone": getattr(pi, "phone", "") or "",
                "email": getattr(pi, "email", "") or "",
                "linkedin": getattr(pi, "linkedin", None) or "#",
                "github": getattr(pi, "github", None) or "#",
                "website": getattr(pi, "website", None) or "#",
                "address": getattr(pi, "address", "") or "",
            }

            return render_cover_letter_tex(
                personal_info=personal_info,
                company_name=getattr(resume, "company_name", "") or "",
                job_title=getattr(resume, "job_title", "") or "",
                content=cover_letter.content,
                template_id=final_template_id,
            )
        except InternalServerException:
            raise
        except Exception as e:
            self.logger.error(f"Error generating cover letter LaTeX: {e}")
            raise InternalServerException(f"Failed to generate LaTeX: {e}") from e

    async def compile_latex_to_pdf(
        self,
        latex_content: str,
        is_cover_letter: bool = False,
        company_name: str | None = None,
        job_title: str | None = None,
    ) -> bytes:
        """Compile LaTeX source into PDF bytes."""
        try:
            doc_type = "cover_letter" if is_cover_letter else "resume"
            company_part = self._sanitize_for_path(company_name, default_name="")
            job_part = self._sanitize_for_path(job_title, default_name="")
            parts = [p for p in (company_part, job_part, doc_type) if p]
            return await compile_tex(latex_content, filename_stem="_".join(parts))
        except Exception as e:
            self.logger.error(f"Error compiling LaTeX to PDF: {e}")
            raise InternalServerException(f"Failed to compile LaTeX: {e}") from e
