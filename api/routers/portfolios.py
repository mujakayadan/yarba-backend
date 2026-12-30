"""Portfolio router for dynamic section-based portfolios."""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, HTTPException, Path, UploadFile, status
from pydantic import BaseModel

from api.schemas.portfolio_quality import (
    GitHubImportRequest,
    GitHubImportResponse,
    PolishBulletsRequest,
    PolishBulletsResponse,
    PortfolioBulletAuditRequest,
    PortfolioBulletAuditResponse,
    UpsertPortfolioEntryRequest,
    UpsertPortfolioEntryResponse,
)
from config.logging_config import get_logger
from config.settings import settings
from core.database.record import RecordId
from core.exceptions.base import NotFoundException
from core.models.portfolio import Portfolio, PortfolioSection, normalize_sections
from core.models.profile import Profile
from core.services.document_parser_service import DocumentParserService
from core.services.portfolio_bullet_service import PortfolioBulletService
from core.services.portfolio_sync_service import PortfolioSyncService

from ..deps import (
    DOCUMENT_ALLOWED_MAGIC,
    AuthenticatedUser,
    CurrentActiveUser,
    get_document_parser_service,
    get_owned_resource,
    get_portfolio_bullet_service,
    get_portfolio_sync_service,
    parse_object_id,
    require_scopes,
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


class ParsedPortfolioResponse(BaseModel):
    """Parsed portfolio sections plus extracted contact/personal information."""

    sections: list[PortfolioSection] = []
    personal_information: dict[str, str] | None = None


class GenerateSkillsRequest(BaseModel):
    """Optional payload for generating skill categories from portfolio sections."""

    sections: list[PortfolioSection] | None = None
    apply: bool = False


class GenerateSkillsResponse(BaseModel):
    """Generated skills section and optionally persisted portfolio."""

    section: PortfolioSection
    portfolio: Portfolio | None = None


async def _get_owned_portfolio(portfolio_id: str, user_id: RecordId) -> Portfolio:
    return await get_owned_resource(
        Portfolio,
        parse_object_id(portfolio_id, "portfolio_id"),
        user_id,
        "Portfolio",
        forbidden_on_mismatch=True,
    )


def mark_import(sections: list[PortfolioSection], kind: str) -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    key = f"{kind}:{uuid4().hex}"
    when = datetime.now(UTC)
    for section in sections:
        for entry in section.entries:
            entry.source_key = key
            entry.synced_at = when


@router.get("/", response_model=Portfolio)
async def get_portfolios(current_user: CurrentActiveUser) -> Portfolio:
    """Get the portfolio for the current user."""
    portfolio = await Portfolio.find_one(Portfolio.table.c.user_id == current_user.id)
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
    db_profile_id: RecordId | None = None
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
    if await Portfolio.find_one({"user_id": current_user.id}):
        raise HTTPException(status_code=409, detail="Portfolio already exists")
    await portfolio.insert()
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
        Portfolio.table.c.profile_id == parse_object_id(profile_id, "profile_id")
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


async def _backfill_profile_personal_info(
    user_id: RecordId, extracted: dict[str, str]
) -> None:
    """Fill blank personal_information fields on the user's Profile from parsed CV data."""
    if not extracted:
        return
    try:
        profile = await Profile.find_one(Profile.table.c.user_id == user_id)
        if not profile:
            return
        personal = profile.personal_information
        changed = False
        for field in (
            "full_name",
            "email",
            "phone",
            "address",
            "linkedin",
            "github",
            "website",
        ):
            new_val = (extracted.get(field) or "").strip()
            current_val = (getattr(personal, field, None) or "").strip()
            if new_val and not current_val:
                setattr(personal, field, new_val)
                changed = True
        if changed:
            profile.updated_at = datetime.now(UTC)
            await profile.save()
    except Exception as exc:
        logger.warning(
            "Could not backfill personal_information for user %s: %s", user_id, exc
        )


async def _parse_portfolio_uploads(
    files: list[UploadFile],
    user_id: RecordId,
    parse_coro: Any,
    label: str,
) -> ParsedPortfolioResponse:
    """Validate uploaded portfolio documents and return parsed sections and personal info."""
    try:
        parsed_data_dict = dict(await parse_coro or {})
        extracted_personal = parsed_data_dict.pop("personal_information", None)
        cleaned_personal = (
            extracted_personal
            if isinstance(extracted_personal, dict) and extracted_personal
            else None
        )
        if cleaned_personal:
            await _backfill_profile_personal_info(user_id, cleaned_personal)
        raw_sections = parsed_data_dict.get("sections") or []
        parsed_sections = normalize_sections(
            [
                s if isinstance(s, PortfolioSection) else PortfolioSection(**s)
                for s in raw_sections
            ]
        )
        mark_import(parsed_sections, "cv")
        return ParsedPortfolioResponse(
            sections=parsed_sections,
            personal_information=cleaned_personal,
        )
    except ValueError as ve:
        logger.warning("Failed to process %s for user %s: %s", label, user_id, ve)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Could not process the uploaded {label}. Please check the file and try again.",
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
            detail=f"An unexpected error occurred while processing the {label}. Please try again.",
        ) from e
    finally:
        await _close_uploads(files)


