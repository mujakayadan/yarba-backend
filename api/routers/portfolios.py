"""Portfolio router for the API."""

from datetime import UTC, datetime
from typing import Annotated, Any

from beanie import PydanticObjectId
from fastapi import APIRouter, Depends, File, HTTPException, Path, UploadFile, status
from pydantic import BaseModel

from config.logging_config import get_logger
from config.settings import settings
from core.models.portfolio import (
    Award,
    CareerSummary,
    CustomSections,
    Education,
    Portfolio,
    Project,
    Publication,
    Skill,
    WorkExperience,
    sort_work_experience,
)
from core.models.profile import Profile
from core.services.document_parser_service import DocumentParserService

from ..deps import (
    DOCX_MAGIC,
    PDF_MAGIC,
    CurrentActiveUser,
    get_document_parser_service,
    get_owned_resource,
    parse_object_id,
    validate_upload,
)

router = APIRouter()
logger = get_logger(__name__)


class PortfolioCreate(BaseModel):
    """Portfolio creation model."""

    profile_id: str | None = None
    career_summary: CareerSummary | None = None
    skills: list[Skill] | None = None
    work_experience: list[WorkExperience] | None = None
    education: list[Education] | None = None
    projects: list[Project] | None = None
    awards: list[Award] | None = None
    publications: list[Publication] | None = None
    certifications: list[Any] | None = None
    custom_sections: CustomSections | None = None


class PortfolioUpdate(BaseModel):
    """Portfolio update model."""

    career_summary: CareerSummary | None = None
    skills: list[Skill] | None = None
    work_experience: list[WorkExperience] | None = None
    education: list[Education] | None = None
    projects: list[Project] | None = None
    awards: list[Award] | None = None
    publications: list[Publication] | None = None
    certifications: list[Any] | None = None
    custom_sections: CustomSections | None = None
    is_active: bool | None = None
    version: str | None = None


class PortfolioPatchOperation(BaseModel):
    """Schema for a portfolio patch operation."""

    career_summary: CareerSummary | None = None
    skills: list[Skill] | None = None
    work_experience: list[WorkExperience] | None = None
    education: list[Education] | None = None
    projects: list[Project] | None = None
    awards: list[Award] | None = None
    publications: list[Publication] | None = None
    certifications: list[Any] | None = None
    custom_sections: CustomSections | None = None
    is_active: bool | None = None
    version: str | None = None


async def _get_owned_portfolio(
    portfolio_id: str, user_id: PydanticObjectId
) -> Portfolio:
    return await get_owned_resource(
        Portfolio,
        parse_object_id(portfolio_id, "portfolio_id"),
        user_id,
        "Portfolio",
        forbidden_on_mismatch=True,
    )


async def _update_section(
    portfolio_id: str, user_id: PydanticObjectId, field: str, value: Any
) -> Portfolio:
    portfolio = await _get_owned_portfolio(portfolio_id, user_id)
    if field == "work_experience":
        value = sort_work_experience(value)
    setattr(portfolio, field, value)
    portfolio.updated_at = datetime.now(UTC)
    await portfolio.save()
    return portfolio


@router.get("/", response_model=Portfolio)
async def get_portfolios(current_user: CurrentActiveUser) -> Portfolio:
    """Get the portfolio for the current user."""
    portfolio = await Portfolio.find_one(Portfolio.user_id == current_user.id)
    if not portfolio:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Portfolio not found",
        )
    return portfolio


@router.post("/", response_model=Portfolio, status_code=status.HTTP_201_CREATED)
async def create_portfolio(
    portfolio_data: PortfolioCreate,
    current_user: CurrentActiveUser,
) -> Portfolio:
    """Create a new portfolio."""
    db_profile_id: PydanticObjectId | None = None
    if portfolio_data.profile_id:
        db_profile_id = parse_object_id(portfolio_data.profile_id, "profile_id")
        profile = await Profile.get(db_profile_id)
        if not profile or profile.user_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to link this profile",
            )

    create_kwargs = portfolio_data.model_dump(exclude_unset=True, exclude_none=False)
    create_kwargs.pop("profile_id", None)
    portfolio = Portfolio(
        user_id=current_user.id,
        profile_id=db_profile_id,
        **create_kwargs,
    )
    await portfolio.create()
    return portfolio


@router.get("/{portfolio_id}", response_model=Portfolio)
async def get_portfolio(
    portfolio_id: Annotated[str, Path(..., description="Portfolio ID")],
    current_user: CurrentActiveUser,
) -> Portfolio:
    """Get a portfolio by ID."""
    return await _get_owned_portfolio(portfolio_id, current_user.id)


@router.put("/{portfolio_id}", response_model=Portfolio)
async def update_portfolio(
    portfolio_data: PortfolioUpdate,
    portfolio_id: Annotated[str, Path(..., description="Portfolio ID")],
    current_user: CurrentActiveUser,
) -> Portfolio:
    """Update a portfolio."""
    portfolio = await _get_owned_portfolio(portfolio_id, current_user.id)
    if portfolio_data.career_summary:
        portfolio.career_summary = portfolio_data.career_summary

    for field, value in portfolio_data.model_dump(exclude_unset=True).items():
        if field == "career_summary":
            continue
        if field == "work_experience":
            value = sort_work_experience(
                [WorkExperience.model_validate(item) for item in value]
            )
        setattr(portfolio, field, value)

    await portfolio.save()
    return portfolio


