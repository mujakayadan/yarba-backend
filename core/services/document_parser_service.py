"""Service for parsing documents (PDF, DOCX) into dynamic Portfolio sections."""

import io
import re
from pathlib import Path
from typing import Any

from docx import Document as DocxDocument
from fastapi import UploadFile
from pdfminer.high_level import extract_text as extract_text_from_pdf
from pydantic import HttpUrl, TypeAdapter, ValidationError

from config.logging_config import get_logger
from core.models.portfolio import (
    PortfolioSection,
    SectionEntry,
    TagGroup,
    normalize_sections,
)
from core.schemas.portfolio_llm_schemas import (
    PersonalInfoLLMSchema,
    PortfolioLLMSchema,
    PortfolioSectionLLMSchema,
    SkillGroupsLLMSchema,
    TranscriptLLMSchema,
)
from core.services.llm_service import LLMService
from prompts.portfolio_parser_prompts import (
    GenerateSkillsFromPortfolioPrompt,
    MapDocumentToPortfolioPrompt,
    MapTranscriptToEducationPrompt,
)

logger = get_logger(__name__)

PDF_CONTENT_TYPE = "application/pdf"
DOCX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
EXTENSION_CONTENT_TYPES: dict[str, str] = {
    ".pdf": PDF_CONTENT_TYPE,
    ".docx": DOCX_CONTENT_TYPE,
}
_HTTP_URL_ADAPTER = TypeAdapter(HttpUrl)


def resolve_document_content_type(
    content_type: str | None,
    filename: str | None = None,
) -> str:
    """Resolve PDF or DOCX MIME type from header or fallback filename extension."""
    normalized = (content_type or "").split(";", 1)[0].strip().lower()
    if normalized in {PDF_CONTENT_TYPE, DOCX_CONTENT_TYPE}:
        return normalized

    if normalized in {"", "application/octet-stream"} and filename:
        inferred = EXTENSION_CONTENT_TYPES.get(Path(filename).suffix.lower())
        if inferred:
            return inferred

    raise ValueError(
        f"Unsupported file type: {content_type}. Only PDF and DOCX are supported for text extraction."
    )


def _extract_docx_text(file_content: bytes) -> str:
    """Extract paragraph and table text from a DOCX binary payload."""
    doc = DocxDocument(io.BytesIO(file_content))
    lines: list[str] = [
        para.text.strip() for para in doc.paragraphs if para.text and para.text.strip()
    ]

    for table in doc.tables:
        for row in table.rows:
            row_cells: list[str] = []
            previous_cell: str | None = None
            for cell in row.cells:
                cell_text = " ".join(
                    part.strip() for part in cell.text.splitlines() if part.strip()
                )
                if not cell_text or cell_text == previous_cell:
                    continue
                row_cells.append(cell_text)
                previous_cell = cell_text
            if row_cells:
                lines.append(" | ".join(row_cells))

    return "\n".join(lines)


def _dedupe_strings(values: list[str]) -> list[str]:
    """Preserve order while removing blank and case-insensitive duplicate strings."""
    seen: set[str] = set()
    result: list[str] = []
    for raw in values:
        cleaned = raw.strip()
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


def _parse_bullets(values: list[str]) -> list[str]:
    """Split explicit list markers but keep soft-wrapped prose together."""
    items = []
    for value in values:
        parts = re.split(r"(?m)^[ \t]*(?:[•▪*]|-|\d+[.)])[ \t]+", value)
        items.extend(" ".join(part.split()) for part in parts)
    return _dedupe_strings(items)


def _sanitize_url(raw_url: Any) -> str | None:
    if not isinstance(raw_url, str):
        return None
    candidate = raw_url.strip()
    if not candidate:
        return None
    try:
        return str(_HTTP_URL_ADAPTER.validate_python(candidate))
    except ValidationError:
        return None


def _sanitize_section(raw: PortfolioSectionLLMSchema, order: int) -> PortfolioSection:
    title = raw.title.strip() or "Section"
    groups = [
        TagGroup(label=g.label.strip(), tags=_dedupe_strings(g.tags))
        for g in raw.groups
        if g.label.strip() or g.tags
    ]
    entries = [
        SectionEntry(
            title=e.title.strip(),
            subtitle=e.subtitle.strip(),
            location=e.location.strip(),
            period=e.period.strip(),
            start_date=e.start_date.strip() if e.start_date else None,
            end_date=e.end_date.strip() if e.end_date else None,
            current=bool(e.current),
            url=_sanitize_url(e.url),
            meta=e.meta.strip(),
            description=e.description.strip(),
            bullets=_parse_bullets(e.bullets),
        )
        for e in raw.entries
    ]
    return PortfolioSection(
        title=title,
        layout=raw.layout,
        order=order,
        enabled=True,
        text=raw.text.strip(),
        groups=groups,
        entries=entries,
    )


