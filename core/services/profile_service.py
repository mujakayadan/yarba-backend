"""Profile service for user profile management."""

from datetime import UTC, datetime
from typing import Any

from beanie import PydanticObjectId
from pydantic import EmailStr

from config.logging_config import get_logger
from config.settings import settings

from ..exceptions.base import NotFoundException
from ..models.profile import (
    PersonalInformation,
    Profile,
    PromptPreferences,
    SystemPreferences,
)
from ..models.user import User
from ..utils.object_id import ObjectIdLike, coerce_object_id, require_object_id
from ..utils.storage import get_storage_provider

logger = get_logger(__name__)


class ProfileService:
    """Service for user profile operations."""

    def __init__(self) -> None:
        self.logger = get_logger(self.__class__.__name__)

    async def get_profile_by_user_id(self, user_id: ObjectIdLike) -> Profile:
        """Get a user's profile by user ID."""
        uid = coerce_object_id(user_id)
        profile = await Profile.find_one(Profile.user_id == uid)
        if profile:
            return profile
        user = await User.get(uid)
        if not user:
            raise NotFoundException(f"User not found: {user_id}")
        raise NotFoundException(f"Profile not found for user: {user_id}")

    async def get_profile_by_id(self, profile_id: ObjectIdLike) -> Profile:
        """Get a profile by its ID."""
        profile = await Profile.get(coerce_object_id(profile_id))
        if not profile:
            raise NotFoundException(f"Profile not found with ID: {profile_id}")
        return profile

    async def create_profile(self, profile: Profile) -> Profile:
        """Create a new profile if one does not already exist."""
        user_id = require_object_id(profile.user_id)
        user = await User.get(user_id)
        if not user:
            raise NotFoundException(f"User not found: {user_id}")

        existing = await Profile.find_one(Profile.user_id == user_id)
        if existing:
            return existing

        if not profile.personal_information:
            raise ValueError("Profile must have personal_information")

        await profile.create()
        self.logger.info("Created new profile for user: %s", user_id)
        return profile

    async def create_for_user(
        self, user: User, email: EmailStr, full_name: str | None = None
    ) -> Profile:
        """Create a profile with default preferences for a user."""
        user_id = require_object_id(user.id)
        existing = await Profile.find_one(Profile.user_id == user_id)
        if existing:
            return existing

        prefs = settings.preferences
        prompt_preferences = PromptPreferences(
            project={
                "max_projects": prefs.project_max_projects,
                "bullet_points_per_project": prefs.project_bullet_points_per_project,
            },
            work_experience={
                "max_jobs": prefs.work_experience_max_jobs,
                "bullet_points_per_job": prefs.work_experience_bullet_points_per_job,
            },
            skills={
                "max_categories": prefs.skills_max_categories,
                "min_per_category": prefs.skills_min_per_category,
                "max_per_category": prefs.skills_max_per_category,
            },
            career_summary={
                "min_words": prefs.career_summary_min_words,
                "max_words": prefs.career_summary_max_words,
            },
            education={
                "max_entries": prefs.education_max_entries,
                "max_courses": prefs.education_max_courses,
            },
            awards={"max_awards": prefs.awards_max_awards},
            publications={"max_publications": prefs.publications_max_publications},
            cover_letter={
                "paragraphs": prefs.cover_letter_paragraphs,
                "target_age": prefs.cover_letter_target_age,
            },
        )
        system_preferences = SystemPreferences(
            templates=dict(prefs.default_latex_templates)
        )
        now = datetime.now(UTC)
        profile = Profile(
            user_id=user_id,
            personal_information=PersonalInformation(full_name=full_name, email=email),
            prompt_preferences=prompt_preferences,
            system_preferences=system_preferences,
            created_at=now,
            updated_at=now,
        )
        await profile.create()
        return profile

    async def update_profile(self, profile: Profile) -> Profile:
        """Persist updates to an existing profile."""
        profile_id = require_object_id(profile.id)
        existing = await Profile.get(profile_id)
        if not existing:
            raise NotFoundException(f"Profile not found with ID: {profile_id}")
        profile.updated_at = datetime.now(UTC)
        await profile.save()
        return profile

    async def update_personal_information(
        self, profile_id: PydanticObjectId, personal_information: dict[str, Any]
    ) -> dict[str, Any]:
        """Update personal information fields for a profile."""
        profile = await Profile.get(profile_id)
        if not profile:
            raise NotFoundException(f"Profile not found with ID: {profile_id}")
        if "full_name" in personal_information and "email" in personal_information:
            try:
                PersonalInformation(**personal_information)
            except Exception as e:
                raise ValueError(f"Invalid personal information: {e}") from e
        for key, value in personal_information.items():
            if hasattr(profile.personal_information, key):
                setattr(profile.personal_information, key, value)
        profile.updated_at = datetime.now(UTC)
        await profile.save()
        return profile.personal_information.model_dump()

    async def get_personal_information(
        self, user_id: PydanticObjectId
    ) -> dict[str, Any]:
        profile = await self.get_profile_by_user_id(user_id)
        return profile.personal_information.model_dump()

    async def get_prompt_preferences(
        self, user_id: PydanticObjectId
    ) -> PromptPreferences | None:
        profile = await self.get_profile_by_user_id(user_id)
        return profile.prompt_preferences

    async def get_system_preferences(
        self, user_id: PydanticObjectId
    ) -> SystemPreferences | None:
        profile = await self.get_profile_by_user_id(user_id)
        return profile.system_preferences

    async def update_prompt_preferences(
        self, user_id: PydanticObjectId, update_data: dict[str, Any]
    ) -> PromptPreferences | None:
        profile = await self.get_profile_by_user_id(user_id)
        for section_name, section_prefs in update_data.items():
            if hasattr(profile.prompt_preferences, section_name):
                current = getattr(profile.prompt_preferences, section_name, {})
                if isinstance(current, dict) and isinstance(section_prefs, dict):
                    current.update(section_prefs)
                    setattr(profile.prompt_preferences, section_name, current)
                else:
                    setattr(profile.prompt_preferences, section_name, section_prefs)
        profile.updated_at = datetime.now(UTC)
        await profile.save()
        return profile.prompt_preferences

    async def update_system_preferences(
        self, user_id: PydanticObjectId, update_data: dict[str, Any]
    ) -> SystemPreferences | None:
        profile = await self.get_profile_by_user_id(user_id)
        for section_name, section_prefs in update_data.items():
            if hasattr(profile.system_preferences, section_name):
                current = getattr(profile.system_preferences, section_name, {})
                if isinstance(current, dict) and isinstance(section_prefs, dict):
                    merged = {**current, **section_prefs}
                    if section_name == "features":
                        if "theme_mode" in section_prefs:
                            merged["dark_mode"] = section_prefs["theme_mode"] == "dark"
                        elif "dark_mode" in section_prefs:
                            merged["theme_mode"] = (
                                "dark"
                                if section_prefs["dark_mode"]
                                else current.get("theme_mode", "default")
                            )
                    setattr(profile.system_preferences, section_name, merged)
                else:
                    setattr(profile.system_preferences, section_name, section_prefs)
        profile.updated_at = datetime.now(UTC)
        await profile.save()
        return profile.system_preferences

    async def get_api_keys(self, user_id: PydanticObjectId) -> dict[str, str]:
        profile = await self.get_profile_by_user_id(user_id)
        return profile.api_keys if hasattr(profile, "api_keys") else {}

    async def get_signature_key(self, user_id: PydanticObjectId) -> str | None:
        profile = await self.get_profile_by_user_id(user_id)
        return profile.signature_key

    async def get_signature_url(self, user_id: PydanticObjectId) -> str | None:
        profile = await self.get_profile_by_user_id(user_id)
        if not profile.signature_key:
            return None
        return get_storage_provider().get_url(profile.signature_key)

    async def get_profile_picture_url(self, user_id: PydanticObjectId) -> str | None:
        profile = await self.get_profile_by_user_id(user_id)
        if not profile.profile_picture_key:
            return None
        return get_storage_provider().get_url(profile.profile_picture_key)
