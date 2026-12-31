"""Employment evidence used in all tailored summaries."""

from datetime import date

import pytest

from core.schemas.resume_schemas import ResumeOutputSchema
from core.services.resume_editorial import prepare_selection
from core.services.resume_summary import compose_summary, summary_opening


def work(*entries):
    return {
        "id": "work",
        "title": "Professional Experience",
        "layout": "timeline",
        "entries": list(entries),
    }


def test_union_counts_omitted_roles_once_and_excludes_gaps_and_non_work():
    role = {"title": "Engineer", "start_date": "2020-01", "end_date": "2021-12"}
    latest = {"title": "Sr. Engineer", "start_date": "2025-01", "current": True}
    overlap = {"title": "Developer", "start_date": "2023-01", "end_date": "2025-08"}
    unrelated = work({"title": "Director", "period": "January 2010 - Present"})
    portfolio = {
        "sections": [
            work(latest, role, overlap, role),
            {**unrelated, "title": "Education"},
            {**unrelated, "title": "Volunteer Experience"},
            {**unrelated, "enabled": False},
        ]
    }
    assert (
        summary_opening(portfolio, today=date(2026, 1, 1))
        == "Senior Engineer with 5+ years of professional experience."
    )
    assert latest["title"] == "Sr. Engineer"


@pytest.mark.parametrize(
    ("period", "expected"),
    [
        ("Feb 2025 - Present", "Developer."),
        ("2025-01 - 2026-01", "Developer with 1+ year of professional experience."),
        ("Jan 2023 – Dec 2024", "Developer with 2+ years of professional experience."),
        (
            "January 2010 to Current",
            "Developer with 16+ years of professional experience.",
        ),
        ("2021 - 2024", ""),
        ("Mar 2026 - Present", ""),
        ("Apr 2025 - Apr 2023", ""),
        ("", ""),
    ],
)
def test_period_text_and_completed_months(period, expected):
    assert (
        summary_opening(
            {"sections": [work({"title": "Developer", "period": period})]},
            today=date(2026, 1, 20),
        )
        == expected
    )


def test_earlier_senior_role_does_not_promote_new_role_or_use_stale_dates():
    roles = work(
        {"title": "Senior Designer", "period": "Jan 2015 - Dec 2015"},
        {
            "title": "Developer",
            "start_date": "2024-01",
            "end_date": "2024-12",
            "period": "Jan 2010 - Present",
        },
    )
    assert (
        summary_opening({"sections": [roles]}, today=date(2026, 1, 1))
        == "Developer with 2+ years of professional experience."
    )


def test_repeated_opening_and_hallucinated_years():
    opening = "Senior Designer with 5+ years of professional experience."
    body = "Improved reliability by 32.8%."
    assert compose_summary(opening, opening + " " + body) == opening + " " + body
    assert (
        compose_summary(opening, "Sr. Designer with 12 years of experience. " + body)
        == opening + " " + body
    )
    assert compose_summary("", "Engineer with 10+ years of experience. " + body) == body


@pytest.mark.asyncio
async def test_summary_survives_selection_and_fitting_without_mutating_titles():
    role = {
        "entry_id": "latest",
        "title": "Sr. Developer",
        "period": "Jan 2020 - Dec 2021",
        "bullet_ids": [],
        "bullets": [],
    }
    omitted = {
        **role,
        "entry_id": "first",
        "period": "Jan 2016 - Dec 2018",
        "title": "Analyst",
    }
    portfolio = {"sections": [work(role, omitted)]}
    output = ResumeOutputSchema.model_validate(
        {
            "summary": "Builds production services.",
            "sections": [
                {
                    "section_id": "work",
                    "entries": [{"entry_id": "latest", "bullet_ids": []}],
                }
            ],
        }
    )
    original = await prepare_selection(
        output,
        portfolio,
        "Principal Developer with 12 years of experience",
        2,
        None,
        "classic",
    )
    output.summary = original["sections"][0]["text"]
    fitted = await prepare_selection(
        output, portfolio, "Principal Developer", 2, None, "classic", previous=original
    )
    assert (
        fitted["sections"][0]["text"]
        == "Senior Developer with 5+ years of professional experience. Builds production services."
    )
    assert fitted["sections"][1]["entries"][0]["title"] == "Sr. Developer"
