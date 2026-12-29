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
        "name": "Classic",
        "description": "Timeless serif layout with centered header and traditional rules",
        "file": "resume/classic.tex.j2",
    },
    "editorial": {
        "id": "editorial",
        "name": "Editorial",
        "description": "Warm archival serif typography with subtle terracotta rules and calm whitespace",
        "file": "resume/editorial.tex.j2",
    },
    "minimal": {
        "id": "minimal",
        "name": "Minimal",
        "description": "Calm Scandinavian sans-serif with hairline dividers and crisp hierarchy",
        "file": "resume/minimal.tex.j2",
    },
    "modern": {
        "id": "modern",
        "name": "Modern",
        "description": "Contemporary sans-serif with navy primary headings and emerald dates",
        "file": "resume/modern.tex.j2",
    },
    "academic": {
        "id": "academic",
        "name": "Academic CV",
        "description": "Scholarly burgundy layout built for research, publications, and coursework",
        "file": "resume/academic.tex.j2",
    },
}

COVER_LETTER_TEMPLATES: dict[str, dict[str, str]] = {
    "standard": {
        "id": "standard",
        "name": "Classic",
        "description": "Traditional centered serif letter with generous margins",
        "file": "cover_letter/standard.tex.j2",
    },
    "editorial": {
        "id": "editorial",
        "name": "Editorial",
        "description": "Warm serif letter with refined left-aligned header and terracotta rule",
        "file": "cover_letter/editorial.tex.j2",
    },
    "minimal": {
        "id": "minimal",
        "name": "Minimal",
        "description": "Calm modern sans-serif letter with clean hairline dividers",
        "file": "cover_letter/minimal.tex.j2",
    },
    "modern": {
        "id": "modern",
        "name": "Modern",
        "description": "Crisp contemporary sans-serif with deep navy header rule",
        "file": "cover_letter/modern.tex.j2",
    },
}

DEFAULT_RESUME_TEMPLATE_ID = "classic"
DEFAULT_COVER_LETTER_TEMPLATE_ID = "standard"

VALID_LAYOUT_DENSITIES = frozenset({"normal", "compact"})

_LAYOUT_HYGIENE_PREAMBLE = (
    "\n% Prevent orphan role/project headings separated from their bullets\n"
    "\\IfFileExists{needspace.sty}{\\usepackage{needspace}}{\\providecommand{\\Needspace}[1]{}}\n"
    "\\clubpenalty=10000\n"
    "\\widowpenalty=10000\n"
    "\\displaywidowpenalty=10000\n"
    "\\setlist[itemize,1]{beginpenalty=10000}\n"
    "\\setlist[itemize,2]{before=\\nopagebreak[4], beginpenalty=10000, topsep=2pt, partopsep=0pt}\n"
)

_COMPACT_DENSITY_PREAMBLE = (
    "\n% Compact layout density overrides\n"
    "\\addtolength{\\topmargin}{-0.12in}\n"
    "\\addtolength{\\textheight}{0.24in}\n"
    "\\linespread{0.95}\n"
    "\\titlespacing*{\\section}{0pt}{11pt plus 2pt minus 1pt}{8.5pt plus 1pt minus 0.5pt}\n"
    "\\setlist[itemize,1]{beginpenalty=10000, topsep=2pt, partopsep=0pt, parsep=2pt, itemsep=5pt}\n"
    "\\setlist[itemize,2]{before=\\nopagebreak[4], beginpenalty=10000, topsep=1pt, partopsep=0pt, parsep=0pt, itemsep=0pt}\n"
)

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


def _normalize_sections(raw: Any) -> list[dict[str, Any]]:
    data = _parse_content(raw)
    if not isinstance(data, list):
        return []

    normalized: list[dict[str, Any]] = []
    ordered = sorted(
        enumerate(data),
        key=lambda pair: (
            int(pair[1].get("order", pair[0]))
            if isinstance(pair[1], dict)
            else pair[0],
            pair[0],
        ),
    )

    for _, raw_section in ordered:
        if not isinstance(raw_section, dict):
            continue
        if raw_section.get("enabled") is False:
            continue

        title = str(raw_section.get("title") or "").strip()
        layout = str(raw_section.get("layout") or "").strip()
        if not title or layout not in {
            "summary",
            "grouped_tags",
            "timeline",
            "bullets",
        }:
            continue

        if layout == "summary":
            text = str(raw_section.get("text") or "").strip()
            if not text:
                continue
            normalized.append({"title": title, "layout": "summary", "text": text})
            continue

        if layout == "grouped_tags":
            groups: list[dict[str, str]] = []
            for raw_group in raw_section.get("groups") or []:
                if not isinstance(raw_group, dict):
                    continue
                label = str(raw_group.get("label") or "").strip()
                raw_tags = raw_group.get("tags") or []
                tags = [str(t).strip() for t in raw_tags if str(t).strip()]
                if label and tags:
                    groups.append({"label": label, "tags_text": ", ".join(tags)})
            if not groups:
                continue
            normalized.append(
                {"title": title, "layout": "grouped_tags", "groups": groups}
            )
            continue

        entries: list[dict[str, Any]] = []
        for raw_entry in raw_section.get("entries") or []:
            if not isinstance(raw_entry, dict):
                continue
            entry_title = str(raw_entry.get("title") or "").strip()
            subtitle = str(raw_entry.get("subtitle") or "").strip()
            location = str(raw_entry.get("location") or "").strip()
            period = str(raw_entry.get("period") or "").strip()
            url = str(raw_entry.get("url") or "").strip()
            meta = str(raw_entry.get("meta") or "").strip()
            description = str(raw_entry.get("description") or "").strip()
            bullets = [
                str(b).strip()
                for b in (raw_entry.get("bullets") or [])
                if str(b).strip()
            ]
            if not any((entry_title, subtitle, description, bullets)):
                continue
            entries.append(
                {
                    "title": entry_title,
                    "subtitle": subtitle,
                    "location": location,
                    "period": period,
                    "url": url,
                    "meta": meta,
                    "description": description,
                    "bullets": bullets,
                }
            )
        if not entries:
            continue
        normalized.append({"title": title, "layout": layout, "entries": entries})

    return normalized


def render_resume_tex(
    resume_content: dict[str, Any],
    template_id: str | None = None,
    layout_density: str = "normal",
) -> str:
    """Render a resume `.tex.j2` template with normalized and sanitized dynamic sections."""
    meta = RESUME_TEMPLATES.get(
        template_id or DEFAULT_RESUME_TEMPLATE_ID,
        RESUME_TEMPLATES[DEFAULT_RESUME_TEMPLATE_ID],
    )
    context = {
        "personal_information": _normalize_personal_info(
            resume_content.get("personal_information")
        ),
        "sections": _normalize_sections(resume_content.get("sections")),
    }
    rendered = _get_jinja_env().get_template(meta["file"]).render(**context)
    if "\\begin{document}" in rendered:
        preamble = _LAYOUT_HYGIENE_PREAMBLE
        if layout_density == "compact":
            preamble += _COMPACT_DENSITY_PREAMBLE
        rendered = rendered.replace(
            "\\begin{document}",
            f"{preamble}\\begin{{document}}",
            1,
        )
    return rendered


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
            "linkedin": str(personal_info.get("linkedin") or ""),
            "github": str(personal_info.get("github") or ""),
            "website": str(personal_info.get("website") or ""),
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