def _sanitize_personal_info(
    raw: PersonalInfoLLMSchema | None,
) -> dict[str, str]:
    """Return non-empty, sanitized contact fields extracted from documents."""
    if raw is None:
        return {}
    result: dict[str, str] = {}
    for field in ("full_name", "email", "phone", "address"):
        val = (getattr(raw, field, "") or "").strip()
        if val:
            result[field] = val
    for url_field in ("linkedin", "github", "website"):
        cleaned_url = _sanitize_url(getattr(raw, url_field, None))
        if cleaned_url:
            result[url_field] = cleaned_url
    return result


def sanitize_llm_sections(
    sections: list[PortfolioSectionLLMSchema],
) -> list[dict[str, Any]]:
    """Sanitize and normalize LLM sections into PortfolioSection dictionaries."""
    cleaned = [
        _sanitize_section(section, idx)
        for idx, section in enumerate(sections)
        if section.title.strip()
    ]
    return [section.model_dump() for section in normalize_sections(cleaned)]


class DocumentParserService:
    """Service to parse uploaded documents (PDF, DOCX) into dynamic Portfolio sections."""

    def __init__(self, llm_service: LLMService):
        self.llm_service = llm_service
        self.map_to_portfolio_prompt = MapDocumentToPortfolioPrompt()
        self.map_transcript_prompt = MapTranscriptToEducationPrompt()
        self.generate_skills_prompt = GenerateSkillsFromPortfolioPrompt()

    async def _extract_text_from_file(
        self,
        file_content: bytes,
        content_type: str | None,
        filename: str | None = None,
    ) -> str:
        """Extract text from PDF or DOCX file content."""
        resolved_type = resolve_document_content_type(content_type, filename)
        try:
            if resolved_type == PDF_CONTENT_TYPE:
                text_content = extract_text_from_pdf(io.BytesIO(file_content))
                logger.info("Successfully extracted text from PDF.")
            else:
                text_content = _extract_docx_text(file_content)
                logger.info("Successfully extracted text from DOCX.")
        except Exception as e:
            logger.error(
                f"Error extracting text from file ({resolved_type}): {e}", exc_info=True
            )
            raise ValueError(
                f"Failed to extract text from the document: {str(e)}"
            ) from e
        return text_content

    async def _extract_combined_documents(
        self, files: list[UploadFile]
    ) -> tuple[str, list[str]]:
        """Read and extract text from one or more uploaded documents."""
        sections: list[str] = []
        file_names: list[str] = []

        for index, file in enumerate(files, start=1):
            file_name = file.filename or f"document-{index}"
            file_names.append(file_name)
            try:
                file_content = await file.read()
                extracted = await self._extract_text_from_file(
                    file_content, file.content_type, file.filename
                )
                if extracted.strip():
                    sections.append(
                        f"=== Document {index}: {file_name} ===\n{extracted.strip()}"
                    )
            finally:
                await file.close()

        if not sections:
            raise ValueError(
                "Could not extract any text from the provided document(s)."
            )

        return "\n\n".join(sections), file_names

    async def parse_files_to_portfolio_data(
        self, files: list[UploadFile], user_id: str
    ) -> dict[str, Any]:
        """Parse one or more uploaded PDF/DOCX documents into a dynamic Portfolio payload."""
        if not files:
            raise ValueError("At least one document file is required.")
        try:
            combined_text, file_names = await self._extract_combined_documents(files)
            prompt_text = self.map_to_portfolio_prompt.format(
                document_text=combined_text
            )
            llm_output_model, _ = await self.llm_service.get_structured_completion(
                prompt=prompt_text,
                schema_model=PortfolioLLMSchema,
                user_id=user_id,
                tags=[
                    "portfolio_parsing_to_dynamic_sections",
                    f"user_id:{user_id}",
                    f"files:{', '.join(file_names)}",
                ],
                fallback_to_text=False,
            )
            if not isinstance(llm_output_model, PortfolioLLMSchema):
                raise ValueError(
                    "LLM failed to produce a valid dynamic Portfolio structure."
                )
            payload: dict[str, Any] = {
                "sections": sanitize_llm_sections(llm_output_model.sections)
            }
            personal_info = _sanitize_personal_info(
                llm_output_model.personal_information
            )
            if personal_info:
                payload["personal_information"] = personal_info
            return payload
        except ValueError:
            raise
        except Exception as e:
            logger.error(
                f"Unexpected error during multi-document parsing: {e}",
                exc_info=True,
            )
            raise ValueError(
                f"An unexpected error occurred during document processing: {str(e)}"
            ) from e

    async def parse_to_portfolio_data(
        self, file: UploadFile, user_id: str
    ) -> dict[str, Any]:
        """Parse a single uploaded PDF or DOCX document into a dynamic Portfolio payload."""
        return await self.parse_files_to_portfolio_data([file], user_id)

    async def parse_transcript_files(
        self, files: list[UploadFile], user_id: str
    ) -> dict[str, Any]:
        """Parse one or more academic transcript documents into an Education section dict."""
        if not files:
            raise ValueError("At least one transcript file is required.")
        try:
            combined_text, file_names = await self._extract_combined_documents(files)
            prompt_text = self.map_transcript_prompt.format(document_text=combined_text)
            llm_output_model, _ = await self.llm_service.get_structured_completion(
                prompt=prompt_text,
                schema_model=TranscriptLLMSchema,
                user_id=user_id,
                tags=[
                    "transcript_parsing_to_education_section",
                    f"user_id:{user_id}",
                    f"files:{', '.join(file_names)}",
                ],
                fallback_to_text=False,
            )
            if not isinstance(llm_output_model, TranscriptLLMSchema):
                raise ValueError(
                    "LLM failed to produce a valid transcript Education section."
                )
            sanitized = _sanitize_section(llm_output_model.section, order=0)
            sanitized = sanitized.model_copy(
                update={"title": sanitized.title or "Education", "layout": "timeline"}
            )
            return sanitized.model_dump()
        except ValueError:
            raise
        except Exception as e:
            logger.error(
                f"Unexpected error during transcript parsing: {e}",
                exc_info=True,
            )
            raise ValueError(
                f"An unexpected error occurred during transcript processing: {str(e)}"
            ) from e

    @staticmethod
    def _serialize_sections_for_skill_extraction(
        sections: list[PortfolioSection],
    ) -> str:
        """Render portfolio sections into clean text for skill extraction."""
        blocks: list[str] = []
        for section in sections:
            lines: list[str] = []
            if section.layout == "summary" and section.text.strip():
                lines.append(section.text.strip())
            elif section.layout == "grouped_tags":
                for group in section.groups:
                    tags = [t.strip() for t in group.tags if t.strip()]
                    if tags:
                        prefix = (
                            f"{group.label.strip()}: " if group.label.strip() else ""
                        )
                        lines.append(f"- {prefix}{', '.join(tags)}")
            else:
                for entry in section.entries:
                    header_parts = [
                        part.strip()
                        for part in (
                            entry.title,
                            entry.subtitle,
                            entry.location,
                            entry.period,
                            entry.meta,
                        )
                        if part and part.strip()
                    ]
                    if header_parts:
                        lines.append(f"- {' | '.join(header_parts)}")
                    if entry.description.strip():
                        lines.append(f"  {entry.description.strip()}")
                    for bullet in entry.bullets:
                        if bullet.strip():
                            lines.append(f"  * {bullet.strip()}")
            if lines:
                blocks.append(
                    f"## {section.title} ({section.layout})\n" + "\n".join(lines)
                )
        return "\n\n".join(blocks)

    async def generate_skills_from_sections(
        self, sections: list[PortfolioSection], user_id: str
    ) -> PortfolioSection:
        """Generate comprehensive, uncapped skill categories from overall portfolio sections."""
        portfolio_text = self._serialize_sections_for_skill_extraction(sections)
        if not portfolio_text.strip():
            raise ValueError(
                "Add portfolio content (experience, education, projects, or summary) before generating skills."
            )
        try:
            prompt_text = self.generate_skills_prompt.format(
                portfolio_text=portfolio_text
            )
            llm_output_model, _ = await self.llm_service.get_structured_completion(
                prompt=prompt_text,
                schema_model=SkillGroupsLLMSchema,
                user_id=user_id,
                tags=[
                    "portfolio_skill_generation",
                    f"user_id:{user_id}",
                ],
                fallback_to_text=False,
            )
            if not isinstance(llm_output_model, SkillGroupsLLMSchema):
                raise ValueError("LLM failed to produce valid skill categories.")

            seen_tags: set[str] = set()
            sanitized_groups: list[TagGroup] = []
            for raw_group in llm_output_model.groups:
                label = raw_group.label.strip() or "Skills"
                unique_tags: list[str] = []
                for raw_tag in raw_group.tags:
                    cleaned = raw_tag.strip()
                    if not cleaned:
                        continue
                    key = cleaned.casefold()
                    if key in seen_tags:
                        continue
                    seen_tags.add(key)
                    unique_tags.append(cleaned)
                if unique_tags:
                    sanitized_groups.append(TagGroup(label=label, tags=unique_tags))

            if not sanitized_groups:
                raise ValueError(
                    "Could not extract any skills from the current portfolio content."
                )

            return PortfolioSection(
                id="skills",
                title=(llm_output_model.title or "").strip() or "Skills",
                layout="grouped_tags",
                order=0,
                enabled=True,
                groups=sanitized_groups,
            )
        except ValueError:
            raise
        except Exception as e:
            logger.error(
                f"Unexpected error during portfolio skill generation: {e}",
                exc_info=True,
            )
            raise ValueError(
                f"An unexpected error occurred during skill generation: {str(e)}"
            ) from e
