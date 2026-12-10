"""API router for cover letter endpoints."""

import re
from typing import Annotated

from beanie import PydanticObjectId
from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    HTTPException,
    Path,
    Query,
    UploadFile,
    status,
)
from fastapi.responses import Response
from pydantic import BaseModel

from api.deps import (
    PDF_MAGIC,
    CurrentActiveUser,
    CurrentUser,
    get_cover_letter_generation_service,
    get_cover_letter_service,
    get_portfolio_service,
    get_profile_service,
    validate_upload,
)
from api.pdf_helpers import (
    compile_pdf_with_timeout,
    delete_stored_file_quietly,
    pdf_download_response,
)
from api.schemas import CoverLetterFilter
from api.schemas.cover_letter import (
    CoverLetterCreate,
    CoverLetterResponse,
    CoverLetterUpdate,
    PaginatedCoverLetterResponse,
)
from config.logging_config import get_logger
from config.settings import settings
from core.services.cover_letter_generation_service import CoverLetterGenerationService
from core.services.cover_letter_service import CoverLetterService
from core.services.portfolio_service import PortfolioService
from core.services.profile_service import ProfileService
from core.utils.object_id import require_object_id
from core.utils.storage import get_storage_provider

logger = get_logger(__name__)
router = APIRouter()


class CoverLetterPDFResponse(BaseModel):
    pdf_url: str | None = None


def convert_cover_letter_to_response(cover_letter) -> CoverLetterResponse:
    response = CoverLetterResponse.model_validate(cover_letter)
    response.has_pdf = bool(cover_letter.cover_letter_pdf_key)
    return response


def _sanitize_download_filename(filename: str) -> str:
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", filename.strip())
    return re.sub(r"\s+", "_", stem) or "cover-letter"


@router.get("", response_model=PaginatedCoverLetterResponse)
async def get_cover_letters(
    current_user: CurrentUser,
    cover_letter_service: CoverLetterService = Depends(get_cover_letter_service),
    template_id: str | None = Query(None),
    resume_id: PydanticObjectId | None = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(10, ge=1, le=100),
    sort_by: str = Query("updated_desc"),
) -> PaginatedCoverLetterResponse:
    """List paginated cover letters for the current user."""
    filter_params = CoverLetterFilter(
        template_id=template_id,
        resume_id=resume_id,
        skip=skip,
        limit=limit,
        sort_by=sort_by,
    )
    items = await cover_letter_service.filter_cover_letters(
        user_id=current_user.id, filter_params=filter_params
    )
    total = await cover_letter_service.count_cover_letters(
        user_id=current_user.id, filter_params=filter_params
    )
    return PaginatedCoverLetterResponse(
        items=[convert_cover_letter_to_response(cl) for cl in items], total=total
    )


@router.get("/{cover_letter_id}", response_model=CoverLetterResponse)
async def get_cover_letter(
    cover_letter_id: Annotated[PydanticObjectId, Path(description="Cover letter ID")],
    current_user: CurrentUser,
    cover_letter_service: CoverLetterService = Depends(get_cover_letter_service),
) -> CoverLetterResponse:
    """Get a cover letter by ID."""
    cover_letter = await cover_letter_service.get_cover_letter_by_id(
        cover_letter_id=cover_letter_id, user_id=current_user.id
    )
    return convert_cover_letter_to_response(cover_letter)


@router.post(
    "", response_model=CoverLetterResponse, status_code=status.HTTP_201_CREATED
)
async def create_cover_letter(
    cover_letter_data: Annotated[
        CoverLetterCreate, Body(description="Cover letter data")
    ],
    current_user: CurrentUser,
    cover_letter_service: CoverLetterService = Depends(get_cover_letter_service),
    profile_service: ProfileService = Depends(get_profile_service),
    portfolio_service: PortfolioService = Depends(get_portfolio_service),
    generation_service: CoverLetterGenerationService = Depends(
        get_cover_letter_generation_service
    ),
) -> CoverLetterResponse:
    """Create a cover letter for an existing resume and generate its content."""
    user_id = PydanticObjectId(current_user.id)
    try:
        profile = await profile_service.get_profile_by_user_id(user_id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to retrieve user profile.",
        ) from exc
    try:
        portfolio = await portfolio_service.get_portfolio_by_user_id(user_id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to retrieve user portfolio.",
        ) from exc

    template_id = "default"
    if profile.system_preferences and profile.system_preferences.templates:
        template_id = profile.system_preferences.templates.get(
            "default_cover_letter_template_id", "default"
        )

    cover_letter = await cover_letter_service.create_cover_letter(
        user_id=user_id,
        profile_id=require_object_id(profile.id),
        portfolio_id=require_object_id(portfolio.id),
        resume_id=cover_letter_data.resume_id,
        template_id=template_id,
    )
    cl_id = require_object_id(cover_letter.id)

    try:
        await generation_service.generate_cover_letter_content(cover_letter_id=cl_id)
        if cover_letter_data.generate_pdf:
            await generation_service.generate_pdf(cl_id)
        cover_letter = await cover_letter_service.get_cover_letter_by_id(
            cover_letter_id=cl_id, user_id=user_id
        )
    except Exception as exc:
        logger.error(f"Error during cover letter generation for {cl_id}: {exc}")

    return convert_cover_letter_to_response(cover_letter)


