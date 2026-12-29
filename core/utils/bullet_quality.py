"""Deterministic Bullet Quality Rubric for portfolio entries and resumes."""

from __future__ import annotations

import re
from typing import Any, Literal

IssueKind = Literal[
    "too_short",
    "too_long",
    "multi_sentence",
    "weak_verb",
    "fluff",
    "low_specificity",
    "formatting",
    "broken_grammar",
    "duplicate",
    "entry_bullet_count",
    "empty_body",
]

IssueSeverity = Literal["error", "warning", "info"]

IDEAL_MIN_WORDS = 14
IDEAL_MAX_WORDS = 28
TOO_SHORT_WORDS = 10
TOO_LONG_WORDS = 32
MAX_PROJECT_BULLETS = 5
MAX_ROLE_BULLETS = 12

# Weak opening verbs/phrases (checked case-insensitively at the start of a bullet)
_WEAK_OPENERS: tuple[str, ...] = (
    "was responsible for",
    "were responsible for",
    "responsible for",
    "worked on",
    "working on",
    "helped with",
    "helped to",
    "helped",
    "assisted with",
    "assisted in",
    "assisted",
    "utilized",
    "utilizing",
    "employed",
    "employing",
    "leveraged",
    "leveraging",
    "participated in",
    "involved in",
    "tasked with",
    "dealt with",
    "handled",
    "used",
    "made",
    "did",
)

_WEAK_OPENER_RE = re.compile(
    r"^(?:" + "|".join(re.escape(p) for p in _WEAK_OPENERS) + r")\b",
    re.IGNORECASE,
)

_FIRST_PERSON_RE = re.compile(r"^(?:i|my|we|our)\b", re.IGNORECASE)

# Fluff / cliche phrases
_FLUFF_PHRASES: tuple[str, ...] = (
    "for optimal performance",
    "optimal performance",
    "for scalability and maintainability",
    "scalability and maintainability",
    "streamlining workflows",
    "streamlined workflows",
    "streamline workflows",
    "seamless",
    "seamlessly",
    "robust",
    "cutting-edge",
    "cutting edge",
    "user-friendly",
    "user friendly",
    "state-of-the-art",
    "state of the art",
    "best-in-class",
    "world-class",
    "synergy",
    "holistic",
    "fast-paced environment",
    "results-driven",
    "proven track record",
    "next-generation",
    "various technologies",
    "enhancing overall",
    "ensuring high quality",
)

_FLUFF_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (phrase, re.compile(r"\b" + re.escape(phrase) + r"\b", re.IGNORECASE))
    for phrase in _FLUFF_PHRASES
)

# Multi-sentence detection: period/exclamation/question followed by whitespace and uppercase letter,
# ignoring common abbreviations and version/domain tokens.
_ABBREV_PREFIX_RE = re.compile(
    r"(?:\b(?:e\.g|i\.e|etc|vs|dr|mr|mrs|ms|prof|sr|jr|u\.s|u\.k|inc|ltd|corp|co|no|fig|approx|st|v\d+)|[A-Za-z]\.[A-Za-z])$",
    re.IGNORECASE,
)
_SENTENCE_SPLIT_RE = re.compile(r"([.!?])\s+(?=[A-Z])")

# Specificity indicators: numbers/metrics or concrete tools/technologies
_METRIC_RE = re.compile(
    r"(?:\b\d+(?:[.,]\d+)?(?:\s*[%xXkKmMbB+]|\s*(?:ms|s|sec|secs|seconds|min|mins|hrs|hours|days|weeks|months|years|users|requests|req/s|rps|qps|gb|mb|tb|kb|px|fps|loc|endpoints|services|pipelines|models|tests|prs|commits|clients|customers|teams|engineers|nodes|pods|gpus|cpus))?\b|\$\d[\d,.]*[kKmMbB]?)"
)

