"""Resume schema models for API."""

from datetime import datetime
from typing import Any, Literal

from beanie import PydanticObjectId
from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.schemas.resume_schemas import (  # noqa: F401
    MatchAnalysis,
    ResumeFilter,
    ResumeSelectionItem,
    SortOptions,
)


class ResumeBase(BaseModel):
    """Base class for resume schemas."""

    job_description: str = Field(
        ..., description="Job description to tailor the resume for"
    )


class ResumeCreate(BaseModel):
    """Schema for resume creation.

    Only job description is required - all other information will be extracted from the
    job description or taken from the user's profile preferences automatically.
    """

    job_description: str = Field(
        ..., description="Job description to tailor the resume for"
    )

    @field_validator("job_description")
    @classmethod
    def validate_description(cls, value: str) -> str:
        if not value.strip() or len(value) > 100_000:
            raise ValueError("Provide a job description of at most 100000 characters")
        return value.strip()

    job_description_url: str | None = Field(
        None, description="URL of the job description"
    )
    template_id: str | None = Field(
        None,
        description="Template ID to use for the resume (e.g., 'classic', 'modern')",
    )
    target_pages: Literal[1, 2] | None = Field(
        None,
        description="Optional target PDF page count (1 or 2). Leave unset for automatic length.",
    )
    compile_pdf: bool = Field(
        True,
        description="Compile the PDF before publishing the résumé",
    )


class ResumeUpdate(BaseModel):
    """Schema for resume update."""

    title: str | None = Field(None, description="Resume title")
    job_title: str | None = Field(None, description="Job title")
    company_name: str | None = Field(None, description="Company name")
    job_description: str | None = Field(None, description="Job description")
    job_description_url: str | None = Field(
        None, description="URL of the job description"
    )
    template_id: str | None = Field(None, description="Template ID")
    target_pages: Literal[1, 2] | None = Field(
        None, description="Optional target PDF page count (1 or 2)"
    )
    layout_density: Literal["normal", "compact"] | None = Field(
        None, description="Typst layout spacing density"
    )
    content: dict[str, Any] | None = Field(None, description="Resume content")


class ResumeResponse(BaseModel):
    """Response schema for resume."""

    id: PydanticObjectId = Field(..., description="Resume ID")
    user_id: PydanticObjectId = Field(..., description="User ID")
    profile_id: PydanticObjectId = Field(..., description="Profile ID")
    portfolio_id: PydanticObjectId = Field(..., description="Portfolio ID")
    title: str = Field(..., description="Resume title")
    template_id: str | None = Field(None, description="Template ID")
    target_pages: int | None = Field(
        None, description="Optional target PDF page count (1 or 2)"
    )
    layout_density: str = Field(
        "normal", description="Typst layout spacing density ('normal' or 'compact')"
    )
    job_title: str | None = Field(None, description="Job title")
    company_name: str | None = Field(None, description="Company name")
    job_description: str | None = Field(None, description="Job description")
    job_description_url: str | None = Field(
        None, description="URL of the job description"
    )
    content: dict[str, Any] | None = Field(None, description="Resume content")
    match_analysis: MatchAnalysis | None = Field(
        None, description="ATS match score and missing-skills analysis"
    )
    has_pdf: bool = Field(False, description="Whether the resume has a PDF")
    created_at: datetime = Field(..., description="Creation timestamp")
    updated_at: datetime = Field(..., description="Last update timestamp")

    model_config = ConfigDict(from_attributes=True)


class PaginatedResumeResponse(BaseModel):
    """Paginated response for resumes."""

    items: list[ResumeResponse] = Field(
        ..., description="List of resumes for the current page"
    )
    total: int = Field(
        ..., description="Total number of resumes matching the filter criteria"
    )


class ResumeSelectionList(BaseModel):
    """Schema for a list of resumes for selection."""

    resumes: list[ResumeSelectionItem] = Field(
        ..., description="List of resumes (ID and name)"
    )


class ResumeFitPagesRequest(BaseModel):
    """Request body for fitting a resume PDF to a target page count."""

    target_pages: Literal[1, 2] = Field(
        ..., description="Target PDF page count (1 or 2)"
    )


class ResumeFitPagesResponse(BaseModel):
    """Response from fitting a resume PDF to a target page count."""

    resume: ResumeResponse = Field(..., description="Updated resume")
    target_pages: int = Field(..., description="Requested target page count")
    actual_pages: int = Field(..., description="Measured compiled PDF page count")
    last_page_fill_ratio: float = Field(
        ..., description="Vertical fill ratio (0.0-1.0) of the final PDF page"
    )
    layout_density: Literal["normal", "compact"] = Field(
        ..., description="Winning Typst layout density"
    )
    iterations: int = Field(
        ..., description="Number of LLM adjustment passes performed"
    )
    status: Literal["already_fitted", "fitted_compact", "fitted", "best_effort"] = (
        Field(..., description="Fit outcome status")
    )
    message: str = Field(..., description="Human-readable fit summary")
