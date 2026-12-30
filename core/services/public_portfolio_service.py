"""Service for public portfolio content retrieval."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from config.settings import settings
from core.database.record import RecordId
from core.exceptions.base import NotFoundException, UnauthorizedException
from core.models.portfolio import Portfolio, PortfolioSection
from core.models.portfolio_site_token import PortfolioSiteToken
from core.models.portfolio_website import PortfolioWebsite
from core.models.profile import Profile
from core.schemas.public_portfolio import (
    PublicAward,
    PublicCareerSummary,
    PublicEducation,
    PublicPersonalInfo,
    PublicPortfolioContent,
    PublicProject,
    PublicPublication,
    PublicSkillCategory,
    PublicWorkExperience,
)
from core.utils.tokens import hash_token

_GPA_PREFIX_RE = re.compile(r"^gpa\s*:\s*", re.IGNORECASE)
_YEARS_EXP_RE = re.compile(r"\b(\d+\+?)\s+years?\s+of\s+experience\b", re.IGNORECASE)


def _split_degree(title: str) -> tuple[str, str]:
    cleaned = title.strip()
    if " in " in cleaned:
        degree_type, degree = cleaned.split(" in ", 1)
        return degree_type.strip(), degree.strip()
    return "", cleaned


@dataclass(frozen=True)
class _ProjectedSections:
    career_summary: PublicCareerSummary
    work_experience: list[PublicWorkExperience]
    education: list[PublicEducation]
    skills: list[PublicSkillCategory]
    projects: list[PublicProject]
    awards: list[PublicAward]
    publications: list[PublicPublication]


def _project_sections(
    sections: list[PortfolioSection],
) -> _ProjectedSections:
    """Project dynamic PortfolioSection items into published snake_case public fields."""
    summary_texts: list[str] = []
    work_experience: list[PublicWorkExperience] = []
    education: list[PublicEducation] = []
    skills: list[PublicSkillCategory] = []
    projects: list[PublicProject] = []
    awards: list[PublicAward] = []
    publications: list[PublicPublication] = []

    for section in sections:
        title_lower = section.title.strip().lower()

        if section.layout == "summary":
            if section.text.strip():
                summary_texts.append(section.text.strip())
            continue

        if section.layout == "grouped_tags":
            for group in section.groups:
                if group.label.strip() or group.tags:
                    skills.append(
                        PublicSkillCategory(
                            category=group.label.strip(),
                            skills=[t.strip() for t in group.tags if t.strip()],
                        )
                    )
            continue

        if any(k in title_lower for k in ("education", "academic", "degree")):
            for entry in section.entries:
                degree_type, degree = _split_degree(entry.title)
                gpa = _GPA_PREFIX_RE.sub("", entry.meta.strip()).strip()
                education.append(
                    PublicEducation(
                        degree_type=degree_type,
                        degree=degree,
                        university_name=entry.subtitle.strip(),
                        time=entry.period.strip(),
                        location=entry.location.strip(),
                        gpa=gpa,
                        transcript=[b.strip() for b in entry.bullets if b.strip()],
                    )
                )
            continue

        if any(k in title_lower for k in ("publication", "paper", "research")):
            for entry in section.entries:
                publications.append(
                    PublicPublication(
                        name=entry.title.strip(),
                        publisher=entry.subtitle.strip(),
                        link=(entry.url or "").strip(),
                        time=entry.period.strip(),
                    )
                )
            continue

        if any(k in title_lower for k in ("award", "honor", "honour", "recognition")):
            for entry in section.entries:
                explanation = (
                    entry.description.strip()
                    or "; ".join(b.strip() for b in entry.bullets if b.strip())
                    or entry.subtitle.strip()
                )
                awards.append(
                    PublicAward(
                        name=entry.title.strip(),
                        explanation=explanation,
                    )
                )
            continue

        if "project" in title_lower:
            for entry in section.entries:
                bullets = [b.strip() for b in entry.bullets if b.strip()]
                if not bullets and entry.description.strip():
                    bullets = [entry.description.strip()]
                projects.append(
                    PublicProject(
                        name=entry.title.strip(),
                        bullet_points=bullets,
                        date=entry.period.strip(),
                        link=entry.url.strip() if entry.url else None,
                    )
                )
            continue

        if section.layout == "timeline" or any(
            k in title_lower for k in ("experience", "employment", "work", "career")
        ):
            for entry in section.entries:
                responsibilities = [b.strip() for b in entry.bullets if b.strip()]
                if not responsibilities and entry.description.strip():
                    responsibilities = [entry.description.strip()]
                work_experience.append(
                    PublicWorkExperience(
                        job_title=entry.title.strip(),
                        company=entry.subtitle.strip(),
                        location=entry.location.strip(),
                        time=entry.period.strip(),
                        start_date=entry.start_date,
                        end_date=entry.end_date,
                        current=entry.current,
                        responsibilities=responsibilities,
                    )
                )

    default_summary = "\n\n".join(summary_texts)
    job_titles: list[str] = []
    seen_titles: set[str] = set()
    for role in work_experience:
        if role.job_title and role.job_title.lower() not in seen_titles:
            seen_titles.add(role.job_title.lower())
            job_titles.append(role.job_title)

    default_job_title = job_titles[0] if job_titles else ""
    years_match = _YEARS_EXP_RE.search(default_summary)
    years_of_experience = years_match.group(1) if years_match else ""

    career_summary = PublicCareerSummary(
        job_titles=job_titles,
        default_job_title=default_job_title,
        default_summary=default_summary,
        years_of_experience=years_of_experience,
    )

    return _ProjectedSections(
        career_summary=career_summary,
        work_experience=work_experience,
        education=education,
        skills=skills,
        projects=projects,
        awards=awards,
        publications=publications,
    )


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
            PortfolioWebsite.table.c.user_id == token_record.user_id
        )
        if website and website.moderation_status.value != "active":
            raise UnauthorizedException(message="Portfolio publication is unavailable")

        portfolio = await self._resolve_portfolio(
            token_record.user_id, token_record.portfolio_id
        )
        if not portfolio:
            raise NotFoundException(message="Portfolio not found for this token")

        profile = await Profile.find_one(
            Profile.table.c.user_id == token_record.user_id
        )
        token_record.last_used_at = datetime.now(UTC)
        token_record.updated_at = datetime.now(UTC)
        await token_record.save()

        return self._build_content(portfolio, profile)

    async def _resolve_portfolio(
        self,
        user_id: RecordId,
        portfolio_id: RecordId | None,
    ) -> Portfolio | None:
        if portfolio_id:
            portfolio = await Portfolio.get(portfolio_id)
            if portfolio and portfolio.user_id == user_id:
                return portfolio
        return await Portfolio.find_one(Portfolio.table.c.user_id == user_id)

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
        enabled_sections = [
            section for section in portfolio.sections if section.enabled
        ]
        projected = _project_sections(enabled_sections)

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
            career_summary=projected.career_summary,
            life_story=profile.life_story if profile else None,
            work_experience=projected.work_experience,
            education=projected.education,
            skills=projected.skills,
            projects=projected.projects,
            awards=projected.awards,
            publications=projected.publications,
            sections=enabled_sections,
        )
