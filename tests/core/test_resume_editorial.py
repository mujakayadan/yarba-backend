"""Editorial invariants shared by initial selection, regeneration and fitting."""

from copy import deepcopy

import pytest

from core.models.profile import PromptPreferences
from core.schemas.resume_schemas import ResumeOutputSchema
from core.services.resume_editorial import (
    EvidenceReferences,
    prepare_selection,
    review_selection,
)


def sample():
    tags = [f"Tool{i}" for i in range(45)]
    role = {
        "entry_id": "role",
        "title": "Engineer",
        "period": "2021 - 2024",
        "bullets": [
            "Attended weekly meetings.",
            "Reduced Python inference latency by 45%.",
            "Led Python service deployments.",
        ],
        "bullet_ids": ["generic", "metric", "lead"],
    }
    portfolio = {
        "sections": [
            {
                "id": "skills",
                "title": "Skills",
                "layout": "grouped_tags",
                "order": 0,
                "entries": [],
                "groups": [
                    {"label": "Tools", "tags": tags},
                    {"label": "Languages", "tags": ["Python", "PYTHON", "Java"]},
                ],
            },
            {
                "id": "education",
                "title": "Education",
                "layout": "timeline",
                "order": 1,
                "entries": [
                    {
                        "entry_id": "degree",
                        "title": "Degree",
                        "bullets": [],
                        "bullet_ids": [],
                    }
                ],
            },
            {
                "id": "work",
                "title": "Work",
                "layout": "timeline",
                "order": 2,
                "entries": [role],
            },
            {
                "id": "projects",
                "title": "Projects",
                "layout": "bullets",
                "order": 3,
                "entries": [
                    {
                        "entry_id": "project",
                        "title": "Service",
                        "bullets": [],
                        "bullet_ids": [],
                    }
                ],
            },
        ]
    }
    output = ResumeOutputSchema.model_validate(
        {
            "summary": "Engineer",
            "sections": [
                {
                    "section_id": "skills",
                    "groups": [
                        {"label": "Tools", "tags": [*tags, "python", "Unverified"]}
                    ],
                    "entries": [],
                },
                {
                    "section_id": "education",
                    "entries": [{"entry_id": "degree", "bullet_ids": []}],
                },
                {
                    "section_id": "work",
                    "entries": [
                        {"entry_id": "role", "bullet_ids": ["generic", "lead"]}
                    ],
                },
                {
                    "section_id": "projects",
                    "entries": [{"entry_id": "project", "bullet_ids": []}],
                },
            ],
        }
    )
    return portfolio, output


@pytest.mark.parametrize(("pages", "count"), [(None, 45), (2, 45), (1, 25)])
@pytest.mark.asyncio
async def test_review_preserves_source_and_limits_evidence(pages, count):
    portfolio, output = sample()
    original = deepcopy(portfolio)
    group = output.sections[0].groups[0]
    output.sections[0].groups = [
        group.model_copy(update={"label": f"Area {i}", "tags": group.tags[i::6]})
        for i in range(6)
    ]
    result = (
        await prepare_selection(
            output, portfolio, "Python inference", pages, None, "classic"
        )
    )["sections"]
    assert [s["title"] for s in result] == [
        "Summary",
        "Work",
        "Skills",
        "Projects",
        "Education",
    ]
    assert [s["order"] for s in result] == list(range(5))
    tags = [tag for group in result[2]["groups"] for tag in group["tags"]]
    assert len(tags) == count
    assert "Python" in tags
    assert not {"Unverified", "PYTHON", "Java"} & set(tags)
    role = result[1]["entries"][0]
    assert role["bullet_ids"] == ["metric", "lead"]
    assert role["bullets"] == original["sections"][2]["entries"][0]["bullets"][1:]
    assert role["period"] == "2021 - 2024"
    assert portfolio == original


def test_manual_skills_and_exact_evidence():
    portfolio, output = sample()
    manual = PromptPreferences(
        selection_mode="manual", skills={"max_categories": 1, "max_per_category": 1}
    )
    result = review_selection(output, portfolio, "Python", 2, manual)
    assert result["sections"][2]["groups"] == [
        {"label": "Languages", "tags": ["Python"]}
    ]
    output.sections[2].entries[0].bullet_ids = ["missing"]
    with pytest.raises(ValueError, match="portfolio bullet"):
        review_selection(output, portfolio, "Python", 2, manual)


