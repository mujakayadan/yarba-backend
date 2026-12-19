"""Resumes router."""

from typing import Annotated, Any

from beanie import PydanticObjectId
from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from fastapi.responses import Response
from pydantic import BaseModel

from api.deps import (
    CurrentActiveUser,
    CurrentUser,
    get_latex_service,
    get_portfolio_service,
    get_profile_service,
    get_resume_generation_service,
    get_resume_service,
)
from api.pdf_helpers import (
    compile_pdf_with_timeout,
    delete_stored_file_quietly,
    pdf_download_response,
)
from api.schemas import (
    PaginatedResumeResponse,
    ResumeCreate,
    ResumeFilter,
    ResumeResponse,
    ResumeSelectionList,
    ResumeUpdate,
)
from api.schemas.resume import (
    ResumeFitPagesRequest,
    ResumeFitPagesResponse,
    SortOptions,
)
from config import get_logger
from core.exceptions.base import InternalServerException
from core.models.resume import Resume
from core.services.portfolio_service import PortfolioService
from core.services.profile_service import ProfileService
from core.services.resume_generation_service import ResumeGenerationService
from core.services.resume_service import ResumeService
from core.utils.object_id import require_object_id
from core.utils.resume_pdf_filename import build_resume_pdf_filename
from core.utils.storage import get_storage_provider

router = APIRouter()
logger = get_logger(__name__)


class ResumePDFResponse(BaseModel):
    pdf_url: str | None = None


def convert_resume_to_response(resume: Resume) -> ResumeResponse:
    response = ResumeResponse.model_validate(resume)
    response.has_pdf = bool(resume.resume_pdf_key)
    return response


async def _get_owned_resume_and_profile(
    resume_id: PydanticObjectId,
    user_id: PydanticObjectId,
    resume_generation_service: ResumeGenerationService,
) -> tuple[Resume, Any]:
    try:
        resume, profile, _ = await resume_generation_service.get_resume_data(resume_id)
    except ValueError as exc:
        if "not found" in str(exc).lower():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve resume data.",
        ) from exc

    if resume.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User does not have permission to access this resume.",
        )
    return resume, profile


async def _compile_and_store_resume_pdf(
    resume: Resume,
    profile: Any,
    user_id: PydanticObjectId,
    timeout: int,
    resume_service: ResumeService,
    resume_generation_service: ResumeGenerationService,
    storage_provider: Any,
) -> tuple[bytes, str]:
    pdf_bytes = await compile_pdf_with_timeout(
        resume_generation_service.compile_pdf(resume, profile),
        timeout_seconds=timeout,
        resource_label=f"resume {resume.id}",
    )
    pdf_key = await storage_provider.save_resume_pdf(pdf_bytes, str(resume.id))
    await resume_service.set_resume_pdf_key(
        resume_id=require_object_id(resume.id),
        user_id=user_id,
        pdf_key=pdf_key,
    )
    return pdf_bytes, pdf_key


@router.get("/list-for-selection", response_model=ResumeSelectionList)
async def list_resumes_for_selection(
    current_user: CurrentUser,
    resume_service: ResumeService = Depends(get_resume_service),
    sort_by: str = Query(
        SortOptions.UPDATED_DESC,
        description="Sort field and direction (e.g., updated_desc, title_asc)",
    ),
) -> ResumeSelectionList:
    """Get a compact list of resumes for dropdown selection."""
    items = await resume_service.list_resumes_for_selection(
        PydanticObjectId(current_user.id), sort_by=sort_by
    )
    return ResumeSelectionList(resumes=items)


