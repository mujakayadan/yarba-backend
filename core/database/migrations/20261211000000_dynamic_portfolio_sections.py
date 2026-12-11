"""Migrate portfolios and resumes from hardcoded section fields to dynamic sections."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from core.database.migrations.migration_manager import Migration

PORTFOLIO_LEGACY_FIELDS = (
    "career_summary",
    "skills",
    "work_experience",
    "education",
    "projects",
    "awards",
    "publications",
    "certifications",
    "custom_sections",
)

BACKUP_PORTFOLIOS_COLLECTION = "portfolios_backup_20261211"
BACKUP_RESUMES_COLLECTION = "resumes_backup_20261211"


def _clean_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _clean_str_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [s for item in value if (s := _clean_str(item))]
    if isinstance(value, str) and value.strip():
        return [line.strip() for line in value.splitlines() if line.strip()]
    return []


def _section_dict(
    *,
    title: str,
    layout: str,
    order: int,
    text: str = "",
    groups: list[dict[str, Any]] | None = None,
    entries: list[dict[str, Any]] | None = None,
    enabled: bool = True,
) -> dict[str, Any]:
    return {
        "id": uuid4().hex[:12],
        "title": title,
        "layout": layout,
        "order": order,
        "enabled": enabled,
        "text": text,
        "groups": groups or [],
        "entries": entries or [],
    }


def _convert_career_summary(raw: Any) -> str:
    if isinstance(raw, str):
        return raw.strip()
    if not isinstance(raw, dict):
        return ""
    job_titles = _clean_str_list(raw.get("job_titles"))
    title = (
        _clean_str(raw.get("job_title"))
        or _clean_str(raw.get("default_job_title"))
        or (job_titles[0] if job_titles else "")
    )
    years = _clean_str(raw.get("years_of_experience"))
    desc = _clean_str(raw.get("default_summary")) or _clean_str(raw.get("summary"))
    if title and years and desc:
        return f"A {title} with {years} years of experience {desc}"
    if title and desc:
        return f"{title} — {desc}"
    return desc or title


def _convert_skills(raw: Any) -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            label = _clean_str(item.get("category") or item.get("label"))
            tags = _clean_str_list(item.get("skills") or item.get("tags"))
            if label or tags:
                groups.append({"label": label or "Skills", "tags": tags})
    elif isinstance(raw, dict):
        nested = raw.get("skills")
        if isinstance(nested, list):
            return _convert_skills(nested)
        for key, val in raw.items():
            tags = _clean_str_list(val)
            if tags:
                groups.append({"label": _clean_str(key), "tags": tags})
    return groups


def _convert_work_experience(raw: Any) -> list[dict[str, Any]]:
    items = raw.get("work_experience", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    entries: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = _clean_str(item.get("job_title") or item.get("position"))
        subtitle = _clean_str(item.get("company"))
        location = _clean_str(item.get("location"))
        period = _clean_str(item.get("time"))
        start_date = _clean_str(item.get("start_date")) or None
        end_date = _clean_str(item.get("end_date")) or None
        current = bool(item.get("current", False))
        bullets = _clean_str_list(
            item.get("responsibilities") or item.get("achievements")
        )
        if any((title, subtitle, location, period, bullets)):
            entries.append(
                {
                    "title": title,
                    "subtitle": subtitle,
                    "location": location,
                    "period": period,
                    "start_date": start_date,
                    "end_date": end_date,
                    "current": current,
                    "url": None,
                    "meta": "",
                    "description": _clean_str(item.get("description")),
                    "bullets": bullets,
                }
            )
    return entries


def _convert_education(raw: Any) -> list[dict[str, Any]]:
    items = raw.get("education", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    entries: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        degree_type = _clean_str(item.get("degree_type"))
        degree = _clean_str(item.get("degree") or item.get("field_of_study"))
        title = (
            f"{degree_type} in {degree}"
            if degree_type and degree
            else degree_type or degree
        )
        subtitle = _clean_str(
            item.get("university_name")
            or item.get("university")
            or item.get("institution")
            or item.get("school")
        )
        location = _clean_str(item.get("location"))
        period = _clean_str(item.get("time") or item.get("graduation_date"))
        gpa = _clean_str(item.get("GPA") or item.get("gpa"))
        meta = f"GPA: {gpa}" if gpa and not gpa.lower().startswith("gpa") else gpa
        bullets = _clean_str_list(
            item.get("transcript") or item.get("key_courses") or item.get("courses")
        )
        if any((title, subtitle, location, period, meta, bullets)):
            entries.append(
                {
                    "title": title,
                    "subtitle": subtitle,
                    "location": location,
                    "period": period,
                    "start_date": None,
                    "end_date": None,
                    "current": False,
                    "url": None,
                    "meta": meta,
                    "description": _clean_str(item.get("description")),
                    "bullets": bullets,
                }
            )
    return entries


def _convert_projects(raw: Any) -> list[dict[str, Any]]:
    items = raw.get("projects", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    entries: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = _clean_str(item.get("name"))
        bullets = _clean_str_list(item.get("bullet_points") or item.get("achievements"))
        period = _clean_str(item.get("date"))
        url = _clean_str(item.get("link") or item.get("url")) or None
        meta = _clean_str(item.get("technologies"))
        if any((title, bullets, period, url)):
            entries.append(
                {
                    "title": title,
                    "subtitle": "",
                    "location": "",
                    "period": period,
                    "start_date": None,
                    "end_date": None,
                    "current": False,
                    "url": url,
                    "meta": meta,
                    "description": _clean_str(item.get("description")),
                    "bullets": bullets,
                }
            )
    return entries


def _convert_certifications(raw: Any) -> list[dict[str, Any]]:
    items = raw.get("certifications", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    entries: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, str) and item.strip():
            entries.append(
                {
                    "title": item.strip(),
                    "subtitle": "",
                    "location": "",
                    "period": "",
                    "start_date": None,
                    "end_date": None,
                    "current": False,
                    "url": None,
                    "meta": "",
                    "description": "",
                    "bullets": [],
                }
            )
            continue
        if not isinstance(item, dict):
            continue
        title = _clean_str(item.get("name") or item.get("title"))
        subtitle = _clean_str(item.get("issuer"))
        period = _clean_str(item.get("date"))
        url = _clean_str(item.get("url") or item.get("link")) or None
        description = _clean_str(item.get("description"))
        if any((title, subtitle, description)):
            entries.append(
                {
                    "title": title,
                    "subtitle": subtitle,
                    "location": "",
                    "period": period,
                    "start_date": None,
                    "end_date": None,
                    "current": False,
                    "url": url,
                    "meta": "",
                    "description": description,
                    "bullets": [],
                }
            )
    return entries


def _convert_awards(raw: Any) -> list[dict[str, Any]]:
    items = raw.get("awards", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    entries: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = _clean_str(item.get("name") or item.get("title"))
        description = _clean_str(item.get("explanation") or item.get("description"))
        subtitle = _clean_str(item.get("issuer"))
        period = _clean_str(item.get("date"))
        if any((title, description)):
            entries.append(
                {
                    "title": title,
                    "subtitle": subtitle,
                    "location": "",
                    "period": period,
                    "start_date": None,
                    "end_date": None,
                    "current": False,
                    "url": None,
                    "meta": "",
                    "description": description,
                    "bullets": [],
                }
            )
    return entries


def _convert_publications(raw: Any) -> list[dict[str, Any]]:
    items = raw.get("publications", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    entries: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = _clean_str(item.get("name") or item.get("title"))
        subtitle = _clean_str(item.get("publisher"))
        period = _clean_str(item.get("time") or item.get("date"))
        url = _clean_str(item.get("link") or item.get("url")) or None
        if any((title, subtitle)):
            entries.append(
                {
                    "title": title,
                    "subtitle": subtitle,
                    "location": "",
                    "period": period,
                    "start_date": None,
                    "end_date": None,
                    "current": False,
                    "url": url,
                    "meta": "",
                    "description": _clean_str(item.get("description")),
                    "bullets": [],
                }
            )
    return entries


def convert_legacy_sections(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert legacy hardcoded portfolio or resume content dict into dynamic sections."""
    sections: list[dict[str, Any]] = []

    summary_text = _convert_career_summary(doc.get("career_summary"))
    if summary_text:
        sections.append(
            _section_dict(
                title="Career Summary",
                layout="summary",
                order=len(sections),
                text=summary_text,
            )
        )

    skill_groups = _convert_skills(doc.get("skills"))
    if skill_groups:
        sections.append(
            _section_dict(
                title="Skills",
                layout="grouped_tags",
                order=len(sections),
                groups=skill_groups,
            )
        )

    work_entries = _convert_work_experience(doc.get("work_experience"))
    if work_entries:
        sections.append(
            _section_dict(
                title="Work Experience",
                layout="timeline",
                order=len(sections),
                entries=work_entries,
            )
        )

    edu_entries = _convert_education(doc.get("education"))
    if edu_entries:
        sections.append(
            _section_dict(
                title="Education",
                layout="timeline",
                order=len(sections),
                entries=edu_entries,
            )
        )

    project_entries = _convert_projects(doc.get("projects"))
    if project_entries:
        sections.append(
            _section_dict(
                title="Projects",
                layout="bullets",
                order=len(sections),
                entries=project_entries,
            )
        )

    cert_entries = _convert_certifications(doc.get("certifications"))
    if cert_entries:
        sections.append(
            _section_dict(
                title="Certifications",
                layout="bullets",
                order=len(sections),
                entries=cert_entries,
            )
        )

    award_entries = _convert_awards(doc.get("awards"))
    if award_entries:
        sections.append(
            _section_dict(
                title="Awards",
                layout="bullets",
                order=len(sections),
                entries=award_entries,
            )
        )

    pub_entries = _convert_publications(doc.get("publications"))
    if pub_entries:
        sections.append(
            _section_dict(
                title="Publications",
                layout="bullets",
                order=len(sections),
                entries=pub_entries,
            )
        )

    return sections