def test_fitting_restores_omitted_result_from_verified_role():
    portfolio, output = sample()
    portfolio["sections"][2]["entries"].append(
        {"entry_id": "other", "title": "Developer", "bullets": [], "bullet_ids": []}
    )
    choice = output.sections[2].entries[0]
    choice.entry_id = "other"
    choice.bullet_ids = []
    result = review_selection(output, portfolio, "Python inference", 2, None)
    assert result["sections"][1]["entries"][0]["bullet_ids"] == ["metric"]


def test_concise_source_excerpt_preserves_measurements():
    portfolio, output = sample()
    role = portfolio["sections"][2]["entries"][0]
    first = "Established automated testing for Python services across multiple production environments."
    role["bullets"][2] = (
        first
        + " The test suite included checks for a variety of implementation details across multiple software packages."
    )
    role["bullets"][1] = (
        first
        + " Reduced Python inference latency by 45% after deployment and validated all measurements with production traffic."
    )
    result = review_selection(output, portfolio, "Python inference", 2, None)
    assert result["sections"][1]["entries"][0]["bullets"] == [role["bullets"][1], first]


def test_shortened_evidence_is_bound_to_exact_bullet_and_preserves_source():
    portfolio, output = sample()
    source = portfolio["sections"][2]["entries"][0]
    full = "Reduced Python inference latency by 45% across production services through careful profiling, multiple controlled experiments, and extensive coordination with service owners."
    source["bullets"][1] = full
    pick = output.sections[2].entries[0]
    pick.bullet_ids = ["lead", "metric"]
    concise = "Reduced Python inference latency by 45% across production services through careful profiling."
    pick.excerpts = ["", concise]
    role = review_selection(output, portfolio, "Python inference", 2, None)["sections"][
        1
    ]["entries"][0]
    assert role["bullet_ids"] == ["metric", "lead"]
    assert role["bullets"] == [concise, source["bullets"][2]]
    assert source["bullets"][1] == full


@pytest.mark.parametrize(
    "change", ["67%", "5%", "65% using Kubernetes", "65% in production"]
)
def test_invalid_edits_cannot_change_a_metric_or_invent_tools(change):
    from core.services.resume_editorial import _concise

    source = "Reduced latency by 65% through careful profiling and improved request scheduling across several independent workloads during repeated evaluation of the experimental system."
    assert (
        _concise(source, f"Reduced latency by {change} through careful profiling.")
        == source
    )


def test_keep_qualifications_and_source_links():
    from core.services.resume_editorial import _concise

    source = "Built a pilot system for evaluating model quality. The study was not deployed and measured only experimental runs, documented in the evaluation report https://example.org/paper"
    assert _concise(source, "Built a system for evaluating model quality.") == source


def test_prompt_references_follow_reordered_bullets_without_mutating_portfolio():
    portfolio, output = sample()
    original = deepcopy(portfolio)
    refs = EvidenceReferences(portfolio)
    prompt = refs.encode(portfolio)
    role = next(
        s
        for s in prompt["sections"]
        if s["layout"] == "timeline" and s["entries"][0]["title"] == "Engineer"
    )
    entry = role["entries"][0]
    assert entry["bullet_ids"][1].startswith("b")
    choice = output.sections[2]
    output.sections = [choice]
    choice.section_id = role["id"]
    pick = choice.entries[0]
    pick.entry_id = entry["entry_id"]
    pick.bullet_ids = entry["bullet_ids"][::-1]
    decoded = refs.decode(output)
    assert decoded.sections[0].entries[0].bullet_ids == ["lead", "metric", "generic"]
    current = decoded.resolve(portfolio)
    assert (
        refs.encode(current)["sections"][-1]["entries"][0]["bullet_ids"]
        == pick.bullet_ids
    )
    assert portfolio == original
    pick.bullet_ids = ["unknown"]
    with pytest.raises(ValueError, match="Unknown evidence reference"):
        refs.decode(output)


