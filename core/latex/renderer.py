"""Jinja2-based LaTeX rendering and isolated subprocess compilation."""

import asyncio
import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader

from config.logging_config import get_logger
from config.settings import settings
from core.latex.utils.safety import sanitize_latex

logger = get_logger(__name__)

RESUME_TEMPLATES: dict[str, dict[str, str]] = {
    "classic": {
        "id": "classic",
        "name": "Classic Resume",
        "description": "A clean, professional resume template with traditional formatting",
        "file": "resume/classic.tex.j2",
    },
    "modern": {
        "id": "modern",
        "name": "Modern Resume",
        "description": "A modern resume template with professional colors and enhanced design",
        "file": "resume/modern.tex.j2",
    },
    "academic": {
        "id": "academic",
        "name": "Academic CV",
        "description": "Focused on academic achievements, publications and research",
        "file": "resume/academic.tex.j2",
    },
}

COVER_LETTER_TEMPLATES: dict[str, dict[str, str]] = {
    "standard": {
        "id": "standard",
        "name": "Standard Cover Letter",
        "description": "A professional cover letter with traditional formatting",
        "file": "cover_letter/standard.tex.j2",
    },
    "modern": {
        "id": "modern",
        "name": "Modern Cover Letter",
        "description": "A sleek, modern cover letter design",
        "file": "cover_letter/modern.tex.j2",
    },
}

DEFAULT_RESUME_TEMPLATE_ID = "classic"
DEFAULT_COVER_LETTER_TEMPLATE_ID = "standard"

_env_cache: dict[Path, Environment] = {}


def _get_jinja_env() -> Environment:
    templates_dir = settings.latex.templates_dir.resolve()
    env = _env_cache.get(templates_dir)
    if env is None:
        env = Environment(
            loader=FileSystemLoader(templates_dir),
            autoescape=False,
            trim_blocks=True,
            lstrip_blocks=True,
            block_start_string="<%",
            block_end_string="%>",
            variable_start_string="<<",
            variable_end_string=">>",
            comment_start_string="<#",
            comment_end_string="#>",
        )
        env.filters["latex"] = sanitize_latex
        _env_cache[templates_dir] = env
    return env


def list_resume_templates() -> list[dict[str, str]]:
    """List available resume templates."""
    return [
        {"id": t["id"], "name": t["name"], "description": t["description"]}
        for t in RESUME_TEMPLATES.values()
    ]


def list_cover_letter_templates() -> list[dict[str, str]]:
    """List available cover letter templates."""
    return [
        {"id": t["id"], "name": t["name"], "description": t["description"]}
        for t in COVER_LETTER_TEMPLATES.values()
    ]


def _parse_content(content: Any) -> Any:
    if content is None or (isinstance(content, str | list | dict) and not content):
        return None
    if isinstance(content, dict | list):
        return content
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
            return parsed if parsed else None
        except (json.JSONDecodeError, TypeError, ValueError):
            return content
    return str(content)


def _extract_entries(data: Any, nested_key: str) -> list[dict[str, Any]]:
    if isinstance(data, dict):
        nested = data.get(nested_key)
        if isinstance(nested, list):
            return [item for item in nested if isinstance(item, dict)]
        return [data]
    if isinstance(data, list):
        if all(isinstance(item, list) for item in data):
            dicts: list[dict[str, Any]] = []
            for pairs in data:
                entry: dict[str, Any] = {}
                for pair in pairs:
                    if isinstance(pair, list) and len(pair) == 2:
                        entry[pair[0]] = pair[1]
                if entry:
                    dicts.append(entry)
            return dicts
        return [item for item in data if isinstance(item, dict)]
    return []


def _normalize_personal_info(raw: Any) -> dict[str, str] | None:
    data = _parse_content(raw)
    if not isinstance(data, dict):
        return None
    return {
        key: str(data.get(key) or "")
        for key in (
            "full_name",
            "email",
            "phone",
            "address",
            "linkedin",
            "github",
            "website",
        )
    }


def _normalize_career_summary(
    raw: Any, portfolio_career_summary: dict[str, Any] | None
) -> dict[str, str] | None:
    data = _parse_content(raw)
    if not data:
        return None
    if isinstance(data, str):
        return {"raw_text": data}
    if not isinstance(data, dict):
        return None

    merged = dict(data)
    if (
        portfolio_career_summary
        and "years_of_experience" in portfolio_career_summary
        and portfolio_career_summary["years_of_experience"] is not None
    ):
        merged["years_of_experience"] = portfolio_career_summary["years_of_experience"]

    job_titles = merged.get("job_titles")
    first_title = job_titles[0] if isinstance(job_titles, list) and job_titles else None
    job_title = (
        merged.get("job_title")
        or merged.get("default_job_title")
        or first_title
        or "Software Engineer"
    )
    years_raw = merged.get("years_of_experience")
    years = (
        str(years_raw)
        if isinstance(years_raw, str | int | float) and not isinstance(years_raw, bool)
        else "some"
    )
    description = (
        merged.get("default_summary")
        or merged.get("summary")
        or "expertise in relevant fields."
    )
    return {
        "raw_text": f"A {job_title} with {years} years of experience {str(description).strip()}"
    }


