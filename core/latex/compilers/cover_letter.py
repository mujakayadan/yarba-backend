"""Cover letter compiler implementation."""

import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from ...models.cover_letter import CoverLetter
from ..base import LatexCompiler
from ..template_registry import get_cover_letter_template
from ..utils.safety import sanitize_latex


class CoverLetterCompiler(LatexCompiler):
    """Cover letter compiler for generating PDF cover letters.

    This class handles the compilation of cover letter data into LaTeX format
    and then into PDF. It uses templates and placeholder substitution to
    generate the final document.
    """

    def __init__(self):
        """Initialize the cover letter compiler."""
        super().__init__()

    async def generate_tex_content(
        self, _cover_letter: CoverLetter, template: dict[str, Any]
    ) -> str:
        """Generate LaTeX content for a cover letter.

        Args:
            _cover_letter: Cover letter data (reserved; content comes from template)
            template: LaTeX template data containing personal_info, company_name, job_title, and cover_letter_content

        Returns:
            str: Generated LaTeX content
        """
        try:
            # Get personal information from template
            personal_info = template.get("personal_info", {})
            name = sanitize_latex(personal_info.get("name", ""))
            phone = sanitize_latex(personal_info.get("phone", ""))
            email = sanitize_latex(personal_info.get("email", ""))
            linkedin = sanitize_latex(personal_info.get("linkedin", "#"))
            github = sanitize_latex(personal_info.get("github", "#"))
            website = sanitize_latex(personal_info.get("website", "#"))
            address = sanitize_latex(personal_info.get("address", ""))

            # Get job information from template
            company_name = sanitize_latex(template.get("company_name", ""))
            job_title = sanitize_latex(template.get("job_title", ""))

            # Get cover letter content from template and process it
            cover_letter_content_raw = template.get("cover_letter_content", "")
            processed_content = self._process_cover_letter_content(
                cover_letter_content_raw
            )

            # Handle either string or dictionary return value
            if isinstance(processed_content, dict):
                cover_letter_content = processed_content.get("content", "")
                closing = processed_content.get("closing", "Sincerely,")
            else:
                cover_letter_content = processed_content
                closing = "Sincerely,"

            # Get signature information (only allow safe relative filenames)
            signature_path = template.get("signature_path")
            if signature_path:
                safe_name = re.sub(
                    r"[^A-Za-z0-9._-]", "", Path(str(signature_path)).name
                )
                signature_path = safe_name or None

            # Get the template preamble or use default
            if template and "header" in template and "preamble" in template["header"]:
                preamble = template["header"]["preamble"]
            else:
                preamble = get_cover_letter_template()["preamble"]

            # Ensure graphicx package is included with proper options for external images
            if signature_path and "\\usepackage{graphicx}" in preamble:
                # Replace standard graphicx include with one that has proper options
                preamble = preamble.replace(
                    "\\usepackage{graphicx}", "\\usepackage[dvips,pdftex]{graphicx}"
                )

            # Generate the closing for the letter (including signature, name, and date)
            if signature_path:
                # Use quoted path for better handling of special characters
                closing_part = f"""
\\vspace{{0.5cm}}
{closing}

\\vspace{{0.3cm}}
\\includegraphics[width=1in]{{{signature_path}}}

\\textbf{{{name}}}

\\today
\\end{{letter}}
\\end{{document}}"""
            else:
                closing_part = f"""
\\vspace{{0.5cm}}
{closing}

\\vspace{{0.5cm}}
\\textbf{{{name}}}

\\today
\\end{{letter}}
\\end{{document}}"""

            # Replace placeholders in the cover letter
            latex_content: str = (
                preamble
                + """
\\begin{document}
\\begin{letter}{{{COMPANY_NAME}} \\\\ {{JOB_TITLE}}}

\\personalInformation{{{NAME}}}{{{PHONE}}}{{{EMAIL}}}{{{LINKEDIN}}}{{{GITHUB}}}{{{WEBSITE}}}{{{ADDRESS}}}

\\vspace{0.3cm}
\\justifying  % Enable justification for the letter content

{{COVER_LETTER_CONTENT}}

"""
                + closing_part
            )
            latex_content = (
                latex_content.replace("{{NAME}}", name)
                .replace("{{PHONE}}", phone)
                .replace("{{EMAIL}}", email)
                .replace("{{LINKEDIN}}", linkedin)
                .replace("{{GITHUB}}", github)
                .replace("{{WEBSITE}}", website)
                .replace("{{ADDRESS}}", address)
                .replace("{{COMPANY_NAME}}", company_name)
                .replace("{{JOB_TITLE}}", job_title)
                .replace("{{COVER_LETTER_CONTENT}}", cover_letter_content)
            )
            return latex_content

        except Exception as e:
            self.logger.error(f"Error generating LaTeX content: {e}")
            raise

    def _process_cover_letter_content(self, content: str) -> dict[str, str]:
        """Process cover letter content (expected to be plain text now).

        Args:
            content: Cover letter content (greeting + body paragraphs)

        Returns:
            dict: Dictionary containing sanitized content and a standard closing
        """
        try:
            sanitized_text = sanitize_latex(content or "")
            return {"content": sanitized_text, "closing": "Sincerely,"}
        except Exception as e:
            self.logger.error(f"Error processing cover letter content: {e}")
            # Return sanitized original content and default closing on error
            return {"content": sanitize_latex(content or ""), "closing": "Sincerely,"}

    async def generate_pdf(
        self, cover_letter: CoverLetter, template: dict[str, Any]
    ) -> bytes | None:
        """Generate a PDF file from a cover letter.

        Args:
            cover_letter: Cover letter data
            template: LaTeX template data

        Returns:
            Optional[bytes]: PDF content if successful, None otherwise
        """
        try:
            work_template = dict(template)
            signature_path = work_template.get("signature_path")
            work_template["signature_path"] = None

            with tempfile.TemporaryDirectory(prefix="yarba_cl_") as tmpdir:
                build_dir = Path(tmpdir)
                tex_path = build_dir / "cover_letter.tex"

                if signature_path:
                    try:
                        src_path = Path(str(signature_path)).resolve()
                        if src_path.is_file():
                            signature_filename = "signature.png"
                            dest_path = build_dir / signature_filename
                            self.logger.info(
                                f"Copying signature from {src_path} to {dest_path}"
                            )
                            shutil.copy2(src_path, dest_path)
                            work_template["signature_path"] = signature_filename
                        else:
                            self.logger.warning(
                                f"Signature file not found: {signature_path}"
                            )
                    except Exception as e:
                        self.logger.error(f"Error copying signature file: {e}")

                latex_content = await self.generate_tex_content(
                    cover_letter, work_template
                )
                return await self.compile_pdf(tex_path, latex_content)

        except Exception as e:
            self.logger.error(f"Error generating PDF: {e}")
            return None
