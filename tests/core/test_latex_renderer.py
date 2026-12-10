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
        "career_summary": {
            "job_title": "Senior Engineer",
            "summary": "in backend & ML systems",
        },
        "skills": [{"category": "Languages", "skills": ["Python", "SQL"]}],
        "work_experience": [
            {
                "job_title": "Lead Engineer",
                "company": "Acme & Co",
                "location": "Remote",
                "time": "2022 - Present",
                "responsibilities": ["Saved $50K to $10K annually (80% cut)."],
            }
        ],
        "education": [
            {
                "university": "UT Austin",
                "location": "Austin, TX",
                "degree_type": "B.S.",
                "degree": "Computer Science",
                "time": "2018 - 2022",
                "key_courses": ["Systems"],
            }
        ],
        "projects": [
            {
                "name": "FastAPI Engine",
                "technologies": "Python",
                "date": "2024",
                "link": "https://github.com/jane/engine",
                "bullet_points": ["Handled 10k RPS"],
            }
        ],
        "awards": [{"name": "Hackathon Winner", "explanation": "1st place"}],
        "publications": [
            {
                "name": "Distributed Systems",
                "publisher": "IEEE",
                "time": "2023",
                "link": "https://ieee.org",
            }
        ],
        "certifications": [{"name": "AWS SAA", "issuer": "Amazon", "date": "2023"}],
    }


def test_resume_templates_are_distinct_and_escape_latex() -> None:
    resume = _sample_resume()
    rendered = {
        tid: render_resume_tex(resume, {"years_of_experience": 5}, template_id=tid)
        for tid in ("classic", "modern", "academic")
    }
    assert len(set(rendered.values())) == 3
    for tex in rendered.values():
        assert r"\$50K to \$10K" in tex
        assert r"Acme \& Co" in tex
        assert "5 years of experience" in tex

    # Academic puts Education and Publications before Work Experience
    academic_tex = rendered["academic"]
    assert academic_tex.index(r"\section{Education}") < academic_tex.index(
        r"\section{Work Experience}"
    )
    assert academic_tex.index(r"\section{Publications}") < academic_tex.index(
        r"\section{Work Experience}"
    )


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
