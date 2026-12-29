"""MongoDB leases and ordered progress history shared by HTTP and MCP."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from beanie import PydanticObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from core.models.resume import Resume
from core.models.resume_job import TERMINAL, JobStatus, ResumeJob, Stage

type Row = dict[str, Any]
LEASE = timedelta(seconds=60)
MAX_ATTEMPTS = 4
PUBLIC = {"events": 1, "state": 1}


class LeaseLost(Exception):
    """Work was cancelled or reclaimed."""


def jobs():
    return ResumeJob.get_pymongo_collection()


def now() -> datetime:
    return datetime.now(UTC)


def status(row: Row, sequence: int | None = None) -> JobStatus:
    index = sequence or len(row["events"])
    return JobStatus(job_id=str(row["_id"]), sequence=index, **row["events"][index - 1])


async def regenerate(
    owner: PydanticObjectId, resume: Resume, generate_pdf: bool, key: str | None
) -> JobStatus:
    if resume.user_id != owner or not resume.job_description.strip():
        raise ValueError("A job description is required for regeneration.")
    return await submit(
        owner,
        {"resume_id": resume.id, "compile_pdf": generate_pdf},
        key,
        source_updated=resume.updated_at,
    )


async def submit(
    owner: PydanticObjectId,
    request: Row,
    key: str | None = None,
    *,
    source_updated: datetime | None = None,
) -> JobStatus:
    if (
        source_updated is None
        and not 1 <= len(request["job_description"].strip()) <= 100000
    ):
        raise ValueError("Invalid job description length")
    identity = {"user_id": owner, "key": key or uuid4().hex}
    instant = now()
    row = {
        **identity,
        "_id": PydanticObjectId(),
        "request": request,
        "source_updated": source_updated,
        "created": instant,
        "available": instant,
        "attempts": 0,
        "state": "queued",
        "events": [{"state": "queued", "message": "Queued"}],
    }
    try:
        await jobs().insert_one(row)
    except DuplicateKeyError:
        found = await jobs().find_one(identity)
        if not found or found["request"] != request:
            raise ValueError(
                "This idempotency key belongs to another request."
            ) from None
        row = found
    return status(row)


async def owned(owner: PydanticObjectId, job_id: PydanticObjectId) -> Row | None:
    return await jobs().find_one({"_id": job_id, "user_id": owner}, PUBLIC)


async def history(
    owner: PydanticObjectId, job_id: PydanticObjectId, after: int = 0
) -> AsyncIterator[JobStatus | None]:
    """None is a keepalive. A client disconnect never cancels the worker."""
    idle = 0
    while row := await owned(owner, job_id):
        for sequence in range(after + 1, len(row["events"]) + 1):
            yield status(row, sequence)
            after = sequence
            idle = 0
        if row["state"] in TERMINAL:
            return
        await asyncio.sleep(0.6)
        idle += 1
        if idle >= 20:
            yield None
            idle = 0


async def transition(
    match: Row,
    state: Stage,
    message: str,
    *,
    fields: Row | None = None,
    details: Row | None = None,
) -> Row | None:
    update: Row = {"state": state, **(fields or {})}
    if state in TERMINAL:
        update.update(available=None, lease=None, expires=now() + timedelta(days=7))
        if state != "failed":
            update["draft"] = None
    return await jobs().find_one_and_update(
        match,
        {
            "$set": update,
            "$push": {
                "events": {"state": state, "message": message, **(details or {})}
            },
        },
        projection=PUBLIC,
        return_document=ReturnDocument.AFTER,
    )


async def control(
    owner: PydanticObjectId, job_id: PydanticObjectId, *, retry: bool
) -> JobStatus | None:
    match: Row = {"user_id": owner, "_id": job_id}
    if retry:
        match.update(state="failed", attempts={"$lt": MAX_ATTEMPTS})
        row = await transition(
            match,
            "queued",
            "Queued for retry",
            fields={"available": now(), "expires": None},
        )
    else:
        match["state"] = {
            "$in": ["queued", "analyzing", "tailoring", "compiling", "fitting"]
        }
        row = await transition(match, "cancelled", "Cancelled")
    return status(row) if row else None


async def claim() -> Row | None:
    instant = now()
    return await jobs().find_one_and_update(
        {"available": {"$lte": instant, "$ne": None}},
        {
            "$set": {"lease": uuid4().hex, "available": instant + LEASE},
            "$inc": {"attempts": 1},
        },
        sort=[("available", 1), ("created", 1)],
        return_document=ReturnDocument.AFTER,
    )
