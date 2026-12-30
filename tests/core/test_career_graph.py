import asyncio

import pytest
from bson import BSON, ObjectId
from sqlalchemy import select

from core.database import tables
from core.database.init import engine
from core.models.portfolio import Portfolio, PortfolioSection, SectionEntry
from core.models.resume import Resume
from core.schemas.portfolio_patch import SectionPatch, apply_section_patches
from core.schemas.resume_schemas import ResumeOutputSchema
from core.services.resume_jobs import claim, submit
from scripts.import_postgres import project


def test_import_is_deterministic_and_preserves_duplicate_bullets():
    pid = ObjectId()
    raw = BSON.encode(
        {
            "_id": pid,
            "user_id": ObjectId(),
            "sections": [
                {
                    "id": "work",
                    "title": "Work",
                    "layout": "timeline",
                    "entries": [{"title": "Role", "bullets": ["Repeated", "Repeated"]}],
                }
            ],
        }
    )
    data = {("portfolios", str(pid)): raw}
    first = project(data)
    again = project(data)
    assert first["career_entries"] == again["career_entries"]
    assert first["career_bullets"] == again["career_bullets"]
    assert len({b["id"] for b in first["career_bullets"]}) == 2
    assert "entries" not in first["portfolios"][0]["sections"][0]


async def test_graph_patch_resolves_stable_ids_and_preserves_snapshot(
    test_portfolio, test_resume
):
    entry = SectionEntry(
        title="Developer",
        bullets=["Remove", "Keep"],
        source_key="github:example/project",
    )
    section = PortfolioSection(title="Work", layout="timeline", entries=[entry])
    test_portfolio.sections = [section]
    await test_portfolio.save()
    removed, kept = entry.bullet_ids
    selection = ResumeOutputSchema.model_validate(
        {
            "summary": "Example",
            "sections": [
                {
                    "section_id": section.id,
                    "entries": [{"entry_id": entry.entry_id, "bullet_ids": [kept]}],
                }
            ],
        }
    )
    test_resume.content = selection.resolve(test_portfolio.model_dump(mode="json"))
    test_resume.version += 1
    await test_resume.save()
    patch = SectionPatch.model_validate(
        {
            "id": section.id,
            "entry_patches": [
                {
                    "entry_id": entry.entry_id,
                    "bullet_patches": [
                        {"op": "delete", "bullet_id": removed},
                        {"op": "replace", "bullet_id": kept, "text": "Edited"},
                    ],
                }
            ],
        }
    )
    test_portfolio.sections = apply_section_patches(test_portfolio.sections, [patch])
    await test_portfolio.save()
    refreshed = await Portfolio.get(test_portfolio.id)
    assert refreshed.sections[0].entries[0].bullet_ids == [kept]
    assert refreshed.sections[0].entries[0].bullets == ["Edited"]
    assert refreshed.sections[0].entries[0].source_key == entry.source_key
    snapshot = (await Resume.get(test_resume.id)).content
    assert snapshot["sections"][1]["entries"][0]["bullets"] == ["Keep"]
    async with engine.connect() as conn:
        versions = tables.resume_versions
        assert (
            await conn.scalar(
                select(versions.c.snapshot).where(
                    versions.c.resume_id == test_resume.id,
                    versions.c.version == test_resume.version,
                )
            )
            == snapshot
        )
    selection.sections[0].entries[0].bullet_ids = [removed]
    with pytest.raises(ValueError, match="bullet"):
        selection.resolve(refreshed.model_dump(mode="json"))
    with pytest.raises(ValueError, match="section"):
        selection.resolve({"sections": []})


async def test_concurrent_claims_are_exclusive(test_user):
    await submit(test_user.id, {"job_description": "Example"})
    claims = await asyncio.gather(claim(), claim())
    assert sum(c is not None for c in claims) == 1
