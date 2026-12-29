"""FastAPI application entry point."""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

# Load environment variables before importing any application modules
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
env_local_path = PROJECT_ROOT / ".env.local"
env_path = PROJECT_ROOT / ".env"

_runtime_env = (
    os.environ.get("APP_ENV") or os.environ.get("ENVIRONMENT") or ""
).lower()
if _runtime_env != "test":
    if env_local_path.exists():
        load_dotenv(dotenv_path=env_local_path, override=False)
    elif env_path.exists():
        load_dotenv(dotenv_path=env_path, override=False)

from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

# Fix middleware import
from api.middleware import setup_middlewares

# Fix imports - use explicit imports from config modules
from config.logging_config import configure_logging, get_logger
from config.settings import assert_safe_environment, settings
from core.database.init import init_db
from core.services.legal_service import LegalService

# Storage directory setup - only needed for local storage
if settings.storage.provider.lower() == "local":
    profile_pictures_dir = (
        settings.paths.base_dir
        / settings.storage.local_storage_path
        / settings.storage.profile_pictures_path
    )
    profile_pictures_dir.mkdir(parents=True, exist_ok=True)

# Define API constants that were missing from config
API_V1_PREFIX = "/api/v1"
API_TAGS_METADATA = [
    {"name": "auth", "description": "Authentication operations"},
    {"name": "profiles", "description": "User profile management"},
    {"name": "resumes", "description": "Resume operations"},
    {"name": "cover-letters", "description": "Cover letter operations"},
    {"name": "portfolios", "description": "Portfolio operations"},
    {
        "name": "portfolio-websites",
        "description": "Portfolio website deployment and management",
    },
    {
        "name": "public-portfolio",
        "description": "Public portfolio content for external sites",
    },
    {
        "name": "agent-tokens",
        "description": "Personal access tokens for apply automation agents",
    },
    {
        "name": "applications",
        "description": "Job application tracking and autofill payloads",
    },
    {"name": "health", "description": "Application health checks"},
    {"name": "jobs", "description": "Job related operations"},
    {"name": "webhooks", "description": "Inbound email webhooks"},
]

# Configure logging
configure_logging()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """FastAPI lifespan event handler.

    This runs on startup and shutdown of the application.

    Args:
        app: FastAPI application
    """
    assert_safe_environment()

    # Startup: Initialize database connection
    logger.info("Initializing database connection")
    client = await init_db()
    if not client:
        logger.error("Failed to initialize database connection")
        raise RuntimeError("Failed to initialize database connection")
    _app.state.mongo_client = client
    await LegalService().ensure_documents_seeded()

    logger.info(
        "Native Google OAuth audiences configured: %s",
        len(settings.auth.google_oauth_audience_allowlist),
    )
    logger.info("Application startup complete")

    from core.services.resume_worker import serve

    workers = [
        asyncio.create_task(serve())
        for _ in range(settings.resume_workers if settings.app_env != "test" else 0)
    ]
    try:
        yield
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)

    # Shutdown: Clean up resources
    _app.state.mongo_client = None
    logger.info("Application shutdown complete")


# Create FastAPI application
app = FastAPI(
    title=settings.api.title,
    description=settings.api.description,
    version=settings.api.version,
    openapi_url=settings.api.openapi_url,
    docs_url=settings.api.docs_url,
    redoc_url=settings.api.redoc_url,
    openapi_tags=API_TAGS_METADATA,
    lifespan=lifespan,
    debug=settings.api.debug,
)

# Set up application middlewares (error handler, logging, rate limit)
setup_middlewares(app)

# CORS must be outermost so error-handler JSON responses include CORS headers
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.api.cors_origins,
    allow_origin_regex=r"^https://(([\w-]+\.yarba\.app)|((www\.|blog\.)?mujakayadan\.com))$",
    allow_credentials=settings.api.cors_allow_credentials,
    allow_methods=settings.api.cors_allow_methods,
    allow_headers=settings.api.cors_allow_headers,
)

