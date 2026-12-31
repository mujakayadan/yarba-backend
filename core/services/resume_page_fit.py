"""Bounded compile-measure-adjust loop to fit a resume PDF to a target page count."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from config.logging_config import get_logger
from core.models.profile import Profile
from core.models.resume import Resume
from core.schemas.resume_schemas import MatchAnalysis, ResumeOutputSchema
from core.services.llm_service import LLMService
from core.services.prompt_service import PromptService
from core.services.resume_editorial import EvidenceReferences, prepare_selection
from core.services.resume_projects import rank_projects
from core.services.typst_service import TypstService
from core.typst.pdf_metrics import PdfLayoutMetrics, inspect_pdf_layout
from core.utils.json_helper import convert_to_serializable
from prompts.resume_prompt import EDITORIAL_RULES

logger = get_logger(__name__)

MAX_LLM_ITERATIONS = 2
MICRO_OVERFLOW_FILL_THRESHOLD = 0.14
MIN_SINGLE_PAGE_FILL = 0.80
MIN_MULTI_PAGE_LAST_FILL = 0.82
IDEAL_LAST_PAGE_FILL = 0.90
APPROX_LINES_PER_PAGE = 48

FitStatus = Literal["already_fitted", "fitted_compact", "fitted", "best_effort"]


@dataclass(frozen=True)
class PageFitResult:
    """Outcome metadata from a resume page-fit run."""

    target_pages: int
    actual_pages: int
    last_page_fill_ratio: float
    layout_density: Literal["normal", "compact"]
    iterations: int
    status: FitStatus
    message: str


@dataclass
class _Candidate:
    score: float
    content: dict[str, Any]
    layout_density: Literal["normal", "compact"]
    pdf_bytes: bytes
    metrics: PdfLayoutMetrics
    match_analysis: MatchAnalysis | None


def is_good_page_fit(metrics: PdfLayoutMetrics, target_pages: int) -> bool:
    """Return True when the compiled PDF cleanly matches the target page count."""
    if metrics.page_count != target_pages:
        return False
    min_fill = MIN_SINGLE_PAGE_FILL if target_pages == 1 else MIN_MULTI_PAGE_LAST_FILL
    return metrics.last_page_fill_ratio >= min_fill


def score_page_fit(metrics: PdfLayoutMetrics, target_pages: int) -> float:
    """Lower is better: 0.0 is an ideal fit for target_pages."""
    diff = abs(metrics.page_count - target_pages)
    if diff == 0:
        return max(0.0, IDEAL_LAST_PAGE_FILL - metrics.last_page_fill_ratio)
    if metrics.page_count > target_pages:
        return diff * 10.0 + metrics.last_page_fill_ratio
    return diff * 10.0 + (1.0 - metrics.last_page_fill_ratio)


def build_length_guidance(target_pages: int | None) -> str:
    """Return a concise prompt instruction for initial resume generation."""
    if target_pages == 1:
        return (
            "Aim for a tight, high-impact 1-page PDF resume (~85-92% full). "
            "Prioritize the most relevant roles, projects, and concise bullets so "
            "the document fills a single page cleanly without overflowing."
        )
    if target_pages == 2:
        return (
            "Aim for a well-balanced 2-page PDF resume (~85-92% full on page 2) "
            "using verified entries from the candidate's portfolio. Include enough "
            "relevant experience, projects, education, publications, awards, and "
            "skills to fill page 2 naturally without leaving large blank space at "
            "the bottom or fabricating facts."
        )
    return ""


def _build_adjustment_prompt(
    *,
    target_pages: int,
    metrics: PdfLayoutMetrics,
    current_content: dict[str, Any],
    job_description: str,
    portfolio_data: dict[str, Any],
) -> str:
    fill_pct = round(metrics.last_page_fill_ratio * 100)
    if metrics.page_count > target_pages:
        direction = (
            f"The compiled PDF is currently {metrics.page_count} page(s) "
            f"(the last page is ~{fill_pct}% full), which EXCEEDS the {target_pages}-page target.\n"
            f"Action: Consolidate sparse skill groups first, then shorten the summary and remove the lowest-relevance "
            f"bullets or secondary entries so the resume fits cleanly on {target_pages} page(s) "
            f"while preserving the strongest evidence for the target role."
        )
    else:
        if metrics.page_count < target_pages:
            remaining_pages = (target_pages - metrics.page_count) + max(
                0.0, IDEAL_LAST_PAGE_FILL - metrics.last_page_fill_ratio
            )
            approx_lines = max(6, round(remaining_pages * APPROX_LINES_PER_PAGE))
        else:
            remaining_ratio = max(
                0.0, IDEAL_LAST_PAGE_FILL - metrics.last_page_fill_ratio
            )
            approx_lines = max(3, round(remaining_ratio * APPROX_LINES_PER_PAGE))
        direction = (
            f"The compiled PDF is currently {metrics.page_count} page(s) "
            f"(the last page is ~{fill_pct}% full), leaving roughly ~{approx_lines} lines of "
            f"empty whitespace below the target fill (~85-92% of page {target_pages}).\n"
            f"Action: Add relevant verified entries (additional roles, projects, publications, "
            f"awards, certifications, or concrete bullets) copied strictly from Portfolio Data "
            f"to fill roughly ~{approx_lines} lines without spilling onto page {target_pages + 1}. "
            f"CRITICAL: Never invent, exaggerate, or fabricate any facts not present in Portfolio Data. "
            f"If Portfolio Data has no more relevant items, return the truthful content as-is."
        )

    return (
        "Task: Adjust the structured resume JSON so the compiled Typst PDF matches "
        f"the target length of {target_pages} page(s).\n\n"
        f"{direction}\n\n"
        f"{EDITORIAL_RULES}\n"
        "CRITICAL RULES:\n"
        "- Use ONLY facts present in Portfolio Data or Current Resume JSON.\n"
        "- Preserve the candidate's real profession, section titles, dates, institutions, and skill names.\n"
        "- Return summary, selections and aligned excerpts. Use the exact section_id, entry_id and bullet_ids from Portfolio Data. Omit summary sections from selections.\n"
        "- Use hyphens for ranges. Avoid em and en dashes.\n"
        "- Return ONLY a single valid JSON object matching the target schema.\n\n"
        f"Job Description:\n{job_description}\n\n"
        f"Current Resume JSON:\n{json.dumps(current_content, ensure_ascii=False)}\n\n"
        f"Portfolio Data:\n{json.dumps(portfolio_data, ensure_ascii=False)}\n"
    )


def _format_fit_message(
    *,
    status: FitStatus,
    target_pages: int,
    metrics: PdfLayoutMetrics,
    iterations: int,
) -> str:
    fill_pct = round(metrics.last_page_fill_ratio * 100)
    page_word = "page" if metrics.page_count == 1 else "pages"
    target_word = "page" if target_pages == 1 else "pages"
    if status == "already_fitted":
        return f"Already fits cleanly on {metrics.page_count} {page_word} ({fill_pct}% filled)."
    if status == "fitted_compact":
        return (
            f"Fitted to {target_pages} {target_word} using compact spacing "
            f"({fill_pct}% filled, no content removed)."
        )
    if status == "fitted":
        pass_word = "pass" if iterations == 1 else "passes"
        return (
            f"Fitted to {target_pages} {target_word} ({fill_pct}% filled) "
            f"in {iterations} adjustment {pass_word}."
        )
    return (
        f"Closest truthful fit is {metrics.page_count} {page_word} ({fill_pct}% filled) "
        f"for a {target_pages}-{target_word} target."
    )


async def _compile_and_measure(
    *,
    resume: Resume,
    content: dict[str, Any],
    profile: Profile,
    typst_service: TypstService,
    layout_density: Literal["normal", "compact"],
) -> tuple[bytes, PdfLayoutMetrics]:
    """Render and compile a candidate resume content dict and measure its PDF layout."""
    original_content = resume.content
    original_density = getattr(resume, "layout_density", "normal")
    try:
        resume.content = content
        resume.layout_density = layout_density
        document = await typst_service.generate_resume_typst(
            resume=resume,
            profile=profile,
            layout_density=layout_density,
        )
        pdf_bytes = await typst_service.compile_typst_to_pdf(document)
        if not pdf_bytes:
            raise ValueError("PDF compilation returned empty bytes")
        metrics = await asyncio.to_thread(inspect_pdf_layout, pdf_bytes)
        return pdf_bytes, metrics
    finally:
        resume.content = original_content
        resume.layout_density = original_density


async def fit_resume_to_pages(
    *,
    resume: Resume,
    profile: Profile,
    target_pages: int,
    typst_service: TypstService,
    llm_service: LLMService,
    prompt_service: PromptService,
    portfolio_data: dict[str, Any],
    persist: bool = True,
    progress: Callable[[PdfLayoutMetrics, int], Awaitable[None]] | None = None,
) -> tuple[bytes, PageFitResult]:
    """Fit a resume to target_pages (1 or 2), persisting winning content and density."""
    if target_pages not in (1, 2):
        raise ValueError("target_pages must be 1 or 2")
    if not resume.content or not isinstance(resume.content, dict):
        raise ValueError("Resume has no content to fit")

    min_fill = MIN_SINGLE_PAGE_FILL if target_pages == 1 else MIN_MULTI_PAGE_LAST_FILL

    async def normal_layout(content: dict) -> tuple[bytes, PdfLayoutMetrics]:
        async def render() -> tuple[bytes, PdfLayoutMetrics]:
            return await _compile_and_measure(
                resume=resume,
                content=content,
                profile=profile,
                typst_service=typst_service,
                layout_density="normal",
            )

        content.pop("spacious", None)
        pdf, metrics = await render()
        if (
            metrics.page_count == target_pages
            and metrics.last_page_fill_ratio < min_fill
        ):
            content["spacious"] = True
            larger, expanded = await render()
            if (
                expanded.page_count == target_pages
                and expanded.last_page_fill_ratio > metrics.last_page_fill_ratio
            ):
                return larger, expanded
            content.pop("spacious")
        return pdf, metrics

    preferences = getattr(profile, "prompt_preferences", None)
    ranking = await rank_projects(
        resume, portfolio_data, preferences, llm_service, target_pages
    )
    portfolio_data = ranking.portfolio
    initial_content = dict(resume.content)
    ranking.apply(initial_content)
    initial_pdf, initial_metrics = await normal_layout(initial_content)
    if progress:
        await progress(initial_metrics, 0)
    best = _Candidate(
        score=score_page_fit(initial_metrics, target_pages),
        content=initial_content,
        layout_density="normal",
        pdf_bytes=initial_pdf,
        metrics=initial_metrics,
        match_analysis=resume.match_analysis,
    )

    if is_good_page_fit(initial_metrics, target_pages):
        await _apply_fit(resume, best, target_pages, persist)
        return best.pdf_bytes, PageFitResult(
            target_pages=target_pages,
            actual_pages=best.metrics.page_count,
            last_page_fill_ratio=best.metrics.last_page_fill_ratio,
            layout_density="normal",
            iterations=0,
            status="already_fitted",
            message=_format_fit_message(
                status="already_fitted",
                target_pages=target_pages,
                metrics=best.metrics,
                iterations=0,
            ),
        )

    # Step 2: Zero-LLM micro-overflow rescue using compact spacing
    if (
        initial_metrics.page_count == target_pages + 1
        and initial_metrics.last_page_fill_ratio <= MICRO_OVERFLOW_FILL_THRESHOLD
    ):
        compact_pdf, compact_metrics = await _compile_and_measure(
            resume=resume,
            content=initial_content,
            profile=profile,
            typst_service=typst_service,
            layout_density="compact",
        )
        compact_score = score_page_fit(compact_metrics, target_pages)
        if compact_score < best.score:
            best = _Candidate(
                score=compact_score,
                content=initial_content,
                layout_density="compact",
                pdf_bytes=compact_pdf,
                metrics=compact_metrics,
                match_analysis=resume.match_analysis,
            )
        if is_good_page_fit(compact_metrics, target_pages):
            await _apply_fit(resume, best, target_pages, persist)
            return best.pdf_bytes, PageFitResult(
                target_pages=target_pages,
                actual_pages=best.metrics.page_count,
                last_page_fill_ratio=best.metrics.last_page_fill_ratio,
                layout_density="compact",
                iterations=0,
                status="fitted_compact",
                message=_format_fit_message(
                    status="fitted_compact",
                    target_pages=target_pages,
                    metrics=best.metrics,
                    iterations=0,
                ),
            )

    # Step 3: Bounded LLM adjustment loop
    await llm_service.configure_for_user(resume.user_id)
    prompt_service.set_user_id(resume.user_id)
    system_prompt = await prompt_service.get_system_prompt()
    references = EvidenceReferences(portfolio_data)
    serialized_portfolio = convert_to_serializable(references.encode(portfolio_data))
    iterations_run = 0
    current_content = dict(best.content)
    current_metrics = best.metrics

    for iteration in range(1, MAX_LLM_ITERATIONS + 1):
        if progress:
            await progress(current_metrics, iteration)
        iterations_run = iteration
        was_expanding = current_metrics.page_count < target_pages or (
            current_metrics.page_count == target_pages
            and current_metrics.last_page_fill_ratio < min_fill
        )
        prompt = _build_adjustment_prompt(
            target_pages=target_pages,
            metrics=current_metrics,
            current_content=references.encode(current_content),
            job_description=resume.job_description or "",
            portfolio_data=serialized_portfolio,
        )
        if preferences and preferences.selection_mode == "manual":
            prompt += (
                "\nRespect these manual selection limits: "
                + preferences.model_dump_json()
            )
        parsed_output, _ = await llm_service.get_structured_completion(
            prompt=prompt,
            schema_model=ResumeOutputSchema,
            system_prompt=system_prompt,
            user_id=str(resume.user_id),
            tags=[
                "operation:fit_resume_pages",
                f"resume_id:{resume.id}",
                f"iteration:{iteration}",
            ],
            fallback_to_text=False,
        )
        if not isinstance(parsed_output, ResumeOutputSchema):
            logger.warning(
                "Page-fit iteration %s returned unexpected schema; stopping early",
                iteration,
            )
            break

        candidate_content = dict(current_content)
        try:
            candidate_content.update(
                await prepare_selection(
                    references.decode(parsed_output),
                    portfolio_data,
                    resume.job_description or "",
                    target_pages,
                    preferences,
                    resume.template_id,
                    previous=current_content,
                )
            )
        except ValueError:
            logger.warning("Discarding invalid evidence selection during fitting")
            break
        if (
            any(
                s.get("entries")
                for s in current_content.get("sections", [])
                if isinstance(s, dict)
            )
            and not any(s.get("entries") for s in candidate_content["sections"])
            and portfolio_data.get("sections")
        ):
            logger.warning("Discarding fit with no supporting entries")
            break
        ranking.apply(candidate_content)
        candidate_match = parsed_output.match_analysis or resume.match_analysis

        cand_pdf, cand_metrics = await normal_layout(candidate_content)
        cand_density: Literal["normal", "compact"] = "normal"

        # If this pass is just barely overflowing, test compact density too
        if (
            cand_metrics.page_count == target_pages + 1
            and cand_metrics.last_page_fill_ratio <= MICRO_OVERFLOW_FILL_THRESHOLD
        ):
            comp_pdf, comp_metrics = await _compile_and_measure(
                resume=resume,
                content=candidate_content,
                profile=profile,
                typst_service=typst_service,
                layout_density="compact",
            )
            if score_page_fit(comp_metrics, target_pages) < score_page_fit(
                cand_metrics, target_pages
            ):
                cand_pdf = comp_pdf
                cand_metrics = comp_metrics
                cand_density = "compact"

        cand_score = score_page_fit(cand_metrics, target_pages)
        if cand_score < best.score:
            best = _Candidate(
                score=cand_score,
                content=candidate_content,
                layout_density=cand_density,
                pdf_bytes=cand_pdf,
                metrics=cand_metrics,
                match_analysis=candidate_match,
            )

        if is_good_page_fit(cand_metrics, target_pages):
            break

        # Stop early if expanding yielded negligible growth (portfolio likely exhausted)
        if (
            was_expanding
            and cand_metrics.page_count <= current_metrics.page_count
            and (
                cand_metrics.last_page_fill_ratio - current_metrics.last_page_fill_ratio
            )
            < 0.03
        ):
            logger.info(
                "Page-fit expansion plateaued at %s pages (%.1f%%); stopping early",
                cand_metrics.page_count,
                cand_metrics.last_page_fill_ratio * 100,
            )
            break

        current_content = candidate_content
        current_metrics = cand_metrics

    await _apply_fit(resume, best, target_pages, persist)
    final_status: FitStatus = (
        "fitted" if is_good_page_fit(best.metrics, target_pages) else "best_effort"
    )
    return best.pdf_bytes, PageFitResult(
        target_pages=target_pages,
        actual_pages=best.metrics.page_count,
        last_page_fill_ratio=best.metrics.last_page_fill_ratio,
        layout_density=best.layout_density,
        iterations=iterations_run,
        status=final_status,
        message=_format_fit_message(
            status=final_status,
            target_pages=target_pages,
            metrics=best.metrics,
            iterations=iterations_run,
        ),
    )


async def _apply_fit(
    resume: Resume,
    best: _Candidate,
    target_pages: int,
    persist: bool,
) -> None:
    """Persist winning content, layout density, and target_pages with partial $set."""
    resume.content = best.content
    resume.layout_density = best.layout_density
    resume.target_pages = target_pages
    if best.match_analysis is not None:
        resume.match_analysis = best.match_analysis
    resume.updated_at = datetime.now(UTC)

    update_fields: dict[str, Any] = {
        "content": resume.content,
        "layout_density": resume.layout_density,
        "target_pages": resume.target_pages,
        "updated_at": resume.updated_at,
    }
    if best.match_analysis is not None:
        update_fields["match_analysis"] = best.match_analysis.model_dump(mode="json")

    if persist:
        await resume.set(update_fields)