@router.patch("/{portfolio_id}", response_model=Portfolio)
async def patch_portfolio(
    portfolio_data: PortfolioPatchOperation,
    portfolio_id: Annotated[str, Path(..., description="Portfolio ID")],
    current_user: CurrentActiveUser,
) -> Portfolio:
    """Partially update a portfolio (only specified fields)."""
    portfolio = await _get_owned_portfolio(portfolio_id, current_user.id)
    patch_data = portfolio_data.model_dump(exclude_unset=True)

    if "career_summary" in patch_data:
        portfolio.career_summary = CareerSummary.model_validate(
            patch_data.pop("career_summary")
        )

    for field, value in patch_data.items():
        if field == "work_experience":
            value = sort_work_experience(
                [WorkExperience.model_validate(item) for item in value]
            )
        setattr(portfolio, field, value)

    portfolio.updated_at = datetime.now(UTC)
    await portfolio.save()
    return portfolio


@router.patch("/{portfolio_id}/career-summary", response_model=Portfolio)
async def patch_career_summary(
    career_summary: CareerSummary,
    portfolio_id: Annotated[str, Path(..., description="Portfolio ID")],
    current_user: CurrentActiveUser,
) -> Portfolio:
    return await _update_section(
        portfolio_id, current_user.id, "career_summary", career_summary
    )


@router.patch("/{portfolio_id}/skills", response_model=Portfolio)
async def patch_skills(
    skills: list[Skill],
    portfolio_id: Annotated[str, Path(..., description="Portfolio ID")],
    current_user: CurrentActiveUser,
) -> Portfolio:
    return await _update_section(portfolio_id, current_user.id, "skills", skills)


@router.patch("/{portfolio_id}/work-experience", response_model=Portfolio)
async def patch_work_experience(
    work_experience: list[WorkExperience],
    portfolio_id: Annotated[str, Path(..., description="Portfolio ID")],
    current_user: CurrentActiveUser,
) -> Portfolio:
    return await _update_section(
        portfolio_id, current_user.id, "work_experience", work_experience
    )


@router.patch("/{portfolio_id}/education", response_model=Portfolio)
async def patch_education(
    education: list[Education],
    portfolio_id: Annotated[str, Path(..., description="Portfolio ID")],
    current_user: CurrentActiveUser,
) -> Portfolio:
    return await _update_section(portfolio_id, current_user.id, "education", education)


@router.patch("/{portfolio_id}/projects", response_model=Portfolio)
async def patch_projects(
    projects: list[Project],
    portfolio_id: Annotated[str, Path(..., description="Portfolio ID")],
    current_user: CurrentActiveUser,
) -> Portfolio:
    return await _update_section(portfolio_id, current_user.id, "projects", projects)


@router.patch("/{portfolio_id}/awards", response_model=Portfolio)
async def patch_awards(
    awards: list[Award],
    portfolio_id: Annotated[str, Path(..., description="Portfolio ID")],
    current_user: CurrentActiveUser,
) -> Portfolio:
    return await _update_section(portfolio_id, current_user.id, "awards", awards)


@router.patch("/{portfolio_id}/publications", response_model=Portfolio)
async def patch_publications(
    publications: list[Publication],
    portfolio_id: Annotated[str, Path(..., description="Portfolio ID")],
    current_user: CurrentActiveUser,
) -> Portfolio:
    return await _update_section(
        portfolio_id, current_user.id, "publications", publications
    )


@router.patch("/{portfolio_id}/certifications", response_model=Portfolio)
async def patch_certifications(
    certifications: list[Any],
    portfolio_id: Annotated[str, Path(..., description="Portfolio ID")],
    current_user: CurrentActiveUser,
) -> Portfolio:
    return await _update_section(
        portfolio_id, current_user.id, "certifications", certifications
    )


@router.delete("/{portfolio_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_portfolio(
    portfolio_id: Annotated[str, Path(..., description="Portfolio ID")],
    current_user: CurrentActiveUser,
) -> None:
    """Delete a portfolio."""
    portfolio = await _get_owned_portfolio(portfolio_id, current_user.id)
    await portfolio.delete()


@router.get("/by-profile/{profile_id}", response_model=Portfolio)
async def get_portfolio_by_profile(
    profile_id: Annotated[str, Path(..., description="Profile ID")],
    current_user: CurrentActiveUser,
) -> Portfolio:
    """Get a portfolio by profile ID."""
    portfolio = await Portfolio.find_one(
        Portfolio.profile_id == parse_object_id(profile_id, "profile_id")
    )
    if not portfolio:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Portfolio not found",
        )
    if portfolio.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this portfolio",
        )
    return portfolio


@router.post(
    "/parse-document", response_model=Portfolio, status_code=status.HTTP_200_OK
)
async def parse_portfolio_document(
    current_user: CurrentActiveUser,
    file: UploadFile = File(
        ..., description="Portfolio document (PDF or DOCX) to upload and parse."
    ),
    parser_service: DocumentParserService = Depends(get_document_parser_service),
) -> Portfolio:
    """Parse an uploaded PDF or DOCX document into an unsaved Portfolio payload."""
    await validate_upload(
        file,
        max_bytes=settings.storage.max_pdf_size,
        allowed_magic={
            "application/pdf": PDF_MAGIC,
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document": DOCX_MAGIC,
        },
    )

    try:
        parsed_data_dict = await parser_service.parse_to_portfolio_data(
            file, user_id=str(current_user.id)
        )
        return Portfolio(
            user_id=current_user.id,
            **(parsed_data_dict or {}),
        )
    except ValueError as ve:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to process document: {ve}",
        ) from ve
    except Exception as e:
        logger.error(
            "Unexpected error in parse_portfolio_document for user %s: %s",
            current_user.id,
            e,
            exc_info=True,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An unexpected error occurred processing the document: {str(e)}",
        ) from e
    finally:
        if file:
            await file.close()
