"""Unit tests for DocumentParserService."""

from io import BytesIO
from unittest.mock import AsyncMock, MagicMock

import pytest
from docx import Document as DocxDocument
from fastapi import UploadFile
from starlette.datastructures import Headers

from core.schemas.portfolio_llm_schemas import (
    EducationLLMSchema,
    PortfolioLLMSchema,
    ProjectLLMSchema,
    TranscriptLLMSchema,
    WorkExperienceLLMSchema,
)
from core.services.document_parser_service import (
    DOCX_CONTENT_TYPE,
    DocumentParserService,
    _sanitize_portfolio_dict,
)


def _make_docx_bytes(*, paragraphs: list[str], table_rows: list[list[str]]) -> bytes:
    doc = DocxDocument()
    for text in paragraphs:
        doc.add_paragraph(text)
    if table_rows:
        table = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r_idx, row in enumerate(table_rows):
            for c_idx, val in enumerate(row):
                table.cell(r_idx, c_idx).text = val
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _upload(filename: str, content: bytes, content_type: str) -> UploadFile:
    return UploadFile(
        file=BytesIO(content),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )


@pytest.mark.asyncio
async def test_extract_docx_reads_paragraphs_tables_and_octet_stream() -> None:
    docx_bytes = _make_docx_bytes(
        paragraphs=["Jane Doe", "Software Engineer"],
        table_rows=[["CS 101", "Algorithms", "A"], ["CS 201", "Systems", "A-"]],
    )
    mock_llm = MagicMock()
    service = DocumentParserService(mock_llm)

    extracted = await service._extract_text_from_file(
        docx_bytes,
        content_type="application/octet-stream",
        filename="transcript.docx",
    )

    assert "Jane Doe" in extracted
    assert "CS 101 | Algorithms | A" in extracted
    assert "CS 201 | Systems | A-" in extracted


def test_sanitize_portfolio_dict_cleans_invalid_urls_dates_and_custom_sections() -> (
    None
):
    cleaned = _sanitize_portfolio_dict(
        {
            "user_id": "abc",
            "custom_sections": {"sections": [{"title": "Notes", "content": "hi"}]},
            "projects": [
                {"name": "Valid", "bullet_points": ["x"], "link": "https://yarba.app"},
                {"name": "Broken", "bullet_points": ["y"], "link": "not a url"},
            ],
            "work_experience": [
                {
                    "job_title": "Engineer",
                    "company": "Acme",
                    "start_date": "2024-01",
                    "end_date": None,
                    "current": False,
                    "time": "Jan 2024 - 2024",
                    "responsibilities": ["Built things"],
                }
            ],
        }
    )

    assert "user_id" not in cleaned
    assert "custom_sections" not in cleaned
    assert cleaned["projects"][0]["link"] == "https://yarba.app/"
    assert cleaned["projects"][1]["link"] is None
    assert cleaned["work_experience"][0]["start_date"] is None
    assert cleaned["work_experience"][0]["time"] == "Jan 2024 - 2024"


@pytest.mark.asyncio
async def test_parse_files_to_portfolio_data_merges_multiple_files() -> None:
    resume_docx = _make_docx_bytes(
        paragraphs=["Resume: Senior Backend Engineer"], table_rows=[]
    )
    notes_docx = _make_docx_bytes(
        paragraphs=[],
        table_rows=[["CS 301", "Distributed Systems", "A"]],
    )
    llm_schema = PortfolioLLMSchema(
        skills=[],
        work_experience=[
            WorkExperienceLLMSchema(
                job_title="Senior Backend Engineer",
                company="Yarba",
                start_date="2023-01",
                current=True,
            )
        ],
        projects=[ProjectLLMSchema(name="Demo", link="not-a-valid-url")],
        education=[
            EducationLLMSchema(
                degree="Computer Science",
                university_name="State University",
                transcript=["CS 301: Distributed Systems (A)"],
            )
        ],
    )
    mock_llm = MagicMock()
    mock_llm.get_structured_completion = AsyncMock(return_value=(llm_schema, None))

    service = DocumentParserService(mock_llm)
    result = await service.parse_files_to_portfolio_data(
        [
            _upload("resume.docx", resume_docx, DOCX_CONTENT_TYPE),
            _upload("courses.docx", notes_docx, "application/octet-stream"),
        ],
        user_id="user-123",
    )

    prompt_sent = mock_llm.get_structured_completion.await_args.kwargs["prompt"]
    assert "=== Document 1: resume.docx ===" in prompt_sent
    assert "=== Document 2: courses.docx ===" in prompt_sent
    assert "CS 301 | Distributed Systems | A" in prompt_sent
    assert result["projects"][0]["link"] is None
    assert result["education"][0]["transcript"] == ["CS 301: Distributed Systems (A)"]


@pytest.mark.asyncio
async def test_parse_transcript_files_dedupes_courses() -> None:
    transcript_docx = _make_docx_bytes(
        paragraphs=["Official Transcript - State University"],
        table_rows=[["MATH 241", "Calculus III", "A"], ["CS 101", "Intro CS", "A"]],
    )
    llm_schema = TranscriptLLMSchema(
        education=[
            EducationLLMSchema(
                degree_type="Bachelor of Science",
                degree="Computer Science",
                university_name="State University",
                GPA="3.92",
                transcript=[
                    "MATH 241: Calculus III (A)",
                    "math 241: calculus iii (a)",
                    "CS 101: Intro CS (A)",
                ],
            )
        ]
    )
    mock_llm = MagicMock()
    mock_llm.get_structured_completion = AsyncMock(return_value=(llm_schema, None))

    service = DocumentParserService(mock_llm)
    education = await service.parse_transcript_files(
        [_upload("transcript.docx", transcript_docx, DOCX_CONTENT_TYPE)],
        user_id="user-123",
    )

    assert len(education) == 1
    assert education[0]["university_name"] == "State University"
    assert education[0]["GPA"] == "3.92"
    assert education[0]["transcript"] == [
        "MATH 241: Calculus III (A)",
        "CS 101: Intro CS (A)",
    ]
