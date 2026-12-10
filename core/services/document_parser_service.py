"""Service for parsing documents (PDF, DOCX) into Portfolio and Education objects."""

import io
from pathlib import Path
from typing import Any

from docx import Document as DocxDocument
from fastapi import UploadFile
from pdfminer.high_level import extract_text as extract_text_from_pdf
from pydantic import HttpUrl, TypeAdapter, ValidationError

from config.logging_config import get_logger
from core.models.portfolio import Education, WorkExperience
from core.schemas.portfolio_llm_schemas import PortfolioLLMSchema, TranscriptLLMSchema
from core.services.llm_service import LLMService
from prompts.portfolio_parser_prompts import (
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


def _dedupe_courses(courses: list[str]) -> list[str]:
    """Preserve order while removing blank and case-insensitive duplicate courses."""
    seen: set[str] = set()
    result: list[str] = []
    for raw in courses:
        cleaned = raw.strip()
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


def _sanitize_project_link(raw_link: Any) -> str | None:
    if not isinstance(raw_link, str):
        return None
    candidate = raw_link.strip()
    if not candidate:
        return None
    try:
        validated = _HTTP_URL_ADAPTER.validate_python(candidate)
    except ValidationError:
        return None
    return str(validated)


def _sanitize_work_experience(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    sanitized: list[dict[str, Any]] = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        try:
            WorkExperience.model_validate(item)
            sanitized.append(item)
        except ValidationError:
            item["start_date"] = None
            item["end_date"] = None
            item["current"] = False
            sanitized.append(item)
    return sanitized


def _sanitize_education(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    sanitized: list[dict[str, Any]] = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        transcript = item.get("transcript")
        if isinstance(transcript, list):
            item["transcript"] = _dedupe_courses(
                [str(entry) for entry in transcript if entry is not None]
            )
        else:
            item["transcript"] = []
        sanitized.append(Education(**item).model_dump())
    return sanitized


def _sanitize_portfolio_dict(data: dict[str, Any]) -> dict[str, Any]:
    """Normalize LLM portfolio output so constructing Portfolio(...) cannot fail on optional fields."""
    cleaned = dict(data)
    cleaned.pop("user_id", None)
    cleaned.pop("id", None)
    cleaned.pop("created_at", None)
    cleaned.pop("updated_at", None)
    cleaned.pop("custom_sections", None)

    projects = cleaned.get("projects")
    if isinstance(projects, list):
        sanitized_projects: list[dict[str, Any]] = []
        for raw_project in projects:
            if not isinstance(raw_project, dict):
                continue
            project = dict(raw_project)
            project["link"] = _sanitize_project_link(project.get("link"))
            sanitized_projects.append(project)
        cleaned["projects"] = sanitized_projects

    if "work_experience" in cleaned:
        cleaned["work_experience"] = _sanitize_work_experience(
            cleaned.get("work_experience")
        )

    if "education" in cleaned:
        cleaned["education"] = _sanitize_education(cleaned.get("education"))

    return cleaned


class DocumentParserService:
    """Service to parse uploaded documents (PDF, DOCX) into Portfolio and Education payloads."""

    def __init__(self, llm_service: LLMService):
        self.llm_service = llm_service
        self.map_to_portfolio_prompt = MapDocumentToPortfolioPrompt()
        self.map_transcript_prompt = MapTranscriptToEducationPrompt()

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

    async def _map_text_to_portfolio_dict_via_llm(
        self, document_text: str, user_id_str: str, file_label: str
    ) -> dict[str, Any]:
        """Use LLMService to map extracted text to a dictionary matching PortfolioLLMSchema."""
        logger.info(
            f"Attempting to map extracted text from '{file_label}' to Portfolio structure via LLM for user {user_id_str}."
        )

        prompt_text = self.map_to_portfolio_prompt.format(document_text=document_text)
        (
            llm_output_model,
            llm_response,
        ) = await self.llm_service.get_structured_completion(
            prompt=prompt_text,
            schema_model=PortfolioLLMSchema,
            user_id=user_id_str,
            tags=[
                "portfolio_parsing_to_llm_schema",
                f"user_id:{user_id_str}",
                f"file:{file_label}",
            ],
            fallback_to_text=False,
        )

        if isinstance(llm_output_model, PortfolioLLMSchema):
            return _sanitize_portfolio_dict(
                llm_output_model.model_dump(exclude_none=True)
            )

        error_detail = (
            "LLM failed to produce valid Portfolio structure using LLM schema."
        )
        if llm_response and hasattr(llm_response, "choices") and llm_response.choices:
            first_choice = llm_response.choices[0]
            message = getattr(first_choice, "message", None)
            message_content = getattr(message, "content", None) if message else None
            if message_content:
                error_detail += f" LLM Message: {message_content[:200]}"
        raise ValueError(error_detail)

    async def parse_files_to_portfolio_data(
        self, files: list[UploadFile], user_id: str
    ) -> dict[str, Any]:
        """Parse one or more uploaded PDF/DOCX documents into a merged Portfolio data dict."""
        if not files:
            raise ValueError("At least one document file is required.")
        try:
            combined_text, file_names = await self._extract_combined_documents(files)
            return await self._map_text_to_portfolio_dict_via_llm(
                combined_text, user_id, ", ".join(file_names)
            )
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
        """Parse a single uploaded PDF or DOCX document into a Portfolio data dict."""
        return await self.parse_files_to_portfolio_data([file], user_id)

    async def parse_transcript_files(
        self, files: list[UploadFile], user_id: str
    ) -> list[dict[str, Any]]:
        """Parse one or more academic transcript documents into Education entries."""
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
                    "transcript_parsing_to_education",
                    f"user_id:{user_id}",
                    f"files:{', '.join(file_names)}",
                ],
                fallback_to_text=False,
            )
            if not isinstance(llm_output_model, TranscriptLLMSchema):
                raise ValueError(
                    "LLM failed to produce a valid transcript education list."
                )
            dumped = llm_output_model.model_dump(exclude_none=True)
            return _sanitize_education(dumped.get("education", []))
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
