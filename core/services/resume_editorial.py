"""Review resolved evidence without changing the underlying Career Graph."""

import re
from collections import Counter
from typing import Any

from core.models.profile import PromptPreferences
from core.schemas.resume_schemas import InvalidEvidence, ResumeOutputSchema
from core.services.resume_projects import is_project_section
from core.services.resume_summary import compose_summary, summary_opening
from core.typst.renderer import fit_skill_rows

Section = dict[str, Any]
_RESULT = re.compile(
    r"\b(improv\w*|increas\w*|reduc\w*|cut|lift\w*|sav\w*|accelerat\w*|grew|boost\w*)\b",
    re.I,
)
_MEASURE = re.compile(
    r"[$€£]\d[\d,.]*|\d+(?:[.,]\d+)*(?:%|\+|x\b|\s?(?:ms|seconds?|minutes?|hours?|days?|weeks?|months?|years?|million|billion|accounts?|users?)\b)|\d{1,3}(?:,\d{3})+"
)
_OWNER = re.compile(
    r"\b(led|owned|designed|architected|directed|launched|established)\b", re.I
)
_EDUCATION = re.compile(r"education|coursework|academic|degrees", re.I)


_STOP_WORDS = frozenset(
    "and for with from the that into are our using this will a in on of to as an by is or at we you".split()
)


class EvidenceReferences:
    """Short, request-local references keep opaque IDs out of model output."""

    def __init__(self, portfolio: Section):
        self._refs: dict[tuple[str, str], str] = {}
        self._ids: dict[str, str] = {}
        for section in portfolio.get("sections", []):
            self._add("s", section["id"])
            for entry in section.get("entries", []):
                self._add("e", entry["entry_id"])
                for key in entry["bullet_ids"]:
                    self._add("b", key)

    def _add(self, kind: str, key: str) -> None:
        ref = f"{kind}{len(self._ids) + 1}"
        self._refs[kind, key] = ref
        self._ids[ref] = key

    def encode(self, data: Section) -> Section:
        sections = []
        for source in data.get("sections", []):
            if source["layout"] == "summary":
                sections.append(source)
                continue
            if ("s", source.get("id")) not in self._refs:
                continue
            entries = [
                {
                    **entry,
                    "entry_id": self._refs["e", entry["entry_id"]],
                    "bullet_ids": [self._refs["b", key] for key in entry["bullet_ids"]],
                }
                for entry in source.get("entries", [])
            ]
            sections.append(
                {**source, "id": self._refs["s", source["id"]], "entries": entries}
            )
        encoded = {**data, "sections": sections}
        encoded.pop("project_ranking", None)
        return encoded

    def decode(self, output: ResumeOutputSchema) -> ResumeOutputSchema:
        result = output.model_copy(deep=True)
        try:
            for section in result.sections:
                section.section_id = self._ids[section.section_id]
                for entry in section.entries:
                    entry.entry_id = self._ids[entry.entry_id]
                    entry.bullet_ids = [self._ids[key] for key in entry.bullet_ids]
        except KeyError:
            raise InvalidEvidence("Unknown evidence reference") from None
        return result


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


_TOKEN = re.compile(
    r"https?://\S+|[-+]?[$€£]?\d+(?:[,.]\d+)*(?:%|\+|[a-z]+)?|[\w+#]+(?:[-./][\w+#]+)*",
    re.I,
)
_COMPARISON = re.compile(r"\b(?:from|to|by|under|over)\s+[$€£]?\d+(?:[.,]\d+)*%?")
_QUALIFIER = re.compile(
    r"\b(?:not|never|only|unless|except|without|limited|assisted|helped|supported|estimated|projected|potential|approximately|pilot|prototype|proposed|up to|at most|at least|less than|more than)\b",
    re.I,
)


def _supported(source: str, excerpt: str) -> bool:
    """Accept deletions only, keeping attribution, qualifiers and measured results."""
    if not 35 <= len(excerpt) <= 165 or not excerpt.isprintable():
        return False
    if re.search(
        r"[<>{}\[\]…]|\.{3}|(?:,|:|;|\b(?:and|for|with|by|to|on|using))\.?$",
        excerpt,
        re.I,
    ):
        return False
    original = source.casefold()
    shortened = excerpt.casefold()
    tokens = _TOKEN.findall(shortened)
    words = _TOKEN.findall(original)
    if not tokens or not words or tokens[0] != words[0]:
        return False
    remaining = iter(words)
    if not all(word in remaining for word in tokens):
        return False
    if _COMPARISON.findall(original) != _COMPARISON.findall(shortened):
        return False
    if _QUALIFIER.findall(original) != _QUALIFIER.findall(shortened):
        return False
    if _MEASURE.findall(original) != _MEASURE.findall(shortened):
        return False
    if _RESULT.search(original) and not _RESULT.search(shortened):
        return False
    return all(
        url in excerpt for url in re.findall(r"https?://\S+|\b10\.\d{4,9}/\S+", source)
    )


