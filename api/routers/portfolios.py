"""Portfolio router for dynamic section-based portfolios."""

from datetime import UTC, datetime
from typing import Annotated, Any

from beanie import PydanticObjectId
from fastapi import APIRouter, Depends, File, HTTPException, Path, UploadFile, status
from pydantic import BaseModel

from config.logging_config import get_logger
from config.settings import settings
from core.models.portfolio import Portfolio, PortfolioSection, normalize_sections
from core.models.profile import Profile
from core.services.document_parser_service import DocumentParserService

from ..deps import (
    DOCUMENT_ALLOWED_MAGIC,
    CurrentActiveUser,
    get_document_parser_service,
    get_owned_resource,
    parse_object_id,
    validate_upload,
)

MAX_PARSE_FILES = 10
MAX_TOTAL_PARSE_BYTES = 25 * 1024 * 1024

router = APIRouter()
logger = get_logger(__name__)


class PortfolioCreate(BaseModel):
    """Portfolio creation payload."""

    profile_id: str | None = None
    sections: list[PortfolioSection] = []


class PortfolioUpdate(BaseModel):
    """Portfolio update payload."""

    sections: list[PortfolioSection] | None = None
    is_active: bool | None = None
    version: str | None = None


class PortfolioPatchOperation(BaseModel):
    """Schema for partial portfolio updates."""

    sections: list[PortfolioSection] | None = None
    is_active: bool | None = None
    version: str | None = None


class TranscriptParseResponse(BaseModel):
    """Parsed academic transcript payload."""

    section: PortfolioSection
    source_files: list[str]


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

    portfolio = Portfolio(
        user_id=current_user.id,
        profile_id=db_profile_id,
        sections=normalize_sections(portfolio_data.sections),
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
    if portfolio_data.sections is not None:
        portfolio.sections = normalize_sections(portfolio_data.sections)
    portfolio.updated_at = datetime.now(UTC)
    await portfolio.save()
    return portfolio


@router.patch("/{portfolio_id}", response_model=Portfolio)
async def patch_portfolio(
    portfolio_data: PortfolioPatchOperation,
    portfolio_id: Annotated[str, Path(..., description="Portfolio ID")],
    current_user: CurrentActiveUser,
) -> Portfolio:
    """Partially update a portfolio."""
    portfolio = await _get_owned_portfolio(portfolio_id, current_user.id)
    if portfolio_data.sections is not None:
        portfolio.sections = normalize_sections(portfolio_data.sections)
    portfolio.updated_at = datetime.now(UTC)
    await portfolio.save()
    return portfolio


@router.put("/{portfolio_id}/sections", response_model=Portfolio)
async def replace_portfolio_sections(
    sections: list[PortfolioSection],
    portfolio_id: Annotated[str, Path(..., description="Portfolio ID")],
    current_user: CurrentActiveUser,
) -> Portfolio:
    """Replace and reorder the sections list on a portfolio."""
    portfolio = await _get_owned_portfolio(portfolio_id, current_user.id)
    portfolio.sections = normalize_sections(sections)
    portfolio.updated_at = datetime.now(UTC)
    await portfolio.save()
    return portfolio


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


async def _validate_document_uploads(files: list[UploadFile]) -> None:
    """Validate 1..MAX_PARSE_FILES PDF/DOCX uploads and cumulative size."""
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one document file is required.",
        )
    if len(files) > MAX_PARSE_FILES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"You can upload at most {MAX_PARSE_FILES} documents at once.",
        )

    total_bytes = 0
    for file in files:
        content = await validate_upload(
            file,
            max_bytes=settings.storage.max_pdf_size,
            allowed_magic=DOCUMENT_ALLOWED_MAGIC,
        )
        total_bytes += len(content)
        if total_bytes > MAX_TOTAL_PARSE_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=(
                    "Total upload size exceeds the "
                    f"{MAX_TOTAL_PARSE_BYTES // (1024 * 1024)} MB limit."
                ),
            )


async def _close_uploads(files: list[UploadFile]) -> None:
    for file in files:
        await file.close()


async def _parse_portfolio_uploads(
    files: list[UploadFile],
    user_id: PydanticObjectId,
    parse_coro: Any,
    label: str,
) -> Portfolio:
    """Validate uploaded portfolio documents and convert parsed data to a Portfolio."""
    try:
        parsed_data_dict = await parse_coro
        return Portfolio(
            user_id=user_id,
            **(parsed_data_dict or {}),
        )
    except ValueError as ve:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to process {label}: {ve}",
        ) from ve
    except Exception as e:
        logger.error(
            "Unexpected error parsing %s for user %s: %s",
            label,
            user_id,
            e,
            exc_info=True,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An unexpected error occurred processing the {label}: {str(e)}",
        ) from e
    finally:
        await _close_uploads(files)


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
    """Parse an uploaded PDF or DOCX document into an unsaved dynamic Portfolio payload."""
    await _validate_document_uploads([file])
    return await _parse_portfolio_uploads(
        [file],
        current_user.id,
        parser_service.parse_to_portfolio_data(file, user_id=str(current_user.id)),
        "document",
    )


@router.post(
    "/parse-documents", response_model=Portfolio, status_code=status.HTTP_200_OK
)
async def parse_portfolio_documents(
    current_user: CurrentActiveUser,
    files: list[UploadFile] = File(
        ...,
        description="One or more PDF or DOCX documents to merge and parse into dynamic portfolio sections.",
    ),
    parser_service: DocumentParserService = Depends(get_document_parser_service),
) -> Portfolio:
    """Parse and merge multiple PDF or DOCX documents into an unsaved dynamic Portfolio payload."""
    await _validate_document_uploads(files)
    return await _parse_portfolio_uploads(
        files,
        current_user.id,
        parser_service.parse_files_to_portfolio_data(
            files, user_id=str(current_user.id)
        ),
        "documents",
    )


@router.post(
    "/parse-transcript",
    response_model=TranscriptParseResponse,
    status_code=status.HTTP_200_OK,
)
async def parse_transcript_documents(
    current_user: CurrentActiveUser,
    files: list[UploadFile] = File(
        ...,
        description="One or more academic transcript documents (PDF or DOCX) to extract an Education section.",
    ),
    parser_service: DocumentParserService = Depends(get_document_parser_service),
) -> TranscriptParseResponse:
    """Parse one or more academic transcript files into a timeline Education section."""
    await _validate_document_uploads(files)
    source_files = [file.filename or "transcript" for file in files]

    try:
        parsed_section = await parser_service.parse_transcript_files(
            files, user_id=str(current_user.id)
        )
        return TranscriptParseResponse(
            section=PortfolioSection(**parsed_section),
            source_files=source_files,
        )
    except ValueError as ve:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to process transcript: {ve}",
        ) from ve
    except Exception as e:
        logger.error(
            "Unexpected error in parse_transcript_documents for user %s: %s",
            current_user.id,
            e,
            exc_info=True,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An unexpected error occurred processing the transcript: {str(e)}",
        ) from e
    finally:
        await _close_uploads(files)