_KNOWN_TOOLS: frozenset[str] = frozenset(
    {
        "python",
        "typescript",
        "javascript",
        "java",
        "kotlin",
        "swift",
        "rust",
        "golang",
        "go",
        "c++",
        "c#",
        "ruby",
        "php",
        "scala",
        "sql",
        "nosql",
        "bash",
        "shell",
        "html",
        "css",
        "sass",
        "tailwind",
        "react",
        "nextjs",
        "next.js",
        "vue",
        "angular",
        "svelte",
        "node",
        "node.js",
        "nodejs",
        "express",
        "fastapi",
        "django",
        "flask",
        "spring",
        "rails",
        "laravel",
        "graphql",
        "grpc",
        "rest",
        "websocket",
        "websockets",
        "postgres",
        "postgresql",
        "mysql",
        "sqlite",
        "mongodb",
        "redis",
        "elasticsearch",
        "dynamodb",
        "cassandra",
        "snowflake",
        "bigquery",
        "kafka",
        "rabbitmq",
        "celery",
        "airflow",
        "spark",
        "dbt",
        "docker",
        "kubernetes",
        "k8s",
        "terraform",
        "ansible",
        "jenkins",
        "github",
        "gitlab",
        "aws",
        "gcp",
        "azure",
        "s3",
        "ec2",
        "ecs",
        "eks",
        "lambda",
        "cloudfront",
        "cloudflare",
        "vercel",
        "nginx",
        "linux",
        "pytorch",
        "tensorflow",
        "keras",
        "scikit-learn",
        "sklearn",
        "pandas",
        "numpy",
        "langchain",
        "langgraph",
        "litellm",
        "openai",
        "anthropic",
        "huggingface",
        "vllm",
        "onnx",
        "cuda",
        "triton",
        "mlflow",
        "wandb",
        "pytest",
        "jest",
        "playwright",
        "cypress",
        "vitest",
        "prometheus",
        "grafana",
        "datadog",
        "sentry",
        "opentelemetry",
        "oauth",
        "jwt",
        "stripe",
        "twilio",
        "firebase",
        "supabase",
        "prisma",
        "beanie",
        "pydantic",
        "sqlalchemy",
        "alembic",
        "vite",
        "webpack",
        "mcp",
        "rag",
        "llm",
        "llms",
        "ci/cd",
        "api",
        "apis",
        "sdk",
        "cli",
        "etl",
        "orm",
        "sso",
    }
)

# CamelCase / PascalCase / uppercase acronyms (e.g. FastAPI, PyTorch, S3, gRPC, OAuth2)
_TECH_TOKEN_RE = re.compile(
    r"\b(?:[A-Z]{2,}[0-9]*|[a-z]+[A-Z][A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*|[A-Za-z]+\.[a-z]{2,4})\b"
)

# Broken grammar patterns
_BROKEN_GRAMMAR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Use 'an' before vowel-sound acronyms like AI/ML/API/LLM/AWS/SQL",
        re.compile(
            r"\ba\s+(?:AI|ML|API|LLM|AWS|SQL|SDK|HTTP|HTML|NLP|ETL|ORM|MVP|SLA|SSO|IAM|S3|EC2|ECS|EKS|R&D)\b"
        ),
    ),
    ("Awkward phrasing 'and with'", re.compile(r"\band\s+with\b", re.IGNORECASE)),
    (
        "Repeated word",
        re.compile(r"\b(the|to|for|in|with|a|an|and|of|on)\s+\1\b", re.IGNORECASE),
    ),
    (
        "Use 'an' before vowel-starting word",
        re.compile(
            r"\ba\s+(?!(?:user|users|unified|uniform|uniformly|unique|unit|units|universal|university|url|urls|ui|ux|use|useful|usable|usage|utility|utilities|one|once|european)\b)[aeiou][a-z]{2,}\b",
            re.IGNORECASE,
        ),
    ),
)

