"""Pydantic schemas for LLM interactions related to dynamic Portfolio sections."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SectionLayoutLLM = Literal["summary", "grouped_tags", "timeline", "bullets"]


class TagGroupLLMSchema(BaseModel):
    """Named group of tags or skills."""

    label: str
    tags: list[str] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")


class SectionEntryLLMSchema(BaseModel):
    """Unified entry for timeline and bullet-list sections."""

    title: str = ""
    subtitle: str = ""
    location: str = ""
    period: str = ""
    start_date: str | None = Field(
        default=None,
        description="Optional start month in YYYY-MM format.",
    )
    end_date: str | None = Field(
        default=None,
        description="Optional end month in YYYY-MM format; null when current is true.",
    )
    current: bool = False
    url: str | None = None
    meta: str = ""
    description: str = ""
    bullets: list[str] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")


class PortfolioSectionLLMSchema(BaseModel):
    """Dynamic portfolio or resume section produced by the LLM."""

    title: str
    layout: SectionLayoutLLM
    text: str = ""
    groups: list[TagGroupLLMSchema] = Field(default_factory=list)
    entries: list[SectionEntryLLMSchema] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")


class PortfolioLLMSchema(BaseModel):
    """LLM output schema for parsing documents into ordered dynamic sections."""

    sections: list[PortfolioSectionLLMSchema] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")


class TranscriptLLMSchema(BaseModel):
    """LLM output schema for parsing academic transcripts into an Education section."""

    section: PortfolioSectionLLMSchema

    model_config = ConfigDict(extra="forbid")


class SkillGroupsLLMSchema(BaseModel):
    """LLM output schema for generating comprehensive skill categories from a portfolio."""

    title: str = "Skills"
    groups: list[TagGroupLLMSchema] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")
