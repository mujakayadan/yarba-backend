"""Schemas for portfolio bullet quality auditing, polishing, entry upsert, and GitHub import."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from core.models.portfolio import PortfolioSection, SectionEntry
from core.utils.bullet_quality import IssueKind, IssueSeverity


class BulletIssue(BaseModel):
    """A single deterministic quality finding on a bullet or entry."""

    kind: IssueKind
    severity: IssueSeverity
    message: str
    match: str | None = None

    model_config = ConfigDict(extra="forbid")


class BulletAuditResult(BaseModel):
    """Audit result for a single bullet."""

    index: int = Field(default=0, ge=0)
    text: str
    word_count: int = Field(ge=0)
    score: int = Field(ge=0, le=100)
    issues: list[BulletIssue] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")


class EntryAuditResult(BaseModel):
    """Audit result for a single portfolio entry."""

    entry_index: int = Field(default=0, ge=0)
    title: str = ""
    subtitle: str = ""
    source_key: str | None = None
    bullet_count: int = Field(default=0, ge=0)
    score: int = Field(ge=0, le=100)
    issues: list[BulletIssue] = Field(default_factory=list)
    bullets: list[BulletAuditResult] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")


class SectionAuditResult(BaseModel):
    """Audit result for a single portfolio section."""

    section_id: str = ""
    title: str = ""
    layout: str = ""
    entry_count: int = Field(default=0, ge=0)
    bullet_count: int = Field(default=0, ge=0)
    score: int = Field(ge=0, le=100)
    entries: list[EntryAuditResult] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")


class PortfolioBulletAuditRequest(BaseModel):
    """Optional payload for deterministic portfolio bullet auditing."""

    sections: list[PortfolioSection] | None = None


class PortfolioBulletAuditResponse(BaseModel):
    """Full deterministic audit report across portfolio sections."""

    overall_score: int = Field(ge=0, le=100)
    total_bullets: int = Field(ge=0)
    total_issues: int = Field(ge=0)
    issue_counts: dict[str, int] = Field(default_factory=dict)
    sections: list[SectionAuditResult] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")


class PolishBulletsRequest(BaseModel):
    """Request to polish bullets for a single entry (preview only; never mutates DB)."""

    entry_title: str = Field(..., min_length=1, max_length=200)
    bullets: list[str] = Field(..., min_length=1, max_length=20)
    context: str | None = Field(default=None, max_length=4000)


class PolishBulletsResponse(BaseModel):
    """Before/after comparison of polished bullets with deterministic rubric scores."""

    original_bullets: list[str]
    polished_bullets: list[str]
    before_score: int = Field(ge=0, le=100)
    after_score: int = Field(ge=0, le=100)
    before_audit: EntryAuditResult
    after_audit: EntryAuditResult

    model_config = ConfigDict(extra="forbid")


class UpsertPortfolioEntryRequest(BaseModel):
    """Idempotent upsert payload for a portfolio section entry."""

    section_title: str = Field(default="Projects", min_length=1, max_length=120)
    source_key: str | None = Field(default=None, max_length=256)
    title: str = Field(..., min_length=1, max_length=200)
    subtitle: str = Field(default="", max_length=200)
    period: str = Field(default="", max_length=100)
    url: str | None = Field(default=None, max_length=500)
    meta: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=2000)
    bullets: list[str] = Field(default_factory=list, max_length=20)
    raw_context: str | None = Field(default=None, max_length=8000)
    auto_format: bool = Field(default=True)


class UpsertPortfolioEntryResponse(BaseModel):
    """Result of an idempotent portfolio entry upsert."""

    action: Literal["created", "updated"]
    section_id: str
    section_title: str
    entry: SectionEntry
    bullet_audit: EntryAuditResult


class GitHubImportRequest(BaseModel):
    """Request to preview or apply GitHub repository imports into Projects."""

    github_username_or_url: str = Field(..., min_length=1, max_length=256)
    repo_names: list[str] | None = Field(default=None, max_length=15)
    max_repos: int = Field(default=6, ge=1, le=15)
    apply: bool = Field(default=False)


class GitHubImportCandidate(BaseModel):
    """A drafted Projects entry candidate derived from a public GitHub repo."""

    source_key: str
    title: str
    subtitle: str = ""
    period: str = ""
    url: str | None = None
    meta: str = ""
    description: str = ""
    bullets: list[str] = Field(default_factory=list)
    already_exists: bool = False
    bullet_audit: EntryAuditResult

    model_config = ConfigDict(extra="forbid")


class GitHubImportResponse(BaseModel):
    """Response from GitHub repository import preview or apply."""

    login: str
    candidates: list[GitHubImportCandidate] = Field(default_factory=list)
    applied_count: int = Field(default=0, ge=0)

    model_config = ConfigDict(extra="forbid")
