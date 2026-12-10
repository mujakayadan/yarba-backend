"""Resume schema models for API."""

from datetime import datetime
from typing import Any

from beanie import PydanticObjectId
from pydantic import BaseModel, ConfigDict, Field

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
    job_description_url: str | None = Field(
        None, description="URL of the job description"
    )
    template_id: str | None = Field(
        None,
        description="Template ID to use for the resume (e.g., 'classic', 'modern')",
    )
    compile_pdf: bool = Field(
        True,
        description="Whether to compile PDF immediately after resume creation (requires content to be populated)",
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
    content: dict[str, Any] | None = Field(None, description="Resume content")


class ResumeResponse(BaseModel):
    """Response schema for resume."""

    id: PydanticObjectId = Field(..., description="Resume ID")
    user_id: PydanticObjectId = Field(..., description="User ID")
    profile_id: PydanticObjectId = Field(..., description="Profile ID")
    portfolio_id: PydanticObjectId = Field(..., description="Portfolio ID")
    title: str = Field(..., description="Resume title")
    template_id: str | None = Field(None, description="Template ID")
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
