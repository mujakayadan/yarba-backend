"""Review resolved evidence without changing the underlying Career Graph."""

import re
from typing import Any

from core.models.profile import PromptPreferences
from core.schemas.resume_schemas import ResumeOutputSchema

Section = dict[str, Any]
_RESULT = re.compile(
    r"\b(improv\w*|increas\w*|reduc\w*|cut|lift\w*|sav\w*|accelerat\w*|grew|boost\w*)\b",
    re.I,
)
_MEASURE = re.compile(r"\d(?:\.\d+)?(?:%|x\b|ms\b)|\d,\d{3}|\d{3,}\+")
_OWNER = re.compile(
    r"\b(led|owned|designed|architected|directed|launched|established)\b", re.I
)
_EDUCATION = re.compile(r"education|coursework|academic|degrees", re.I)


_STOP_WORDS = frozenset(
    "and for with from the that into are our using this will a in on of to as an by is or at we you".split()
)


def _terms(text: str) -> set[str]:
    return set(re.findall(r"[\w+#]+", text.casefold())) - _STOP_WORDS


def _rank(text: str, job: set[str]) -> int:
    overlap = len(_terms(text) & job)
    result = bool(_RESULT.search(text))
    measured = bool(_MEASURE.search(text))
    return (
        3 * min(4, overlap)
        + 4 * result
        + 4 * measured
        + 4 * (result and measured)
        + 2 * bool(_OWNER.search(text))
        - min(3, len(text) // 180)
    )


def _concise(text: str) -> str:
    """Use a complete opening sentence only when it retains the outcome."""
    if len(text) <= 180:
        return text
    # Keep qualifiers, links and measured outcomes attached to the claim.
    parts = re.split(r"(?<=\.)\s+(?=[A-Z])|; (?=(?:[^,;]*,){3})", text, maxsplit=1)
    if len(parts) == 2:
        head, tail = parts
        if (
            len(head) >= 75
            and not _RESULT.search(tail)
            and not re.search(
                r"\d|https?://|\b(?:but|except|however|only|not|never|limited|although|unless)\b",
                tail,
                re.I,
            )
        ):
            return head.rstrip(".") + "."
    return text


def _section_order(section: Section) -> int:
    match section["layout"]:
        case "summary":
            return 0
        case "timeline":
            return 4 if _EDUCATION.search(section["title"]) else 1
        case "grouped_tags":
            return 2
        case _:
            return 3


def _review_skills(
    sections: list[Section], job: set[str], manual: dict | None, pages: int | None
) -> None:
    groups = [g for s in sections if s["layout"] == "grouped_tags" for g in s["groups"]]
    limit = 20 if pages == 1 else 35
    ranked = [(i, tag) for i, group in enumerate(groups) for tag in group["tags"]]
    ranked.sort(key=lambda pair: len(_terms(pair[1]) & job), reverse=True)
    seen: set[str] = set()
    kept: dict[int, list[str]] = {}

    def cap(field: str, fallback: int) -> int:
        value = manual.get(field) if manual else None
        return value if type(value) is int and value >= 0 else fallback

    max_groups = cap("max_categories", len(groups))
    per_group = cap("max_per_category", len(ranked))
    for i, tag in ranked:
        key = tag.strip().casefold()
        if not key or key in seen:
            continue
        if manual is not None:
            if i not in kept and len(kept) >= max_groups:
                continue
            if len(kept.get(i, [])) >= per_group:
                continue
        elif len(seen) >= limit:
            break
        kept.setdefault(i, []).append(tag)
        seen.add(key)
    for i, group in enumerate(groups):
        group["tags"] = kept.get(i, [])
    for section in sections:
        if section["layout"] == "grouped_tags":
            section["groups"] = [g for g in section["groups"] if g["tags"]]


def _review_entries(
    section: Section,
    source: Section,
    job: set[str],
    manual: PromptPreferences | None,
    pages: int | None,
) -> None:
    work = _section_order(section) == 1
    entries = {e["entry_id"]: e for e in source["entries"]}
    selected = section["entries"]
    scores: dict[str, int] = {}
    results: dict[str, str] = {}
    for entry_id, entry in entries.items():
        for key, line in zip(entry["bullet_ids"], entry["bullets"], strict=True):
            score = _rank(line, job)
            scores[key] = score
            if work and _RESULT.search(line) and (_MEASURE.search(line) or score >= 8):
                if entry_id not in results or score > scores[results[entry_id]]:
                    results[entry_id] = key

    # Keep a small, stable set of relevant results even if a pass omits the role.
    if work and not manual:
        included = {e["entry_id"] for e in selected}
        strongest = sorted(results, key=lambda k: scores[results[k]], reverse=True)
        for entry_id in strongest[: 1 if pages == 1 else 2]:
            key = results[entry_id]
            if entry_id in included or scores[key] < 12:
                continue
            entry = entries[entry_id]
            line = entry["bullets"][entry["bullet_ids"].index(key)]
            if not (_terms(entry["title"] + " " + line) & job):
                continue
            selected.append({**entry, "bullet_ids": [key], "bullets": [line]})
        if len(selected) > len(included):
            positions = {key: i for i, key in enumerate(entries)}
            selected.sort(key=lambda e: positions[e["entry_id"]])

    for entry in selected:
        entry_id = entry["entry_id"]
        original = entries[entry_id]
        lines = dict(zip(original["bullet_ids"], original["bullets"], strict=True))
        chosen = sorted(entry["bullet_ids"], key=scores.__getitem__, reverse=True)
        best = results.get(entry_id)
        if best and (chosen or not manual) and best not in chosen:
            chosen = [best, *chosen[:-1]]
        ids = []
        bullets = []
        used: set[str] = set()
        for key in sorted(chosen, key=scores.__getitem__, reverse=True):
            line = _concise(lines[key].strip())
            if line and line.casefold() not in used:
                ids.append(key)
                bullets.append(line)
                used.add(line.casefold())
        entry.update(bullet_ids=ids, bullets=bullets)


def review_selection(
    output: ResumeOutputSchema,
    portfolio: dict,
    description: str,
    pages: int | None,
    preferences: PromptPreferences | None,
) -> dict:
    content = output.resolve(portfolio)
    sections = content["sections"]
    job = _terms(description)
    manual = (
        preferences if preferences and preferences.selection_mode == "manual" else None
    )
    _review_skills(sections, job, manual.skills if manual else None, pages)
    available = {
        s["id"]: s for s in portfolio.get("sections", []) if s.get("enabled", True)
    }
    for section in sections:
        if _section_order(section) in (1, 3):
            _review_entries(section, available[section["id"]], job, manual, pages)
    sections[:] = [s for s in sections if s["layout"] != "grouped_tags" or s["groups"]]
    if not sections:
        raise ValueError("No verified evidence selected")
    if any(_section_order(s) == 1 and s["entries"] for s in sections):
        sections.sort(key=_section_order)
    for index, section in enumerate(sections):
        section["order"] = index
    return content