def _skill_item(cat: Any) -> dict[str, str] | None:
    if not isinstance(cat, dict):
        return None
    name = str(cat.get("category") or "")
    items = cat.get("skills") or []
    if name and isinstance(items, list) and items:
        return {"category": name, "items": ", ".join(str(s) for s in items)}
    return None


def _normalize_skills(raw: Any) -> dict[str, Any] | None:
    data = _parse_content(raw)
    if not data:
        return None
    if isinstance(data, str):
        return {"raw_text": data, "categories": []}

    categories: list[dict[str, str]] = []
    if isinstance(data, dict):
        items = data.get("skills")
        if isinstance(items, list):
            categories = [c for cat in items if (c := _skill_item(cat))]
        else:
            categories = [
                {"category": str(k), "items": ", ".join(str(s) for s in v)}
                for k, v in data.items()
                if isinstance(v, list) and v
            ]
    elif isinstance(data, list):
        categories = [c for item in data if (c := _skill_item(item))]

    if not categories:
        categories.append(
            {"category": "Technical Skills", "items": "Placeholder skills"}
        )
    return {"raw_text": "", "categories": categories}


def _normalize_work_experience(raw: Any) -> list[dict[str, Any]]:
    data = _parse_content(raw)
    entries = _extract_entries(data, "work_experience") if data else []
    normalized: list[dict[str, Any]] = []
    for entry in entries:
        resps_raw = entry.get("responsibilities", [])
        if isinstance(resps_raw, list):
            resps = [str(r) for r in resps_raw]
        elif isinstance(resps_raw, str):
            resps = [line.strip() for line in resps_raw.split("\n") if line.strip()]
        else:
            resps = []
        normalized.append(
            {
                "job_title": str(entry.get("job_title") or ""),
                "company": str(entry.get("company") or ""),
                "location": str(entry.get("location") or ""),
                "time": str(entry.get("time") or ""),
                "responsibilities": resps,
            }
        )
    return normalized


def _normalize_education(raw: Any) -> list[dict[str, str]]:
    data = _parse_content(raw)
    entries = _extract_entries(data, "education") if data else []
    normalized: list[dict[str, str]] = []
    for edu in entries:
        university = (
            str(
                edu.get("university")
                or edu.get("university_name")
                or edu.get("school")
                or ""
            )
            or "University Name"
        )
        location = str(edu.get("location") or "") or "Location"
        degree_type = str(edu.get("degree_type") or "")
        degree_val = str(edu.get("degree") or "")
        if degree_type and degree_val:
            degree = f"{degree_type} in {degree_val}"
        else:
            degree = (
                degree_type or degree_val or str(edu.get("field_of_study") or "")
            ) or "Degree"
        time = str(edu.get("time") or edu.get("graduation_date") or "") or "Time Period"
        courses_raw = edu.get("key_courses") or edu.get("transcript")
        if isinstance(courses_raw, list):
            key_courses = ", ".join(str(c) for c in courses_raw)
        elif isinstance(courses_raw, str):
            key_courses = courses_raw
        else:
            key_courses = ""
        normalized.append(
            {
                "university": university,
                "location": location,
                "degree": degree,
                "time": time,
                "key_courses": key_courses,
            }
        )
    return normalized


def _normalize_projects(raw: Any) -> list[dict[str, Any]]:
    data = _parse_content(raw)
    entries = _extract_entries(data, "projects") if data else []
    normalized: list[dict[str, Any]] = []
    for proj in entries:
        bp = proj.get("bullet_points", [])
        if isinstance(bp, list) and bp:
            bullets = [str(p) for p in bp]
        elif isinstance(bp, str) and bp:
            bullets = [bp]
        else:
            bullets = ["Project description"]
        normalized.append(
            {
                "name": str(proj.get("name") or "") or "Project",
                "technologies": str(proj.get("technologies") or ""),
                "date": str(proj.get("date") or "") or "01/2023 - Present",
                "link": str(proj["link"]) if proj.get("link") else "",
                "bullet_points": bullets,
            }
        )
    return normalized


def _normalize_awards(raw: Any) -> list[dict[str, str]]:
    data = _parse_content(raw)
    if not data:
        return []
    entries = _extract_entries(data, "awards")
    items = [
        {
            "name": str(e.get("name") or ""),
            "explanation": str(e.get("explanation") or ""),
        }
        for e in entries
        if e.get("name")
    ]
    return items or [
        {"name": "Achievement", "explanation": "Notable achievement or award"}
    ]