@router.post("", response_model=ResumeResponse, status_code=status.HTTP_201_CREATED)
async def create_resume(
    request: ResumeCreate,
    current_user: CurrentUser,
    resume_service: ResumeService = Depends(get_resume_service),
    resume_generation_service: ResumeGenerationService = Depends(
        get_resume_generation_service
    ),
    profile_service: ProfileService = Depends(get_profile_service),
    portfolio_service: PortfolioService = Depends(get_portfolio_service),
) -> ResumeResponse:
    """Create a resume, generate tailored content via LLM, and optionally compile PDF."""
    user_id = PydanticObjectId(current_user.id)
    profile = await profile_service.get_profile_by_user_id(user_id)
    portfolio = await portfolio_service.get_portfolio_by_user_id(user_id)

    resume = await resume_service.create_resume(
        user_id=user_id,
        profile_id=require_object_id(profile.id),
        portfolio_id=require_object_id(portfolio.id),
        job_description=request.job_description,
        job_description_url=request.job_description_url,
        template_id=request.template_id,
        target_pages=request.target_pages,
    )
    rid = require_object_id(resume.id)

    try:
        await resume_generation_service.generate_resume_textual_content(resume_id=rid)
    except Exception as exc:
        logger.exception("Failed to generate resume text content for %s", rid)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Resume record was created, but content generation failed. Please try again.",
        ) from exc

    resume = await resume_service.get_resume_by_id(rid, user_id)

    if request.compile_pdf:
        if not resume.content:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot compile PDF: Text content was not populated or is missing.",
            )
        if request.target_pages in (1, 2):
            pdf_bytes, _ = await resume_generation_service.fit_resume_pages(
                resume_id=rid, target_pages=request.target_pages
            )
        else:
            pdf_bytes = await resume_generation_service.compile_pdf(resume, profile)
        if not pdf_bytes:
            raise InternalServerException(
                f"Failed to compile PDF content for resume {resume.id}"
            )
        pdf_key = await get_storage_provider().save_resume_pdf(pdf_bytes, str(rid))
        resume = await resume_service.set_resume_pdf_key(
            resume_id=rid, user_id=user_id, pdf_key=pdf_key
        )

    return convert_resume_to_response(resume)


@router.get("", response_model=PaginatedResumeResponse)
async def get_resumes(
    current_user: CurrentUser,
    skip: int = Query(0, ge=0),
    limit: int = Query(10, ge=1, le=100),
    sort_by: str = Query("updated_desc"),
    search_term: str | None = Query(None),
    resume_service: ResumeService = Depends(get_resume_service),
) -> PaginatedResumeResponse:
    """List paginated resumes for the current user."""
    user_id = PydanticObjectId(current_user.id)
    filter_params = ResumeFilter(
        skip=skip, limit=limit, sort_by=sort_by, search_term=search_term
    )
    resumes = await resume_service.filter_resumes(
        user_id=user_id, filter_params=filter_params
    )
    total = await resume_service.count_resumes(
        user_id=user_id, filter_params=filter_params
    )
    return PaginatedResumeResponse(
        items=[convert_resume_to_response(r) for r in resumes], total=total
    )


@router.get("/templates", response_model=list[dict[str, str]])
async def get_available_templates(
    _current_user: CurrentUser,
    latex_service: Any = Depends(get_latex_service),
) -> list[dict[str, str]]:
    """Get available resume LaTeX templates."""
    return latex_service.get_available_resume_templates()


@router.get("/{resume_id}", response_model=ResumeResponse)
async def get_resume(
    resume_id: Annotated[PydanticObjectId, Path(description="Resume ID")],
    current_user: CurrentUser,
    resume_service: ResumeService = Depends(get_resume_service),
) -> ResumeResponse:
    """Get a resume by ID."""
    resume = await resume_service.get_resume_by_id(
        resume_id=resume_id, user_id=PydanticObjectId(current_user.id)
    )
    return convert_resume_to_response(resume)


@router.put("/{resume_id}", response_model=ResumeResponse)
async def update_resume(
    resume_id: Annotated[PydanticObjectId, Path(description="Resume ID")],
    request: ResumeUpdate,
    current_user: CurrentUser,
    resume_service: ResumeService = Depends(get_resume_service),
) -> ResumeResponse:
    """Update a resume."""
    updated = await resume_service.update_resume(
        resume_id=resume_id,
        user_id=PydanticObjectId(current_user.id),
        update_data=request.model_dump(exclude_unset=True),
    )
    return convert_resume_to_response(updated)


