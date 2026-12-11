"""Service for public portfolio content retrieval."""

from datetime import UTC, datetime

from beanie import PydanticObjectId

from config.settings import settings
from core.exceptions.base import NotFoundException, UnauthorizedException
from core.models.portfolio import Portfolio
from core.models.portfolio_site_token import PortfolioSiteToken
from core.models.portfolio_website import PortfolioWebsite
from core.models.profile import Profile
from core.schemas.public_portfolio import (
    PublicPersonalInfo,
    PublicPortfolioContent,
)
from core.utils.tokens import hash_token


class PublicPortfolioService:
    """Resolve site tokens and build sanitized portfolio payloads."""

    async def get_content_by_token(self, raw_token: str) -> PublicPortfolioContent:
        """Validate token and return public portfolio content."""
        if not raw_token or not raw_token.strip():
            raise UnauthorizedException(message="Missing portfolio site token")

        token_record = await PortfolioSiteToken.find_one(
            {"token_hash": hash_token(raw_token.strip()), "is_active": True}
        )
        if not token_record:
            raise UnauthorizedException(
                message="Invalid or revoked portfolio site token"
            )

        if "portfolio:read" not in token_record.scopes:
            raise UnauthorizedException(message="Token lacks portfolio:read scope")
        website = await PortfolioWebsite.find_one(
            PortfolioWebsite.user_id == token_record.user_id
        )
        if website and website.moderation_status.value != "active":
            raise UnauthorizedException(message="Portfolio publication is unavailable")

        portfolio = await self._resolve_portfolio(
            token_record.user_id, token_record.portfolio_id
        )
        if not portfolio:
            raise NotFoundException(message="Portfolio not found for this token")

        profile = await Profile.find_one(Profile.user_id == token_record.user_id)
        token_record.last_used_at = datetime.now(UTC)
        token_record.updated_at = datetime.now(UTC)
        await token_record.save()

        return self._build_content(portfolio, profile)

    async def _resolve_portfolio(
        self,
        user_id: PydanticObjectId,
        portfolio_id: PydanticObjectId | None,
    ) -> Portfolio | None:
        if portfolio_id:
            portfolio = await Portfolio.get(portfolio_id)
            if portfolio and portfolio.user_id == user_id:
                return portfolio
        return await Portfolio.find_one(Portfolio.user_id == user_id)

    def _build_profile_picture_url(self, profile: Profile | None) -> str | None:
        if not profile or not profile.profile_picture_key:
            return None
        if settings.storage.cloudfront_domain:
            return f"https://{settings.storage.cloudfront_domain}/{profile.profile_picture_key}"
        return profile.profile_picture_key

    def _build_content(
        self,
        portfolio: Portfolio,
        profile: Profile | None,
    ) -> PublicPortfolioContent:
        personal_info = profile.personal_information if profile else None

        return PublicPortfolioContent(
            personal=PublicPersonalInfo(
                full_name=personal_info.full_name if personal_info else None,
                email=str(personal_info.email) if personal_info else None,
                phone=personal_info.phone if personal_info else None,
                linkedin=personal_info.linkedin if personal_info else None,
                github=personal_info.github if personal_info else None,
                website=personal_info.website if personal_info else None,
                profile_picture_url=self._build_profile_picture_url(profile),
            ),
            life_story=profile.life_story if profile else None,
            sections=[section for section in portfolio.sections if section.enabled],
        )
