"""Tests for core services."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from beanie import PydanticObjectId

from core.exceptions.base import NotFoundException
from core.models.cover_letter import CoverLetter
from core.models.resume import Resume
from core.services.cover_letter_generation_service import CoverLetterGenerationService
from core.services.latex_service import LatexService
from core.services.resume_generation_service import ResumeGenerationService
from core.services.resume_service import ResumeService
from tests.factories import make_resume, make_user


class TestResumeService:
    @pytest.mark.asyncio
    async def test_create_resume_success(self, beanie_db):
        user = make_user()
        await user.insert()
        profile_id = PydanticObjectId()
        portfolio_id = PydanticObjectId()

        service = ResumeService()
        result = await service.create_resume(
            user_id=user.id,
            profile_id=profile_id,
            portfolio_id=portfolio_id,
            job_description="Python role",
        )

        assert result.user_id == user.id
        assert await Resume.get(result.id) is not None

    @pytest.mark.asyncio
    async def test_create_resume_user_not_found(self, beanie_db):
        service = ResumeService()

        with pytest.raises(NotFoundException, match="User not found"):
            await service.create_resume(
                user_id=PydanticObjectId(),
                job_description="Role",
            )

    @pytest.mark.asyncio
    async def test_get_resume_by_id_success(self, monkeypatch):
        user_id = PydanticObjectId()
        resume = make_resume(
            user_id=user_id,
            profile_id=PydanticObjectId(),
            portfolio_id=PydanticObjectId(),
        )
        monkeypatch.setattr(Resume, "get", AsyncMock(return_value=resume))

        service = ResumeService()
        result = await service.get_resume_by_id(resume_id=resume.id, user_id=user_id)

        assert result == resume

    @pytest.mark.asyncio
    async def test_get_resume_by_id_wrong_user(self, monkeypatch):
        resume = make_resume(
            user_id=PydanticObjectId(),
            profile_id=PydanticObjectId(),
            portfolio_id=PydanticObjectId(),
        )
        monkeypatch.setattr(Resume, "get", AsyncMock(return_value=resume))

        service = ResumeService()

        with pytest.raises(NotFoundException, match="Resume not found"):
            await service.get_resume_by_id(
                resume_id=resume.id,
                user_id=PydanticObjectId(),
            )


class TestLatexService:
    def test_sanitize_for_path(self):
        service = LatexService(portfolio_service=MagicMock())
        assert (
            service._sanitize_for_path("Acme Corp!", default_name="unknown")
            == "acme_corp"
        )


class TestResumeGenerationService:
    @pytest.fixture
    def generation_service(self):
        return ResumeGenerationService(
            prompt_service=AsyncMock(),
            profile_service=AsyncMock(),
            portfolio_service=AsyncMock(),
            llm_service=AsyncMock(),
            latex_service=AsyncMock(),
            job_service=AsyncMock(),
        )

    @pytest.mark.asyncio
    async def test_generate_proper_title(self):
        from core.utils.resume_title import generate_resume_title

        title = generate_resume_title("Acme", "Engineer")
        assert "Acme" in title
        assert "Engineer" in title


class TestCoverLetterGenerationService:
    @pytest.fixture
    def generation_service(self):
        return CoverLetterGenerationService(
            llm_service=AsyncMock(),
            prompt_service=AsyncMock(),
            latex_service=AsyncMock(),
        )

    @pytest.mark.asyncio
    async def test_get_cover_letter_data_missing_cover_letter(
        self, generation_service, monkeypatch
    ):
        monkeypatch.setattr(CoverLetter, "get", AsyncMock(return_value=None))
        with pytest.raises(ValueError, match="Cover letter with ID"):
            await generation_service.get_cover_letter_data(PydanticObjectId())