def _normalize_publications(raw: Any) -> list[dict[str, str]]:
    data = _parse_content(raw)
    if not data:
        return []
    entries = _extract_entries(data, "publications")
    items = [
        {
            "name": str(e.get("name") or ""),
            "publisher": str(e.get("publisher") or ""),
            "time": str(e.get("time") or ""),
            "link": str(e.get("link") or "") or "#",
        }
        for e in entries
        if e.get("name")
    ]
    return items or [
        {
            "name": "Publication Title",
            "publisher": "Journal or Conference",
            "time": "YYYY-MM",
            "link": "#",
        }
    ]


def _normalize_certifications(raw: Any) -> list[dict[str, str]]:
    data = _parse_content(raw)
    if not data:
        return []
    entries = _extract_entries(data, "certifications")
    return [
        {
            "name": str(e.get("name") or ""),
            "issuer": str(e.get("issuer") or ""),
            "date": str(e.get("date") or ""),
        }
        for e in entries
        if e.get("name")
    ]


def render_resume_tex(
    resume_content: dict[str, Any],
    portfolio_career_summary: dict[str, Any] | None = None,
    template_id: str | None = None,
) -> str:
    """Render a resume `.tex.j2` template with normalized and sanitized sections."""
    meta = RESUME_TEMPLATES.get(
        template_id or DEFAULT_RESUME_TEMPLATE_ID,
        RESUME_TEMPLATES[DEFAULT_RESUME_TEMPLATE_ID],
    )
    context = {
        "personal_information": _normalize_personal_info(
            resume_content.get("personal_information")
        ),
        "career_summary": _normalize_career_summary(
            resume_content.get("career_summary"), portfolio_career_summary
        ),
        "skills": _normalize_skills(resume_content.get("skills")),
        "work_experience": _normalize_work_experience(
            resume_content.get("work_experience")
        ),
        "education": _normalize_education(resume_content.get("education")),
        "projects": _normalize_projects(resume_content.get("projects")),
        "awards": _normalize_awards(resume_content.get("awards")),
        "publications": _normalize_publications(resume_content.get("publications")),
        "certifications": _normalize_certifications(
            resume_content.get("certifications")
        ),
    }
    return _get_jinja_env().get_template(meta["file"]).render(**context)


def render_cover_letter_tex(
    personal_info: dict[str, Any],
    company_name: str,
    job_title: str,
    content: str,
    template_id: str | None = None,
    closing: str = "Sincerely,",
    signature_path: str | None = None,
) -> str:
    """Render a cover letter `.tex.j2` template."""
    meta = COVER_LETTER_TEMPLATES.get(
        template_id or DEFAULT_COVER_LETTER_TEMPLATE_ID,
        COVER_LETTER_TEMPLATES[DEFAULT_COVER_LETTER_TEMPLATE_ID],
    )
    safe_sig = None
    if signature_path:
        cleaned = re.sub(r"[^A-Za-z0-9._-]", "", Path(str(signature_path)).name)
        safe_sig = cleaned or None

    context = {
        "personal_info": {
            "name": str(personal_info.get("name") or ""),
            "phone": str(personal_info.get("phone") or ""),
            "email": str(personal_info.get("email") or ""),
            "linkedin": str(personal_info.get("linkedin") or "#"),
            "github": str(personal_info.get("github") or "#"),
            "website": str(personal_info.get("website") or "#"),
            "address": str(personal_info.get("address") or ""),
        },
        "company_name": company_name,
        "job_title": job_title,
        "content": content,
        "closing": closing,
        "signature_path": safe_sig,
    }
    return _get_jinja_env().get_template(meta["file"]).render(**context)


async def compile_tex(latex_content: str, filename_stem: str = "document") -> bytes:
    """Compile LaTeX source into PDF bytes inside an isolated temporary directory."""
    options = list(settings.latex.compiler_options)
    if "-no-shell-escape" not in options:
        options.append("-no-shell-escape")

    with tempfile.TemporaryDirectory(prefix="yarba_tex_") as tmpdir:
        build_dir = Path(tmpdir)
        tex_path = build_dir / f"{filename_stem}.tex"
        tex_path.write_text(latex_content, encoding="utf-8")

        cmd = [settings.latex.compiler_path, *options, tex_path.name]

        def _run() -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                cmd,
                cwd=str(build_dir),
                capture_output=True,
                check=False,
                text=True,
                timeout=60,
            )

        result = await asyncio.to_thread(_run)
        pdf_path = tex_path.with_suffix(".pdf")
        if result.returncode != 0:
            logger.error(f"LaTeX compilation failed with code {result.returncode}")
            if not (pdf_path.exists() and pdf_path.stat().st_size > 0):
                stderr_tail = "\n".join(result.stderr.strip().splitlines()[-5:])
                raise RuntimeError(f"LaTeX compilation failed: {stderr_tail}")
            logger.warning(
                "PDF created despite non-zero pdflatex exit status; returning output"
            )

        if not pdf_path.exists():
            raise RuntimeError("PDF file was not created by LaTeX compiler")

        return pdf_path.read_bytes()
