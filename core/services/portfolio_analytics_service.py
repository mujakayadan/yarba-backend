"""Service for public portfolio/blog event ingestion and owner analytics summaries."""

import hashlib
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from beanie import PydanticObjectId

from api.schemas.portfolio_events import (
    DailyViewMetric,
    PortfolioAnalyticsSummaryResponse,
    PortfolioEventInput,
    RecentActivityItem,
    TopPageMetric,
    TopTargetMetric,
)
from config.settings import settings
from core.exceptions.base import NotFoundException
from core.models.portfolio_event import PortfolioEvent, PortfolioEventType, SiteKind
from core.models.portfolio_website import PortfolioWebsite

VIEW_EVENTS = {"page_view", "paper_view"}


def hash_visitor_ip(client_ip: str | None) -> str | None:
    """Return a salted one-way truncated hash of the client IP (never stores raw IP)."""
    if not client_ip or client_ip == "unknown":
        return None
    salt = settings.auth.jwt_secret_key or "yarba-analytics"
    digest = hashlib.sha256(f"{salt}:{client_ip}".encode()).hexdigest()
    return digest[:24]


class PortfolioAnalyticsService:
    """Ingests anonymized visitor events and computes owner analytics summaries."""

    async def ingest_events(
        self,
        items: list[PortfolioEventInput],
        client_ip: str | None = None,
    ) -> int:
        """Validate subdomain ownership and persist a batch of visitor events."""
        if not items:
            return 0

        subdomains = {item.subdomain for item in items}
        websites = await PortfolioWebsite.find(
            {"subdomain": {"$in": list(subdomains)}}
        ).to_list()
        subdomain_to_user: dict[str, PydanticObjectId] = {
            w.subdomain.lower(): w.user_id for w in websites
        }

        missing = subdomains - set(subdomain_to_user.keys())
        if missing:
            raise NotFoundException(
                f"Portfolio subdomain not found: {', '.join(sorted(missing))}"
            )

        ip_hash = hash_visitor_ip(client_ip)
        now = datetime.now(UTC)
        docs = [
            PortfolioEvent(
                user_id=subdomain_to_user[item.subdomain],
                subdomain=item.subdomain,
                site=item.site,
                event=item.event,
                path=item.path,
                target=item.target,
                referrer=item.referrer,
                session_id=item.sessionId,
                ip_hash=ip_hash,
                metadata=item.metadata,
                created_at=now,
            )
            for item in items
        ]
        await PortfolioEvent.insert_many(docs)
        return len(docs)

    async def get_owner_summary(
        self,
        user_id: PydanticObjectId,
        days: int = 30,
        site: SiteKind | None = None,
    ) -> PortfolioAnalyticsSummaryResponse:
        """Compute an owner analytics summary over the requested rolling window."""
        since = datetime.now(UTC) - timedelta(days=days)
        website = await PortfolioWebsite.find_one(PortfolioWebsite.user_id == user_id)

        query: dict = {
            "user_id": user_id,
            "created_at": {"$gte": since},
        }
        if site is not None:
            query["site"] = site

        events = (
            await PortfolioEvent.find(query).sort("-created_at").limit(5000).to_list()
        )

        by_site: Counter[str] = Counter({"portfolio": 0, "blog": 0})
        by_event: Counter[str] = Counter()
        sessions: set[str] = set()
        page_views: Counter[tuple[str, SiteKind]] = Counter()
        page_sessions: dict[tuple[str, SiteKind], set[str]] = defaultdict(set)
        target_counts: Counter[tuple[str, PortfolioEventType, SiteKind]] = Counter()
        daily_counts: Counter[str] = Counter()

        for ev in events:
            by_site[ev.site] += 1
            by_event[ev.event] += 1
            session_key = ev.session_id or ev.ip_hash
            if session_key:
                sessions.add(session_key)

            if ev.event in VIEW_EVENTS:
                page_key = (ev.path, ev.site)
                page_views[page_key] += 1
                if session_key:
                    page_sessions[page_key].add(session_key)
                day_key = ev.created_at.strftime("%Y-%m-%d")
                daily_counts[day_key] += 1

            if ev.target:
                target_counts[(ev.target, ev.event, ev.site)] += 1

        top_pages = [
            TopPageMetric(
                path=path,
                site=ev_site,
                views=views,
                unique_sessions=len(page_sessions[(path, ev_site)]),
            )
            for (path, ev_site), views in page_views.most_common(10)
        ]

        top_targets = [
            TopTargetMetric(
                target=target,
                event=ev_type,
                site=ev_site,
                count=count,
            )
            for (target, ev_type, ev_site), count in target_counts.most_common(10)
        ]

        daily_views = [
            DailyViewMetric(date=day, views=views)
            for day, views in sorted(daily_counts.items())
        ]

        recent_activity = [
            RecentActivityItem(
                site=ev.site,
                event=ev.event,
                path=ev.path,
                target=ev.target,
                referrer=ev.referrer,
                metadata=ev.metadata,
                created_at=ev.created_at,
            )
            for ev in events[:25]
        ]

        return PortfolioAnalyticsSummaryResponse(
            days=days,
            subdomain=website.subdomain if website else None,
            total_views=by_event["page_view"] + by_event["paper_view"],
            unique_sessions=len(sessions),
            pdf_downloads=by_event["pdf_download"],
            doi_clicks=by_event["doi_click"],
            repo_clicks=by_event["repo_click"],
            project_clicks=by_event["project_click"],
            blog_cta_clicks=by_event["blog_cta_click"],
            chat_opens=by_event["chat_open"],
            contact_submits=by_event["contact_submit"],
            by_site=dict(by_site),
            by_event=dict(by_event),
            top_pages=top_pages,
            top_targets=top_targets,
            daily_views=daily_views,
            recent_activity=recent_activity,
        )