_LEADING_MARKER_RE = re.compile(r"^\s*(?:[-*•▪◦‣–—]+|\d+[.)])\s+")
_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:[-'./+][A-Za-z0-9]+)*")
_NORMALIZE_DEDUP_RE = re.compile(r"[^a-z0-9\s]+")

_DEDUCTIONS: dict[str, int] = {
    "too_short": 25,
    "too_long": 15,
    "multi_sentence": 15,
    "weak_verb": 20,
    "fluff": 15,
    "low_specificity": 15,
    "broken_grammar": 20,
    "formatting": 10,
    "duplicate": 25,
}


def _count_words(text: str) -> int:
    return len(_WORD_RE.findall(text))


def _has_multi_sentence(text: str) -> bool:
    for match in _SENTENCE_SPLIT_RE.finditer(text):
        prefix = text[: match.start()].rstrip()
        if _ABBREV_PREFIX_RE.search(prefix):
            continue
        return True
    return False


def _has_specificity(text: str) -> bool:
    if _METRIC_RE.search(text):
        return True
    words_lower = {w.lower() for w in _WORD_RE.findall(text)}
    if words_lower & _KNOWN_TOOLS:
        return True
    # Check tech tokens after the first word (so the leading capitalized verb doesn't count)
    parts = text.split(None, 1)
    rest = parts[1] if len(parts) > 1 else ""
    if _TECH_TOKEN_RE.search(rest):
        return True
    return False


def _normalize_for_dedup(text: str) -> str:
    cleaned = _NORMALIZE_DEDUP_RE.sub(" ", text.lower())
    return " ".join(cleaned.split())


def _token_jaccard(a: str, b: str) -> float:
    tokens_a = set(a.split())
    tokens_b = set(b.split())
    if not tokens_a or not tokens_b:
        return 0.0
    union = tokens_a | tokens_b
    return len(tokens_a & tokens_b) / len(union)


def audit_bullet(text: str, *, index: int = 0) -> dict[str, Any]:
    """Audit a single resume/portfolio bullet against the deterministic rubric."""
    raw = text if isinstance(text, str) else str(text or "")
    stripped = raw.strip()
    word_count = _count_words(stripped)
    issues: list[dict[str, Any]] = []

    if not stripped:
        issues.append(
            {
                "kind": "too_short",
                "severity": "error",
                "message": "Bullet is empty; write 14–28 words describing action, mechanism, and outcome.",
                "match": None,
            }
        )
        return {
            "index": index,
            "text": raw,
            "word_count": 0,
            "score": 0,
            "issues": issues,
        }

    # 1. Formatting hygiene
    formatting_hits = 0
    if _LEADING_MARKER_RE.match(raw):
        issues.append(
            {
                "kind": "formatting",
                "severity": "warning",
                "message": "Remove leading bullet marker or numbering; bullets are rendered automatically.",
                "match": raw[:6].strip(),
            }
        )
        formatting_hits += 1

    clean_for_checks = _LEADING_MARKER_RE.sub("", stripped).strip()
    first_alpha = next((ch for ch in clean_for_checks if ch.isalpha()), None)
    if first_alpha is not None and first_alpha.islower():
        issues.append(
            {
                "kind": "formatting",
                "severity": "warning",
                "message": "Capitalize the first word of the bullet.",
                "match": clean_for_checks.split(None, 1)[0],
            }
        )
        formatting_hits += 1

    if not clean_for_checks.endswith("."):
        issues.append(
            {
                "kind": "formatting",
                "severity": "info",
                "message": "End the bullet with a trailing period for consistent formatting.",
                "match": clean_for_checks[-12:]
                if len(clean_for_checks) > 12
                else clean_for_checks,
            }
        )
        formatting_hits += 1

    if "  " in clean_for_checks:
        issues.append(
            {
                "kind": "formatting",
                "severity": "info",
                "message": "Remove repeated spaces inside the bullet.",
                "match": "  ",
            }
        )
        formatting_hits += 1

    # 2. Length & sentence count
    if word_count < TOO_SHORT_WORDS:
        issues.append(
            {
                "kind": "too_short",
                "severity": "error",
                "message": f"Bullet is too short ({word_count} words); aim for {IDEAL_MIN_WORDS}–{IDEAL_MAX_WORDS} words with action, mechanism, and outcome.",
                "match": None,
            }
        )
    elif word_count > TOO_LONG_WORDS:
        issues.append(
            {
                "kind": "too_long",
                "severity": "warning",
                "message": f"Bullet is too long ({word_count} words); tighten to {IDEAL_MIN_WORDS}–{IDEAL_MAX_WORDS} words.",
                "match": None,
            }
        )

    if _has_multi_sentence(clean_for_checks):
        issues.append(
            {
                "kind": "multi_sentence",
                "severity": "warning",
                "message": "Keep each bullet to a single concise sentence.",
                "match": None,
            }
        )

    # 3. Action-verb lead
    weak_match = _WEAK_OPENER_RE.match(clean_for_checks)
    if weak_match:
        issues.append(
            {
                "kind": "weak_verb",
                "severity": "warning",
                "message": f"Replace weak opener '{weak_match.group(0)}' with a concrete action verb (e.g., Built, Designed, Reduced, Automated).",
                "match": weak_match.group(0),
            }
        )
    else:
        fp_match = _FIRST_PERSON_RE.match(clean_for_checks)
        if fp_match:
            issues.append(
                {
                    "kind": "weak_verb",
                    "severity": "warning",
                    "message": f"Avoid first-person opener '{fp_match.group(0)}'; lead directly with a strong action verb.",
                    "match": fp_match.group(0),
                }
            )

    # 4. Fluff / cliche detector
    seen_fluff: set[str] = set()
    for _phrase, pattern in _FLUFF_PATTERNS:
        m = pattern.search(clean_for_checks)
        if m:
            matched_lower = m.group(0).lower()
            # Avoid double-flagging substring phrases like "optimal performance" inside "for optimal performance"
            if any(matched_lower in prev for prev in seen_fluff):
                continue
            seen_fluff.add(matched_lower)
            issues.append(
                {
                    "kind": "fluff",
                    "severity": "warning",
                    "message": f"Remove vague filler/cliche '{m.group(0)}' and replace with concrete technical detail or impact.",
                    "match": m.group(0),
                }
            )

    # 5. Specificity (concrete tools or numbers)
    if not _has_specificity(clean_for_checks):
        issues.append(
            {
                "kind": "low_specificity",
                "severity": "warning",
                "message": "Add concrete tools, technologies, or measurable outcomes to ground this bullet.",
                "match": None,
            }
        )

    # 6. Broken grammar & unmatched quotes
    if clean_for_checks.count('"') % 2 == 1:
        issues.append(
            {
                "kind": "formatting",
                "severity": "warning",
                "message": "Unmatched double quotation mark in bullet.",
                "match": '"',
            }
        )

    for msg, pattern in _BROKEN_GRAMMAR_PATTERNS:
        gm = pattern.search(clean_for_checks)
        if gm:
            issues.append(
                {
                    "kind": "broken_grammar",
                    "severity": "error",
                    "message": f"Grammar issue near '{gm.group(0)}': {msg}.",
                    "match": gm.group(0),
                }
            )

    # Score computation
    score = 100
    fluff_penalty = 0
    formatting_penalty = 0
    for issue in issues:
        kind = issue["kind"]
        deduction = _DEDUCTIONS.get(kind, 10)
        if kind == "fluff":
            if fluff_penalty < 30:
                score -= deduction
                fluff_penalty += deduction
        elif kind == "formatting":
            if formatting_penalty < 20:
                score -= deduction
                formatting_penalty += deduction
        else:
            score -= deduction

    # Mild penalty if outside ideal 14-28 window without triggering too_short/too_long
    if (
        TOO_SHORT_WORDS <= word_count < IDEAL_MIN_WORDS
        or IDEAL_MAX_WORDS < word_count <= TOO_LONG_WORDS
    ):
        score -= 5

    score = max(0, min(100, score))
    return {
        "index": index,
        "text": raw,
        "word_count": word_count,
        "score": score,
        "issues": issues,
    }


def _is_project_section(section_title: str, layout: str) -> bool:
    title_lower = section_title.strip().lower()
    if "project" in title_lower:
        return True
    return layout == "bullets" and any(
        kw in title_lower for kw in ("open source", "side", "portfolio", "hackathon")
    )


def _is_role_section(section_title: str, layout: str) -> bool:
    title_lower = section_title.strip().lower()
    if any(
        kw in title_lower
        for kw in ("experience", "employment", "work", "career", "internship", "role")
    ):
        return True
    return layout == "timeline" and "education" not in title_lower


def audit_entry(
    entry: dict[str, Any],
    *,
    entry_index: int = 0,
    section_title: str = "",
    layout: str = "",
) -> dict[str, Any]:
    """Audit all bullets in a single portfolio section entry, including duplicates and count advisories."""
    raw_bullets = entry.get("bullets") or []
    bullets_list = [str(b) for b in raw_bullets]
    bullet_results: list[dict[str, Any]] = []
    seen_normalized: list[tuple[int, str]] = []

    for idx, bullet_text in enumerate(bullets_list):
        res = audit_bullet(bullet_text, index=idx)
        norm = _normalize_for_dedup(bullet_text)
        if norm:
            dup_of: int | None = None
            for prev_idx, prev_norm in seen_normalized:
                if norm == prev_norm or _token_jaccard(norm, prev_norm) >= 0.85:
                    dup_of = prev_idx
                    break
            if dup_of is not None:
                res["issues"].append(
                    {
                        "kind": "duplicate",
                        "severity": "error",
                        "message": f"Bullet duplicates or nearly duplicates bullet #{dup_of + 1} in this entry.",
                        "match": bullet_text[:80],
                    }
                )
                res["score"] = max(0, res["score"] - _DEDUCTIONS["duplicate"])
            else:
                seen_normalized.append((idx, norm))
        bullet_results.append(res)

    entry_issues: list[dict[str, Any]] = []
    description_text = str(entry.get("description") or "").strip()
    if description_text:
        if description_text.count('"') % 2 == 1:
            entry_issues.append(
                {
                    "kind": "formatting",
                    "severity": "warning",
                    "message": "Unmatched double quotation mark in entry description.",
                    "match": '"',
                }
            )
        for msg, pattern in _BROKEN_GRAMMAR_PATTERNS:
            gm = pattern.search(description_text)
            if gm:
                entry_issues.append(
                    {
                        "kind": "broken_grammar",
                        "severity": "error",
                        "message": f"Grammar issue in description near '{gm.group(0)}': {msg}.",
                        "match": gm.group(0),
                    }
                )

    bullet_count = len(bullet_results)
    if layout == "bullets" and bullet_count == 0 and not description_text:
        entry_issues.append(
            {
                "kind": "empty_body",
                "severity": "warning",
                "message": "Entry has no description or bullets; add a concise summary of the contribution or impact.",
                "match": None,
            }
        )
    if (
        _is_project_section(section_title, layout)
        and bullet_count > MAX_PROJECT_BULLETS
    ):
        entry_issues.append(
            {
                "kind": "entry_bullet_count",
                "severity": "warning",
                "message": (
                    f"Project entry has {bullet_count} bullets; keep project entries to "
                    f"at most {MAX_PROJECT_BULLETS} focused bullets."
                ),
                "match": str(bullet_count),
            }
        )
    elif _is_role_section(section_title, layout) and bullet_count > MAX_ROLE_BULLETS:
        entry_issues.append(
            {
                "kind": "entry_bullet_count",
                "severity": "warning",
                "message": (
                    f"Role entry has {bullet_count} bullets; keep role entries to "
                    f"at most {MAX_ROLE_BULLETS} bullets."
                ),
                "match": str(bullet_count),
            }
        )

    if bullet_results:
        avg_score = round(sum(b["score"] for b in bullet_results) / len(bullet_results))
        if entry_issues:
            avg_score = max(0, avg_score - 10)
    elif entry_issues:
        avg_score = max(0, 100 - min(40, len(entry_issues) * 15))
    else:
        avg_score = 100

    return {
        "entry_index": entry_index,
        "title": str(entry.get("title") or ""),
        "subtitle": str(entry.get("subtitle") or ""),
        "source_key": entry.get("source_key"),
        "bullet_count": bullet_count,
        "score": avg_score,
        "issues": entry_issues,
        "bullets": bullet_results,
    }


def _as_dict(item: Any) -> dict[str, Any]:
    dumper = getattr(item, "model_dump", None)
    if callable(dumper):
        return dict(dumper())  # type: ignore[arg-type]
    return dict(item)


def _is_education_section(section_title: str) -> bool:
    lowered = section_title.lower()
    return any(tok in lowered for tok in ("education", "coursework", "academic"))


def audit_sections(sections: list[dict[str, Any]]) -> dict[str, Any]:
    """Audit all entries and bullets across portfolio sections."""
    section_results: list[dict[str, Any]] = []
    issue_counts: dict[str, int] = {}
    all_bullet_scores: list[int] = []
    entry_advisory_count = 0

    for raw_section in sections:
        section_dict = _as_dict(raw_section)
        section_id = str(section_dict.get("id") or "")
        title = str(section_dict.get("title") or "")
        layout = str(section_dict.get("layout") or "")
        entries_raw = section_dict.get("entries") or []

        # Education sections store short coursework names in `bullets`, not achievement bullets.
        if _is_education_section(title):
            section_results.append(
                {
                    "section_id": section_id,
                    "title": title,
                    "layout": layout,
                    "entry_count": len(entries_raw),
                    "bullet_count": 0,
                    "score": 100,
                    "entries": [],
                }
            )
            continue

        entry_results: list[dict[str, Any]] = []
        section_bullet_scores: list[int] = []
        section_advisories = 0

        for entry_idx, raw_entry in enumerate(entries_raw):
            entry_dict = _as_dict(raw_entry)
            entry_audit = audit_entry(
                entry_dict,
                entry_index=entry_idx,
                section_title=title,
                layout=layout,
            )
            entry_results.append(entry_audit)

            for e_issue in entry_audit["issues"]:
                kind = e_issue["kind"]
                issue_counts[kind] = issue_counts.get(kind, 0) + 1
                section_advisories += 1
                entry_advisory_count += 1

            for b_audit in entry_audit["bullets"]:
                section_bullet_scores.append(b_audit["score"])
                all_bullet_scores.append(b_audit["score"])
                for b_issue in b_audit["issues"]:
                    kind = b_issue["kind"]
                    issue_counts[kind] = issue_counts.get(kind, 0) + 1

        if section_bullet_scores:
            sec_score = round(sum(section_bullet_scores) / len(section_bullet_scores))
            if section_advisories:
                sec_score = max(0, sec_score - min(15, section_advisories * 5))
        elif section_advisories:
            sec_score = max(0, 100 - min(40, section_advisories * 15))
        else:
            sec_score = 100

        section_results.append(
            {
                "section_id": section_id,
                "title": title,
                "layout": layout,
                "entry_count": len(entry_results),
                "bullet_count": len(section_bullet_scores),
                "score": sec_score,
                "entries": entry_results,
            }
        )

    total_bullets = len(all_bullet_scores)
    total_issues = sum(issue_counts.values())
    if all_bullet_scores:
        overall_score = round(sum(all_bullet_scores) / len(all_bullet_scores))
        if entry_advisory_count:
            overall_score = max(0, overall_score - min(15, entry_advisory_count * 3))
    else:
        overall_score = 100

    return {
        "overall_score": overall_score,
        "total_bullets": total_bullets,
        "total_issues": total_issues,
        "issue_counts": issue_counts,
        "sections": section_results,
    }
