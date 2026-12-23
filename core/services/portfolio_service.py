"""Portfolio service for user portfolio management."""

from datetime import UTC, datetime
from typing import Any

from beanie import PydanticObjectId

from config.logging_config import get_logger

from ..exceptions.base import NotFoundException
from ..models.portfolio import Portfolio, PortfolioSection, normalize_sections
from ..models.user import User
from ..schemas.portfolio_patch import SectionPatch, apply_section_patches

logger = get_logger(__name__)


class PortfolioService:
    """Service for dynamic section-based portfolio operations."""

    def __init__(self) -> None:
        self.logger = get_logger(self.__class__.__name__)

    async def get_portfolio_by_user_id(self, user_id: PydanticObjectId) -> Portfolio:
        """Get a user's portfolio."""
        portfolio = await Portfolio.find_one(Portfolio.user_id == user_id)
        if not portfolio:
            self.logger.warning(f"Portfolio not found for user: {user_id}")
            raise NotFoundException("Portfolio not found")
        return portfolio

    async def get_portfolio_by_id(self, portfolio_id: PydanticObjectId) -> Portfolio:
        """Get a portfolio by its ID."""
        try:
            portfolio = await Portfolio.get(portfolio_id)
        except Exception as e:
            self.logger.error(f"Error retrieving portfolio with ID {portfolio_id}: {e}")
            raise NotFoundException(f"Could not retrieve portfolio: {str(e)}") from e
        if not portfolio:
            raise NotFoundException(f"Portfolio not found with ID: {portfolio_id}")
        return portfolio

    async def create_portfolio(
        self,
        user_id: PydanticObjectId,
        sections: list[PortfolioSection] | None = None,
    ) -> Portfolio:
        """Create a new portfolio for a user or return existing one."""
        user = await User.get(user_id)
        if not user:
            raise NotFoundException("User not found")
        existing = await Portfolio.find_one(Portfolio.user_id == user_id)
        if existing:
            return existing
        portfolio = Portfolio(
            user_id=user_id,
            sections=normalize_sections(sections or []),
        )
        await portfolio.insert()
        self.logger.info(f"Portfolio created for user: {user_id}")
        return portfolio

    async def update_portfolio(
        self, user_id: PydanticObjectId, update_data: dict[str, Any]
    ) -> Portfolio:
        """Update a user's portfolio."""
        portfolio = await self.get_portfolio_by_user_id(user_id)
        if "sections" in update_data and isinstance(update_data["sections"], list):
            parsed = [
                item
                if isinstance(item, PortfolioSection)
                else PortfolioSection.model_validate(item)
                for item in update_data["sections"]
            ]
            portfolio.sections = normalize_sections(parsed)
        portfolio.updated_at = datetime.now(UTC)
        await portfolio.save()
        return portfolio

    async def update_sections(
        self, user_id: PydanticObjectId, sections: list[PortfolioSection]
    ) -> Portfolio:
        """Replace and reorder the sections on a user's portfolio."""
        portfolio = await self.get_portfolio_by_user_id(user_id)
        portfolio.sections = normalize_sections(sections)
        portfolio.updated_at = datetime.now(UTC)
        await portfolio.save()
        return portfolio

    async def patch_sections(
        self, user_id: PydanticObjectId, patches: list[SectionPatch]
    ) -> Portfolio:
        """Apply partial section patches without clobbering untouched sections."""
        portfolio = await self.get_portfolio_by_user_id(user_id)
        portfolio.sections = apply_section_patches(portfolio.sections, patches)
        portfolio.updated_at = datetime.now(UTC)
        await portfolio.save()
        return portfolio
