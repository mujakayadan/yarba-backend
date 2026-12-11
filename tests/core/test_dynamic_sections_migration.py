"""Tests for DynamicPortfolioSectionsMigration (backup + legacy-to-dynamic conversion)."""

import importlib

from beanie import PydanticObjectId
from mongomock import MongoClient

from core.models.portfolio import Portfolio

_migration_mod = importlib.import_module(
    "core.database.migrations.20261211000000_dynamic_portfolio_sections"
)
BACKUP_PORTFOLIOS_COLLECTION = _migration_mod.BACKUP_PORTFOLIOS_COLLECTION
BACKUP_RESUMES_COLLECTION = _migration_mod.BACKUP_RESUMES_COLLECTION
PORTFOLIO_LEGACY_FIELDS = _migration_mod.PORTFOLIO_LEGACY_FIELDS
DynamicPortfolioSectionsMigration = _migration_mod.DynamicPortfolioSectionsMigration


def test_dynamic_sections_migration_backups_converts_and_is_idempotent() -> None:
    client = MongoClient()
    db = client["test_migration_db"]

    user_id = PydanticObjectId()
    portfolio_id = PydanticObjectId()
    resume_id = PydanticObjectId()

    db.portfolios.insert_one(
        {
            "_id": portfolio_id,
            "user_id": user_id,
            "career_summary": {
                "job_titles": ["Educator"],
                "default_job_title": "Educator",
                "years_of_experience": "4",
                "default_summary": "in bilingual curriculum design.",
            },
            "skills": [
                {"category": "Computer", "skills": ["MS Office", "Google Classroom"]},
                {"category": "Languages", "skills": ["English", "Turkish"]},
            ],
            "work_experience": [
                {
                    "job_title": "Lead Teacher",
                    "company": "Oak Elementary",
                    "location": "Austin, TX",
                    "time": "Aug 2021 - Present",
                    "current": True,
                    "responsibilities": ["Designed bilingual literacy curriculum"],
                }
            ],
            "education": [
                {
                    "degree_type": "B.A.",
                    "degree": "Education",
                    "university_name": "State University",
                    "time": "2016 - 2020",
                    "GPA": "3.90",
                    "transcript": ["EDU 101: Pedagogy (A)"],
                }
            ],
            "projects": [],
            "awards": [{"name": "Teacher of the Year", "explanation": "2023 award"}],
            "publications": [],
            "certifications": ["State Teaching License"],
            "custom_sections": {"enabled": [], "order": []},
        }
    )

    db.resumes.insert_one(
        {
            "_id": resume_id,
            "user_id": user_id,
            "profile_id": PydanticObjectId(),
            "portfolio_id": portfolio_id,
            "content": {
                "personal_information": {
                    "full_name": "Alex Rivera",
                    "email": "a@b.com",
                },
                "skills": [{"category": "Work Skills", "skills": ["Mentoring"]}],
            },
            "custom_sections": [
                {
                    "title": "Volunteering",
                    "content": "Community library tutor",
                    "is_visible": True,
                }
            ],
        }
    )

    migration = DynamicPortfolioSectionsMigration(db)
    migration.upgrade()
    # Second run must be a no-op and preserve the original backup collections
    migration.upgrade()

    assert db[BACKUP_PORTFOLIOS_COLLECTION].count_documents({}) == 1
    assert db[BACKUP_RESUMES_COLLECTION].count_documents({}) == 1

    migrated_portfolio = db.portfolios.find_one({"_id": portfolio_id})
    assert migrated_portfolio is not None
    for legacy_field in PORTFOLIO_LEGACY_FIELDS:
        assert legacy_field not in migrated_portfolio

    titles = [sec["title"] for sec in migrated_portfolio["sections"]]
    assert titles == [
        "Career Summary",
        "Skills",
        "Work Experience",
        "Education",
        "Certifications",
        "Awards",
    ]

    # Validate migrated portfolio loads cleanly with the new Pydantic/Beanie model
    model = Portfolio.model_validate(migrated_portfolio)
    assert len(model.sections) == 6
    assert model.sections[1].layout == "grouped_tags"
    assert model.sections[1].groups[0].label == "Computer"
    assert model.sections[3].entries[0].meta == "GPA: 3.90"
    assert model.sections[3].entries[0].bullets == ["EDU 101: Pedagogy (A)"]

    migrated_resume = db.resumes.find_one({"_id": resume_id})
    assert migrated_resume is not None
    assert "custom_sections" not in migrated_resume
    assert (
        migrated_resume["content"]["personal_information"]["full_name"] == "Alex Rivera"
    )
    assert [s["title"] for s in migrated_resume["content"]["sections"]] == [
        "Skills",
        "Volunteering",
    ]

    # Downgrade restores original documents from backup collections
    migration.downgrade()
    restored = db.portfolios.find_one({"_id": portfolio_id})
    assert restored is not None
    assert "work_experience" in restored
    assert "sections" not in restored
