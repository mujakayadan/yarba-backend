from datetime import datetime
from typing import Any, Literal

from beanie import PydanticObjectId
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from core.schemas.application_preferences import ApplicationPreferences

AppearanceMode = Literal["default", "light", "dark"]
SelectionMode = Literal["dynamic", "manual"]


class FeaturePreferencesUpdate(BaseModel):
    """Partial update for system feature preferences."""

    check_clearance: bool | None = None
    auto_save: bool | None = None
    dark_mode: bool | None = None
    theme_mode: AppearanceMode | None = None


class LLMUsageResponse(BaseModel):
    """Response model for LLM usage."""

    total_tokens: int = 0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cost: float = 0.0
    usage_by_model: dict[str, dict[str, float]] = Field(default_factory=dict)
    usage_by_operation: dict[str, dict[str, float]] = Field(default_factory=dict)
    monthly_quota: int | None = None
    monthly_cost_limit: float | None = None
    current_month_tokens: int = 0
    current_month_cost: float = 0.0
    last_used: datetime | None = None
    monthly_history: dict[str, dict[str, float]] = Field(default_factory=dict)


class PersonalInfoCreate(BaseModel):
    """Schema for creating personal information."""

    full_name: str
    email: EmailStr
    phone: str | None = None
    address: str | None = None
    linkedin: str | None = None
    github: str | None = None
    website: str | None = None
    calendly_url: str | None = None


class PersonalInfoUpdate(BaseModel):
    """Schema for updating personal information. All fields optional."""

    full_name: str | None = None
    email: EmailStr | None = None
    phone: str | None = None
    address: str | None = None
    linkedin: str | None = None
    github: str | None = None
    website: str | None = None
    calendly_url: str | None = None


class PromptPreferencesUpdate(BaseModel):
    """Schema for updating prompt preferences. All fields are optional."""

    selection_mode: SelectionMode | None = None
    project: dict[str, Any] | None = None
    work_experience: dict[str, Any] | None = None
    skills: dict[str, Any] | None = None
    career_summary: dict[str, Any] | None = None
    education: dict[str, Any] | None = None
    cover_letter: dict[str, Any] | None = None
    awards: dict[str, Any] | None = None
    publications: dict[str, Any] | None = None


class SystemPreferencesUpdate(BaseModel):
    """Schema for updating system preferences. All fields are optional."""

    features: FeaturePreferencesUpdate | None = None
    notifications: dict[str, Any] | None = None
    privacy: dict[str, Any] | None = None
    llm: dict[str, Any] | None = None
    templates: dict[str, str] | None = None


class ProfileCreate(BaseModel):
    """Schema for creating a profile. Requires only personal info."""

    personal_information: PersonalInfoCreate
    preferences: dict | None = None


class ProfileUpdate(BaseModel):
    """Schema for updating a profile (currently only supports personal info update via this specific schema)."""

    personal_information: PersonalInfoUpdate | None = None


class ProfilePatch(BaseModel):
    """Schema for patching specific top-level profile fields."""

    life_story: str | None = None
    api_keys: dict | None = None


class LifeStoryPatch(BaseModel):
    """Schema for patching just the life story field."""

    life_story: str = Field(..., description="User's life story content")


class ProfileResponse(BaseModel):
    """Response schema for a Profile (strips encrypted secrets and API keys)."""

    id: PydanticObjectId
    user_id: PydanticObjectId
    personal_information: PersonalInfoUpdate
    signature_key: str | None = None
    life_story: str | None = None
    profile_picture_key: str | None = None
    prompt_preferences: dict[str, Any] | None = None
    system_preferences: dict[str, Any] | None = None
    application_preferences: ApplicationPreferences | None = None
    llm_usage: LLMUsageResponse | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

    @field_validator("prompt_preferences", "system_preferences", mode="before")
    @classmethod
    def _coerce_prefs_dict(cls, value: Any) -> Any:
        return value.model_dump() if isinstance(value, BaseModel) else value


class SignatureResponse(BaseModel):
    """Response model for signature storage key and URL."""

    signature_key: str | None = None
    signature_url: str | None = None
