"""Tests for Jinja2 LaTeX template rendering and isolated compilation."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from core.latex.renderer import (
    compile_tex,
    render_cover_letter_tex,
    render_resume_tex,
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


def test_resume_templates_are_distinct_and_escape_latex() -> None:
    resume = _sample_resume()
    rendered = {
        tid: render_resume_tex(resume, template_id=tid)
        for tid in ("classic", "editorial", "minimal", "modern", "academic")
    }
    assert len(set(rendered.values())) == 5
    for tex in rendered.values():
        assert r"\$50K to \$10K" in tex
        assert r"Acme \& Co" in tex
        assert "5 years of experience" in tex
        assert "Python, SQL" in tex
        assert "<built-in method" not in tex
        assert "Hidden Section" not in tex
        assert "Should never appear." not in tex
        assert r"\resumeEducationHeading" in tex
        assert "Relevant Coursework: Systems" in tex
        assert r"\resumeItem{Systems}" not in tex


def test_resume_templates_omit_empty_contact_fields() -> None:
    resume = {
        "personal_information": {
            "full_name": "Alex Rivera",
            "email": "alex@example.com",
            "phone": "+1 555-0199",
            "linkedin": "",
            "github": "",
            "website": "",
            "address": "Istanbul, Turkey",
        },
        "sections": [],
    }
    for tid in ("classic", "editorial", "minimal", "modern", "academic"):
        tex = render_resume_tex(resume, template_id=tid)
        assert "alex@example.com" in tex
        assert "+1 555-0199" in tex
        assert "Istanbul, Turkey" in tex
        assert r"\faLinkedin" not in tex
        assert r"\faGithub" not in tex
        assert r"\faGlobe" not in tex
        assert "{LinkedIn}" not in tex
        assert "{GitHub}" not in tex
        assert "{Website}" not in tex


def test_all_cover_letter_templates_distinct_and_omit_empty_contacts() -> None:
    rendered = {
        tid: render_cover_letter_tex(
            content="Excited to apply.",
            personal_info={
                "name": "Alex Rivera",
                "email": "alex@example.com",
                "phone": "",
                "linkedin": "",
                "github": "",
                "website": "",
                "address": "Austin, TX",
            },
            company_name="Acme",
            job_title="Analyst",
            template_id=tid,
        )
        for tid in ("standard", "editorial", "minimal", "modern")
    }
    assert len(set(rendered.values())) == 4
    for tex in rendered.values():
        assert "alex@example.com" in tex
        assert "Austin, TX" in tex
        assert r"\faLinkedin" not in tex
        assert r"\faGithub" not in tex
        assert r"\faGlobe" not in tex
        assert r"\faMobile" not in tex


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

    tex = render_resume_tex(resume, template_id="classic")
    assert tex.index(r"\section{Core Competencies}") < tex.index(
        r"\section{Teaching Experience}"
    )
    assert "MS Office, Google Classroom" in tex
    assert "Curriculum Design, Mentoring" in tex
    assert "English, Spanish" in tex
    assert "<built-in method" not in tex
    assert "Software Engineer" not in tex
    assert "Technical Skills" not in tex


def test_cover_letter_templates_are_distinct_and_sanitize_signature() -> None:
    personal = {
        "name": "Jane Doe",
        "email": "jane@example.com",
        "phone": "555-0100",
        "address": "Austin, TX",
    }
    rendered = {
        tid: render_cover_letter_tex(
            personal,
            "Acme & Co",
            "Staff Engineer",
            "Saved $50K to $10K on infra.",
            template_id=tid,
            signature_path="../../evil/sig.png",
        )
        for tid in ("standard", "modern")
    }
    assert len(set(rendered.values())) == 2
    for tex in rendered.values():
        assert r"\$50K to \$10K" in tex
        assert "../../" not in tex
        assert r"\includegraphics[width=1in]{sig.png}" in tex


@pytest.mark.asyncio
async def test_compile_tex_enforces_no_shell_escape_in_tempdir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_cmds: list[list[str]] = []

    def fake_run(cmd, cwd, **_kwargs):
        captured_cmds.append(list(cmd))
        from pathlib import Path

        (Path(cwd) / "resume.pdf").write_bytes(b"%PDF-1.4 mock")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("core.latex.renderer.settings.latex.compiler_options", [])
    with patch("core.latex.renderer.subprocess.run", side_effect=fake_run):
        pdf = await compile_tex(r"\documentclass{article}", filename_stem="resume")

    assert pdf == b"%PDF-1.4 mock"
    assert "-no-shell-escape" in captured_cmds[0]
