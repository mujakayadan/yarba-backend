"""Tests for the cover letter service."""

import pytest
from beanie import PydanticObjectId

from api.schemas.cover_letter import CoverLetterFilter
from core.exceptions.base import NotFoundException
from core.models.cover_letter import CoverLetter
from core.models.resume import Resume
from core.services.cover_letter_service import CoverLetterService


@pytest.fixture
def cover_letter_service():
    return CoverLetterService()


class TestCoverLetterService:
    async def test_create_cover_letter(
        self,
        cover_letter_service,
        test_user,
        test_profile,
        test_portfolio,
        test_resume,
    ):
        result = await cover_letter_service.create_cover_letter(
            user_id=test_user.id,
            profile_id=test_profile.id,
            portfolio_id=test_portfolio.id,
            resume_id=test_resume.id,
            template_id="default",
        )

        assert result.user_id == test_user.id
        assert result.resume_id == test_resume.id
        refreshed_resume = await Resume.get(test_resume.id)
        assert refreshed_resume is not None
        assert result.id in refreshed_resume.cover_letter_ids

    async def test_get_cover_letter_by_id(
        self, cover_letter_service, test_user, test_cover_letter
    ):
        result = await cover_letter_service.get_cover_letter_by_id(
            cover_letter_id=test_cover_letter.id,
            user_id=test_user.id,
        )
        assert result.id == test_cover_letter.id

    async def test_get_cover_letter_by_id_not_found(
        self, cover_letter_service, beanie_db
    ):
        with pytest.raises(NotFoundException, match="Cover letter not found"):
            await cover_letter_service.get_cover_letter_by_id(
                cover_letter_id=PydanticObjectId(),
                user_id=PydanticObjectId(),
            )

    async def test_get_cover_letter_by_id_wrong_user(
        self, cover_letter_service, test_cover_letter
    ):
        with pytest.raises(NotFoundException, match="Cover letter not found"):
            await cover_letter_service.get_cover_letter_by_id(
                cover_letter_id=test_cover_letter.id,
                user_id=PydanticObjectId(),
            )

    async def test_filter_cover_letters(
        self, cover_letter_service, test_user, test_cover_letter
    ):
        filter_params = CoverLetterFilter(template_id="default")
        result = await cover_letter_service.filter_cover_letters(
            user_id=test_user.id,
            filter_params=filter_params,
        )
        assert [c.id for c in result] == [test_cover_letter.id]

    async def test_update_cover_letter(
        self, cover_letter_service, test_user, test_cover_letter
    ):
        result = await cover_letter_service.update_cover_letter(
            cover_letter_id=test_cover_letter.id,
            user_id=test_user.id,
            content="Updated body",
        )
        assert result.content == "Updated body"

    async def test_delete_cover_letter(
        self, cover_letter_service, test_user, test_cover_letter, test_resume
    ):
        test_resume.cover_letter_ids = [test_cover_letter.id]
        await test_resume.save()

        result = await cover_letter_service.delete_cover_letter(
            cover_letter_id=test_cover_letter.id,
            user_id=test_user.id,
        )
        assert result is True
        assert await CoverLetter.get(test_cover_letter.id) is None
        refreshed_resume = await Resume.get(test_resume.id)
        assert refreshed_resume is not None
        assert test_cover_letter.id not in refreshed_resume.cover_letter_ids
