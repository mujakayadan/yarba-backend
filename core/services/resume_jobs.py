"""PostgreSQL leases and ordered progress history shared by HTTP and MCP."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from core.database.init import engine
from core.database.record import RecordId
from core.models.resume import Resume
from core.models.resume_job import TERMINAL, JobStatus, ResumeJob, Stage

type Row = dict[str, Any]
LEASE = timedelta(seconds=60)
MAX_ATTEMPTS = 4
wake = asyncio.Event()


class LeaseLost(Exception):
    """Work was cancelled or reclaimed."""


def now() -> datetime:
    return datetime.now(UTC)


def status(row: Row, sequence: int | None = None) -> JobStatus:
    index = sequence or len(row["events"])
    return JobStatus(job_id=str(row["id"]), sequence=index, **row["events"][index - 1])


async def regenerate(
    owner: RecordId,
    resume: Resume,
    generate_pdf: bool,
    key: str | None,
    *,
    verification: bool = False,
) -> JobStatus:
    if resume.user_id != owner or not resume.job_description.strip():
        raise ValueError("A job description is required for regeneration.")
    return await submit(
        owner,
        {"resume_id": resume.id, "compile_pdf": generate_pdf},
        key,
        source_updated=resume.updated_at,
        verification=verification,
    )


async def submit(
    owner: RecordId,
    request: Row,
    key: str | None = None,
    *,
    source_updated: datetime | None = None,
    verification: bool = False,
) -> JobStatus:
    if (
        source_updated is None
        and not 1 <= len(request["job_description"].strip()) <= 100000
    ):
        raise ValueError("Invalid job description length")
    if verification:
        request = {**request, "verification": True}
    identity = {"user_id": owner, "key": key or uuid4().hex}
    instant = now()
    row = {
        **identity,
        "id": RecordId(),
        "request": request,
        "source_updated": source_updated,
        "created": instant,
        "available": instant,
        "attempts": 0,
        "state": "queued",
        "events": [{"state": "queued", "message": "Queued"}],
    }
    try:
        await ResumeJob.model_validate(row).insert()
        wake.set()
    except IntegrityError:
        found = await ResumeJob.find_one(identity)
        if not found or found.request != request:
            raise ValueError(
                "This idempotency key belongs to another request."
            ) from None
        row = found.values()
    return status(row)


async def owned(owner: RecordId, job_id: RecordId) -> Row | None:
    c = ResumeJob.table.c
    async with engine.connect() as conn:
        row = (
            (
                await conn.execute(
                    select(c.id, c.events, c.state).where(
                        c.id == job_id, c.user_id == owner
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        return dict(row) if row else None


async def history(
    owner: RecordId, job_id: RecordId, after: int = 0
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
        if state != "failed" and "draft" not in (fields or {}):
            update["draft"] = None
        if state == "completed" and update.get("draft"):
            update["expires"] = now() + timedelta(hours=1)
    update["events"] = ResumeJob.table.c.events + [
        {"state": state, "message": message, **(details or {})}
    ]
    row = await ResumeJob.find(match).update_returning(update)
    if row and state == "queued":
        wake.set()
    return row


async def control(
    owner: RecordId, job_id: RecordId, *, retry: bool
) -> JobStatus | None:
    match: Row = {"user_id": owner, "id": job_id}
    if retry:
        match.update(state="failed", attempts=ResumeJob.table.c.attempts < MAX_ATTEMPTS)
        row = await transition(
            match,
            "queued",
            "Queued for retry",
            fields={"available": now(), "expires": None},
        )
    else:
        match["state"] = ResumeJob.table.c.state.in_(
            ["queued", "analyzing", "tailoring", "compiling", "fitting"]
        )
        row = await transition(match, "cancelled", "Cancelled")
    return status(row) if row else None


async def claim() -> Row | None:
    instant = now()
    table = ResumeJob.table
    candidate = (
        select(table.c.id)
        .where(table.c.available <= instant)
        .order_by(table.c.available, table.c.created)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    async with engine.begin() as conn:
        result = await conn.execute(
            update(table)
            .where(table.c.id == candidate.scalar_subquery())
            .values(
                lease=uuid4().hex,
                available=instant + LEASE,
                attempts=table.c.attempts + 1,
            )
            .returning(table)
        )
        row = result.mappings().one_or_none()
        return dict(row) if row else None