@router.post(
    "/parse-document",
    response_model=ParsedPortfolioResponse,
    status_code=status.HTTP_200_OK,
)
async def parse_portfolio_document(
    current_user: CurrentActiveUser,
    file: UploadFile = File(
        ..., description="Portfolio document (PDF or DOCX) to upload and parse."
    ),
    parser_service: DocumentParserService = Depends(get_document_parser_service),
) -> ParsedPortfolioResponse:
    """Parse an uploaded PDF or DOCX document into dynamic sections and personal info."""
    await _validate_document_uploads([file])
    return await _parse_portfolio_uploads(
        [file],
        current_user.id,
        parser_service.parse_to_portfolio_data(file, user_id=str(current_user.id)),
        "document",
    )


@router.post(
    "/parse-documents",
    response_model=ParsedPortfolioResponse,
    status_code=status.HTTP_200_OK,
)
async def parse_portfolio_documents(
    current_user: CurrentActiveUser,
    files: list[UploadFile] = File(
        ...,
        description="One or more PDF or DOCX documents to merge and parse into dynamic portfolio sections.",
    ),
    parser_service: DocumentParserService = Depends(get_document_parser_service),
) -> ParsedPortfolioResponse:
    """Parse and merge multiple PDF or DOCX documents into dynamic sections and personal info."""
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
        transcript = PortfolioSection(**parsed_section)
        mark_import([transcript], "transcript")
        return TranscriptParseResponse(
            section=transcript,
            source_files=source_files,
        )
    except ValueError as ve:
        logger.warning(
            "Failed to process transcript for user %s: %s", current_user.id, ve
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not process the uploaded transcript. Please check the file and try again.",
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
            detail="An unexpected error occurred while processing the transcript. Please try again.",
        ) from e
    finally:
        await _close_uploads(files)


def _upsert_skills_section(
    sections: list[PortfolioSection], generated: PortfolioSection
) -> list[PortfolioSection]:
    """Replace existing grouped_tags skills section in-place or append a new one."""
    updated: list[PortfolioSection] = []
    replaced = False
    for section in sections:
        if not replaced and section.layout == "grouped_tags":
            updated.append(
                section.model_copy(
                    update={
                        "title": section.title.strip() or generated.title,
                        "groups": generated.groups,
                        "enabled": True,
                    }
                )
            )
            replaced = True
        else:
            updated.append(section)
    if not replaced:
        updated.append(generated)
    return normalize_sections(updated)


@router.post(
    "/generate-skills",
    response_model=GenerateSkillsResponse,
    status_code=status.HTTP_200_OK,
)
async def generate_portfolio_skills(
    current_user: CurrentActiveUser,
    payload: GenerateSkillsRequest | None = None,
    parser_service: DocumentParserService = Depends(get_document_parser_service),
) -> GenerateSkillsResponse:
    """Generate uncapped, domain-accurate skill categories from the user's portfolio."""
    request = payload or GenerateSkillsRequest()
    portfolio = await Portfolio.find_one(Portfolio.table.c.user_id == current_user.id)

    source_sections = (
        request.sections
        if request.sections is not None
        else (portfolio.sections if portfolio else None)
    )
    if source_sections is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Portfolio not found",
        )

    try:
        generated_section = await parser_service.generate_skills_from_sections(
            source_sections, user_id=str(current_user.id)
        )
    except ValueError as ve:
        logger.warning("Failed to generate skills for user %s: %s", current_user.id, ve)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not generate skills from your portfolio. Make sure your portfolio has enough content and try again.",
        ) from ve
    except Exception as e:
        logger.error(
            "Unexpected error in generate_portfolio_skills for user %s: %s",
            current_user.id,
            e,
            exc_info=True,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected error occurred while generating skills. Please try again.",
        ) from e

    if request.apply:
        if not portfolio:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Portfolio not found",
            )
        portfolio.sections = _upsert_skills_section(
            request.sections if request.sections is not None else portfolio.sections,
            generated_section,
        )
        portfolio.updated_at = datetime.now(UTC)
        await portfolio.save()
        return GenerateSkillsResponse(section=generated_section, portfolio=portfolio)

    return GenerateSkillsResponse(section=generated_section, portfolio=None)