class DynamicPortfolioSectionsMigration(Migration):
    """Backup and migrate portfolios and resumes to dynamic variable sections."""

    def _backup_collection(self, source_name: str, backup_name: str) -> None:
        existing = set(self.db.list_collection_names())
        if source_name not in existing or backup_name in existing:
            return
        docs = list(self.db[source_name].find({}))
        if docs:
            self.db[backup_name].insert_many(docs)

    def _relax_portfolio_validator(self) -> None:
        try:
            self.db.command(
                "collMod",
                "portfolios",
                validator={
                    "$jsonSchema": {
                        "bsonType": "object",
                        "required": ["user_id"],
                        "properties": {
                            "user_id": {"bsonType": "objectId"},
                            "sections": {"bsonType": "array"},
                        },
                    }
                },
                validationLevel="moderate",
            )
        except Exception:
            # mongomock or collections without admin privileges skip collMod.
            pass

    def upgrade(self) -> None:
        self._backup_collection("portfolios", BACKUP_PORTFOLIOS_COLLECTION)
        self._backup_collection("resumes", BACKUP_RESUMES_COLLECTION)
        self._relax_portfolio_validator()

        unset_legacy = dict.fromkeys(PORTFOLIO_LEGACY_FIELDS, "")

        for doc in list(self.db.portfolios.find({})):
            has_sections = isinstance(doc.get("sections"), list)
            has_legacy = any(field in doc for field in PORTFOLIO_LEGACY_FIELDS)
            if has_sections and not has_legacy:
                continue

            sections = (
                doc["sections"]
                if has_sections and doc["sections"]
                else convert_legacy_sections(doc)
            )
            self.db.portfolios.update_one(
                {"_id": doc["_id"]},
                {"$set": {"sections": sections}, "$unset": unset_legacy},
            )

        for doc in list(self.db.resumes.find({})):
            content = doc.get("content")
            if not isinstance(content, dict):
                content = {}
            has_sections = isinstance(content.get("sections"), list)
            has_legacy_content = any(
                field in content for field in PORTFOLIO_LEGACY_FIELDS
            )
            has_custom = "custom_sections" in doc

            if has_sections and not has_legacy_content and not has_custom:
                continue

            sections = (
                list(content["sections"])
                if has_sections and content["sections"]
                else convert_legacy_sections(content)
            )
            legacy_custom = doc.get("custom_sections")
            if isinstance(legacy_custom, list):
                for custom in legacy_custom:
                    if not isinstance(custom, dict):
                        continue
                    title = _clean_str(custom.get("title"))
                    body = _clean_str(custom.get("content"))
                    if title and body:
                        sections.append(
                            _section_dict(
                                title=title,
                                layout="summary",
                                order=len(sections),
                                text=body,
                                enabled=bool(custom.get("is_visible", True)),
                            )
                        )

            new_content: dict[str, Any] = {"sections": sections}
            if "personal_information" in content:
                new_content["personal_information"] = content["personal_information"]

            self.db.resumes.update_one(
                {"_id": doc["_id"]},
                {
                    "$set": {"content": new_content},
                    "$unset": {"custom_sections": ""},
                },
            )

    def downgrade(self) -> None:
        existing = set(self.db.list_collection_names())
        if BACKUP_PORTFOLIOS_COLLECTION in existing:
            backup_docs = list(self.db[BACKUP_PORTFOLIOS_COLLECTION].find({}))
            self.db.portfolios.delete_many({})
            if backup_docs:
                self.db.portfolios.insert_many(backup_docs)
        if BACKUP_RESUMES_COLLECTION in existing:
            backup_docs = list(self.db[BACKUP_RESUMES_COLLECTION].find({}))
            self.db.resumes.delete_many({})
            if backup_docs:
                self.db.resumes.insert_many(backup_docs)
