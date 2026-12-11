"""Tests for resume generation service."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from beanie import PydanticObjectId

from core.models.profile import Profile
from core.models.resume import Resume
from core.services.resume_generation_service import ResumeGenerationService
from tests.factories import make_portfolio, make_profile, make_resume


@pytest.fixture
def generation_service():
    return ResumeGenerationService(
        prompt_service=AsyncMock(),
        profile_service=AsyncMock(),
        portfolio_service=AsyncMock(),
        llm_service=AsyncMock(),
        latex_service=AsyncMock(),
        job_service=AsyncMock(),
    )


def test_generation_service_init(generation_service):
    assert generation_service.llm_service is not None


def test_generate_proper_title():
    from core.utils.resume_title import generate_resume_title

    title = generate_resume_title("acme_corp", "backend_engineer")
    assert "Acme Corp" in title
    assert "Backend Engineer" in title


@pytest.mark.asyncio
async def test_get_resume_data_raises_when_resume_missing(
    generation_service, monkeypatch
):
    monkeypatch.setattr(Resume, "get", AsyncMock(return_value=None))
    with pytest.raises(ValueError, match="Resume with ID"):
        await generation_service.get_resume_data(PydanticObjectId())


@pytest.mark.asyncio
async def test_get_resume_data_success(generation_service, monkeypatch):
    user_id = PydanticObjectId()
    profile_id = PydanticObjectId()
    portfolio_id = PydanticObjectId()
    profile = make_profile(user_id=user_id)
    profile.id = profile_id
    portfolio = make_portfolio(user_id=user_id, profile_id=profile_id)
    portfolio.id = portfolio_id
    resume = make_resume(
        user_id=user_id,
        profile_id=profile_id,
        portfolio_id=portfolio_id,
    )

    monkeypatch.setattr(Resume, "get", AsyncMock(return_value=resume))
    monkeypatch.setattr(Profile, "get", AsyncMock(return_value=profile))
    generation_service.portfolio_service.get_portfolio_by_id = AsyncMock(
        return_value=portfolio
    )
    generation_service.job_service.check_job_restrictions = MagicMock(
        return_value=False
    )

    result = await generation_service.get_resume_data(resume.id)
    assert result[0] == resume
    assert result[1] == profile
    assert result[2] == portfolio


def _sample_resume_output(with_match: bool = True):
    from core.schemas.portfolio_llm_schemas import (
        PortfolioSectionLLMSchema,
        TagGroupLLMSchema,
    )
    from core.schemas.resume_schemas import MatchAnalysis, ResumeOutputSchema

    return ResumeOutputSchema(
        personal_information={
            "full_name": "Test User",
            "email": "test@example.com",
        },
        sections=[
            PortfolioSectionLLMSchema(
                title="Career Summary",
                layout="summary",
                text="Experienced in Python and distributed systems.",
            ),
            PortfolioSectionLLMSchema(
                title="Skills",
                layout="grouped_tags",
                groups=[TagGroupLLMSchema(label="Languages", tags=["Python"])],
            ),
        ],
        match_analysis=(
            MatchAnalysis(
                score=88,
                matched_keywords=["Python", "FastAPI"],
                missing_skills=["GraphQL"],
                tailoring_notes=["Emphasized Python APIs"],
            )
            if with_match
            else None
        ),
    )


@pytest.mark.asyncio
async def test_generate_resume_textual_content_persists_match_analysis(
    beanie_db, generation_service
):
    user_id = PydanticObjectId()
    profile = make_profile(user_id=user_id)
    await profile.insert()
    portfolio = make_portfolio(user_id=user_id, profile_id=profile.id)
    await portfolio.insert()
    resume = make_resume(
        user_id=user_id,
        profile_id=profile.id,
        portfolio_id=portfolio.id,
        job_description="Looking for Python and GraphQL engineer.",
    )
    await resume.insert()

    generation_service.portfolio_service.get_portfolio_by_id = AsyncMock(
        return_value=portfolio
    )
    generation_service.job_service.check_job_restrictions = MagicMock(
        return_value=False
    )
    generation_service.llm_service.configure_for_user = AsyncMock(
        return_value={"model": "gpt-4.1", "temperature": 0.1}
    )
    generation_service.llm_service.model = "gpt-4.1"
    generation_service.llm_service.temperature = 0.1
    generation_service.llm_service.max_tokens = 2048
    generation_service.prompt_service.set_user_id = MagicMock()
    generation_service.prompt_service.get_system_prompt = AsyncMock(
        return_value="System prompt"
    )
    generation_service.prompt_service._get_prompt_variables = AsyncMock(
        return_value={"preferences": {}}
    )
    generation_service.prompt_service.format_prompt = AsyncMock(
        return_value="Formatted resume prompt"
    )
    generation_service.llm_service.get_structured_completion = AsyncMock(
        return_value=(_sample_resume_output(with_match=True), None)
    )

    content = await generation_service.generate_resume_textual_content(resume.id)

    generation_service.llm_service.get_structured_completion.assert_awaited_once()
    call_kwargs = (
        generation_service.llm_service.get_structured_completion.await_args.kwargs
    )
    assert call_kwargs["cache_system_prompt"] is True
    assert "match_analysis" not in content

    refreshed = await Resume.get(resume.id)
    assert refreshed is not None
    assert refreshed.match_analysis is not None
    assert refreshed.match_analysis.score == 88
    assert refreshed.match_analysis.matched_keywords == ["Python", "FastAPI"]
    assert refreshed.match_analysis.missing_skills == ["GraphQL"]


@pytest.mark.asyncio
async def test_generate_resume_textual_content_keeps_match_analysis_none_when_omitted(
    beanie_db, generation_service
):
    user_id = PydanticObjectId()
    profile = make_profile(user_id=user_id)
    await profile.insert()
    portfolio = make_portfolio(user_id=user_id, profile_id=profile.id)
    await portfolio.insert()
    resume = make_resume(
        user_id=user_id,
        profile_id=profile.id,
        portfolio_id=portfolio.id,
        job_description="Backend role.",
    )
    await resume.insert()

    generation_service.portfolio_service.get_portfolio_by_id = AsyncMock(
        return_value=portfolio
    )
    generation_service.job_service.check_job_restrictions = MagicMock(
        return_value=False
    )
    generation_service.llm_service.configure_for_user = AsyncMock(return_value={})
    generation_service.llm_service.model = "gpt-4.1"
    generation_service.llm_service.temperature = 0.1
    generation_service.llm_service.max_tokens = 2048
    generation_service.prompt_service.set_user_id = MagicMock()
    generation_service.prompt_service.get_system_prompt = AsyncMock(return_value="Sys")
    generation_service.prompt_service._get_prompt_variables = AsyncMock(return_value={})
    generation_service.prompt_service.format_prompt = AsyncMock(return_value="Prompt")
    generation_service.llm_service.get_structured_completion = AsyncMock(
        return_value=(_sample_resume_output(with_match=False), None)
    )

    await generation_service.generate_resume_textual_content(resume.id)

    refreshed = await Resume.get(resume.id)
    assert refreshed is not None
    assert refreshed.match_analysis is None
