"""Typst service for document rendering and PDF compilation."""

from config.logging_config import get_logger
from core.exceptions.base import InternalServerException
from core.models.cover_letter import CoverLetter
from core.models.profile import Profile
from core.models.resume import Resume
from core.typst.renderer import (
    compile_document,
    list_cover_letter_templates,
    list_resume_templates,
    render_cover_letter_input,
    render_resume_input,
)

logger = get_logger(__name__)


class TypstService:
    """Service for rendering Typst templates and compiling PDFs."""

    def get_available_resume_templates(self) -> list[dict[str, str]]:
        """Get list of available resume templates."""
        return list_resume_templates()

    def get_available_cover_letter_templates(self) -> list[dict[str, str]]:
        """Get list of available cover letter templates."""
        return list_cover_letter_templates()

    async def generate_resume_typst(
        self,
        resume: Resume,
        profile: Profile,
        template_id: str | None = None,
        layout_density: str | None = None,
    ) -> str:
        """Render Typst for a resume."""
        try:
            if not resume.content or not isinstance(resume.content, dict):
                raise InternalServerException(
                    "Resume content is invalid or missing for Typst generation."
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

            final_density = (
                layout_density or getattr(resume, "layout_density", None) or "normal"
            )

            return render_resume_input(
                resume_content=resume.content,
                template_id=final_template_id,
                layout_density=final_density,
            )
        except InternalServerException:
            raise
        except Exception as e:
            logger.error(f"Error generating resume Typst: {e}")
            raise InternalServerException(f"Failed to generate Typst: {e}") from e

    async def generate_cover_letter_typst(
        self,
        cover_letter: CoverLetter,
        profile: Profile,
        resume: Resume,
        template_id: str | None = None,
    ) -> str:
        """Render Typst for a cover letter."""
        try:
            if not cover_letter.content or not isinstance(cover_letter.content, str):
                raise InternalServerException(
                    "Cover letter content is invalid or missing for Typst generation."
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
                "linkedin": getattr(pi, "linkedin", None) or "",
                "github": getattr(pi, "github", None) or "",
                "website": getattr(pi, "website", None) or "",
                "address": getattr(pi, "address", "") or "",
            }

            return render_cover_letter_input(
                personal_info=personal_info,
                company_name=getattr(resume, "company_name", "") or "",
                job_title=getattr(resume, "job_title", "") or "",
                content=cover_letter.content,
                template_id=final_template_id,
            )
        except InternalServerException:
            raise
        except Exception as e:
            logger.error(f"Error generating cover letter Typst: {e}")
            raise InternalServerException(f"Failed to generate Typst: {e}") from e

    async def compile_typst_to_pdf(self, document: str) -> bytes:
        try:
            return await compile_document(document)
        except (RuntimeError, TimeoutError) as exc:
            raise InternalServerException("Typst PDF compilation failed") from exc