def _concise(text: str, suggestion: str = "", prior: str = "") -> str:
    if len(text) <= 150 and "\n" not in text:
        return text
    for excerpt in (suggestion, prior):
        if excerpt and len(excerpt) < len(text) and _supported(text, excerpt):
            return excerpt.rstrip(".") + "."
    clean = " ".join(text.split())
    simple = re.sub(r" \([^()]*\)", "", clean)
    head = re.split(
        r"(?<=\.)\s+(?=[A-Z])|; |, (?:with|including|alongside|using|covering|spanning|supporting) ",
        simple,
        maxsplit=1,
    )[0]
    # An evidence ID recovered during fitting might have no proposed excerpt.
    # Drop a subordinate implementation clause while retaining the result.
    result = re.sub(
        r" in which [^;]+?(?=, (?:lifting|reducing|increasing|improving|saving)\b)",
        "",
        simple,
        count=1,
    )
    # A migration's implementation details can separate its subject from its impact.
    impact = re.sub(
        r" (?:from [^.;]+? (?:into|to)|using|with|involving) [^.;]+?(?=, (?:serving|supporting|handling|processing|lifting|reducing|increasing|improving|saving)\b)",
        "",
        simple,
        count=1,
    )
    scale = re.sub(
        r" (?:on|using|via) [^,;.]+(?:schema|stack|infrastructure|backend|platform)\.?$",
        "",
        impact,
    )
    for candidate in (scale, impact, simple, result, head):
        if len(candidate) < len(clean) and _supported(clean, candidate):
            return candidate.rstrip(".") + "."
    return clean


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


_SOFT_SKILLS = {
    "leadership",
    "team leadership",
    "teamwork",
    "communication",
    "stakeholder management",
    "problem solving",
    "time management",
}
_SKILL_KEYS = {
    "ci/cd pipelines": "ci/cd",
    "amazon sagemaker": "sagemaker",
    "amazon web services": "aws",
    "amazon s3": "aws s3",
}


def _review_skills(
    sections: list[Section], job: set[str], manual: dict | None, pages: int | None
) -> None:
    groups = [g for s in sections if s["layout"] == "grouped_tags" for g in s["groups"]]
    depth = Counter(
        term
        for section in sections
        for entry in section.get("entries", [])
        for bullet in entry["bullets"]
        for term in _terms(bullet)
    )

    def priority(pair: tuple[int, str]) -> tuple[int, int]:
        terms = _terms(pair[1])
        return len(terms & job), min((depth[t] for t in terms), default=0)

    ranked = [(i, tag) for i, group in enumerate(groups) for tag in group["tags"]]
    ranked.sort(key=priority, reverse=True)
    seen: set[str] = set()
    kept: dict[int, list[str]] = {}

    def cap(field: str, fallback: int) -> int:
        value = manual.get(field) if manual else None
        return value if type(value) is int and value >= 0 else fallback

    max_groups = (
        cap("max_categories", len(groups))
        if manual is not None
        else (4 if pages == 1 else 7)
    )
    per_group = cap("max_per_category", len(ranked)) if manual is not None else 12
    for i, tag in ranked:
        key = tag.strip().casefold()
        if manual is None:
            if key in _SOFT_SKILLS and not _terms(key) & job:
                continue
            key = _SKILL_KEYS.get(key, key)
        if not key or key in seen:
            continue
        if i not in kept and len(kept) >= max_groups:
            continue
        if len(kept.get(i, [])) >= per_group:
            continue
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
    excerpts: dict[str, str],
    previous: dict[str, str],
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
        ordered = (
            entry["bullet_ids"]
            if is_project_section(section)
            else sorted(chosen, key=scores.__getitem__, reverse=True)
        )
        for key in ordered:
            line = _concise(
                lines[key].strip(), excerpts.get(key, "").strip(), previous.get(key, "")
            )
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
    previous: dict | None = None,
) -> dict:
    job = _terms(description)
    manual = (
        preferences if preferences and preferences.selection_mode == "manual" else None
    )
    content = output.resolve(portfolio, manual=manual is not None)
    sections = content["sections"]
    prior = {
        key: text
        for section in (previous or {}).get("sections", [])
        for entry in section.get("entries", [])
        for key, text in zip(
            entry.get("bullet_ids", []), entry.get("bullets", []), strict=False
        )
        if isinstance(text, str) and len(text) <= 165
    }
    excerpts = {
        key: value
        for choice in output.sections
        for pick in choice.entries
        if len(pick.excerpts) == len(pick.bullet_ids)
        for key, value in zip(pick.bullet_ids, pick.excerpts, strict=True)
    }
    available = {
        s["id"]: s for s in portfolio.get("sections", []) if s.get("enabled", True)
    }
    for section in sections:
        if _section_order(section) in (1, 3):
            _review_entries(
                section, available[section["id"]], excerpts, prior, job, manual, pages
            )
    _review_skills(sections, job, manual.skills if manual else None, pages)
    sections[:] = [s for s in sections if s["layout"] != "grouped_tags" or s["groups"]]
    if not sections:
        raise InvalidEvidence("No verified evidence selected")
    if any(_section_order(s) == 1 and s["entries"] for s in sections):
        sections.sort(key=_section_order)
    for index, section in enumerate(sections):
        section["order"] = index
    return content


async def prepare_selection(
    output: ResumeOutputSchema,
    portfolio: dict,
    description: str,
    pages: int | None,
    preferences: PromptPreferences | None,
    template_id: str | None,
    previous: dict | None = None,
) -> dict:
    summary = compose_summary(summary_opening(portfolio), output.summary)
    output = output.model_copy(update={"summary": summary})
    content = review_selection(
        output, portfolio, description, pages, preferences, previous
    )
    if not preferences or preferences.selection_mode != "manual":
        groups = [
            group
            for section in content["sections"]
            if section["layout"] == "grouped_tags"
            for group in section["groups"]
        ]
        await fit_skill_rows(groups, template_id, limit=25 if pages == 1 else 45)
    return content