@router.delete("/{resume_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_resume(
    resume_id: Annotated[PydanticObjectId, Path(description="Resume ID")],
    current_user: CurrentUser,
    resume_service: ResumeService = Depends(get_resume_service),
) -> None:
    """Delete a resume."""
    await resume_service.delete_resume(resume_id, PydanticObjectId(current_user.id))


@router.post(
    "/{resume_id}/duplicate",
    response_model=ResumeResponse,
    status_code=status.HTTP_201_CREATED,
)
async def duplicate_resume(
    resume_id: Annotated[PydanticObjectId, Path(description="Resume ID")],
    current_user: CurrentUser,
    resume_service: ResumeService = Depends(get_resume_service),
) -> ResumeResponse:
    """Duplicate an existing resume without copying its stored PDF."""
    duplicated = await resume_service.duplicate_resume(
        resume_id=resume_id, user_id=PydanticObjectId(current_user.id)
    )
    return convert_resume_to_response(duplicated)


@router.get("/{resume_id}/pdf", response_model=ResumePDFResponse)
async def get_resume_pdf(
    resume_id: Annotated[PydanticObjectId, Path(description="Resume ID")],
    current_user: CurrentUser,
    timeout: int = Query(30, ge=5, le=60),
    force: bool = Query(False, description="Force fresh PDF recompilation"),
    resume_service: ResumeService = Depends(get_resume_service),
    resume_generation_service: ResumeGenerationService = Depends(
        get_resume_generation_service
    ),
) -> ResumePDFResponse:
    """Get or compile and store the resume PDF URL."""
    user_id = PydanticObjectId(current_user.id)
    resume, profile = await _get_owned_resume_and_profile(
        resume_id, user_id, resume_generation_service
    )
    storage = get_storage_provider()

    if resume.resume_pdf_key and not force:
        pdf_url = storage.get_url(resume.resume_pdf_key)
        if not pdf_url:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="PDF is temporarily unavailable or the stored key is invalid.",
            )
        return ResumePDFResponse(pdf_url=pdf_url)

    _, pdf_key = await _compile_and_store_resume_pdf(
        resume,
        profile,
        user_id,
        timeout,
        resume_service,
        resume_generation_service,
        storage,
    )
    return ResumePDFResponse(pdf_url=storage.get_url(pdf_key))


@router.get("/{resume_id}/pdf/download")
async def download_resume_pdf(
    resume_id: Annotated[PydanticObjectId, Path(description="Resume ID")],
    current_user: CurrentUser,
    timeout: int = Query(30, ge=5, le=60),
    resume_service: ResumeService = Depends(get_resume_service),
    resume_generation_service: ResumeGenerationService = Depends(
        get_resume_generation_service
    ),
) -> Response:
    """Download resume PDF bytes directly through the API."""
    user_id = PydanticObjectId(current_user.id)
    resume, profile = await _get_owned_resume_and_profile(
        resume_id, user_id, resume_generation_service
    )
    storage = get_storage_provider()

    if resume.resume_pdf_key:
        pdf_bytes = await storage.get_file(resume.resume_pdf_key)
    else:
        pdf_bytes, _ = await _compile_and_store_resume_pdf(
            resume,
            profile,
            user_id,
            timeout,
            resume_service,
            resume_generation_service,
            storage,
        )

    filename = build_resume_pdf_filename(resume.company_name, resume.job_title)
    return pdf_download_response(pdf_bytes, filename)


