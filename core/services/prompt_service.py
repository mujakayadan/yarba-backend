"""Lean prompt formatting service directly backed by prompt templates."""

from typing import Any, cast

from config.settings import settings
from core.database.record import RecordId
from core.exceptions.base import NotFoundException
from core.models.profile import Profile
from prompts import (
    COVER_LETTER_PROMPT,
    FOLDER_NAME_PROMPT,
    RESUME_PROMPT,
    SYSTEM_PROMPT,
)

_PROMPTS = {
    "cover_letter": COVER_LETTER_PROMPT,
    "folder_name": FOLDER_NAME_PROMPT,
    "resume": RESUME_PROMPT,
    "system": SYSTEM_PROMPT,
}


class PromptService:
    """Format built-in prompt templates with user profile preferences."""

    def __init__(self, user_id: RecordId | None = None):
        self.user_id = user_id
        self._profile: Profile | None = None

    def set_user_id(self, user_id: RecordId | None) -> None:
        self.user_id = user_id
        self._profile = None

    async def _get_prompt_variables(self) -> dict[str, Any]:
        if self._profile is None and self.user_id:
            self._profile = await Profile.find_one(
                Profile.table.c.user_id == self.user_id
            )

        if self._profile and self._profile.prompt_preferences:
            return {
                "preferences": self._profile.prompt_preferences.model_dump(),
                "life_story": self._profile.life_story
                or "No personal story available.",
            }
        return {
            "preferences": settings.preferences.get_prompt_variables(),
            "life_story": "No personal story available.",
        }

    def _template(self, prompt_name: str) -> Any:
        tpl = _PROMPTS.get(prompt_name.lower())
        if not tpl:
            raise NotFoundException(f"Prompt not found: {prompt_name}")
        return tpl

    async def format_prompt(self, prompt_name: str, variables: dict[str, Any]) -> str:
        return cast(str, self._template(prompt_name).format(**variables))

    async def get_prompt(self, prompt_name: str) -> str:
        return cast(
            str,
            self._template(prompt_name).format(**(await self._get_prompt_variables())),
        )

    async def get_system_prompt(self) -> str:
        return await self.get_prompt("system")

    async def get_cover_letter_prompt(self) -> str:
        return await self.get_prompt("cover_letter")
