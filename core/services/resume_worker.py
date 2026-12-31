"""Bounded résumé generation with recoverable checkpoints and fenced publication."""

import asyncio
import base64
from dataclasses import asdict

from sqlalchemy.exc import IntegrityError

from config.logging_config import get_logger
from core.database.record import RecordId
from core.models.resume import Resume
from core.models.resume_job import ResumeJob, Stage
from core.models.user import User
from core.schemas.resume_schemas import InvalidEvidence
from core.services.job_service import JobService
from core.services.llm_service import LLMService
from core.services.portfolio_service import PortfolioService
from core.services.profile_service import ProfileService
from core.services.prompt_service import PromptService
from core.services.resume_generation_service import (
    ClearanceRequiredException,
    ResumeGenerationService,
)
from core.services.resume_jobs import (
    LEASE,
    MAX_ATTEMPTS,
    LeaseLost,
    Row,
    claim,
    now,
    transition,
    wake,
)
from core.services.resume_page_fit import fit_resume_to_pages
from core.services.resume_service import ResumeService
from core.services.typst_service import TypstService
from core.typst.pdf_metrics import PdfLayoutMetrics
from core.utils.storage import get_storage_provider

logger = get_logger(__name__)


def generation_service() -> ResumeGenerationService:
    llm = LLMService()
    prompt = PromptService()
    return ResumeGenerationService(
        prompt,
        ProfileService(),
        PortfolioService(),
        llm,
        TypstService(),
        JobService(llm, prompt),
    )


class SourceChanged(Exception):
    """A newer edit or deletion takes precedence over a generation job."""


class Run:
    def __init__(self, row: Row):
        self.row = row
        self.stage: Stage = "queued"
        self.match = {"id": row["id"], "lease": row["lease"]}
        self.owner = RecordId(row["user_id"])
        self.job_id = RecordId(row["id"])
        self.source_id = row["request"].get("resume_id")

    async def published(self) -> bool:
        if not self.source_id:
            return await Resume.get(self.job_id) is not None
        return bool(
            await Resume.find_one(
                {
                    "id": self.source_id,
                    "user_id": self.owner,
                    "generation_job_id": self.job_id,
                },
            )
        )

    async def emit(
        self,
        state: Stage,
        message: str,
        *,
        fields: Row | None = None,
        details: Row | None = None,
    ) -> None:
        self.stage = state
        if not await transition(
            self.match, state, message, fields=fields, details=details
        ):
            raise LeaseLost

    async def execute(self) -> None:
        # The reserved document ID makes a crash after publication safe to replay.
        owner = await User.get(self.owner)
        if not owner or not owner.is_active:
            raise ValueError("Inactive account")
        if self.row.get("ready"):
            await self.publish(
                Resume.model_validate(self.row["draft"]), self.row.get("fit")
            )
            return
        request = dict(self.row["request"])
        verification = request.pop("verification", False)
        compile_pdf = request.pop("compile_pdf", True)

        await self.emit("analyzing", "Checking job and portfolio")
        service = generation_service()
        profile = await service.profile_service.get_profile_by_user_id(self.owner)
        portfolio = await service.portfolio_service.get_portfolio_by_user_id(self.owner)
        await service.configure_for_user(self.owner)
        if self.row.get("draft"):
            resume = Resume.model_validate(self.row["draft"])
        else:
            if self.source_id:
                resume = await Resume.find_one(
                    {
                        "id": self.source_id,
                        "user_id": self.owner,
                        "updated_at": self.row["source_updated"],
                    }
                )
                if resume is None:
                    raise SourceChanged
                resume.resume_pdf_key = None
            else:
                resume = await ResumeService(service.job_service).create_resume(
                    user_id=self.owner,
                    profile_id=profile.id,
                    portfolio_id=portfolio.id,
                    draft_id=self.job_id,
                    **request,
                )
            await self.emit(
                "tailoring", "Selecting portfolio items and tailoring résumé"
            )
            service.llm_service.draft = resume
            await service.tailor(resume, profile, portfolio, persist=False)
        if not resume.content:
            raise ValueError("Missing résumé content")
        service.llm_service.draft = resume
        target = resume.target_pages
        fit = None
        pdf = None
        if compile_pdf:
            await self.emit(
                "compiling",
                "Compiling PDF",
                fields={"draft": resume.model_dump(mode="json")},
            )
            if self.row.get("fit"):
                fit = self.row["fit"]
                pdf = await service.compile_pdf(resume, profile)
            elif target:

                async def progress(metrics: PdfLayoutMetrics, iteration: int) -> None:
                    action = (
                        f"Fitting to {target} pages, pass {iteration}"
                        if iteration
                        else f"Checking {target}-page fit"
                    )
                    await self.emit(
                        "fitting",
                        f"{action} · {metrics.page_count} pages, last page {metrics.last_page_fill_ratio:.0%} full",
                    )

                pdf, result = await fit_resume_to_pages(
                    resume=resume,
                    profile=profile,
                    target_pages=target,
                    typst_service=service.typst_service,
                    llm_service=service.llm_service,
                    prompt_service=service.prompt_service,
                    portfolio_data=service._prepare_portfolio_data(profile, portfolio),
                    persist=False,
                    progress=progress,
                )
                fit = asdict(result)
            else:
                pdf = await service.compile_pdf(resume, profile)
        if compile_pdf and not pdf:
            raise ValueError("Empty PDF")
        await self.emit(
            "finalizing",
            "Saving résumé",
            fields={"draft": resume.model_dump(mode="json"), "fit": fit},
        )
        if verification:
            await self.emit(
                "completed",
                "Verification complete. No résumé saved.",
                fields={
                    "draft": {
                        "pdf_base64": base64.b64encode(pdf).decode("ascii")
                        if pdf
                        else None,
                        "size_bytes": len(pdf or b""),
                    }
                },
                details={"page_fit": fit},
            )
            return
        if pdf:
            resume.resume_pdf_key = await get_storage_provider().save_resume_pdf(
                pdf, str(self.job_id)
            )
        saved = await ResumeJob.find(self.match).update_many(
            {"ready": True, "draft": resume.model_dump(mode="json")}
        )
        if not saved:
            if resume.resume_pdf_key:
                await get_storage_provider().delete_file(resume.resume_pdf_key)
            raise LeaseLost
        await self.publish(resume, fit)

    async def publish(self, resume: Resume, fit: Row | None) -> None:
        if not await ResumeJob.find_one(self.match):
            raise LeaseLost
        if self.source_id:
            await self.replace_content(resume)
        else:
            await self.insert(resume)
        await self.emit(
            "completed", "Ready", details={"resume_id": str(resume.id), "page_fit": fit}
        )

    async def replace_content(self, resume: Resume) -> None:
        values = resume.model_dump(
            mode="json",
            include={
                "content",
                "match_analysis",
                "layout_density",
                "llm_settings",
                "llm_usage",
                "resume_pdf_key",
            },
        )
        values.update(updated_at=now(), generation_job_id=self.job_id)
        from core.database.init import engine
        from core.database.record import freeze

        table = Resume.table
        values["version"] = table.c.version + 1
        async with engine.begin() as conn:
            result = await conn.execute(
                table.update()
                .where(
                    table.c.id == self.source_id,
                    table.c.user_id == self.owner,
                    table.c.updated_at == self.row["source_updated"],
                )
                .values(values)
                .returning(table)
            )
            original = result.mappings().one_or_none()
            if original:
                await freeze(conn, dict(original))
        if original is None:
            if await self.published():
                return
            if resume.resume_pdf_key:
                await get_storage_provider().delete_file(resume.resume_pdf_key)
            raise SourceChanged

    async def insert(self, resume: Resume) -> None:
        try:
            await resume.insert()
        except IntegrityError:
            existing = await Resume.get(self.job_id)
            if not existing or existing.user_id != self.owner:
                raise


