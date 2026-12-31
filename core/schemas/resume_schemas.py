"""Pydantic schemas for resume filtering, selection, and LLM output."""

from pydantic import BaseModel, ConfigDict, Field

from core.database.record import RecordId
from core.schemas.portfolio_llm_schemas import TagGroupLLMSchema


class SortOptions(str):
    """Enum-like class for sorting options."""

    UPDATED_DESC = "updated_desc"
    UPDATED_ASC = "updated_asc"
    CREATED_DESC = "created_desc"
    CREATED_ASC = "created_asc"
    TITLE_ASC = "title_asc"
    TITLE_DESC = "title_desc"


class ResumeFilter(BaseModel):
    """Resume filtering and pagination options."""

    title: str | None = Field(None, description="Filter by title")
    template_id: str | None = Field(None, description="Filter by template ID")
    is_cover_letter: bool | None = Field(None, description="Filter by document type")
    search_term: str | None = Field(
        None,
        description="Search term for title, company_name, job_title, and job_description",
    )
    sort_by: str | None = Field(
        SortOptions.UPDATED_DESC,
        description="Sort field and direction",
    )
    skip: int = Field(0, ge=0)
    limit: int = Field(10, ge=1, le=100)


class ResumeSelectionItem(BaseModel):
    """Compact resume item for dropdown selection."""

    id: RecordId = Field(..., description="Resume ID")
    resume_name: str = Field(..., description="Formatted resume name for display")

    model_config = ConfigDict(from_attributes=True)


class PersonalInformationSchema(BaseModel):
    """Schema for personal information header of a resume."""

    full_name: str = Field(..., description="Full name of the person")
    email: str = Field(..., description="Email address")
    phone: str | None = Field(None, description="Phone number")
    address: str | None = Field(None, description="Physical address")
    linkedin: str | None = Field(None, description="LinkedIn profile URL")
    github: str | None = Field(None, description="GitHub profile URL")
    website: str | None = Field(None, description="Personal website URL")

    model_config = ConfigDict(extra="forbid")


class MatchAnalysis(BaseModel):
    """ATS match score and missing-skills analysis against the target job description."""

    score: int = Field(
        ..., ge=0, le=100, description="Estimated ATS match score from 0 to 100"
    )
    matched_keywords: list[str] = Field(
        default_factory=list,
        description="Job description keywords and skills present in the candidate's tailored resume",
    )
    missing_skills: list[str] = Field(
        default_factory=list,
        description="Required or preferred skills from the job description missing from the candidate's portfolio",
    )
    tailoring_notes: list[str] = Field(
        default_factory=list,
        description="Actionable notes explaining tailoring decisions or key skill gaps",
    )

    model_config = ConfigDict(extra="forbid")


class EvidenceChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entry_id: str
    bullet_ids: list[str]
    excerpts: list[str] = Field(
        default_factory=list,
        description="One extract per selected bullet ID in order. Empty string keeps the full source.",
    )


class SectionChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    section_id: str
    entries: list[EvidenceChoice]
    groups: list[TagGroupLLMSchema] = Field(default_factory=list)


class InvalidEvidence(ValueError):
    """Model selections cannot be resolved against the supplied portfolio."""


class ResumeOutputSchema(BaseModel):
    """LLM selection over the requesting user's enabled portfolio."""

    model_config = ConfigDict(extra="forbid")
    summary: str
    sections: list[SectionChoice]
    match_analysis: MatchAnalysis | None = None

    def resolve(self, portfolio: dict, *, manual: bool = False) -> dict:
        available = {
            s["id"]: s for s in portfolio.get("sections", []) if s.get("enabled", True)
        }
        sections = []
        if self.summary.strip():
            sections.append(
                {
                    "title": "Summary",
                    "layout": "summary",
                    "text": self.summary.strip(),
                    "entries": [],
                    "groups": [],
                }
            )
        for choice in self.sections:
            section = available.pop(choice.section_id, None)
            if not section or section["layout"] == "summary":
                raise InvalidEvidence("Unknown or repeated portfolio section")
            candidates = {e["entry_id"]: e for e in section["entries"]}
            selected = []
            for pick in choice.entries:
                entry = candidates.pop(pick.entry_id, None)
                if not entry:
                    raise InvalidEvidence("Unknown or repeated portfolio entry")
                lines = dict(zip(entry["bullet_ids"], entry["bullets"], strict=True))
                if len(set(pick.bullet_ids)) != len(
                    pick.bullet_ids
                ) or not lines.keys() >= set(pick.bullet_ids):
                    raise InvalidEvidence("Unknown or repeated portfolio bullet")
                selected.append(
                    {
                        **entry,
                        "bullet_ids": pick.bullet_ids,
                        "bullets": [lines[i] for i in pick.bullet_ids],
                    }
                )
            if section["layout"] == "grouped_tags":
                sources = section.get("groups", [])
                verified = {
                    tag.strip().casefold(): tag
                    for group in reversed(sources)
                    for tag in reversed(group["tags"])
                }
                groups = []
                if manual:
                    selected_tags = {
                        tag.strip().casefold()
                        for group in choice.groups
                        for tag in group.tags
                    }
                    for group in sources:
                        tags = [
                            tag
                            for tag in group["tags"]
                            if tag.strip().casefold() in selected_tags
                        ]
                        if tags:
                            groups.append({**group, "tags": tags})
                else:
                    labels: dict[str, list[str]] = {}
                    for proposed in choice.groups:
                        label = proposed.label.strip().strip(":")
                        if not label or len(label) > 48 or not label.isprintable():
                            continue
                        for tag in proposed.tags:
                            exact = verified.get(tag.strip().casefold())
                            if exact:
                                labels.setdefault(label, []).append(exact)
                    groups = [
                        {"label": label, "tags": tags} for label, tags in labels.items()
                    ]
                if groups:
                    sections.append({**section, "groups": groups, "entries": []})
            elif selected:
                sections.append({**section, "entries": selected})
        if not sections:
            raise InvalidEvidence("No evidence selected")
        contact = portfolio.get("personal_information") or {}
        return {
            "sections": sections,
            "personal_information": {
                k: contact.get(k) for k in PersonalInformationSchema.model_fields
            },
        }
