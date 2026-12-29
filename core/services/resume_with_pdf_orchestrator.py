"""Wait for the durable generation result required by email and application workflows."""

import asyncio

from beanie import PydanticObjectId

from core.exceptions.base import InternalServerException
from core.models.resume import Resume
from core.services.resume_generation_service import ClearanceRequiredException
from core.services.resume_jobs import history, submit


async def create_resume_with_pdf(
    *,
    user_id: PydanticObjectId,
    job_description: str,
    job_description_url: str | None,
    compile_pdf: bool = True,
) -> Resume:
    job = await submit(
        user_id,
        {
            "job_description": job_description,
            "job_description_url": job_description_url,
            "compile_pdf": compile_pdf,
        },
    )
    job_id = PydanticObjectId(job.job_id)
    async with asyncio.timeout(900):
        async for event in history(user_id, job_id):
            if event is None:
                continue
            if event.state == "completed":
                resume = await Resume.get(job_id)
                if resume and resume.user_id == user_id:
                    return resume
            if event.state == "failed" and event.reason == "clearance":
                raise ClearanceRequiredException()
    raise InternalServerException("Resume generation did not complete.")
