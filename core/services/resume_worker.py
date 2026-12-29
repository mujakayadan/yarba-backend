"""Bounded résumé generation with recoverable checkpoints and fenced publication."""

import asyncio
from dataclasses import asdict

from beanie import PydanticObjectId
from pymongo.errors import DuplicateKeyError

from config.logging_config import get_logger
from core.models.resume import Resume
from core.models.resume_job import Stage
from core.models.user import User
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
    jobs,
    now,
    transition,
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


class Run:
    def __init__(self, row: Row):
        self.row = row
        self.match = {"_id": row["_id"], "lease": row["lease"]}
        self.owner = PydanticObjectId(row["user_id"])
        self.job_id = PydanticObjectId(row["_id"])

    async def emit(
        self,
        state: Stage,
        message: str,
        *,
        fields: Row | None = None,
        details: Row | None = None,
    ) -> None:
        if not await transition(
            self.match, state, message, fields=fields, details=details
        ):
            raise LeaseLost

    async def execute(self) -> None:
        # The reserved document ID makes a crash after insert safe to replay.
        owner = await User.get(self.owner)
        if not owner or not owner.is_active:
            raise ValueError("Inactive account")
        if self.row.get("ready"):
            await self.publish(
                Resume.model_validate(self.row["draft"]), self.row.get("fit")
            )
            return
        request = dict(self.row["request"])
        compile_pdf = request.pop("compile_pdf", True)
        target = request.get("target_pages")
        await self.emit("analyzing", "Checking job and portfolio")
        service = generation_service()
        profile = await service.profile_service.get_profile_by_user_id(self.owner)
        portfolio = await service.portfolio_service.get_portfolio_by_user_id(self.owner)
        await service.configure_for_user(self.owner)
        if self.row.get("draft"):
            resume = Resume.model_validate(self.row["draft"])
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
        if pdf:
            resume.resume_pdf_key = await get_storage_provider().save_resume_pdf(
                pdf, str(self.job_id)
            )
        saved = await jobs().update_one(
            self.match,
            {"$set": {"ready": True, "draft": resume.model_dump(mode="json")}},
        )
        if not saved.matched_count:
            if resume.resume_pdf_key:
                await get_storage_provider().delete_file(resume.resume_pdf_key)
            raise LeaseLost
        await self.publish(resume, fit)

    async def publish(self, resume: Resume, fit: Row | None) -> None:
        if not await jobs().find_one(self.match, {"_id": 1}):
            raise LeaseLost
        try:
            await resume.insert()
        except DuplicateKeyError:
            existing = await Resume.get(self.job_id)
            if not existing or existing.user_id != self.owner:
                raise
        await self.emit(
            "completed",
            "Ready",
            details={"resume_id": str(self.job_id), "page_fit": fit},
        )


async def run_one() -> bool:
    row = await claim()
    if not row:
        return False
    run = Run(row)
    if row["attempts"] > MAX_ATTEMPTS and not (
        row.get("ready") and await Resume.get(run.job_id)
    ):
        await run.emit("failed", "Recovery limit reached. Start a new request.")
        return True
    task = asyncio.create_task(run.execute())
    try:
        async with asyncio.timeout(600):
            while not task.done():
                done, _ = await asyncio.wait([task], timeout=10)
                if not done:
                    renewed = await jobs().update_one(
                        run.match, {"$set": {"available": now() + LEASE}}
                    )
                    if not renewed.matched_count:
                        raise LeaseLost
            await task
    except LeaseLost:
        pass
    except Exception as exc:
        logger.warning("Generation job %s failed (%s)", run.job_id, type(exc).__name__)
        message = (
            exc.message
            if isinstance(exc, ClearanceRequiredException)
            else "Generation failed. Retry or review your settings."
        )
        # A lost acknowledgement after insert must not turn a published résumé into a failed job.
        if await Resume.get(run.job_id):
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


async def serve() -> None:
    while True:
        try:
            if not await run_one():
                await asyncio.sleep(1)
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
        await serve()
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
