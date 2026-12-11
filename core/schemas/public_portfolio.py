"""Core domain schemas for public portfolio content."""

from pydantic import BaseModel, ConfigDict, Field

from core.models.portfolio import PortfolioSection


class PublicPersonalInfo(BaseModel):
    full_name: str | None = None
    email: str | None = None
    phone: str | None = None
    linkedin: str | None = None
    github: str | None = None
    website: str | None = None
    profile_picture_url: str | None = None


class PublicPortfolioContent(BaseModel):
    """Sanitized dynamic-section portfolio payload for public site consumption."""

    model_config = ConfigDict(from_attributes=True)

    personal: PublicPersonalInfo
    life_story: str | None = None
    sections: list[PortfolioSection] = Field(default_factory=list)
