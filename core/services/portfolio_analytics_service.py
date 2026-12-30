"""Service for public portfolio/blog event ingestion and owner analytics summaries."""

import hashlib
import re
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from api.schemas.portfolio_events import (
    DailyViewMetric,
    PopularEngagementItem,
    PortfolioAnalyticsSummaryResponse,
    PortfolioEventInput,
    PublicPopularAnalyticsResponse,
    RecentActivityItem,
    TopPageMetric,
    TopTargetMetric,
)
from config.settings import settings
from core.database.record import RecordId
from core.exceptions.base import NotFoundException
from core.models.portfolio_event import PortfolioEvent, PortfolioEventType, SiteKind
from core.models.portfolio_website import PortfolioWebsite

VIEW_EVENTS = {"page_view", "paper_view"}
ENGAGEMENT_EVENTS: tuple[PortfolioEventType, ...] = (
    "page_view",
    "paper_view",
    "pdf_download",
    "doi_click",
    "repo_click",
)
_SLUG_PATH_RE = re.compile(r"^/(?:papers|posts|blog)/([^/?#]+)")

POPULAR_CACHE_TTL_SECONDS = 300.0
MAX_POPULAR_CACHE_KEYS = 256
_POPULAR_CACHE: dict[
    tuple[str, SiteKind, int], tuple[float, PublicPopularAnalyticsResponse]
] = {}


def clear_popular_cache() -> None:
    """Clear the in-memory public popular analytics cache (for tests)."""
    _POPULAR_CACHE.clear()


def _clean_slug(raw: str) -> str | None:
    slug = raw.strip().strip("/")
    for suffix in (".html", ".pdf"):
        if slug.lower().endswith(suffix):
            slug = slug[: -len(suffix)]
    return slug or None


def extract_engagement_slug(target: str | None, path: str | None) -> str | None:
    """Resolve an article/paper slug from event target or a content path."""
    if target:
        cleaned = target.strip()
        if cleaned:
            path_match = _SLUG_PATH_RE.match(cleaned)
            if path_match:
                cleaned = path_match.group(1)
            return _clean_slug(cleaned)

    if path:
        match = _SLUG_PATH_RE.match(path.strip())
        if match:
            return _clean_slug(match.group(1))

    return None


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
            {"subdomain": PortfolioWebsite.table.c.subdomain.in_(subdomains)}
        ).to_list()
        subdomain_to_user: dict[str, RecordId] = {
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
        user_id: RecordId,
        days: int = 30,
        site: SiteKind | None = None,
    ) -> PortfolioAnalyticsSummaryResponse:
        """Compute an owner analytics summary over the requested rolling window."""
        since = datetime.now(UTC) - timedelta(days=days)
        website = await PortfolioWebsite.find_one(
            PortfolioWebsite.table.c.user_id == user_id
        )

        query: dict = {
            "user_id": user_id,
            "created_at": PortfolioEvent.table.c.created_at >= since,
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

    async def get_public_popular(
        self,
        subdomain: str,
        site: SiteKind = "blog",
        days: int = 30,
    ) -> PublicPopularAnalyticsResponse:
        """Return anonymized per-slug engagement rankings for public sorting."""
        normalized = subdomain.strip().lower()
        if not normalized:
            raise NotFoundException("Portfolio subdomain not found.")

        cache_key = (normalized, site, days)
        now_monotonic = time.monotonic()
        cached = _POPULAR_CACHE.get(cache_key)
        if cached and cached[0] > now_monotonic:
            return cached[1]

        website = await PortfolioWebsite.find_one({"subdomain": normalized})
        if not website:
            raise NotFoundException(f"Portfolio subdomain not found: {normalized}")

        since = datetime.now(UTC) - timedelta(days=days)
        events = await PortfolioEvent.find(
            {
                "subdomain": normalized,
                "site": site,
                "event": PortfolioEvent.table.c.event.in_(ENGAGEMENT_EVENTS),
                "created_at": PortfolioEvent.table.c.created_at >= since,
            }
        ).to_list()

        counts: dict[str, dict[str, int]] = defaultdict(
            lambda: {
                "views": 0,
                "pdfDownloads": 0,
                "doiClicks": 0,
                "repoClicks": 0,
            }
        )

        for ev in events:
            slug = extract_engagement_slug(ev.target, ev.path)
            if not slug:
                continue
            bucket = counts[slug]
            if ev.event in VIEW_EVENTS:
                bucket["views"] += 1
            elif ev.event == "pdf_download":
                bucket["pdfDownloads"] += 1
            elif ev.event == "doi_click":
                bucket["doiClicks"] += 1
            elif ev.event == "repo_click":
                bucket["repoClicks"] += 1

        items = [
            PopularEngagementItem(
                slug=slug,
                score=(
                    m["views"]
                    + 2 * m["pdfDownloads"]
                    + 2 * m["doiClicks"]
                    + 2 * m["repoClicks"]
                ),
                views=m["views"],
                pdfDownloads=m["pdfDownloads"],
                doiClicks=m["doiClicks"],
                repoClicks=m["repoClicks"],
            )
            for slug, m in counts.items()
        ]
        items.sort(key=lambda item: (-item.score, -item.views, item.slug))

        result = PublicPopularAnalyticsResponse(
            subdomain=normalized,
            site=site,
            days=days,
            items=items,
        )

        if len(_POPULAR_CACHE) >= MAX_POPULAR_CACHE_KEYS:
            oldest_key = min(_POPULAR_CACHE, key=lambda k: _POPULAR_CACHE[k][0])
            _POPULAR_CACHE.pop(oldest_key, None)
        _POPULAR_CACHE[cache_key] = (
            now_monotonic + POPULAR_CACHE_TTL_SECONDS,
            result,
        )
        return result
