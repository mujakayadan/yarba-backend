"""Router for job-related operations."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, HttpUrl

from api.deps import get_job_service, require_scopes
from config.logging_config import get_logger
from core.database.record import RecordId
from core.models.job_extractor import JobDetails
from core.models.resume_job import JobStatus, ResumeJob
from core.models.user import AuthenticatedUser
from core.services.job_service import JobService
from core.services.resume_jobs import control, history, owned, status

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
    from sqlalchemy import select

    from core.database.init import engine

    c = ResumeJob.table.c
    async with engine.connect() as conn:
        result = await conn.execute(
            select(c.id, c.events, c.state)
            .where(
                c.user_id == user.id,
                c.request["verification"].as_boolean().is_not(True),
                c.events[-1]["dismissed"].as_boolean().is_not(True),
            )
            .order_by(c.created.desc())
            .limit(30)
        )
        rows = [dict(row) for row in result.mappings()]
    return [status(row) for row in rows]


@router.post("/{job_id}/dismiss", status_code=204)
async def dismiss_job(job_id: RecordId, user: JobUser) -> None:
    """Hide a failed job from the dashboard while retaining its retry link."""
    from sqlalchemy import func, update

    from core.database.init import engine

    table = ResumeJob.table
    c = table.c
    async with engine.begin() as conn:
        result = await conn.execute(
            update(table)
            .where(c.id == job_id, c.user_id == user.id, c.state == "failed")
            .values(
                events=func.jsonb_set(
                    c.events, ["-1", "dismissed"], func.to_jsonb(True)
                )
            )
            .returning(c.id)
        )
        if result.scalar_one_or_none() is None:
            raise HTTPException(404, "Failed job not found")


@router.get("/{job_id}")
async def get_job(job_id: RecordId, user: JobUser) -> JobStatus:
    row = await owned(RecordId(user.id), job_id)
    if not row:
        raise HTTPException(404, "Job not found")
    return status(row)


@router.get(
    "/{job_id}/events",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def stream_job(
    job_id: RecordId,
    user: JobUser,
    last_event_id: Annotated[int, Header(ge=0)] = 0,
) -> StreamingResponse:
    snapshot = await get_job(job_id, user)
    if last_event_id > snapshot.sequence:
        raise HTTPException(400, "Unknown event sequence")

    async def events():
        async for event in history(RecordId(user.id), job_id, last_event_id):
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
    job_id: RecordId, user: AuthenticatedUser, *, retry: bool
) -> JobStatus:
    await get_job(job_id, user)
    result = await control(RecordId(user.id), job_id, retry=retry)
    if not result:
        raise HTTPException(409, "Job cannot be changed in its current state")
    return result


@router.post("/{job_id}/cancel")
async def cancel_job(job_id: RecordId, user: JobUser) -> JobStatus:
    return await change_job(job_id, user, retry=False)


@router.post("/{job_id}/retry")
async def retry_job(job_id: RecordId, user: JobUser) -> JobStatus:
    return await change_job(job_id, user, retry=True)
