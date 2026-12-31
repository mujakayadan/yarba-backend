"""Project ranking is independent of the writer and page budget."""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.models.profile import PromptPreferences
from core.services.resume_editorial import EvidenceReferences
from core.services.resume_projects import Rating, Ratings, _recency, rank_projects


def fixture():
    projects = {
        "id": "p",
        "title": "Selected Projects",
        "layout": "bullets",
        "entries": [
            {
                "entry_id": key,
                "title": key,
                "bullets": [text],
                "bullet_ids": [key + "1"],
                "period": "Present",
            }
            for key, text in [
                ("arcade", "Game with accessible controls"),
                ("maps", "Reconstructed a city from aerial imagery"),
                ("vision", "Tracked objects using optical flow"),
                ("camera", "Calibrated cameras"),
            ]
        ],
    }
    portfolio = {
        "sections": [
            projects,
            {"id": "awards", "title": "Awards", "layout": "bullets", "entries": []},
        ]
    }
    resume = SimpleNamespace(
        content={},
        job_description="Mapping with computer vision",
        user_id="user",
        id="resume",
    )

    async def assess(*, prompt, **kwargs):
        data = json.loads(prompt)
        rows = []
        for project in data["projects"]:
            key = project["title"]
            domain = 4 if key == "maps" else 1 if key == "arcade" else 3
            if data["job"] == "Game engineer":
                domain = 4 if key == "arcade" else 1
            rows.append(
                Rating(
                    number=project["number"],
                    domain=domain,
                    required=4 if key != "camera" else 2,
                    depth=3,
                    outcomes=2,
                    preferred=4 if key == "arcade" else 0,
                )
            )
        return Ratings(ratings=rows[::-1]), None

    llm = SimpleNamespace(get_structured_completion=AsyncMock(side_effect=assess))
    return resume, portfolio, llm


@pytest.mark.asyncio
async def test_domain_gate_replaces_lower_ranked_pick_and_reuses_ratings():
    resume, portfolio, llm = fixture()
    original = deepcopy(portfolio)
    ranking = await rank_projects(resume, portfolio, None, llm, 2)
    assert ranking.shortlist == ["maps", "vision", "camera"]
    assert ranking.scores["maps"]["score"] == 81.25
    assert ranking.scores["arcade"]["eligible"] is False
    assert ranking.portfolio["sections"][1] == portfolio["sections"][1]
    assert "arcade" not in str(ranking.portfolio)
    section = portfolio["sections"][0]
    resume.content = {"sections": [{**section, "entries": section["entries"][-1:]}]}
    ranking.apply(resume.content)
    assert resume.content["sections"][0]["entries"][0]["entry_id"] == "maps"
    assert (
        resume.content["project_ranking"]["scores"]["arcade"]["decision"]
        == "below_domain_threshold"
    )
    assert "project_ranking" not in EvidenceReferences(ranking.portfolio).encode(
        resume.content
    )
    assert (await rank_projects(resume, portfolio, None, llm, 1)).shortlist == [
        "maps",
        "vision",
    ]
    assert llm.get_structured_completion.await_count == 1
    assert portfolio == original
    resume.job_description = "Game engineer"
    game = await rank_projects(resume, portfolio, None, llm, 2)
    assert game.shortlist == ["arcade"]
    game.apply(resume.content)
    portfolio["sections"][0]["entries"][0]["bullets"].append("Added multiplayer.")
    await rank_projects(resume, portfolio, None, llm, 2)
    assert llm.get_structured_completion.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, 1])
async def test_manual_cap_and_hidden_projects(limit):
    resume, portfolio, llm = fixture()
    portfolio["sections"].append(
        {
            **portfolio["sections"][0],
            "id": "hidden",
            "enabled": False,
            "entries": [{"entry_id": "private"}],
        }
    )
    prefs = PromptPreferences(selection_mode="manual", project={"max_projects": limit})
    ranking = await rank_projects(resume, portfolio, prefs, llm, 2)
    assert ranking.shortlist == ["maps"][:limit]
    assert "private" not in llm.get_structured_completion.call_args.kwargs["prompt"]
    assert "private" not in str(ranking.portfolio)


@pytest.mark.asyncio
async def test_batched_ratings_and_incomplete_responses():
    resume, portfolio, llm = fixture()
    entries = portfolio["sections"][0]["entries"]
    entries[:] = [{**entries[1], "entry_id": str(i)} for i in range(53)]
    ranking = await rank_projects(resume, portfolio, None, llm, 2)
    assert len(ranking.scores) == 53 and len(ranking.shortlist) == 4
    assert llm.get_structured_completion.await_count == 2
    llm.get_structured_completion = AsyncMock(return_value=(Ratings(ratings=[]), None))
    with pytest.raises(ValueError, match="Incomplete"):
        await rank_projects(resume, portfolio, None, llm, 2)


def test_recency_is_bounded():
    assert _recency("2024 - Present", 2026) == 4
    assert _recency("2022 - 2025", 2026) == 3
    assert _recency("2010", 2026) == 0
    assert _recency("unknown", 2026) == 0


@pytest.mark.asyncio
async def test_strong_projects_share_space_across_fitting_passes():
    resume, portfolio, llm = fixture()
    section = portfolio["sections"][0]
    entries = section["entries"]
    for entry in entries:
        entry["title"] = "maps"
        entry["bullets"] = [f"Detail {n}" for n in range(6)]
        entry["bullet_ids"] = [f"{entry['entry_id']}-{n}" for n in range(6)]
    ranking = await rank_projects(resume, portfolio, None, llm, 2)
    for selected in ([entries[0]], []):
        content = {"sections": [{**section, "entries": selected}]}
        ranking.apply(content)
        kept = content["sections"][0]["entries"]
        assert [e["entry_id"] for e in kept] == ranking.shortlist[:3]
        assert all(1 <= len(e["bullets"]) == len(e["bullet_ids"]) <= 3 for e in kept)
    assert len(entries[0]["bullets"]) == 6
    manual = PromptPreferences(selection_mode="manual", project={"max_projects": 1})
    limited = await rank_projects(resume, portfolio, manual, llm, 2)
    content = {"sections": [section]}
    limited.apply(content)
    assert len(content["sections"][0]["entries"]) == 1
    assert len(content["sections"][0]["entries"][0]["bullets"]) == 6
