"""Unit tests for DocumentParserService with dynamic sections."""

from io import BytesIO
from unittest.mock import AsyncMock, MagicMock

import pytest
from docx import Document as DocxDocument
from fastapi import UploadFile
from starlette.datastructures import Headers

from core.schemas.portfolio_llm_schemas import (
    PortfolioLLMSchema,
    PortfolioSectionLLMSchema,
    SectionEntryLLMSchema,
    TagGroupLLMSchema,
    TranscriptLLMSchema,
)
from core.services.document_parser_service import (
    DOCX_CONTENT_TYPE,
    DocumentParserService,
    sanitize_llm_sections,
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
        paragraphs=["Jane Doe", "Educator"],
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


def test_sanitize_llm_sections_cleans_invalid_urls_and_dedupes() -> None:
    cleaned = sanitize_llm_sections(
        [
            PortfolioSectionLLMSchema(
                title="Projects",
                layout="bullets",
                entries=[
                    SectionEntryLLMSchema(
                        title="Valid",
                        url="https://yarba.app",
                        bullets=["Built it", "built it"],
                    ),
                    SectionEntryLLMSchema(
                        title="Broken URL",
                        url="not a url",
                        bullets=["Shipped"],
                    ),
                ],
            )
        ]
    )

    assert len(cleaned) == 1
    assert cleaned[0]["entries"][0]["url"] == "https://yarba.app/"
    assert cleaned[0]["entries"][0]["bullets"] == ["Built it"]
    assert cleaned[0]["entries"][1]["url"] is None


@pytest.mark.asyncio
async def test_parse_files_to_portfolio_data_merges_multiple_files() -> None:
    resume_docx = _make_docx_bytes(
        paragraphs=["Resume: Bilingual Teacher"], table_rows=[]
    )
    notes_docx = _make_docx_bytes(
        paragraphs=[],
        table_rows=[["EDU 301", "Literacy", "A"]],
    )
    llm_schema = PortfolioLLMSchema(
        sections=[
            PortfolioSectionLLMSchema(
                title="Skills",
                layout="grouped_tags",
                groups=[
                    TagGroupLLMSchema(
                        label="Computer",
                        tags=["MS Office", "ms office", "Google Classroom"],
                    )
                ],
            ),
            PortfolioSectionLLMSchema(
                title="Education",
                layout="timeline",
                entries=[
                    SectionEntryLLMSchema(
                        title="B.A. in Education",
                        subtitle="State University",
                        bullets=["EDU 301: Literacy (A)"],
                    )
                ],
            ),
        ]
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
    assert "EDU 301 | Literacy | A" in prompt_sent
    assert len(result["sections"]) == 2
    assert result["sections"][0]["groups"][0]["tags"] == [
        "MS Office",
        "Google Classroom",
    ]


@pytest.mark.asyncio
async def test_parse_transcript_files_returns_education_section() -> None:
    transcript_docx = _make_docx_bytes(
        paragraphs=["Official Transcript - State University"],
        table_rows=[["MATH 241", "Calculus III", "A"], ["CS 101", "Intro CS", "A"]],
    )
    llm_schema = TranscriptLLMSchema(
        section=PortfolioSectionLLMSchema(
            title="Education",
            layout="timeline",
            entries=[
                SectionEntryLLMSchema(
                    title="Bachelor of Science in Computer Science",
                    subtitle="State University",
                    meta="GPA: 3.92",
                    bullets=[
                        "MATH 241: Calculus III (A)",
                        "math 241: calculus iii (a)",
                        "CS 101: Intro CS (A)",
                    ],
                )
            ],
        )
    )
    mock_llm = MagicMock()
    mock_llm.get_structured_completion = AsyncMock(return_value=(llm_schema, None))

    service = DocumentParserService(mock_llm)
    section = await service.parse_transcript_files(
        [_upload("transcript.docx", transcript_docx, DOCX_CONTENT_TYPE)],
        user_id="user-123",
    )

    assert section["title"] == "Education"
    assert section["layout"] == "timeline"
    assert section["entries"][0]["subtitle"] == "State University"
    assert section["entries"][0]["meta"] == "GPA: 3.92"
    assert section["entries"][0]["bullets"] == [
        "MATH 241: Calculus III (A)",
        "CS 101: Intro CS (A)",
    ]


@pytest.mark.asyncio
async def test_generate_skills_from_sections_dedupes_and_stays_uncapped() -> None:
    from api.routers.portfolios import _upsert_skills_section
    from core.models.portfolio import PortfolioSection, SectionEntry
    from core.schemas.portfolio_llm_schemas import (
        SkillGroupsLLMSchema,
        TagGroupLLMSchema,
    )

    sections = [
        PortfolioSection(
            id="work-experience",
            title="Work Experience",
            layout="timeline",
            entries=[
                SectionEntry(
                    title="Operations Coordinator",
                    subtitle="Aegean Trade Co.",
                    bullets=[
                        "Prepared structured reporting in MS Excel and MS PowerPoint.",
                        "Coordinated foreign trade shipments and guest relations.",
                    ],
                )
            ],
        )
    ]
    llm_schema = SkillGroupsLLMSchema(
        title="Skills",
        groups=[
            TagGroupLLMSchema(
                label="Domain & Operations",
                tags=["Foreign Trade", "Guest Relations", "Structured Reporting"],
            ),
            TagGroupLLMSchema(
                label="Tools",
                tags=["MS Excel", "ms excel", "MS PowerPoint", "  "],
            ),
        ],
    )
    mock_llm = MagicMock()
    mock_llm.get_structured_completion = AsyncMock(return_value=(llm_schema, None))

    service = DocumentParserService(mock_llm)
    generated = await service.generate_skills_from_sections(
        sections, user_id="user-123"
    )

    assert generated.layout == "grouped_tags"
    assert generated.title == "Skills"
    assert len(generated.groups) == 2
    assert generated.groups[0].tags == [
        "Foreign Trade",
        "Guest Relations",
        "Structured Reporting",
    ]
    assert generated.groups[1].tags == ["MS Excel", "MS PowerPoint"]

    merged = _upsert_skills_section(sections, generated)
    assert len(merged) == 2
    assert merged[1].layout == "grouped_tags"
    assert merged[1].groups[0].label == "Domain & Operations"


@pytest.mark.asyncio
async def test_generate_skills_from_sections_requires_content() -> None:
    mock_llm = MagicMock()
    service = DocumentParserService(mock_llm)

    with pytest.raises(ValueError, match="Add portfolio content"):
        await service.generate_skills_from_sections([], user_id="user-123")


@pytest.mark.asyncio
async def test_parse_files_extracts_sanitized_personal_information() -> None:
    from core.schemas.portfolio_llm_schemas import PersonalInfoLLMSchema

    resume_docx = _make_docx_bytes(
        paragraphs=[
            "Alex Rivera",
            "+90 555 010 2030",
            "Izmir, Turkey",
            "alex@example.com",
        ],
        table_rows=[],
    )
    llm_schema = PortfolioLLMSchema(
        personal_information=PersonalInfoLLMSchema(
            full_name="Alex Rivera",
            email="alex@example.com",
            phone="+90 555 010 2030",
            address="Izmir, Turkey",
            linkedin="not-a-url",
            github="",
            website="",
        ),
        sections=[],
    )
    mock_llm = MagicMock()
    mock_llm.get_structured_completion = AsyncMock(return_value=(llm_schema, None))

    service = DocumentParserService(mock_llm)
    result = await service.parse_files_to_portfolio_data(
        [_upload("cv.docx", resume_docx, DOCX_CONTENT_TYPE)],
        user_id="user-123",
    )

    assert result["personal_information"] == {
        "full_name": "Alex Rivera",
        "email": "alex@example.com",
        "phone": "+90 555 010 2030",
        "address": "Izmir, Turkey",
    }


def test_import_splits_marked_lists_but_preserves_wrapping_and_decimals():
    section = PortfolioSectionLLMSchema(
        title="Experience",
        layout="timeline",
        entries=[
            SectionEntryLLMSchema(
                title="Engineer",
                bullets=[
                    "• Reduced latency by 5.2%\n  in pilot runs.\n- Tested v2.1.\n  3) Added monitoring.",
                    "Tested v2.1.",
                    " \n ",
                ],
            )
        ],
    )
    entry = sanitize_llm_sections([section])[0]["entries"][0]
    assert entry["bullets"] == [
        "Reduced latency by 5.2% in pilot runs.",
        "Tested v2.1.",
        "Added monitoring.",
    ]
    assert len(set(entry["bullet_ids"])) == 3