@pytest.mark.asyncio
async def test_dynamic_skills_regroup_verified_tags_and_fit_around_oversized_candidate():
    portfolio, output = sample()
    source = portfolio["sections"][0]["groups"]
    tags = [
        "Team Leadership",
        "CI/CD Pipelines",
        "CI/CD",
        "SageMaker",
        "Amazon SageMaker",
        "Large " * 50 + "tool",
        "SQL",
    ]
    source[0]["tags"] = tags
    original = deepcopy(portfolio)
    group = output.sections[0].groups[0]
    group.label = "Engineering"
    group.tags = [*tags, "python", "Unknown"]
    result = await prepare_selection(
        output, portfolio, "Python inference", 2, None, "classic"
    )
    assert result["sections"][2]["groups"] == [
        {
            "label": "Engineering",
            "tags": ["Python", "CI/CD Pipelines", "SageMaker", "SQL"],
        }
    ]
    assert portfolio == original


@pytest.mark.parametrize(("pages", "rows"), [(1, 4), (2, 7)])
def test_skill_row_limits_prioritize_job_matches_and_demonstrated_depth(pages, rows):
    portfolio, output = sample()
    group = output.sections[0].groups[0]
    output.sections[0].groups = [
        group.model_copy(update={"label": f"Group {i}", "tags": [f"Tool{i}"]})
        for i in range(10)
    ]
    output.sections[0].groups.append(
        group.model_copy(update={"label": "Languages", "tags": ["Python"]})
    )
    groups = review_selection(output, portfolio, "Tool9", pages, None)["sections"][2][
        "groups"
    ]
    assert len(groups) == rows
    assert groups[-1]["tags"] == ["Python"]
    assert groups[-2]["tags"] == ["Tool9"]


def test_migration_keeps_scale_without_stack_or_losing_qualifiers():
    from core.services.resume_editorial import _concise

    subject = "Led the redesign of a large reporting platform"
    stack = " from a monolithic application into a distributed backend (Python, SQL) and a separate web application"
    outcome = ", serving 8,200+ accounts, 6,000+ teams, and 73 partner organizations"
    source = subject + stack + outcome + " on a 150-table relational schema."
    assert _concise(source) == subject + outcome + "."
    qualified = source.replace("distributed", "pilot distributed")
    assert _concise(qualified) == qualified


def test_reuse_only_verified_excerpts_for_the_same_bullet():
    portfolio, output = sample()
    source = portfolio["sections"][2]["entries"][0]
    short = "Reduced Python inference latency by 45% across production services."
    source["bullets"][1] = (
        short[:-1]
        + " through careful profiling and extensive service coordination across three independent teams during the rollout."
    )
    prior = {
        "sections": [{"entries": [{"bullet_ids": ["metric"], "bullets": [short]}]}]
    }
    reviewed = review_selection(output, portfolio, "Python", 2, None, prior)
    assert reviewed["sections"][1]["entries"][0]["bullets"][0] == short
    source["bullets"][1] = source["bullets"][1].replace("45%", "12%")
    reviewed = review_selection(output, portfolio, "Python", 2, None, prior)
    assert "12%" in reviewed["sections"][1]["entries"][0]["bullets"][0]


@pytest.mark.asyncio
async def test_skill_budget_keeps_a_short_row_when_a_full_row_can_spare_a_tag():
    from core.typst.renderer import fit_skill_rows

    groups = [
        {
            "label": "Storage",
            "tags": ["Relational databases", "Data warehousing", "SQL"],
        },
        {"label": "APIs", "tags": ["REST", "RPC", "HTTP"]},
    ]
    await fit_skill_rows(groups, "classic", limit=5)
    assert groups[0]["tags"] == ["Relational databases", "Data warehousing"]
    assert groups[1]["tags"] == ["REST", "RPC", "HTTP"]


@pytest.mark.asyncio
async def test_measured_alternative_can_fill_a_short_row_without_replacing_anchor():
    from core.typst.renderer import fit_skill_rows

    anchors = ["Development and design", "Continuous integration"]
    groups = [
        {"label": "Engineering", "tags": [*anchors, "SQL", "X" * size]}
        for size in range(12, 44)
    ]
    await fit_skill_rows(groups, "classic", limit=128)
    assert all(group["tags"][:2] == anchors for group in groups)
    assert any(
        len(group["tags"]) == 3 and "SQL" not in group["tags"] for group in groups
    )
