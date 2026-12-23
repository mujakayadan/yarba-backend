"""Public portfolio content API (site-token authenticated)."""

import json

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from pydantic import ValidationError

from api.deps import (
    CurrentActiveUser,
    get_portfolio_chat_service,
    get_public_portfolio_service,
)
from api.schemas.portfolio_chat import (
    PortfolioChatRequest,
    PortfolioChatResponse,
    PortfolioVoiceRequest,
)
from api.schemas.portfolio_events import (
    MAX_BATCH_EVENTS,
    PortfolioAnalyticsSummaryResponse,
    PortfolioEventBatchInput,
    PortfolioEventIngestResponse,
    PortfolioEventInput,
    PublicPopularAnalyticsResponse,
)
from api.schemas.public_portfolio import PublicPortfolioContent
from api.schemas.safety import AbuseReportRequest, AbuseReportResponse
from core.exceptions.base import (
    AppException,
    BadRequestException,
    ForbiddenException,
    NotFoundException,
    UnauthorizedException,
)
from core.models.portfolio_event import SiteKind
from core.services.moderation_service import ModerationService
from core.services.portfolio_analytics_service import PortfolioAnalyticsService
from core.services.portfolio_chat_service import (
    ChatVisitorMetadata,
    PortfolioChatService,
)
from core.services.portfolio_voice_service import PortfolioVoiceService
from core.services.public_portfolio_service import PublicPortfolioService

router = APIRouter(prefix="/public/portfolio", tags=["public-portfolio"])
owner_analytics_router = APIRouter(prefix="/portfolio", tags=["portfolio-analytics"])

PORTFOLIO_SITE_TOKEN_HEADER = "X-Portfolio-Site-Token"


def get_moderation_service() -> ModerationService:
    return ModerationService()


def get_portfolio_analytics_service() -> PortfolioAnalyticsService:
    return PortfolioAnalyticsService()


def get_portfolio_voice_service() -> PortfolioVoiceService:
    return PortfolioVoiceService()


def _resolve_public_base_url(request: Request) -> str:
    base = str(request.base_url).rstrip("/")
    proto = (request.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip()
    if proto == "https" and base.startswith("http://"):
        base = "https://" + base[len("http://") :]
    return base


def _extract_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",", 1)[0].strip()
    return request.client.host if request.client else "unknown"


@router.post("/reports", response_model=AbuseReportResponse, status_code=202)
async def submit_abuse_report(
    body: AbuseReportRequest,
    request: Request,
    service: ModerationService = Depends(get_moderation_service),
) -> AbuseReportResponse:
    forwarded = request.headers.get("x-forwarded-for")
    client_ip = (
        forwarded.split(",", 1)[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )
    return await service.submit_report(body, client_ip)


@router.get(
    "/content",
    response_model=PublicPortfolioContent,
    summary="Get public portfolio content",
    description=(
        "Return sanitized portfolio and profile data for an external portfolio site. "
        f"Requires the `{PORTFOLIO_SITE_TOKEN_HEADER}` header."
    ),
)
async def get_public_portfolio_content(
    x_portfolio_site_token: str | None = Header(
        default=None, alias=PORTFOLIO_SITE_TOKEN_HEADER
    ),
    service: PublicPortfolioService = Depends(get_public_portfolio_service),
) -> PublicPortfolioContent:
    """Get portfolio content for a validated site token."""
    try:
        return await service.get_content_by_token(x_portfolio_site_token or "")
    except UnauthorizedException as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc
    except NotFoundException as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.post(
    "/chat",
    response_model=PortfolioChatResponse,
    summary="Chat with portfolio AI assistant",
    description=(
        "Send a message to the portfolio chatbot for a published subdomain. "
        "Requires chatbot to be enabled on the portfolio website."
    ),
)
async def portfolio_chat(
    body: PortfolioChatRequest,
    request: Request,
    service: PortfolioChatService = Depends(get_portfolio_chat_service),
) -> PortfolioChatResponse:
    """Chat with a portfolio website's AI assistant."""
    visitor_metadata = ChatVisitorMetadata(
        user_agent=request.headers.get("user-agent"),
        referrer=request.headers.get("referer"),
    )
    try:
        return await service.chat(
            body,
            visitor_metadata=visitor_metadata,
            public_base_url=_resolve_public_base_url(request),
        )
    except BadRequestException as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except ForbiddenException as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except NotFoundException as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        ) from exc


