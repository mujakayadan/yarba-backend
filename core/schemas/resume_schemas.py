"""Pydantic schemas for resume filtering, selection, and LLM output."""

from beanie import PydanticObjectId
from pydantic import BaseModel, ConfigDict, Field

from core.schemas.portfolio_llm_schemas import PortfolioSectionLLMSchema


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

    id: PydanticObjectId = Field(..., description="Resume ID")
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


class ResumeOutputSchema(BaseModel):
    """Structured LLM output for a tailored dynamic-section resume."""

    personal_information: PersonalInformationSchema = Field(
        ..., description="Candidate's personal contact information"
    )
    sections: list[PortfolioSectionLLMSchema] = Field(
        default_factory=list,
        description="Ordered, tailored resume sections selected from the candidate's portfolio",
    )
    match_analysis: MatchAnalysis | None = Field(
        default=None,
        description="ATS match score and missing-skills diff against the target job description",
    )

    model_config = ConfigDict(extra="forbid")
