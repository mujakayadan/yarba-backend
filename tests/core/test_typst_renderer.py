"""Compile real templates and check the text available to PDF readers."""

import json
from io import BytesIO

import pytest
from pdfminer.high_level import extract_text
from pdfminer.pdfpage import PDFPage
from pdfminer.pdftypes import resolve1

from core.typst.renderer import (
    COVER_LETTER_TEMPLATES,
    RESUME_TEMPLATES,
    compile_document,
    fit_skill_rows,
    render_cover_letter_input,
    render_resume_input,
)


def _sample_resume() -> dict:
    return {
        "personal_information": {
            "full_name": "Jane Doe",
            "phone": "+1 555-0100",
            "email": "jane@example.com",
            "linkedin": "https://linkedin.com/in/jane",
            "github": "https://github.com/jane",
            "website": "https://jane.dev",
            "address": "Austin, TX",
        },
        "sections": [
            {
                "id": "s1",
                "title": "Career Summary",
                "layout": "summary",
                "order": 0,
                "enabled": True,
                "text": "Senior Engineer with 5 years of experience in backend & ML systems.",
            },
            {
                "id": "s2",
                "title": "Skills",
                "layout": "grouped_tags",
                "order": 1,
                "enabled": True,
                "groups": [{"label": "Languages", "tags": ["Python", "SQL"]}],
            },
            {
                "id": "s3",
                "title": "Work Experience",
                "layout": "timeline",
                "order": 2,
                "enabled": True,
                "entries": [
                    {
                        "title": "Lead Engineer",
                        "subtitle": "Acme & Co",
                        "location": "Remote",
                        "period": "2022 - Present",
                        "bullets": ["Saved $50K to $10K annually (80% cut)."],
                    }
                ],
            },
            {
                "id": "s4",
                "title": "Education",
                "layout": "timeline",
                "order": 3,
                "enabled": True,
                "entries": [
                    {
                        "title": "B.S. in Computer Science",
                        "subtitle": "UT Austin",
                        "location": "Austin, TX",
                        "period": "2018 - 2022",
                        "meta": "GPA: 3.95",
                        "bullets": ["Systems"],
                    }
                ],
            },
            {
                "id": "s5",
                "title": "Projects",
                "layout": "bullets",
                "order": 4,
                "enabled": True,
                "entries": [
                    {
                        "title": "FastAPI Engine",
                        "meta": "Python",
                        "period": "2024",
                        "url": "https://github.com/jane/engine",
                        "bullets": ["Handled 10k RPS"],
                    }
                ],
            },
            {
                "id": "s6",
                "title": "Hidden Section",
                "layout": "summary",
                "order": 5,
                "enabled": False,
                "text": "Should never appear.",
            },
        ],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("style", RESUME_TEMPLATES)
async def test_resume_pdf(style):
    doc = render_resume_input(_sample_resume(), style)
    text = extract_text(BytesIO(await compile_document(doc)))
    for value in (
        "$50K to $10K",
        "Acme & Co",
        "Python, SQL",
        "Relevant Coursework: Systems",
        "Handled 10k RPS",
        "jane@example.com",
    ):
        assert value in text
    assert "Hidden Section" not in text
    assert text.lower().index("skills") < text.lower().index("education")


@pytest.mark.asyncio
@pytest.mark.parametrize("style", COVER_LETTER_TEMPLATES)
async def test_letter_data_is_literal(style):
    doc = render_cover_letter_input(
        {
            "name": "Applicant",
            "email": "applicant@example.com",
            "github": "javascript:alert(1)",
        },
        "Acme & Co",
        "Analyst",
        'Dear team,\n\n#panic("oops") [$50K] café',
        style,
    )
    text = extract_text(BytesIO(await compile_document(doc)))
    for value in (
        "Applicant",
        "applicant@example.com",
        "Acme & Co",
        "Analyst",
        "Dear team,",
        "#panic",
        "$50K",
        "café",
        "Sincerely,",
    ):
        assert value in text
    assert "GitHub" not in text
    assert "LinkedIn" not in text


@pytest.mark.asyncio
async def test_fallback_and_empty_contacts():
    doc = render_resume_input({"sections": []}, "../../unknown")
    assert json.loads(doc)["style"] == "classic"
    assert await compile_document(doc)
    with pytest.raises(RuntimeError, match="compilation failed"):
        await compile_document('{"kind":"../../unknown"}')


def test_non_it_dynamic_sections_render_verbatim_in_order() -> None:
    resume = {
        "personal_information": {
            "full_name": "Alex Rivera",
            "email": "alex@example.com",
        },
        "sections": [
            {
                "id": "sec-teaching",
                "title": "Teaching Experience",
                "layout": "timeline",
                "order": 1,
                "enabled": True,
                "entries": [
                    {
                        "title": "Bilingual Educator",
                        "subtitle": "Oak Elementary",
                        "period": "2021 - Present",
                        "bullets": ["Led 2nd-grade literacy program"],
                    }
                ],
            },
            {
                "id": "sec-skills",
                "title": "Core Competencies",
                "layout": "grouped_tags",
                "order": 0,
                "enabled": True,
                "groups": [
                    {"label": "Computer", "tags": ["MS Office", "Google Classroom"]},
                    {
                        "label": "Work Skills",
                        "tags": ["Curriculum Design", "Mentoring"],
                    },
                    {"label": "Languages", "tags": ["English", "Spanish"]},
                ],
            },
        ],
    }

    document = render_resume_input(resume)
    assert document.index("Core Competencies") < document.index("Teaching Experience")
    assert "MS Office, Google Classroom" in document
    assert "Curriculum Design, Mentoring" in document
    assert "English, Spanish" in document


@pytest.mark.asyncio
@pytest.mark.parametrize("style", RESUME_TEMPLATES)
async def test_contact_icons_project_separators_and_body_links(style):
    content = _sample_resume()
    projects = content["sections"][4]["entries"]
    projects.append(
        {
            "title": "Benchmark",
            "subtitle": " ",
            "meta": "",
            "period": "2024\u20132025",
            "bullets": [
                "Report \u2014 details (DOI: 10.5281/zenodo.12345).",
                "See https://example.org/paper?q=1&v=2.",
                "Untrusted #panic() and javascript:alert(1)",
            ],
        }
    )
    doc = render_resume_input(content, style)
    assert [item["kind"] for item in json.loads(doc)["header"]["contacts"]] == [
        "phone",
        "email",
        "linkedin",
        "github",
        "website",
        "address",
    ]
    pdf = await compile_document(doc)
    text = " ".join(extract_text(BytesIO(pdf)).split())
    assert "Benchmark ·" not in text
    assert "FastAPI Engine · Python" in text
    assert "\u2014" not in text and "\u2013" not in text
    assert "2024-2025" in text
    links = []
    for page in PDFPage.get_pages(BytesIO(pdf)):
        for ref in resolve1(page.annots) or []:
            action = resolve1(resolve1(ref).get("A"))
            if action and "URI" in action:
                links.append(action["URI"].decode())
    assert "https://doi.org/10.5281/zenodo.12345" in links
    assert "https://example.org/paper?q=1&v=2" in links
    assert "https://github.com/jane/engine" in links
    assert not any(link.startswith("javascript:") for link in links)


@pytest.mark.asyncio
@pytest.mark.parametrize("style", RESUME_TEMPLATES)
async def test_adjacent_short_skill_categories_share_a_line(style):
    content = {
        "sections": [
            {
                "layout": "grouped_tags",
                "title": "Skills",
                "groups": [
                    {"label": "Languages", "tags": ["Python", "SQL"]},
                    {"label": "Cloud", "tags": ["AWS", "Docker"]},
                ],
            }
        ]
    }
    pdf = await compile_document(render_resume_input(content, style))
    text = extract_text(BytesIO(pdf))
    assert any("Python" in line and "Docker" in line for line in text.splitlines())


@pytest.mark.asyncio
@pytest.mark.parametrize("style", RESUME_TEMPLATES)
async def test_spacious_layout_keeps_measured_skills_on_one_line(style):
    group = {
        "label": "Systems",
        "tags": [
            "Distributed computing",
            "Cloud infrastructure",
            "Data storage",
            "Containers",
            "Python",
            "SQL",
            "C",
            "Go",
            "R",
            "AI",
            "ML",
            "UI",
        ],
    }
    await fit_skill_rows([group], style, limit=12)
    content = {
        "spacious": True,
        "sections": [{"title": "Skills", "layout": "grouped_tags", "groups": [group]}],
    }
    text = extract_text(
        BytesIO(await compile_document(render_resume_input(content, style)))
    )
    row = next(line for line in text.splitlines() if "Systems:" in line)
    assert ", ".join(group["tags"]) in row
