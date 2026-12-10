"""Resume schema models for API."""

from datetime import datetime
from typing import Any

from beanie import PydanticObjectId
from pydantic import BaseModel, ConfigDict, Field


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


class SortOptions(str):
    """Enum-like class for sorting options."""

    UPDATED_DESC = "updated_desc"
    UPDATED_ASC = "updated_asc"
    CREATED_DESC = "created_desc"
    CREATED_ASC = "created_asc"
    TITLE_ASC = "title_asc"
    TITLE_DESC = "title_desc"


class ResumeFilter(BaseModel):
    """Schema for API resume filtering and pagination.

    This class is used for API request validation and represents
    filtering parameters that users can specify in their requests.
    It is different from the repository-level ResumeFilter.
    """

    title: str | None = Field(None, description="Filter by title")
    template_id: str | None = Field(None, description="Filter by template ID")
    is_cover_letter: bool | None = Field(None, description="Filter by document type")
    search_term: str | None = Field(
        None,
        description="Search term for title, company_name, job_title, and job_description",
    )
    sort_by: str | None = Field(
        SortOptions.UPDATED_DESC,
        description="Sort field and direction (updated_desc, updated_asc, created_desc, created_asc, title_asc, title_desc)",
    )
    skip: int = Field(0, ge=0, description="Number of resumes to skip")
    limit: int = Field(10, ge=1, le=100, description="Number of resumes to return")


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


class ResumeSelectionItem(BaseModel):
    """Schema for a single resume item in a selection list."""

    id: PydanticObjectId = Field(..., description="Resume ID")
    resume_name: str = Field(..., description="Formatted resume name for display")

    model_config = ConfigDict(from_attributes=True)


class ResumeSelectionList(BaseModel):
    """Schema for a list of resumes for selection."""

    resumes: list[ResumeSelectionItem] = Field(
        ..., description="List of resumes (ID and name)"
    )
