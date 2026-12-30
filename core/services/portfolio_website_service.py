"""Portfolio website service for website generation and deployment."""

import asyncio
import hashlib
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from config.logging_config import get_logger
from config.settings import settings
from core.database.record import RecordId

from ..exceptions.base import (
    ConflictException,
    DeploymentException,
    NotFoundException,
    ValidationException,
)
from ..models.portfolio import Portfolio
from ..models.portfolio_chat_conversation import PortfolioChatConversation
from ..models.portfolio_website import ModerationStatus, PortfolioWebsite, WebsiteConfig
from ..models.profile import Profile
from ..models.user import User
from ..utils.object_id import require_object_id
from .aws_deployment_service import AWSDeploymentService
from .content_policy_service import ContentPolicyService, PolicyDecision
from .website_generator_service import WebsiteGeneratorService


class PortfolioWebsiteService:
    """Service for portfolio website operations."""

    def __init__(
        self,
        aws_deployment_service: AWSDeploymentService,
        website_generator_service: WebsiteGeneratorService,
        content_policy_service: ContentPolicyService | None = None,
    ) -> None:
        self.aws_deployment_service = aws_deployment_service
        self.website_generator_service = website_generator_service
        self.content_policy_service = content_policy_service or ContentPolicyService()
        self.logger = get_logger(self.__class__.__name__)

    async def _is_subdomain_available(self, subdomain: str) -> bool:
        return (
            await PortfolioWebsite.find_one(
                PortfolioWebsite.table.c.subdomain == subdomain
            )
            is None
        )

    async def _suggest_alternative_subdomains(
        self, base_subdomain: str, count: int = 5
    ) -> list[str]:
        suggestions: list[str] = []
        for i in range(1, count + 5):
            candidate = f"{base_subdomain}{i}"
            if await self._is_subdomain_available(candidate):
                suggestions.append(candidate)
                if len(suggestions) >= count:
                    return suggestions[:count]
        variations = [
            f"{base_subdomain}dev",
            f"{base_subdomain}pro",
            f"{base_subdomain}portfolio",
            f"the{base_subdomain}",
            f"{base_subdomain}official",
        ]
        for variation in variations:
            if len(suggestions) >= count:
                break
            if await self._is_subdomain_available(variation):
                suggestions.append(variation)
        return suggestions[:count]

    async def _update_deployment_status(
        self, website_id: RecordId, status: str, **kwargs: Any
    ) -> PortfolioWebsite | None:
        website = await PortfolioWebsite.get(website_id)
        if not website:
            return None
        website.deployment.status = status
        for key, value in kwargs.items():
            if hasattr(website.deployment, key):
                setattr(website.deployment, key, value)
        await website.save()
        return website

    async def create_portfolio_website(
        self,
        user_id: RecordId,
        config: WebsiteConfig | None = None,
        custom_subdomain: str | None = None,
    ) -> PortfolioWebsite:
        """Create a new portfolio website for a user and trigger initial deployment."""
        user = await User.get(user_id)
        if not user:
            raise NotFoundException("User not found")

        if await PortfolioWebsite.find_one(PortfolioWebsite.table.c.user_id == user_id):
            raise ConflictException("User already has a portfolio website")

        portfolio = await Portfolio.find_one(Portfolio.table.c.user_id == user_id)
        if not portfolio:
            portfolio = Portfolio(user_id=user_id, sections=[])
            await portfolio.insert()

        profile = await Profile.find_one(Profile.table.c.user_id == user_id)

        if custom_subdomain:
            subdomain = custom_subdomain.lower().strip()
            if not await self._is_subdomain_available(subdomain):
                raise ConflictException(f"Subdomain '{subdomain}' is already taken")
        else:
            subdomain = await self._generate_subdomain(user, profile)

        website_config = (
            WebsiteConfig(**config.model_dump())
            if config and hasattr(config, "model_dump")
            else (config or WebsiteConfig())
        )

        website = PortfolioWebsite(
            user_id=user_id,
            portfolio_id=require_object_id(portfolio.id),
            subdomain=subdomain,
            config=website_config,
        )
        await website.insert()

        if not await self._allow_publication(website, portfolio, profile):
            return website

        asyncio.create_task(self._deploy_website_async(require_object_id(website.id)))
        return website

    async def get_portfolio_website(self, user_id: RecordId) -> PortfolioWebsite | None:
        return await PortfolioWebsite.find_one(
            PortfolioWebsite.table.c.user_id == user_id
        )

    async def get_website_by_subdomain(self, subdomain: str) -> PortfolioWebsite | None:
        return await PortfolioWebsite.find_one(
            PortfolioWebsite.table.c.subdomain == subdomain
        )

    async def update_website_config(
        self,
        user_id: RecordId,
        config: WebsiteConfig,
        force_rebuild: bool = False,
    ) -> PortfolioWebsite:
        website = await PortfolioWebsite.find_one(
            PortfolioWebsite.table.c.user_id == user_id
        )
        if not website:
            raise NotFoundException("Portfolio website not found")

        website_config = (
            WebsiteConfig(**config.model_dump())
            if hasattr(config, "model_dump")
            else config
        )
        website_id = require_object_id(website.id)
        old_config = website.config

        website.config = website_config
        website.updated_at = datetime.now(UTC)
        await website.save()

        if website.moderation_status.value == "active" and (
            force_rebuild or self._config_requires_rebuild(old_config, website_config)
        ):
            asyncio.create_task(self._deploy_website_async(website_id))

        return website

    async def deploy_website(
        self,
        user_id: RecordId,
        force_rebuild: bool = False,
        clean_deploy: bool = False,
    ) -> PortfolioWebsite:
        website = await PortfolioWebsite.find_one(
            PortfolioWebsite.table.c.user_id == user_id
        )
        if not website:
            raise NotFoundException("Portfolio website not found")
        if website.moderation_status.value != "active":
            raise ValidationException(
                "Portfolio publication is unavailable while moderation review is active"
            )

        portfolio = await Portfolio.get(website.portfolio_id)
        if not portfolio:
            raise NotFoundException("Portfolio not found")

        profile = await Profile.find_one(Profile.table.c.user_id == user_id)
        if not await self._allow_publication(website, portfolio, profile):
            return website
        clean_deploy = clean_deploy or website.clean_redeploy_required
        current_hash = self._calculate_portfolio_hash(
            portfolio, website.config, profile=profile
        )

        if (
            not force_rebuild
            and not clean_deploy
            and website.last_build_hash == current_hash
        ):
            return website

        website_id = require_object_id(website.id)
        await self._deploy_website_sync(website_id, clean_deploy=clean_deploy)

        updated_website = await PortfolioWebsite.get(website_id)
        if not updated_website:
            raise NotFoundException("Website not found after deployment")
        if updated_website.deployment.status == "failed":
            raise DeploymentException(
                updated_website.deployment.error_message or "Deployment failed"
            )
        return updated_website

    async def _allow_publication(
        self,
        website: PortfolioWebsite,
        portfolio: Portfolio,
        profile: Profile | None,
    ) -> bool:
        review_payload = {
            "portfolio": portfolio.model_dump(mode="json"),
            "profile": (
                {
                    "personal_information": profile.personal_information.model_dump(
                        mode="json"
                    ),
                    "life_story": profile.life_story,
                }
                if profile is not None
                else None
            ),
            "website_config": website.config.model_dump(mode="json"),
        }
        result = await self.content_policy_service.review_text(
            json.dumps(review_payload, ensure_ascii=False),
            publication=True,
        )
        if result.decision == PolicyDecision.ALLOW:
            return True
        website.moderation_status = ModerationStatus.UNDER_REVIEW
        website.moderation_message = (
            "This site is unavailable while a content safety review is completed."
        )
        website.is_published = False
        website.is_indexable = False
        website.updated_at = datetime.now(UTC)
        await website.save()
        await self.aws_deployment_service.deploy_suspension_page(website.subdomain)
        return False

    async def _deploy_website(
        self,
        website_id: RecordId,
        *,
        clean_deploy: bool = False,
        raise_on_error: bool = False,
    ) -> None:
        try:
            await self._update_deployment_status(
                website_id,
                "building",
                started_at=datetime.now(UTC),
                completed_at=None,
                build_id=f"build_{int(datetime.now().timestamp())}",
                error_message=None,
                error_code=None,
            )

            website = await PortfolioWebsite.get(website_id)
            if not website:
                msg = f"Website {website_id} not found during deployment"
                self.logger.error(msg)
                if raise_on_error:
                    raise DeploymentException("Website not found during deployment")
                return

            portfolio = await Portfolio.get(website.portfolio_id)
            if not portfolio:
                await self._update_deployment_status(
                    website_id,
                    "failed",
                    error_message="Portfolio not found",
                    completed_at=datetime.now(UTC),
                )
                if raise_on_error:
                    raise DeploymentException("Portfolio not found")
                return

            user = await User.get(website.user_id)
            profile = await Profile.find_one(Profile.table.c.user_id == website.user_id)

            website_files = await self.website_generator_service.generate_website(
                portfolio=portfolio,
                subdomain=website.subdomain,
                user=user,
                profile=profile,
                config=website.config,
            )

            deployment_result = await self.aws_deployment_service.deploy_website(
                subdomain=website.subdomain,
                files=website_files,
                config=website.config,
                clean_deploy=clean_deploy,
            )

            completed_time = datetime.now(UTC)
            build_duration_val = (
                int(
                    completed_time.timestamp()
                    - website.deployment.started_at.timestamp()
                )
                if website.deployment.started_at
                else None
            )

            updated_website = await self._update_deployment_status(
                website_id,
                "success",
                deployment_url=deployment_result.get("website_url"),
                s3_bucket_name=deployment_result.get("bucket_name"),
                cloudfront_distribution_id=(
                    deployment_result.get("distribution_id")
                    or settings.storage.cloudfront_distribution_id
                ),
                cloudfront_domain=(
                    deployment_result.get("cloudfront_domain")
                    or settings.storage.cloudfront_domain
                ),
                completed_at=completed_time,
                build_duration=build_duration_val,
                error_message=None,
                error_code=None,
            )

            if not updated_website:
                if raise_on_error:
                    raise DeploymentException(
                        f"Website {website_id} not found after status update to success."
                    )
                return

            updated_website.is_published = True
            updated_website.is_indexable = True
            updated_website.clean_redeploy_required = False
            updated_website.last_build_hash = self._calculate_portfolio_hash(
                portfolio, updated_website.config, profile=profile
            )
            updated_website.last_deployed_at = completed_time
            await updated_website.save()
        except DeploymentException as e:
            self.logger.error("Deployment failed for website %s: %s", website_id, e)
            await self._update_deployment_status(
                website_id,
                "failed",
                error_message=str(e),
                completed_at=datetime.now(UTC),
            )
            if raise_on_error:
                raise
        except Exception as e:
            self.logger.error(
                "Unexpected error during deployment of website %s: %s", website_id, e
            )
            await self._update_deployment_status(
                website_id,
                "failed",
                error_message=str(e)
                if raise_on_error
                else f"Unexpected error during deployment: {e}",
                completed_at=datetime.now(UTC),
            )
            if raise_on_error:
                raise DeploymentException(f"Deployment failed: {e}") from e

    async def _deploy_website_async(self, website_id: RecordId) -> None:
        await self._deploy_website(website_id, clean_deploy=False, raise_on_error=False)

    async def _deploy_website_sync(
        self, website_id: RecordId, clean_deploy: bool = False
    ) -> None:
        await self._deploy_website(
            website_id, clean_deploy=clean_deploy, raise_on_error=True
        )

    async def check_subdomain_availability(self, subdomain: str) -> dict[str, Any]:
        subdomain = subdomain.lower().strip()
        if not self._is_valid_subdomain(subdomain):
            raise ValidationException("Invalid subdomain format")

        available = await self._is_subdomain_available(subdomain)
        suggestions = (
            [] if available else await self._suggest_alternative_subdomains(subdomain)
        )
        return {
            "subdomain": subdomain,
            "available": available,
            "suggested_alternatives": suggestions,
        }

    async def delete_website(self, user_id: RecordId) -> bool:
        website = await PortfolioWebsite.find_one(
            PortfolioWebsite.table.c.user_id == user_id
        )
        if not website:
            raise NotFoundException("Portfolio website not found")

        subdomain = website.subdomain
        website_id = require_object_id(website.id)

        await PortfolioChatConversation.find(
            PortfolioChatConversation.table.c.website_id == website_id
        ).delete()
        await website.delete()

        try:
            await self.aws_deployment_service.delete_website(subdomain)
        except Exception as e:
            self.logger.warning(
                "Failed to delete AWS resources for %s: %s", subdomain, e
            )
        return True

    async def _generate_subdomain(self, user: User, profile: Profile | None) -> str:
        raw = (
            profile.personal_information.full_name
            if profile and profile.personal_information.full_name
            else (user.username or user.email.split("@")[0])
        )
        base_subdomain = self._clean_name_for_subdomain(raw)
        if await self._is_subdomain_available(base_subdomain):
            return base_subdomain
        suggestions = await self._suggest_alternative_subdomains(base_subdomain, 1)
        if suggestions:
            return suggestions[0]
        return f"user{str(uuid.uuid4())[:8]}"

    def _clean_name_for_subdomain(self, name: str) -> str:
        clean_name = re.sub(r"[^a-z0-9\s]", "", name.lower())
        subdomain = "".join(clean_name.split())
        if len(subdomain) > 63:
            return subdomain[:63]
        if len(subdomain) < 3:
            return f"user{subdomain}"
        return subdomain

    def _is_valid_subdomain(self, subdomain: str) -> bool:
        return bool(
            subdomain
            and 3 <= len(subdomain) <= 63
            and re.match(r"^[a-z0-9].*[a-z0-9]$", subdomain)
            and re.match(r"^[a-z0-9-]*$", subdomain)
            and "--" not in subdomain
        )

    def _calculate_portfolio_hash(
        self,
        portfolio: Portfolio,
        config: WebsiteConfig,
        profile: Profile | None = None,
    ) -> str:
        personal = profile.personal_information if profile else None
        data = {
            "portfolio": portfolio.model_dump(
                exclude={"id", "created_at", "updated_at"}
            ),
            "config": config.model_dump(),
            "profile_chat": {
                "life_story": profile.life_story if profile else None,
                "profile_picture_key": profile.profile_picture_key if profile else None,
                "calendly_url": personal.calendly_url if personal else None,
                "full_name": personal.full_name if personal else None,
            },
        }
        return hashlib.sha256(
            json.dumps(data, sort_keys=True, default=str).encode()
        ).hexdigest()

    def _config_requires_rebuild(
        self, old_config: WebsiteConfig, new_config: WebsiteConfig
    ) -> bool:
        significant_fields = (
            "theme",
            "primary_color",
            "secondary_color",
            "enabled_sections",
            "section_order",
            "chatbot_enabled",
            "chatbot_welcome_message",
        )
        return any(
            getattr(old_config, field) != getattr(new_config, field)
            for field in significant_fields
        )
