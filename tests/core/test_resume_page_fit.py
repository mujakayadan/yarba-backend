"""Tests for PDF layout metrics, compact density rendering, and resume page-fit loop."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.latex.pdf_metrics import PdfLayoutMetrics, inspect_pdf_layout
from core.latex.renderer import RESUME_TEMPLATES, render_resume_tex
from core.schemas.resume_schemas import ResumeOutputSchema
from core.services.resume_page_fit import (
    fit_resume_to_pages,
    is_good_page_fit,
    score_page_fit,
)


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


def test_render_resume_tex_compact_density_all_templates():
    content = _sample_content()
    for template_id in RESUME_TEMPLATES:
        normal_tex = render_resume_tex(
            content, template_id=template_id, layout_density="normal"
        )
        compact_tex = render_resume_tex(
            content, template_id=template_id, layout_density="compact"
        )
        assert "Compact layout density overrides" not in normal_tex
        assert "Compact layout density overrides" in compact_tex
        assert compact_tex.index(
            "Compact layout density overrides"
        ) < compact_tex.index("\\begin{document}")


def test_compact_density_preamble_avoids_negative_overlap_all_templates():
    content = _sample_content()
    for template_id in RESUME_TEMPLATES:
        compact_tex = render_resume_tex(
            content, template_id=template_id, layout_density="compact"
        )
        # Never use negative itemsep or unscoped global itemize overrides
        assert "itemsep=-2pt" not in compact_tex
        assert "\\setlist[itemize]{" not in compact_tex
        # Never use colliding titlespacing aftersep (2pt) with negative \titlerule \vspace
        assert "\\titlespacing*{\\section}{0pt}{4pt}{2pt}" not in compact_tex
        # Never use negative itemsep in skill/award headings
        assert "\\itemsep -0." not in compact_tex
        # Scope list overrides separately per level with non-negative itemsep
        assert "\\setlist[itemize,1]{" in compact_tex
        assert "\\setlist[itemize,2]{" in compact_tex
        assert "beginpenalty=10000" in compact_tex


def test_render_resume_tex_prevents_orphan_section_and_entry_headings():
    content = {
        "personal_information": {
            "full_name": "Ada Lovelace",
            "email": "ada@example.com",
        },
        "sections": [
            {
                "title": "Career Summary",
                "layout": "summary",
                "text": "Systems engineer.",
            },
            {
                "title": "Skills",
                "layout": "grouped_tags",
                "groups": [{"label": "Languages:", "tags": ["Python", "C++"]}],
            },
            {
                "title": "Work Experience",
                "layout": "timeline",
                "entries": [
                    {
                        "title": "Senior Engineer",
                        "subtitle": "Alpha Corp",
                        "period": "2023 - Present",
                        "bullets": ["Built distributed systems."],
                    },
                    {
                        "title": "Engineer",
                        "subtitle": "Beta Corp",
                        "period": "2021 - 2023",
                        "bullets": ["Maintained services."],
                    },
                ],
            },
            {
                "title": "Projects",
                "layout": "bullets",
                "entries": [
                    {
                        "title": "Project One",
                        "period": "2025",
                        "bullets": ["First bullet."],
                    },
                    {
                        "title": "Project Two",
                        "period": "2024",
                        "bullets": ["Second bullet."],
                    },
                ],
            },
        ],
    }
    for template_id in RESUME_TEMPLATES:
        tex = render_resume_tex(content, template_id=template_id)
        assert "\\IfFileExists{needspace.sty}" in tex
        assert "\\Needspace{6\\baselineskip}" in tex
        assert "\\Needspace{5\\baselineskip}" in tex
        assert "\\Needspace{4\\baselineskip}" in tex
        assert "\\Needspace{3.5\\baselineskip}" in tex
        assert "\\setlist[itemize,1]{beginpenalty=10000}" in tex
        assert "beginpenalty=10000" in tex


def test_render_resume_tex_uses_wrapping_tabularx_and_tight_bullet_spacing():
    content = _sample_content()
    for template_id in RESUME_TEMPLATES:
        tex = render_resume_tex(content, template_id=template_id)
        assert "\\begin{tabularx}" in tex
        assert "\\begin{tabular*}" not in tex
        assert "topsep=2pt, partopsep=0pt" in tex


def test_render_resume_tex_bullets_subtitle_inline_not_bullet():
    content = {
        "personal_information": {
            "full_name": "Ada Lovelace",
            "email": "ada@example.com",
        },
        "sections": [
            {
                "title": "Publications",
                "layout": "bullets",
                "entries": [
                    {
                        "title": "High Accuracy Gender Determination",
                        "subtitle": "Nature Scientific Reports",
                        "meta": "DOI: 10.1038/example",
                        "period": "Jan, 2023",
                        "url": "https://example.com/paper",
                        "description": "",
                        "bullets": [],
                    }
                ],
            }
        ],
    }
    tex = render_resume_tex(content, template_id="classic")
    body = tex.split("\\begin{document}", 1)[1]
    assert "\\normalfont\\textit{--- Nature Scientific Reports}" in body
    assert "\\resumeItem{Nature Scientific Reports}" not in body
    assert "\\resumeItemListStart" not in body

    # Description-only entry (no bullets) renders as plain text without a bullet dot
    content["sections"][0]["entries"][0]["description"] = (
        "Published a non-invasive pre-incubation chick sexing method."
    )
    desc_tex = render_resume_tex(content, template_id="classic")
    desc_body = desc_tex.split("\\begin{document}", 1)[1]
    assert (
        "\\small Published a non-invasive pre-incubation chick sexing method."
        in desc_body
    )
    assert "\\resumeItemListStart" not in desc_body


def test_resume_prompt_requires_tailored_summary_with_truthful_role_title():
    from prompts.resume_prompt import TEMPLATE

    assert "DO NOT copy the default summary verbatim" in TEMPLATE
    assert "closest truthful target role title" in TEMPLATE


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
    profile = SimpleNamespace()
    latex_service = MagicMock()
    latex_service.generate_resume_latex = AsyncMock(
        return_value="\\begin{document}\\end{document}"
    )
    latex_service.compile_latex_to_pdf = AsyncMock(return_value=b"%PDF-1")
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
            latex_service=latex_service,
            llm_service=llm_service,
            prompt_service=prompt_service,
            portfolio_data=_sample_content(),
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
    profile = SimpleNamespace()
    latex_service = MagicMock()
    latex_service.generate_resume_latex = AsyncMock(
        return_value="\\begin{document}\\end{document}"
    )
    latex_service.compile_latex_to_pdf = AsyncMock(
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
            latex_service=latex_service,
            llm_service=llm_service,
            prompt_service=prompt_service,
            portfolio_data=_sample_content(),
        )

    assert pdf_bytes == b"%PDF-compact"
    assert result.status == "fitted_compact"
    assert result.layout_density == "compact"
    assert result.iterations == 0
    llm_service.get_structured_completion.assert_not_called()


@pytest.mark.asyncio
async def test_fit_resume_shrinks_with_bounded_llm_loop():
    resume = _mock_resume()
    profile = SimpleNamespace()
    latex_service = MagicMock()
    latex_service.generate_resume_latex = AsyncMock(
        return_value="\\begin{document}\\end{document}"
    )
    latex_service.compile_latex_to_pdf = AsyncMock(side_effect=[b"%PDF-2p", b"%PDF-1p"])

    tightened = ResumeOutputSchema.model_validate(_sample_content())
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
            latex_service=latex_service,
            llm_service=llm_service,
            prompt_service=prompt_service,
            portfolio_data=_sample_content(),
        )

    assert pdf_bytes == b"%PDF-1p"
    assert result.status == "fitted"
    assert result.actual_pages == 1
    assert result.iterations == 1
    llm_service.get_structured_completion.assert_awaited_once()


@pytest.mark.asyncio
async def test_fit_resume_stops_early_when_expansion_plateaus():
    resume = _mock_resume()
    profile = SimpleNamespace()
    latex_service = MagicMock()
    latex_service.generate_resume_latex = AsyncMock(
        return_value="\\begin{document}\\end{document}"
    )
    latex_service.compile_latex_to_pdf = AsyncMock(side_effect=[b"%PDF-1a", b"%PDF-1b"])

    same_output = ResumeOutputSchema.model_validate(_sample_content())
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
            latex_service=latex_service,
            llm_service=llm_service,
            prompt_service=prompt_service,
            portfolio_data=_sample_content(),
        )

    assert result.status == "best_effort"
    assert result.actual_pages == 1
    assert result.iterations == 1
    llm_service.get_structured_completion.assert_awaited_once()


@pytest.mark.asyncio
async def test_fit_resume_expands_underfilled_two_page_resume():
    resume = _mock_resume()
    profile = SimpleNamespace()
    latex_service = MagicMock()
    latex_service.generate_resume_latex = AsyncMock(
        return_value="\\begin{document}\\end{document}"
    )
    latex_service.compile_latex_to_pdf = AsyncMock(
        side_effect=[b"%PDF-sparse-2p", b"%PDF-full-2p"]
    )

    expanded = ResumeOutputSchema.model_validate(_sample_content())
    llm_service = MagicMock()
    llm_service.configure_for_user = AsyncMock()
    llm_service.get_structured_completion = AsyncMock(return_value=(expanded, {}))
    prompt_service = MagicMock()
    prompt_service.get_system_prompt = AsyncMock(return_value="sys")

    with patch(
        "core.services.resume_page_fit.inspect_pdf_layout",
        side_effect=[
            PdfLayoutMetrics(page_count=2, last_page_fill_ratio=0.70),
            PdfLayoutMetrics(page_count=2, last_page_fill_ratio=0.88),
        ],
    ):
        pdf_bytes, result = await fit_resume_to_pages(
            resume=resume,
            profile=profile,
            target_pages=2,
            latex_service=latex_service,
            llm_service=llm_service,
            prompt_service=prompt_service,
            portfolio_data=_sample_content(),
        )

    assert pdf_bytes == b"%PDF-full-2p"
    assert result.status == "fitted"
    assert result.actual_pages == 2
    assert result.last_page_fill_ratio == pytest.approx(0.88)
    assert result.iterations == 1
    prompt_arg = llm_service.get_structured_completion.call_args.kwargs["prompt"]
    assert "lines of empty whitespace" in prompt_arg
    assert "70% full" in prompt_arg