# Mount static files for profile pictures if using local storage
if settings.storage.provider.lower() == "local":
    app.mount(
        f"/static/{settings.storage.profile_pictures_path}",
        StaticFiles(directory=str(profile_pictures_dir)),
        name="profile_pictures",
    )

# Import and include routers
from api.routers import (
    account,
    agent_tokens,
    applications,
    cover_letters,
    job_router,
    legal,
    mcp,
    moderation,
    oauth_auth,
    password_auth,
    portfolio_websites,
    portfolios,
    profiles,
    public_portfolio,
    resumes,
    webhooks,
)

app.include_router(
    account.auth_me_router, prefix=f"{API_V1_PREFIX}/auth", tags=["auth"]
)
app.include_router(
    password_auth.router,
    prefix=f"{API_V1_PREFIX}/auth/password",
    tags=["auth"],
)
app.include_router(
    oauth_auth.router,
    prefix=f"{API_V1_PREFIX}/auth/oauth",
    tags=["auth"],
)
app.include_router(
    agent_tokens.router,
    prefix=f"{API_V1_PREFIX}/auth/agent-tokens",
    tags=["agent-tokens"],
)
app.include_router(resumes.router, prefix=f"{API_V1_PREFIX}/resumes", tags=["resumes"])
app.include_router(
    cover_letters.router,
    prefix=f"{API_V1_PREFIX}/cover-letters",
    tags=["cover-letters"],
)
app.include_router(
    portfolios.router,
    prefix=f"{API_V1_PREFIX}/portfolios",
    tags=["portfolios"],
)
app.include_router(
    portfolio_websites.router,
    prefix=f"{API_V1_PREFIX}",
    tags=["portfolio-websites"],
)
app.include_router(
    public_portfolio.router,
    prefix=f"{API_V1_PREFIX}",
    tags=["public-portfolio"],
)
app.include_router(
    public_portfolio.owner_analytics_router,
    prefix=f"{API_V1_PREFIX}",
    tags=["portfolio-analytics"],
)
app.include_router(
    profiles.router,
    prefix=f"{API_V1_PREFIX}/profiles",
    tags=["profiles"],
)
app.include_router(job_router.router, prefix=f"{API_V1_PREFIX}/jobs", tags=["jobs"])
app.include_router(
    applications.router,
    prefix=f"{API_V1_PREFIX}/applications",
    tags=["applications"],
)
app.include_router(
    webhooks.router,
    prefix=f"{API_V1_PREFIX}/webhooks",
    tags=["webhooks"],
)
app.include_router(legal.router, prefix=API_V1_PREFIX)
app.include_router(moderation.router, prefix=API_V1_PREFIX)
app.include_router(account.router, prefix=API_V1_PREFIX)
app.include_router(mcp.router)


@app.get("/", tags=["health"])
async def health_check():
    """Health check endpoint."""
    return {"status": "ok", "version": app.version}


@app.get("/healthz", tags=["health"])
async def liveness_check():
    """Liveness probe endpoint."""
    return {"status": "ok"}


@app.get("/readyz", tags=["health"])
async def readiness_check():
    """Readiness probe verifying required configuration and MongoDB connectivity."""
    if not settings.database.url or not settings.database.name:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database configuration is incomplete",
        )
    jwt_secret = settings.auth.jwt_secret_key.get_secret_value()
    if not jwt_secret or (
        settings.app_env == "production" and jwt_secret == "your-secret-key"
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication configuration is incomplete",
        )

    client = getattr(app.state, "mongo_client", None)
    try:
        if client is not None:
            await client.admin.command("ping")
        else:
            from core.models.user import User

            await User.get_pymongo_collection().database.command("ping")
    except Exception as exc:
        logger.warning("Readiness ping failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database is not ready",
        ) from exc

    return {"status": "ready"}
