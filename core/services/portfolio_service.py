"""Portfolio service for user portfolio management."""

from datetime import UTC, datetime
from typing import Any

from beanie import PydanticObjectId

from config.logging_config import get_logger

from ..exceptions.base import NotFoundException
from ..models.portfolio import (
    Award,
    CareerSummary,
    Education,
    Portfolio,
    Project,
    Publication,
    Skill,
    WorkExperience,
)
from ..models.user import User

logger = get_logger(__name__)


class PortfolioService:
    """Service for portfolio operations."""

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

    async def create_portfolio(self, user_id: PydanticObjectId) -> Portfolio:
        """Create a new portfolio for a user or return existing one."""
        user = await User.get(user_id)
        if not user:
            raise NotFoundException("User not found")
        existing = await Portfolio.find_one(Portfolio.user_id == user_id)
        if existing:
            return existing
        portfolio = Portfolio(
            user_id=user_id,
            career_summary=CareerSummary(job_title="", default_summary=""),
        )
        await portfolio.insert()
        self.logger.info(f"Portfolio created for user: {user_id}")
        return portfolio

    async def update_portfolio(
        self, user_id: PydanticObjectId, update_data: dict[str, Any]
    ) -> Portfolio:
        """Update a user's portfolio."""
        portfolio = await self.get_portfolio_by_user_id(user_id)
        for key, value in update_data.items():
            if hasattr(portfolio, key) and key not in {"id", "user", "items"}:
                setattr(portfolio, key, value)
        portfolio.updated_at = datetime.now(UTC)
        await portfolio.save()
        return portfolio

    async def _update_section(
        self, user_id: PydanticObjectId, field: str, value: Any
    ) -> Portfolio:
        portfolio = await self.get_portfolio_by_user_id(user_id)
        setattr(portfolio, field, value)
        portfolio.updated_at = datetime.now(UTC)
        await portfolio.save()
        return portfolio

    async def update_skills(
        self, user_id: PydanticObjectId, skills: list[Skill]
    ) -> Portfolio:
        return await self._update_section(user_id, "skills", skills)

    async def update_work_experience(
        self, user_id: PydanticObjectId, work_experience: list[WorkExperience]
    ) -> Portfolio:
        return await self._update_section(user_id, "work_experience", work_experience)

    async def update_education(
        self, user_id: PydanticObjectId, education: list[Education]
    ) -> Portfolio:
        return await self._update_section(user_id, "education", education)

    async def update_projects(
        self, user_id: PydanticObjectId, projects: list[Project]
    ) -> Portfolio:
        return await self._update_section(user_id, "projects", projects)

    async def update_awards(
        self, user_id: PydanticObjectId, awards: list[Award]
    ) -> Portfolio:
        return await self._update_section(user_id, "awards", awards)

    async def update_publications(
        self, user_id: PydanticObjectId, publications: list[Publication]
    ) -> Portfolio:
        return await self._update_section(user_id, "publications", publications)

    async def update_career_summary(
        self, user_id: PydanticObjectId, career_summary: CareerSummary
    ) -> Portfolio:
        return await self._update_section(user_id, "career_summary", career_summary)

    async def get_career_summary(
        self, user_id: PydanticObjectId
    ) -> CareerSummary | None:
        portfolio = await Portfolio.find_one(Portfolio.user_id == user_id)
        return portfolio.career_summary if portfolio else None

    async def get_skills(self, user_id: PydanticObjectId) -> list[Skill]:
        portfolio = await Portfolio.find_one(Portfolio.user_id == user_id)
        return portfolio.skills if portfolio else []

    async def get_work_experience(
        self, user_id: PydanticObjectId
    ) -> list[WorkExperience]:
        portfolio = await Portfolio.find_one(Portfolio.user_id == user_id)
        return portfolio.work_experience if portfolio else []

    async def get_education(self, user_id: PydanticObjectId) -> list[Education]:
        portfolio = await Portfolio.find_one(Portfolio.user_id == user_id)
        return portfolio.education if portfolio else []

    async def get_projects(self, user_id: PydanticObjectId) -> list[Project]:
        portfolio = await Portfolio.find_one(Portfolio.user_id == user_id)
        return portfolio.projects if portfolio else []

    async def get_publications(self, user_id: PydanticObjectId) -> list[Publication]:
        portfolio = await Portfolio.find_one(Portfolio.user_id == user_id)
        return portfolio.publications if portfolio else []

    async def get_awards(self, user_id: PydanticObjectId) -> list[Award]:
        portfolio = await Portfolio.find_one(Portfolio.user_id == user_id)
        return portfolio.awards if portfolio else []