@router.post("/{resume_id}/fit-pages", response_model=ResumeFitPagesResponse)
async def fit_resume_pages(
    resume_id: Annotated[PydanticObjectId, Path(description="Resume ID")],
    request: ResumeFitPagesRequest,
    current_user: CurrentUser,
    resume_service: ResumeService = Depends(get_resume_service),
    resume_generation_service: ResumeGenerationService = Depends(
        get_resume_generation_service
    ),
) -> ResumeFitPagesResponse:
    """Compile, measure, and iteratively adjust an existing resume to fit target_pages."""
    user_id = PydanticObjectId(current_user.id)
    resume = await resume_service.get_resume_by_id(resume_id=resume_id, user_id=user_id)
    if not resume.content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot fit pages: resume has no content yet.",
        )

    try:
        pdf_bytes, fit_result = await resume_generation_service.fit_resume_pages(
            resume_id=resume_id, target_pages=request.target_pages
        )
    except ValueError as exc:
        logger.warning(
            "Failed to fit resume %s to %s pages: %s",
            resume_id,
            request.target_pages,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not adjust resume length. Please check the resume content and try again.",
        ) from exc

    pdf_key = await get_storage_provider().save_resume_pdf(pdf_bytes, str(resume_id))
    updated_resume = await resume_service.set_resume_pdf_key(
        resume_id=resume_id, user_id=user_id, pdf_key=pdf_key
    )
    return ResumeFitPagesResponse(
        resume=convert_resume_to_response(updated_resume),
        target_pages=fit_result.target_pages,
        actual_pages=fit_result.actual_pages,
        last_page_fill_ratio=fit_result.last_page_fill_ratio,
        layout_density=fit_result.layout_density,
        iterations=fit_result.iterations,
        status=fit_result.status,
        message=fit_result.message,
    )


@router.post("/{resume_id}/regenerate", response_model=ResumeResponse)
async def regenerate_resume(
    resume_id: Annotated[PydanticObjectId, Path(description="Resume ID")],
    current_user: CurrentUser,
    generate_pdf: bool = Query(True),
    resume_service: ResumeService = Depends(get_resume_service),
    resume_generation_service: ResumeGenerationService = Depends(
        get_resume_generation_service
    ),
    profile_service: ProfileService = Depends(get_profile_service),
) -> ResumeResponse:
    """Regenerate resume content and optionally recompile PDF."""
    user_id = PydanticObjectId(current_user.id)
    await resume_service.get_resume_by_id(resume_id=resume_id, user_id=user_id)
    await resume_generation_service.generate_resume_textual_content(resume_id=resume_id)

    if generate_pdf:
        updated = await resume_service.get_resume_by_id(
            resume_id=resume_id, user_id=user_id
        )
        storage = get_storage_provider()
        if updated.target_pages in (1, 2):
            pdf_bytes, _ = await resume_generation_service.fit_resume_pages(
                resume_id=resume_id, target_pages=updated.target_pages
            )
            pdf_key = await storage.save_resume_pdf(pdf_bytes, str(resume_id))
            await resume_service.set_resume_pdf_key(
                resume_id=resume_id, user_id=user_id, pdf_key=pdf_key
            )
        else:
            profile = await profile_service.get_profile_by_id(updated.profile_id)
            await _compile_and_store_resume_pdf(
                updated,
                profile,
                user_id,
                timeout=60,
                resume_service=resume_service,
                resume_generation_service=resume_generation_service,
                storage_provider=storage,
            )

    final_resume = await resume_service.get_resume_by_id(
        resume_id=resume_id, user_id=user_id
    )
    return convert_resume_to_response(final_resume)


@router.delete("/{resume_id}/pdf", response_model=ResumePDFResponse)
async def delete_resume_pdf(
    current_user: CurrentActiveUser,
    resume_id: Annotated[PydanticObjectId, Path(..., description="Resume ID")],
    resume_service: ResumeService = Depends(get_resume_service),
):
    """Delete the stored PDF file for a resume."""
    user_id = PydanticObjectId(current_user.id)
    resume = await resume_service.get_resume_by_id(resume_id=resume_id, user_id=user_id)
    if resume.resume_pdf_key:
        await delete_stored_file_quietly(get_storage_provider(), resume.resume_pdf_key)
        await resume_service.set_resume_pdf_key(
            resume_id=resume_id, user_id=user_id, pdf_key=None
        )
    return {"pdf_url": None}
