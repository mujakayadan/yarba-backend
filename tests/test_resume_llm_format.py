"""Tests for resume LLM output schema and serialization."""

import pytest
from beanie import PydanticObjectId
from pydantic import ValidationError

from core.schemas.resume_schemas import MatchAnalysis, ResumeOutputSchema
from core.utils.json_helper import convert_to_serializable


def test_resume_output_schema_validates_minimal_payload():
    payload = {
        "personal_information": {
            "full_name": "Test User",
            "email": "test@example.com",
        },
        "sections": [
            {
                "title": "Career Summary",
                "layout": "summary",
                "text": "Five years of backend development.",
            },
            {
                "title": "Skills",
                "layout": "grouped_tags",
                "groups": [{"label": "Languages", "tags": ["Python", "Go"]}],
            },
            {
                "title": "Work Experience",
                "layout": "timeline",
                "entries": [
                    {
                        "title": "Engineer",
                        "subtitle": "Acme",
                        "location": "Remote",
                        "period": "2020 - Present",
                        "bullets": ["Built APIs"],
                    }
                ],
            },
        ],
    }

    model = ResumeOutputSchema.model_validate(payload)
    assert model.personal_information.full_name == "Test User"
    assert model.sections[1].groups[0].tags == ["Python", "Go"]
    assert model.match_analysis is None


def test_match_analysis_validation_and_bounds():
    analysis = MatchAnalysis(
        score=82,
        matched_keywords=["Python", "FastAPI"],
        missing_skills=["Kubernetes"],
        tailoring_notes=["Highlighted API work"],
    )
    assert analysis.score == 82
    assert analysis.missing_skills == ["Kubernetes"]

    with pytest.raises(ValidationError):
        MatchAnalysis(score=-1)
    with pytest.raises(ValidationError):
        MatchAnalysis(score=101)


def test_convert_to_serializable_handles_object_ids():
    user_id = PydanticObjectId()
    assert convert_to_serializable(user_id) == str(user_id)

    profile_payload = {
        "user_id": user_id,
        "personal_information": {
            "full_name": "Test User",
            "email": "test@example.com",
        },
    }
    serialized_profile = convert_to_serializable(profile_payload)
    assert serialized_profile["user_id"] == str(user_id)
    assert serialized_profile["personal_information"]["email"] == "test@example.com"