@router.post(
    "/audit-bullets",
    response_model=PortfolioBulletAuditResponse,
    status_code=status.HTTP_200_OK,
)
async def audit_portfolio_bullets(
    current_user: CurrentActiveUser,
    payload: PortfolioBulletAuditRequest | None = None,
    bullet_service: PortfolioBulletService = Depends(get_portfolio_bullet_service),
) -> PortfolioBulletAuditResponse:
    """Run the deterministic bullet quality rubric on provided or saved portfolio sections."""
    request = payload or PortfolioBulletAuditRequest()
    if request.sections is not None:
        source_sections = request.sections
    else:
        portfolio = await Portfolio.find_one(
            Portfolio.table.c.user_id == current_user.id
        )
        if not portfolio:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Portfolio not found",
            )
        source_sections = portfolio.sections

    return bullet_service.audit_sections(source_sections)


@router.post(
    "/polish-bullets",
    response_model=PolishBulletsResponse,
    status_code=status.HTTP_200_OK,
)
async def polish_portfolio_bullets(
    payload: PolishBulletsRequest,
    current_user: CurrentActiveUser,
    bullet_service: PortfolioBulletService = Depends(get_portfolio_bullet_service),
) -> PolishBulletsResponse:
    """Preview rubric-compliant XYZ rewrites for an entry's bullets without mutating the DB."""
    try:
        return await bullet_service.polish_bullets(
            entry_title=payload.entry_title,
            bullets=payload.bullets,
            context=payload.context,
            user_id=str(current_user.id),
        )
    except ValueError as ve:
        logger.warning(
            "Invalid polish_portfolio_bullets request for user %s: %s",
            current_user.id,
            ve,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not polish bullets. Check your input and try again.",
        ) from ve
    except Exception as exc:
        logger.error(
            "Unexpected error in polish_portfolio_bullets for user %s: %s",
            current_user.id,
            exc,
            exc_info=True,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected error occurred while polishing bullets. Please try again.",
        ) from exc


@router.post(
    "/entries/upsert",
    response_model=UpsertPortfolioEntryResponse,
    status_code=status.HTTP_200_OK,
)
async def upsert_portfolio_entry(
    payload: UpsertPortfolioEntryRequest,
    current_user: Annotated[
        AuthenticatedUser, Depends(require_scopes("portfolios:write"))
    ],
    sync_service: PortfolioSyncService = Depends(get_portfolio_sync_service),
) -> UpsertPortfolioEntryResponse:
    """Idempotently create or update a portfolio section entry (JWT or PAT with portfolios:write)."""
    try:
        return await sync_service.upsert_entry(
            user_id=RecordId(current_user.id),
            request=payload,
        )
    except NotFoundException as nf:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Portfolio not found",
        ) from nf
    except ValueError as ve:
        logger.warning(
            "Invalid upsert_portfolio_entry request for user %s: %s",
            current_user.id,
            ve,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not upsert portfolio entry. Check your payload and try again.",
        ) from ve
    except Exception as exc:
        logger.error(
            "Unexpected error in upsert_portfolio_entry for user %s: %s",
            current_user.id,
            exc,
            exc_info=True,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected error occurred while saving the portfolio entry. Please try again.",
        ) from exc


@router.post(
    "/import/github",
    response_model=GitHubImportResponse,
    status_code=status.HTTP_200_OK,
)
async def import_github_projects(
    payload: GitHubImportRequest,
    current_user: CurrentActiveUser,
    sync_service: PortfolioSyncService = Depends(get_portfolio_sync_service),
) -> GitHubImportResponse:
    """Preview or idempotently import public non-fork GitHub repositories into Projects."""
    try:
        return await sync_service.import_from_github(
            user_id=RecordId(current_user.id),
            request=payload,
        )
    except NotFoundException as nf:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Portfolio not found",
        ) from nf
    except ValueError as ve:
        logger.warning(
            "Invalid import_github_projects request for user %s: %s",
            current_user.id,
            ve,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid GitHub username or profile URL.",
        ) from ve
    except Exception as exc:
        logger.error(
            "Unexpected error in import_github_projects for user %s: %s",
            current_user.id,
            exc,
            exc_info=True,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected error occurred while importing GitHub repositories. Please try again.",
        ) from exc