@router.post(
    "/voice",
    summary="Synthesize opt-in portfolio voice audio",
    description=(
        "Returns an `audio/mpeg` binary stream synthesized with the portfolio owner's "
        "opt-in ElevenLabs voice_id stored server-side. Returns 403 if the owner has not "
        "opted in, 404 if the subdomain is unpublished, and 503 if voice synthesis is not configured."
    ),
    responses={
        200: {"content": {"audio/mpeg": {}}, "description": "MP3 audio stream"},
    },
)
async def synthesize_portfolio_voice(
    body: PortfolioVoiceRequest,
    service: PortfolioVoiceService = Depends(get_portfolio_voice_service),
) -> Response:
    """Synthesize speech audio for an opt-in published portfolio."""
    try:
        audio_bytes = await service.synthesize_for_subdomain(body.subdomain, body.text)
    except BadRequestException as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid voice request parameters.",
        ) from exc
    except ForbiddenException as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Voice synthesis is not enabled for this portfolio.",
        ) from exc
    except NotFoundException as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Portfolio website not found.",
        ) from exc
    except AppException as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail="Voice synthesis is currently unavailable.",
        ) from exc

    return Response(
        content=audio_bytes,
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )


@router.get(
    "/voice/clips/{clip_id}",
    summary="Fetch a short-lived conversation-mode voice clip",
    responses={
        200: {"content": {"audio/mpeg": {}}, "description": "MP3 audio clip"},
    },
)
async def get_portfolio_voice_clip(
    clip_id: str,
    service: PortfolioVoiceService = Depends(get_portfolio_voice_service),
) -> Response:
    """Return a short-lived MP3 audio clip generated during conversation mode."""
    audio_bytes = service.get_clip(clip_id)
    if audio_bytes is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Voice clip not found or expired.",
        )
    return Response(
        content=audio_bytes,
        media_type="audio/mpeg",
        headers={"Cache-Control": "private, max-age=300"},
    )


@router.post(
    "/events",
    response_model=PortfolioEventIngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ingest public portfolio or blog activity events",
    description=(
        "Accepts a single event JSON object, `{events: [...]}`, or a JSON array of up to "
        f"{MAX_BATCH_EVENTS} events. Supports `application/json` and `text/plain` bodies "
        "for zero-preflight `navigator.sendBeacon` and `fetch(..., { keepalive: true })`."
    ),
)
async def ingest_portfolio_events(
    request: Request,
    service: PortfolioAnalyticsService = Depends(get_portfolio_analytics_service),
) -> PortfolioEventIngestResponse:
    """Ingest anonymized visitor analytics events for a published portfolio or blog."""
    raw_bytes = await request.body()
    if not raw_bytes or len(raw_bytes) > 64 * 1024:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Event payload must be non-empty and under 64 KB.",
        )

    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON payload.",
        ) from exc

    try:
        if isinstance(parsed, list):
            if not parsed or len(parsed) > MAX_BATCH_EVENTS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Batch must contain between 1 and {MAX_BATCH_EVENTS} events.",
                )
            items = [PortfolioEventInput.model_validate(item) for item in parsed]
        elif isinstance(parsed, dict) and "events" in parsed:
            batch = PortfolioEventBatchInput.model_validate(parsed)
            items = batch.events
        elif isinstance(parsed, dict):
            items = [PortfolioEventInput.model_validate(parsed)]
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Payload must be an event object or batch of events.",
            )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors(),
        ) from exc

    try:
        accepted = await service.ingest_events(
            items, client_ip=_extract_client_ip(request)
        )
    except NotFoundException as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    return PortfolioEventIngestResponse(status="accepted", accepted=accepted)


@router.get(
    "/analytics/popular",
    response_model=PublicPopularAnalyticsResponse,
    summary="Get public per-slug engagement ranking for a portfolio or blog",
    description=(
        "Returns aggregate per-slug engagement counts (views, PDF downloads, DOI clicks, "
        "repo clicks) and a weighted score for sorting published articles or papers. "
        "Never exposes visitor PII, session IDs, IP hashes, referrers, or user agents."
    ),
)
async def get_public_popular_analytics(
    response: Response,
    subdomain: str = Query(..., min_length=1, max_length=64),
    site: SiteKind = Query("blog"),
    days: int = Query(30, ge=1, le=365),
    service: PortfolioAnalyticsService = Depends(get_portfolio_analytics_service),
) -> PublicPopularAnalyticsResponse:
    """Return read-only aggregate engagement scores per slug for public sorting."""
    try:
        result = await service.get_public_popular(
            subdomain=subdomain, site=site, days=days
        )
    except NotFoundException as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Portfolio subdomain not found.",
        ) from exc

    response.headers["Cache-Control"] = "public, max-age=300"
    return result


@owner_analytics_router.get(
    "/analytics",
    response_model=PortfolioAnalyticsSummaryResponse,
    summary="Get owner portfolio & blog analytics summary",
)
async def get_owner_portfolio_analytics(
    current_user: CurrentActiveUser,
    days: int = Query(30, ge=1, le=365),
    site: SiteKind | None = Query(default=None),
    service: PortfolioAnalyticsService = Depends(get_portfolio_analytics_service),
) -> PortfolioAnalyticsSummaryResponse:
    """Return aggregated views, sessions, clicks, and recent activity for the signed-in owner."""
    return await service.get_owner_summary(current_user.id, days=days, site=site)