@router.patch("/{cover_letter_id}", response_model=CoverLetterResponse)
async def update_cover_letter(
    cover_letter_id: Annotated[PydanticObjectId, Path(description="Cover letter ID")],
    cover_letter_data: Annotated[
        CoverLetterUpdate, Body(description="Cover letter update data")
    ],
    current_user: CurrentUser,
    cover_letter_service: CoverLetterService = Depends(get_cover_letter_service),
) -> CoverLetterResponse:
    """Update a cover letter."""
    updated = await cover_letter_service.update_cover_letter(
        cover_letter_id=cover_letter_id,
        user_id=current_user.id,
        **cover_letter_data.model_dump(exclude_unset=True),
    )
    return convert_cover_letter_to_response(updated)


@router.delete("/{cover_letter_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_cover_letter(
    cover_letter_id: Annotated[PydanticObjectId, Path(description="Cover letter ID")],
    current_user: CurrentUser,
    cover_letter_service: CoverLetterService = Depends(get_cover_letter_service),
) -> None:
    """Delete a cover letter."""
    await cover_letter_service.delete_cover_letter(
        cover_letter_id=cover_letter_id, user_id=current_user.id
    )


@router.post(
    "/{cover_letter_id}/duplicate",
    response_model=CoverLetterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def duplicate_cover_letter(
    cover_letter_id: Annotated[PydanticObjectId, Path(description="Cover letter ID")],
    current_user: CurrentUser,
    cover_letter_service: CoverLetterService = Depends(get_cover_letter_service),
) -> CoverLetterResponse:
    """Duplicate an existing cover letter without copying its stored PDF."""
    duplicated = await cover_letter_service.duplicate_cover_letter(
        cover_letter_id=cover_letter_id,
        user_id=PydanticObjectId(current_user.id),
    )
    return convert_cover_letter_to_response(duplicated)


@router.post("/{cover_letter_id}/generate", response_model=CoverLetterResponse)
async def generate_cover_letter(
    cover_letter_id: Annotated[PydanticObjectId, Path(description="Cover letter ID")],
    current_user: CurrentUser,
    cover_letter_service: CoverLetterService = Depends(get_cover_letter_service),
    generation_service: CoverLetterGenerationService = Depends(
        get_cover_letter_generation_service
    ),
) -> CoverLetterResponse:
    """Generate cover letter content based on job description."""
    await cover_letter_service.get_cover_letter_by_id(
        cover_letter_id=cover_letter_id, user_id=current_user.id
    )
    await generation_service.generate_cover_letter_content(
        cover_letter_id=cover_letter_id
    )
    updated = await cover_letter_service.get_cover_letter_by_id(
        cover_letter_id=cover_letter_id, user_id=current_user.id
    )
    return convert_cover_letter_to_response(updated)


@router.post("/{cover_letter_id}/pdf", response_model=CoverLetterPDFResponse)
async def generate_cover_letter_pdf(
    cover_letter_id: Annotated[PydanticObjectId, Path(description="Cover letter ID")],
    current_user: CurrentUser,
    timeout: int = Query(30, ge=5, le=60),
    cover_letter_service: CoverLetterService = Depends(get_cover_letter_service),
    generation_service: CoverLetterGenerationService = Depends(
        get_cover_letter_generation_service
    ),
) -> CoverLetterPDFResponse:
    """Generate and store PDF for a cover letter, returning its storage URL."""
    await cover_letter_service.get_cover_letter_by_id(
        cover_letter_id=cover_letter_id, user_id=current_user.id
    )
    await compile_pdf_with_timeout(
        generation_service.generate_pdf(cover_letter_id=cover_letter_id),
        timeout_seconds=timeout,
        resource_label=f"cover letter {cover_letter_id}",
    )
    updated = await cover_letter_service.get_cover_letter_by_id(
        cover_letter_id=cover_letter_id, user_id=current_user.id
    )
    if not updated.cover_letter_pdf_key:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="PDF was generated but storage key is missing",
        )
    return CoverLetterPDFResponse(
        pdf_url=get_storage_provider().get_url(updated.cover_letter_pdf_key)
    )