def failure_message(exc: Exception, stage: Stage, retryable: bool) -> str:
    if isinstance(exc, ClearanceRequiredException):
        return exc.message
    if isinstance(exc, InvalidEvidence):
        cause = "The AI selected evidence that could not be verified against your portfolio."
    else:
        cause = {
            "analyzing": "Could not read the job or portfolio. Check the job description and enabled portfolio entries.",
            "tailoring": "The AI could not finish tailoring your résumé.",
            "compiling": "The PDF could not be compiled. Check the template and content.",
            "fitting": "The PDF could not be fitted. Try a different page target.",
            "finalizing": "Could not finish saving the résumé.",
        }.get(stage, "Could not start generation.")
    return cause + (
        " Retry this job."
        if retryable
        else " Start a new request or contact support with the job ID."
    )


async def run_one() -> bool:
    row = await claim()
    if not row:
        return False
    run = Run(row)
    if row["attempts"] > MAX_ATTEMPTS and not (
        row.get("ready") and await run.published()
    ):
        await run.emit("failed", "Recovery limit reached. Start a new request.")
        return True
    task = asyncio.create_task(run.execute())
    try:
        async with asyncio.timeout(600):
            while not task.done():
                done, _ = await asyncio.wait([task], timeout=10)
                if not done:
                    renewed = await ResumeJob.find(run.match).update_many(
                        {"available": now() + LEASE}
                    )
                    if not renewed:
                        raise LeaseLost
            await task
    except SourceChanged:
        await transition(
            run.match,
            "failed",
            "Résumé changed or was deleted. Reload before regenerating.",
        )
    except LeaseLost:
        pass
    except Exception as exc:
        logger.warning("Generation job %s failed (%s)", run.job_id, type(exc).__name__)
        message = failure_message(exc, run.stage, row["attempts"] < MAX_ATTEMPTS)
        # A lost acknowledgement after publication must not turn a published résumé into a failed job.
        if await run.published():
            return True
        await transition(
            run.match,
            "failed",
            message,
            details={
                "retryable": row["attempts"] < MAX_ATTEMPTS,
                "reason": "clearance"
                if isinstance(exc, ClearanceRequiredException)
                else "generation",
            },
        )
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    return True


async def idle_delay() -> float:
    """Check abandoned leases promptly without holding idle serverless compute open."""
    from sqlalchemy import func, select

    from core.database.init import engine

    async with engine.connect() as conn:
        deadline = await conn.scalar(select(func.min(ResumeJob.table.c.available)))
    return max(0.1, (deadline - now()).total_seconds()) if deadline else 3600


async def serve(*, standalone: bool = False) -> None:
    from core.database.init import expire_records

    loop = asyncio.get_running_loop()
    cleanup_due = 0
    while True:
        try:
            if loop.time() >= cleanup_due:
                cleanup_due = loop.time() + 3600
                await expire_records()
            if not await run_one():
                try:
                    await asyncio.wait_for(
                        wake.wait(), timeout=1 if standalone else await idle_delay()
                    )
                except TimeoutError:
                    pass
                wake.clear()
        except Exception as exc:
            logger.error("Job worker unavailable (%s)", type(exc).__name__)
            await asyncio.sleep(5)


async def main() -> None:
    from config.settings import assert_safe_environment
    from core.database.init import init_db

    assert_safe_environment()
    client = await init_db()
    if client is None:
        raise RuntimeError("Database initialization failed")
    try:
        await serve(standalone=True)
    finally:
        await client.dispose()


if __name__ == "__main__":
    asyncio.run(main())
