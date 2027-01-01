"""Tests for PDF layout metrics, compact density rendering, and resume page-fit loop."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.schemas.resume_schemas import ResumeOutputSchema
from core.services.resume_page_fit import (
    fit_resume_to_pages,
    is_good_page_fit,
    score_page_fit,
)
from core.services.typst_service import TypstService
from core.typst.pdf_metrics import PdfLayoutMetrics, inspect_pdf_layout
from core.typst.renderer import RESUME_TEMPLATES, compile_document, render_resume_input


def _sample_content() -> dict:
    return {
        "personal_information": {
            "full_name": "Ada Lovelace",
            "email": "ada@example.com",
        },
        "sections": [
            {
                "title": "Experience",
                "layout": "timeline",
                "entries": [
                    {
                        "title": "Engineer",
                        "subtitle": "Analytical Engine Co",
                        "period": "2022 - Present",
                        "bullets": ["Built symbolic algorithms"],
                    }
                ],
            }
        ],
    }


def _mock_resume(content: dict | None = None) -> MagicMock:
    resume = MagicMock()
    resume.id = "507f1f77bcf86cd799439011"
    resume.user_id = "507f1f77bcf86cd799439012"
    resume.company_name = "Acme"
    resume.job_title = "Engineer"
    resume.job_description = "Seeking a software engineer."
    resume.content = content if content is not None else _sample_content()
    resume.layout_density = "normal"
    resume.target_pages = None
    resume.match_analysis = None
    resume.set = AsyncMock()
    return resume


@pytest.mark.asyncio
@pytest.mark.parametrize("style", RESUME_TEMPLATES)
async def test_compact_density_reduces_height(style):
    content = _sample_content()
    content["sections"][0]["entries"] *= 4
    normal = await compile_document(render_resume_input(content, style))
    compact = await compile_document(render_resume_input(content, style, "compact"))
    assert (
        inspect_pdf_layout(compact).last_page_fill_ratio
        < inspect_pdf_layout(normal).last_page_fill_ratio
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("density", ["normal", "compact"])
async def test_headings_stay_with_first_bullet(density):
    from io import BytesIO

    from pdfminer.high_level import extract_text

    content = _sample_content()
    content["sections"] = [
        {
            "title": f"Section {i:02}",
            "layout": "timeline",
            "entries": [
                {
                    "title": f"Engineer {i:02}",
                    "bullets": [f"Built systems {i:02}", "More work"],
                }
            ],
        }
        for i in range(30)
    ]
    pdf = await compile_document(render_resume_input(content, "modern", density))
    pages = extract_text(BytesIO(pdf)).split("\f")
    assert inspect_pdf_layout(pdf).page_count > 1
    for i in range(30):
        assert any(
            all(
                f"{label} {i:02}" in page
                for label in ("Section", "Engineer", "Built systems")
            )
            for page in pages
        )


def test_resume_prompt_reserves_title_and_tenure_for_server():
    from prompts.resume_prompt import TEMPLATE

    assert "DO NOT copy the default summary verbatim" in TEMPLATE
    assert "Return only the summary body" in TEMPLATE
    assert "Never state total years, infer seniority" in TEMPLATE


def test_resume_prompt_dynamic_vs_manual_selection_mode():
    from config.settings import settings
    from core.models.profile import PromptPreferences
    from prompts.resume_prompt import RESUME_PROMPT

    assert PromptPreferences().selection_mode == "dynamic"

    base_prefs = settings.preferences.get_prompt_variables()
    dynamic_prompt = RESUME_PROMPT.format(
        preferences={**base_prefs, "selection_mode": "dynamic"},
        job_description="ML Systems Engineer",
        portfolio_data="{}",
        length_guidance="",
    )
    assert (
        "Dynamically choose which work/experience and education entries"
        in dynamic_prompt
    )
    assert "up to 4 work/experience entries" not in dynamic_prompt

    manual_prompt = RESUME_PROMPT.format(
        preferences={
            **base_prefs,
            "selection_mode": "manual",
            "work_experience": {"max_jobs": 3, "bullet_points_per_job": 5},
        },
        job_description="ML Systems Engineer",
        portfolio_data="{}",
        length_guidance="",
    )
    assert "up to 3 work/experience entries with up to 5 bullets each" in manual_prompt


def test_inspect_pdf_layout_empty_and_fallback():
    assert inspect_pdf_layout(b"") == PdfLayoutMetrics(
        page_count=0, last_page_fill_ratio=0.0
    )
    fake_pdf = (
        b"%PDF-1.4\n1 0 obj << /Type /Page >> endobj\n2 0 obj << /Type /Page >> endobj"
    )
    metrics = inspect_pdf_layout(fake_pdf)
    assert metrics.page_count == 2
    assert metrics.last_page_fill_ratio == 0.5


def test_score_and_good_fit_rules():
    assert not is_good_page_fit(PdfLayoutMetrics(1, 0.72), target_pages=1)
    assert is_good_page_fit(PdfLayoutMetrics(1, 0.85), target_pages=1)
    assert not is_good_page_fit(PdfLayoutMetrics(2, 0.10), target_pages=1)
    assert not is_good_page_fit(PdfLayoutMetrics(2, 0.70), target_pages=2)
    assert is_good_page_fit(PdfLayoutMetrics(2, 0.85), target_pages=2)
    assert score_page_fit(PdfLayoutMetrics(2, 0.88), 2) < score_page_fit(
        PdfLayoutMetrics(2, 0.70), 2
    )
    assert score_page_fit(PdfLayoutMetrics(1, 0.90), 1) < score_page_fit(
        PdfLayoutMetrics(2, 0.10), 1
    )


@pytest.mark.asyncio
async def test_fit_resume_already_fitted_makes_zero_llm_calls():
    resume = _mock_resume()
    profile = MagicMock(prompt_preferences=None)
    typst_service = MagicMock()
    typst_service.generate_resume_typst = AsyncMock(return_value="{}")
    typst_service.compile_typst_to_pdf = AsyncMock(return_value=b"%PDF-1")
    llm_service = MagicMock()
    llm_service.configure_for_user = AsyncMock()
    llm_service.get_structured_completion = AsyncMock()
    prompt_service = MagicMock()

    with patch(
        "core.services.resume_page_fit.inspect_pdf_layout",
        return_value=PdfLayoutMetrics(page_count=1, last_page_fill_ratio=0.82),
    ):
        pdf_bytes, result = await fit_resume_to_pages(
            resume=resume,
            profile=profile,
            target_pages=1,
            typst_service=typst_service,
            llm_service=llm_service,
            prompt_service=prompt_service,
            portfolio_data={"sections": []},
        )

    assert pdf_bytes == b"%PDF-1"
    assert result.status == "already_fitted"
    assert result.iterations == 0
    assert result.layout_density == "normal"
    llm_service.get_structured_completion.assert_not_called()
    resume.set.assert_awaited_once()


@pytest.mark.asyncio
async def test_fit_resume_micro_overflow_uses_compact_without_llm():
    resume = _mock_resume()
    profile = MagicMock(prompt_preferences=None)
    typst_service = MagicMock()
    typst_service.generate_resume_typst = AsyncMock(return_value="{}")
    typst_service.compile_typst_to_pdf = AsyncMock(
        side_effect=[b"%PDF-normal", b"%PDF-compact"]
    )
    llm_service = MagicMock()
    llm_service.get_structured_completion = AsyncMock()
    prompt_service = MagicMock()

    with patch(
        "core.services.resume_page_fit.inspect_pdf_layout",
        side_effect=[
            PdfLayoutMetrics(page_count=2, last_page_fill_ratio=0.09),
            PdfLayoutMetrics(page_count=1, last_page_fill_ratio=0.93),
        ],
    ):
        pdf_bytes, result = await fit_resume_to_pages(
            resume=resume,
            profile=profile,
            target_pages=1,
            typst_service=typst_service,
            llm_service=llm_service,
            prompt_service=prompt_service,
            portfolio_data={"sections": []},
        )

    assert pdf_bytes == b"%PDF-compact"
    assert result.status == "fitted_compact"
    assert result.layout_density == "compact"
    assert result.iterations == 0
    llm_service.get_structured_completion.assert_not_called()


@pytest.mark.asyncio
async def test_two_page_fit_keeps_whole_roles_without_overcompressing():
    content = {
        "personal_information": {"full_name": "Example"},
        "sections": [
            {
                "title": "Experience",
                "layout": "timeline",
                "entries": [
                    {
                        "title": f"Engineer {i}",
                        "subtitle": "Company",
                        "bullets": ["Achievement"] * 5,
                    }
                    for i in range(15)
                ],
            }
        ],
    }
    normal = await compile_document(render_resume_input(content, "classic"))
    compact = await compile_document(render_resume_input(content, "classic", "compact"))
    assert inspect_pdf_layout(normal).page_count == 3
    assert inspect_pdf_layout(compact).last_page_fill_ratio < 0.82

    resume = _mock_resume(content)
    resume.template_id = "classic"
    service = TypstService()
    profile = MagicMock(prompt_preferences=None)
    pdf, result = await fit_resume_to_pages(
        resume=resume,
        profile=profile,
        target_pages=2,
        typst_service=service,
        llm_service=MagicMock(),
        prompt_service=MagicMock(),
        portfolio_data={},
    )
    assert result.status == "fitted_compact"
    assert result.iterations == 0
    assert is_good_page_fit(inspect_pdf_layout(pdf), 2)
    saved = resume.set.await_args.args[0]
    assert saved["content"]["compression"] == 0.5
    assert saved["content"]["sections"] == content["sections"]
    document = await service.generate_resume_typst(resume, profile)
    assert inspect_pdf_layout(await compile_document(document)) == inspect_pdf_layout(
        pdf
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("midpoint", "expected"),
    [(PdfLayoutMetrics(2, 0.68), 0.25), (PdfLayoutMetrics(3, 0.06), 0.75)],
)
async def test_two_page_fit_refines_spacing_in_both_directions(midpoint, expected):
    resume = _mock_resume()
    typst = MagicMock()
    typst.generate_resume_typst = AsyncMock(return_value="{}")
    typst.compile_typst_to_pdf = AsyncMock(
        side_effect=[b"normal", b"midpoint", b"refined"]
    )
    with patch(
        "core.services.resume_page_fit.inspect_pdf_layout",
        side_effect=[PdfLayoutMetrics(3, 0.11), midpoint, PdfLayoutMetrics(2, 0.91)],
    ):
        pdf, result = await fit_resume_to_pages(
            resume=resume,
            profile=MagicMock(prompt_preferences=None),
            target_pages=2,
            typst_service=typst,
            llm_service=MagicMock(),
            prompt_service=MagicMock(),
            portfolio_data={},
            persist=False,
        )
    assert pdf == b"refined"
    assert result.iterations == 0
    assert resume.content["compression"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("initial", "adjusted", "page"),
    [
        (PdfLayoutMetrics(2, 0.99, 0.84), PdfLayoutMetrics(2, 0.99, 0.93), 1),
        (PdfLayoutMetrics(2, 0.83, 0.96), PdfLayoutMetrics(2, 0.92, 0.96), 2),
        (PdfLayoutMetrics(2, 0.99, 0.84), PdfLayoutMetrics(3, 0.05), None),
        (PdfLayoutMetrics(2, 0.83, 0.96), PdfLayoutMetrics(2, 0.99, 0.82), None),
    ],
)
async def test_balance_only_keeps_improved_two_page_breaks(initial, adjusted, page):
    resume = _mock_resume()
    resume.content.update(compression=0.5, relaxed_page=2, spacious=True)
    typst = MagicMock()
    typst.generate_resume_typst = AsyncMock(return_value="{}")
    typst.compile_typst_to_pdf = AsyncMock(side_effect=[b"normal", b"balanced"])
    with patch(
        "core.services.resume_page_fit.inspect_pdf_layout",
        side_effect=[initial, adjusted],
    ):
        pdf, result = await fit_resume_to_pages(
            resume=resume,
            profile=MagicMock(prompt_preferences=None),
            target_pages=2,
            typst_service=typst,
            llm_service=MagicMock(),
            prompt_service=MagicMock(),
            portfolio_data={},
        )
    assert pdf == (b"balanced" if page else b"normal")
    assert result.actual_pages == 2
    saved = resume.set.await_args.args[0]["content"]
    assert saved.get("relaxed_page") == page
    assert "compression" not in saved
    assert "spacious" not in saved


@pytest.mark.asyncio
async def test_fit_resume_shrinks_with_bounded_llm_loop():
    resume = _mock_resume()
    profile = MagicMock(prompt_preferences=None)
    typst_service = MagicMock()
    typst_service.generate_resume_typst = AsyncMock(return_value="{}")
    typst_service.compile_typst_to_pdf = AsyncMock(side_effect=[b"%PDF-2p", b"%PDF-1p"])

    tightened = ResumeOutputSchema(summary="Sample", sections=[])
    llm_service = MagicMock()
    llm_service.configure_for_user = AsyncMock()
    llm_service.get_structured_completion = AsyncMock(return_value=(tightened, {}))
    prompt_service = MagicMock()
    prompt_service.get_system_prompt = AsyncMock(return_value="sys")

    with patch(
        "core.services.resume_page_fit.inspect_pdf_layout",
        side_effect=[
            PdfLayoutMetrics(page_count=2, last_page_fill_ratio=0.55),
            PdfLayoutMetrics(page_count=1, last_page_fill_ratio=0.88),
        ],
    ):
        pdf_bytes, result = await fit_resume_to_pages(
            resume=resume,
            profile=profile,
            target_pages=1,
            typst_service=typst_service,
            llm_service=llm_service,
            prompt_service=prompt_service,
            portfolio_data={"sections": []},
        )

    assert pdf_bytes == b"%PDF-1p"
    assert result.status == "fitted"
    assert result.actual_pages == 1
    assert result.iterations == 1
    llm_service.get_structured_completion.assert_awaited_once()


@pytest.mark.asyncio
async def test_fit_resume_stops_early_when_expansion_plateaus():
    resume = _mock_resume()
    profile = MagicMock(prompt_preferences=None)
    typst_service = MagicMock()
    typst_service.generate_resume_typst = AsyncMock(return_value="{}")
    typst_service.compile_typst_to_pdf = AsyncMock(side_effect=[b"%PDF-1a", b"%PDF-1b"])

    same_output = ResumeOutputSchema(summary="Sample", sections=[])
    llm_service = MagicMock()
    llm_service.configure_for_user = AsyncMock()
    llm_service.get_structured_completion = AsyncMock(return_value=(same_output, {}))
    prompt_service = MagicMock()
    prompt_service.get_system_prompt = AsyncMock(return_value="sys")

    with patch(
        "core.services.resume_page_fit.inspect_pdf_layout",
        side_effect=[
            PdfLayoutMetrics(page_count=1, last_page_fill_ratio=0.75),
            PdfLayoutMetrics(page_count=1, last_page_fill_ratio=0.76),
        ],
    ):
        _, result = await fit_resume_to_pages(
            resume=resume,
            profile=profile,
            target_pages=2,
            typst_service=typst_service,
            llm_service=llm_service,
            prompt_service=prompt_service,
            portfolio_data={"sections": []},
        )

    assert result.status == "best_effort"
    assert result.actual_pages == 1
    assert result.iterations == 1
    llm_service.get_structured_completion.assert_awaited_once()


@pytest.mark.asyncio
async def test_fit_resume_expands_underfilled_two_page_resume():
    resume = _mock_resume()
    profile = MagicMock(prompt_preferences=None)
    typst_service = MagicMock()
    typst_service.generate_resume_typst = AsyncMock(return_value="{}")
    typst_service.compile_typst_to_pdf = AsyncMock(
        side_effect=[b"%PDF-sparse-2p", b"%PDF-roomy", b"%PDF-full-2p"]
    )

    expanded = ResumeOutputSchema(summary="Sample", sections=[])
    llm_service = MagicMock()
    llm_service.configure_for_user = AsyncMock()
    llm_service.get_structured_completion = AsyncMock(return_value=(expanded, {}))
    prompt_service = MagicMock()
    prompt_service.get_system_prompt = AsyncMock(return_value="sys")

    with patch(
        "core.services.resume_page_fit.inspect_pdf_layout",
        side_effect=[
            PdfLayoutMetrics(page_count=2, last_page_fill_ratio=0.67),
            PdfLayoutMetrics(page_count=2, last_page_fill_ratio=0.70),
            PdfLayoutMetrics(page_count=2, last_page_fill_ratio=0.88),
        ],
    ):
        pdf_bytes, result = await fit_resume_to_pages(
            resume=resume,
            profile=profile,
            target_pages=2,
            typst_service=typst_service,
            llm_service=llm_service,
            prompt_service=prompt_service,
            portfolio_data={"sections": []},
        )

    assert pdf_bytes == b"%PDF-full-2p"
    assert result.status == "fitted"
    assert result.actual_pages == 2
    assert result.last_page_fill_ratio == pytest.approx(0.88)
    assert result.iterations == 1
    prompt_arg = llm_service.get_structured_completion.call_args.kwargs["prompt"]
    assert "lines of empty whitespace" in prompt_arg
    assert "70% full" in prompt_arg


@pytest.mark.asyncio
async def test_more_readable_fit_before_adding_evidence():
    resume = _mock_resume()
    typst = MagicMock()
    typst.generate_resume_typst = AsyncMock(return_value="{}")
    typst.compile_typst_to_pdf = AsyncMock(side_effect=[b"normal", b"larger"])
    with patch(
        "core.services.resume_page_fit.inspect_pdf_layout",
        side_effect=[PdfLayoutMetrics(2, 0.74), PdfLayoutMetrics(2, 0.89)],
    ):
        pdf, result = await fit_resume_to_pages(
            resume=resume,
            profile=MagicMock(prompt_preferences=None),
            target_pages=2,
            typst_service=typst,
            llm_service=MagicMock(),
            prompt_service=MagicMock(),
            portfolio_data={},
            persist=False,
        )
    assert pdf == b"larger"
    assert result.iterations == 0
    assert resume.content["spacious"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("density", ["normal", "compact"])
async def test_roles_that_fit_a_fresh_page_stay_together(density):
    from io import BytesIO

    from pdfminer.high_level import extract_text

    content = _sample_content()
    content["sections"][0]["entries"] = [
        {
            "title": f"Role {i:02}",
            "bullets": [
                f"First {i:02}",
                *(["Built and deployed production services. " * 4] * 5),
                f"Final {i:02}",
            ],
        }
        for i in range(9)
    ]
    normal = await compile_document(render_resume_input(content, "classic", density))
    pages = extract_text(BytesIO(normal)).split("\f")
    assert len(pages) > 2
    for i in range(9):
        assert any(f"Role {i:02}" in page and f"Final {i:02}" in page for page in pages)


@pytest.mark.asyncio
@pytest.mark.parametrize("style", RESUME_TEMPLATES)
async def test_degree_without_coursework_renders_with_experience(style):
    from io import BytesIO

    from pdfminer.high_level import extract_text

    content = _sample_content()
    content["sections"].append(
        {
            "title": "Education",
            "layout": "timeline",
            "entries": [{"title": "Computer Science", "bullets": []}],
        }
    )
    pdf = await compile_document(render_resume_input(content, style))
    text = extract_text(BytesIO(pdf))
    assert "Computer Science" in text
    assert "Built symbolic algorithms" in text
    assert "Relevant Coursework" not in text


@pytest.mark.asyncio
async def test_oversized_role_preserves_last_bullet_on_following_page():
    from io import BytesIO

    from pdfminer.high_level import extract_text

    content = _sample_content()
    content["sections"][0]["entries"][0]["bullets"] = [
        f"Achievement {i:03}" for i in range(85)
    ]
    pdf = await compile_document(render_resume_input(content, "classic"))
    pages = extract_text(BytesIO(pdf)).strip().split("\f")
    assert len(pages) >= 2
    assert "Achievement 000" in pages[0]
    assert "Achievement 084" in pages[-1]
