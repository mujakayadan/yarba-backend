"""Prepare JSON data for trusted Typst templates."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

RESUME_TEMPLATES: dict[str, dict[str, str]] = {
    "classic": {
        "id": "classic",
        "name": "Classic",
        "description": "Timeless serif layout with centered header and traditional rules",
    },
    "editorial": {
        "id": "editorial",
        "name": "Editorial",
        "description": "Warm archival serif typography with subtle terracotta rules and calm whitespace",
    },
    "minimal": {
        "id": "minimal",
        "name": "Minimal",
        "description": "Calm Scandinavian sans-serif with hairline dividers and crisp hierarchy",
    },
    "modern": {
        "id": "modern",
        "name": "Modern",
        "description": "Contemporary sans-serif with navy primary headings and emerald dates",
    },
    "academic": {
        "id": "academic",
        "name": "Academic CV",
        "description": "Scholarly burgundy layout built for research, publications, and coursework",
    },
}

COVER_LETTER_TEMPLATES: dict[str, dict[str, str]] = {
    "standard": {
        "id": "standard",
        "name": "Classic",
        "description": "Traditional centered serif letter with generous margins",
    },
    "editorial": {
        "id": "editorial",
        "name": "Editorial",
        "description": "Warm serif letter with refined left-aligned header and terracotta rule",
    },
    "minimal": {
        "id": "minimal",
        "name": "Minimal",
        "description": "Calm modern sans-serif letter with clean hairline dividers",
    },
    "modern": {
        "id": "modern",
        "name": "Modern",
        "description": "Crisp contemporary sans-serif with deep navy header rule",
    },
}

DEFAULT_RESUME_TEMPLATE_ID = "classic"
DEFAULT_COVER_LETTER_TEMPLATE_ID = "standard"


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
        except json.JSONDecodeError, TypeError, ValueError:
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
            url = _web_url(str(raw_entry.get("url") or "").strip())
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


def _web_url(value: str) -> str:
    try:
        url = urlsplit(value)
        if (
            url.scheme in {"https", "http"}
            and url.hostname
            and not any(c.isspace() for c in value)
        ):
            return value
    except ValueError:
        return ""
    return ""


def _header(info: dict[str, str]) -> dict[str, Any]:
    contacts = []
    for key, label in (
        ("phone", ""),
        ("email", ""),
        ("linkedin", "LinkedIn"),
        ("github", "GitHub"),
        ("website", "Website"),
        ("address", ""),
    ):
        value = str(info.get(key) or "").strip()
        if not value or value == "#":
            continue
        url = ""
        if label:
            url = _web_url(value)
            if not url:
                continue
        elif key == "phone":
            url = "tel:" + value
        elif key == "email":
            url = "mailto:" + value
        contacts.append({"kind": key, "label": label or value, "url": url})
    return {
        "name": info.get("full_name") or info.get("name") or "",
        "contacts": contacts,
    }


def render_resume_input(
    resume_content: dict[str, Any],
    template_id: str | None = None,
    layout_density: str = "normal",
) -> str:
    relaxed_page = resume_content.get("relaxed_page")
    compression = resume_content.get("compression")
    if compression not in (0.25, 0.5, 0.75):
        compression = 1.0
    return json.dumps(
        {
            "kind": "resume",
            "style": template_id
            if template_id in RESUME_TEMPLATES
            else DEFAULT_RESUME_TEMPLATE_ID,
            "relaxed_page": relaxed_page if relaxed_page in (1, 2) else 0,
            "compression": compression if layout_density == "compact" else 0,
            "spacious": layout_density == "normal"
            and resume_content.get("spacious") is True,
            "header": _header(
                _normalize_personal_info(resume_content.get("personal_information"))
                or {}
            ),
            "sections": _normalize_sections(resume_content.get("sections")),
        }
    )


def render_cover_letter_input(
    personal_info: dict[str, Any],
    company_name: str,
    job_title: str,
    content: str,
    template_id: str | None = None,
    closing: str = "Sincerely,",
) -> str:
    return json.dumps(
        {
            "kind": "cover_letter",
            "style": template_id
            if template_id in COVER_LETTER_TEMPLATES
            else DEFAULT_COVER_LETTER_TEMPLATE_ID,
            "header": _header(personal_info),
            "company": company_name,
            "job": job_title,
            "body": content.splitlines(),
            "closing": closing,
        }
    )


async def _run_typst(document: str, *args: str) -> bytes:
    """Keep the compiler off the event loop and terminate runaway builds."""
    worker = Path(__file__).with_name("compile_pdf.py")
    try:
        result = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-I", str(worker), *args],
            input=document.encode(),
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("Typst compiler unavailable or timed out") from exc
    if result.returncode or not isinstance(result.stdout, bytes) or not result.stdout:
        raise RuntimeError("Typst compilation failed")
    return result.stdout


async def compile_document(document: str) -> bytes:
    pdf = await _run_typst(document)
    if not pdf.startswith(b"%PDF-"):
        raise RuntimeError("Typst compilation failed")
    return pdf


async def fit_skill_rows(
    groups: list[dict[str, Any]], template_id: str | None, *, limit: int
) -> None:
    """Measure all ranked rows in one isolated pass before freezing the selected tags."""
    if not groups:
        return
    style = (
        template_id if template_id in RESUME_TEMPLATES else DEFAULT_RESUME_TEMPLATE_ID
    )
    document = json.dumps({"style": style, "groups": groups})
    rows = json.loads(await _run_typst(document, "--skills"))
    # Remove the lowest-priority tail that leaves the fullest remaining row.
    for _ in range(sum(map(len, rows)) - limit):
        fullest = max((row for row in rows if len(row) > 1), key=lambda row: row[-2][1])
        fullest.pop()
    for group, row in zip(groups, rows, strict=True):
        group["tags"] = [group["tags"][i] for i, _ in row]
