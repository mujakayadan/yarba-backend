"""Router for job-related operations."""

from typing import Annotated

from beanie import PydanticObjectId
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, HttpUrl

from api.deps import get_job_service, require_scopes
from config.logging_config import get_logger
from core.models.job_extractor import JobDetails
from core.models.resume_job import JobStatus
from core.models.user import AuthenticatedUser
from core.services.job_service import JobService
from core.services.resume_jobs import PUBLIC, control, history, jobs, owned, status

router = APIRouter(
    tags=["jobs"],
    responses={404: {"description": "Not found"}},
)

# Initialize logger for this module
logger = get_logger(__name__)


class JobExtractionRequest(BaseModel):
    url: HttpUrl


@router.post(
    "/extract/", response_model=JobDetails, summary="Extract Job Details from URL"
)
async def extract_job_details(
    url: Annotated[
        HttpUrl, Query(description="URL of the job posting to extract details from.")
    ],
    _current_user: Annotated[
        AuthenticatedUser, Depends(require_scopes("jobs:extract"))
    ],
    job_service: JobService = Depends(get_job_service),
):
    """Extracts job title, description, and other relevant details from a given job posting URL."""
    if not url:
        raise HTTPException(status_code=400, detail="URL parameter is required.")

    try:
        job_details = await job_service.extract_job_details_from_url(str(url))
        if not job_details:
            raise HTTPException(
                status_code=404,
                detail=f"Could not extract job details from the provided URL: {url}",
            )
        return job_details
    except HTTPException as http_exc:
        # Re-raise HTTPException directly
        raise http_exc
    except ValueError as val_exc:
        logger.warning("Invalid job extraction request for URL %s: %s", url, val_exc)
        raise HTTPException(
            status_code=400,
            detail="Invalid job posting URL or unsupported page format.",
        ) from val_exc
    except Exception as e:
        # Log the exception details for debugging
        logger.error(
            f"Unexpected error during job extraction from URL {url}: {e}", exc_info=True
        )
        raise HTTPException(
            status_code=500,
            detail="Could not extract job details from that URL. Please paste the job description manually.",
        ) from e


JobUser = Annotated[AuthenticatedUser, Depends(require_scopes("resumes:write"))]


@router.get("")
async def list_jobs(user: JobUser) -> list[JobStatus]:
    rows = (
        await jobs()
        .find(
            {"user_id": PydanticObjectId(user.id)},
            PUBLIC,
            sort=[("created", -1)],
            limit=30,
        )
        .to_list()
    )
    return [status(row) for row in rows]


@router.get("/{job_id}")
async def get_job(job_id: PydanticObjectId, user: JobUser) -> JobStatus:
    row = await owned(PydanticObjectId(user.id), job_id)
    if not row:
        raise HTTPException(404, "Job not found")
    return status(row)


@router.get(
    "/{job_id}/events",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def stream_job(
    job_id: PydanticObjectId,
    user: JobUser,
    last_event_id: Annotated[int, Header(ge=0)] = 0,
) -> StreamingResponse:
    snapshot = await get_job(job_id, user)
    if last_event_id > snapshot.sequence:
        raise HTTPException(400, "Unknown event sequence")

    async def events():
        async for event in history(PydanticObjectId(user.id), job_id, last_event_id):
            if event is None:
                yield ": keepalive\n\n"
            else:
                yield f"id: {event.sequence}\nevent: progress\ndata: {event.model_dump_json()}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def change_job(
    job_id: PydanticObjectId, user: AuthenticatedUser, *, retry: bool
) -> JobStatus:
    await get_job(job_id, user)
    result = await control(PydanticObjectId(user.id), job_id, retry=retry)
    if not result:
        raise HTTPException(409, "Job cannot be changed in its current state")
    return result


@router.post("/{job_id}/cancel")
async def cancel_job(job_id: PydanticObjectId, user: JobUser) -> JobStatus:
    return await change_job(job_id, user, retry=False)


@router.post("/{job_id}/retry")
async def retry_job(job_id: PydanticObjectId, user: JobUser) -> JobStatus:
    return await change_job(job_id, user, retry=True)