@router.get(
    "/{cover_letter_id}/pdf",
    response_model=CoverLetterPDFResponse,
    responses={
        200: {"description": "PDF URL"},
        404: {"description": "Cover letter not found or PDF not available"},
    },
)
async def get_cover_letter_pdf(
    cover_letter_id: Annotated[PydanticObjectId, Path(description="Cover letter ID")],
    current_user: CurrentUser,
    cover_letter_service: CoverLetterService = Depends(get_cover_letter_service),
) -> CoverLetterPDFResponse:
    """Get the stored PDF URL for a cover letter."""
    cover_letter = await cover_letter_service.get_cover_letter_by_id(
        cover_letter_id=cover_letter_id, user_id=current_user.id
    )
    if not cover_letter.cover_letter_pdf_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="PDF not available for this cover letter. Generate PDF first.",
        )
    return CoverLetterPDFResponse(
        pdf_url=get_storage_provider().get_url(cover_letter.cover_letter_pdf_key)
    )


@router.get("/{cover_letter_id}/pdf/download")
async def download_cover_letter_pdf(
    cover_letter_id: Annotated[PydanticObjectId, Path(description="Cover letter ID")],
    current_user: CurrentUser,
    cover_letter_service: CoverLetterService = Depends(get_cover_letter_service),
) -> Response:
    """Download cover letter PDF bytes directly through the API."""
    cover_letter = await cover_letter_service.get_cover_letter_by_id(
        cover_letter_id=cover_letter_id, user_id=current_user.id
    )
    if not cover_letter.cover_letter_pdf_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="PDF not available for this cover letter. Generate PDF first.",
        )
    pdf_bytes = await get_storage_provider().get_file(cover_letter.cover_letter_pdf_key)
    filename = (
        f"{_sanitize_download_filename(cover_letter.title or 'cover-letter')}.pdf"
    )
    return pdf_download_response(pdf_bytes, filename)


@router.post("/{cover_letter_id}/upload-pdf", response_model=CoverLetterPDFResponse)
async def upload_cover_letter_pdf(
    current_user: CurrentActiveUser,
    cover_letter_id: Annotated[
        PydanticObjectId, Path(..., description="Cover Letter ID")
    ],
    file: UploadFile = File(..., description="PDF file to upload"),
    cover_letter_service: CoverLetterService = Depends(get_cover_letter_service),
):
    """Upload a PDF file directly for a cover letter."""
    content = await validate_upload(
        file,
        max_bytes=settings.storage.max_pdf_size,
        allowed_magic=PDF_MAGIC,
        allowed_content_types={"application/pdf"},
    )
    cover_letter = await cover_letter_service.get_cover_letter_by_id(
        cover_letter_id=cover_letter_id, user_id=current_user.id
    )
    storage = get_storage_provider()
    await delete_stored_file_quietly(storage, cover_letter.cover_letter_pdf_key)
    pdf_key = await storage.save_cover_letter_pdf(content, str(cover_letter_id))
    await cover_letter_service.update_cover_letter(
        cover_letter_id=cover_letter_id,
        user_id=current_user.id,
        cover_letter_pdf_key=pdf_key,
    )
    return {"pdf_url": storage.get_url(pdf_key)}


@router.delete("/{cover_letter_id}/pdf", response_model=CoverLetterPDFResponse)
async def delete_cover_letter_pdf(
    current_user: CurrentActiveUser,
    cover_letter_id: Annotated[
        PydanticObjectId, Path(..., description="Cover Letter ID")
    ],
    cover_letter_service: CoverLetterService = Depends(get_cover_letter_service),
):
    """Delete the stored PDF file for a cover letter."""
    cover_letter = await cover_letter_service.get_cover_letter_by_id(
        cover_letter_id=cover_letter_id, user_id=current_user.id
    )
    if cover_letter.cover_letter_pdf_key:
        await delete_stored_file_quietly(
            get_storage_provider(), cover_letter.cover_letter_pdf_key
        )
        await cover_letter_service.update_cover_letter(
            cover_letter_id=cover_letter_id,
            user_id=current_user.id,
            cover_letter_pdf_key=None,
        )
    return {"pdf_url": None}
