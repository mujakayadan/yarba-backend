"""Shared pytest fixtures for the Yarba backend test suite."""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import AsyncMock

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("MONGODB_DATABASE", "test_db")
os.environ.setdefault("STORAGE_PROVIDER", "local")

import pytest
from beanie import init_beanie
from httpx import ASGITransport, AsyncClient

from tests.support.async_mongo_mock import AsyncMongoMockClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import FastAPI

from api.deps import (
    get_cover_letter_generation_service,
    get_current_active_user,
    get_current_user,
    get_resume_generation_service,
)
from api.main import app as fastapi_app
from api.middleware.rate_limit import RATE_LIMIT_STORE
from core.models.agent_access_token import AgentAccessToken
from core.models.auth_action_token import AuthActionToken
from core.models.auth_identity import AuthIdentity
from core.models.cover_letter import CoverLetter
from core.models.data_rights import AccountDeletionRequest, AccountExportRequest
from core.models.inbound_email import InboundEmail
from core.models.job_application import JobApplication
from core.models.legal import LegalAcceptance, LegalDocumentVersion
from core.models.oauth_nonce import OAuthNonce
from core.models.portfolio import Portfolio
from core.models.portfolio_chat_conversation import PortfolioChatConversation
from core.models.portfolio_event import PortfolioEvent
from core.models.portfolio_site_token import PortfolioSiteToken
from core.models.portfolio_website import PortfolioWebsite
from core.models.profile import Profile
from core.models.refresh_token_session import RefreshTokenSession
from core.models.resume import Resume
from core.models.resume_job import ResumeJob
from core.models.safety import AbuseReport, ModerationAuditEvent
from core.models.unknown_email_sender import UnknownEmailSender
from core.models.user import User
from core.services.legal_service import LegalService
from core.services.resume_generation_service import ResumeGenerationService
from tests.factories import (
    make_cover_letter,
    make_portfolio,
    make_profile,
    make_resume,
    make_user,
)


async def _resume_data_bundle(resume_id):
    resume = await Resume.get(resume_id)
    profile = await Profile.find_one(Profile.user_id == resume.user_id)
    portfolio = await Portfolio.find_one(Portfolio.user_id == resume.user_id)
    return resume, profile, portfolio


BEANIE_DOCUMENT_MODELS = [
    User,
    AuthActionToken,
    AuthIdentity,
    OAuthNonce,
    RefreshTokenSession,
    ResumeJob,
    Resume,
    CoverLetter,
    Profile,
    Portfolio,
    PortfolioSiteToken,
    AgentAccessToken,
    JobApplication,
    PortfolioWebsite,
    PortfolioEvent,
    PortfolioChatConversation,
    InboundEmail,
    UnknownEmailSender,
    LegalDocumentVersion,
    LegalAcceptance,
    AbuseReport,
    ModerationAuditEvent,
    AccountExportRequest,
    AccountDeletionRequest,
]

_test_mongo_client: AsyncMongoMockClient | None = None


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def mock_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provide stable test environment variables."""
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DEBUG", "True")
    monkeypatch.setenv("MONGODB_URI", "mongodb://localhost:27017")
    monkeypatch.setenv("MONGODB_DATABASE", "test_db")
    monkeypatch.setenv("STORAGE_PROVIDER", "local")
    monkeypatch.setenv("JWT_SECRET_KEY", "test_secret_key_for_jwt_signing_32chars")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv(
        "APPLICATION_DATA_ENCRYPTION_KEY",
        "TgZeYVef4KUoP8PcgdoEnEOD1O7G-OhprF7S_GPksx0=",
    )
    from pydantic import SecretStr

    from config.settings import settings

    monkeypatch.setattr(
        settings.auth,
        "application_data_encryption_key",
        SecretStr("TgZeYVef4KUoP8PcgdoEnEOD1O7G-OhprF7S_GPksx0="),
    )
    monkeypatch.setenv("AWS_BUCKET", "yarba-local")


@pytest.fixture(autouse=True)
def clear_rate_limit_store() -> None:
    """Rate limit counters are process-global; reset them between tests."""
    RATE_LIMIT_STORE.clear()
    yield
    RATE_LIMIT_STORE.clear()


@pytest.fixture
async def beanie_db() -> AsyncIterator[AsyncMongoMockClient]:
    """Initialize Beanie against an in-memory MongoDB mock."""
    global _test_mongo_client
    _test_mongo_client = AsyncMongoMockClient()
    await init_beanie(
        database=_test_mongo_client["test_db"],
        document_models=BEANIE_DOCUMENT_MODELS,
    )
    await LegalService().ensure_documents_seeded()
    yield _test_mongo_client
    # Always clear via the mock client handle — never model.get_pymongo_collection(),
    # which follows Beanie's global connection and could point at a real database
    # if app lifespan re-initialized Beanie during the test.
    test_db = _test_mongo_client["test_db"]
    for model in BEANIE_DOCUMENT_MODELS:
        await test_db[model.Settings.name].delete_many({})
    _test_mongo_client = None


@pytest.fixture
async def test_user(beanie_db: AsyncMongoMockClient) -> User:
    user = make_user()
    await user.insert()
    return user


@pytest.fixture
async def test_profile(test_user: User, beanie_db: AsyncMongoMockClient) -> Profile:
    profile = make_profile(user_id=test_user.id)
    await profile.insert()
    return profile


@pytest.fixture
async def test_portfolio(
    test_user: User, test_profile: Profile, beanie_db: AsyncMongoMockClient
) -> Portfolio:
    portfolio = make_portfolio(user_id=test_user.id, profile_id=test_profile.id)
    await portfolio.insert()
    return portfolio


@pytest.fixture
async def test_resume(
    test_user: User,
    test_profile: Profile,
    test_portfolio: Portfolio,
    beanie_db: AsyncMongoMockClient,
) -> Resume:
    resume = make_resume(
        user_id=test_user.id,
        profile_id=test_profile.id,
        portfolio_id=test_portfolio.id,
    )
    await resume.insert()
    return resume


@pytest.fixture
async def test_cover_letter(
    test_user: User,
    test_profile: Profile,
    test_portfolio: Portfolio,
    test_resume: Resume,
    beanie_db: AsyncMongoMockClient,
) -> CoverLetter:
    cover_letter = make_cover_letter(
        user_id=test_user.id,
        profile_id=test_profile.id,
        portfolio_id=test_portfolio.id,
        resume_id=test_resume.id,
    )
    await cover_letter.insert()
    return cover_letter


@pytest.fixture
def app() -> FastAPI:
    return fastapi_app


async def _mock_init_db() -> AsyncMongoMockClient:
    """Reuse the same mongomock client as test fixtures (app lifespan calls init_db)."""
    global _test_mongo_client
    if _test_mongo_client is None:
        _test_mongo_client = AsyncMongoMockClient()
        await init_beanie(
            database=_test_mongo_client["test_db"],
            document_models=BEANIE_DOCUMENT_MODELS,
        )
    return _test_mongo_client


@pytest.fixture
async def async_client(
    test_user: User,
    test_profile: Profile,
    test_portfolio: Portfolio,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[AsyncClient]:
    """HTTP client with mocked DB startup and authenticated user."""

    async def _populate_resume_text(resume_id) -> None:
        resume = await Resume.get(resume_id)
        if resume:
            resume.content = {"summary": "Generated test content"}
            await resume.save()

    mock_resume_generation = AsyncMock(spec=ResumeGenerationService)
    mock_resume_generation.generate_resume_content = AsyncMock()
    mock_resume_generation.generate_cover_letter = AsyncMock()
    mock_resume_generation.generate_resume_textual_content = AsyncMock(
        side_effect=_populate_resume_text
    )
    mock_resume_generation.compile_pdf = AsyncMock(return_value=b"%PDF-1.4")
    mock_resume_generation.get_resume_data = AsyncMock(side_effect=_resume_data_bundle)

    async def _populate_cover_letter(cover_letter_id) -> None:
        cover_letter = await CoverLetter.get(cover_letter_id)
        if cover_letter:
            cover_letter.content = "Generated cover letter content"
            await cover_letter.save()

    mock_cover_letter_generation = AsyncMock()
    mock_cover_letter_generation.generate_cover_letter_content = AsyncMock(
        side_effect=_populate_cover_letter
    )
    mock_cover_letter_generation.generate_pdf = AsyncMock(return_value=b"%PDF-1.4")

    monkeypatch.setattr("api.main.init_db", _mock_init_db)
    monkeypatch.setattr("core.database.init.init_db", _mock_init_db)

    async def override_active_user() -> User:
        return test_user

    fastapi_app.dependency_overrides[get_current_user] = override_active_user
    fastapi_app.dependency_overrides[get_current_active_user] = override_active_user
    fastapi_app.dependency_overrides[get_resume_generation_service] = lambda: (
        mock_resume_generation
    )
    fastapi_app.dependency_overrides[get_cover_letter_generation_service] = lambda: (
        mock_cover_letter_generation
    )

    transport = ASGITransport(app=fastapi_app)
    async with fastapi_app.router.lifespan_context(fastapi_app):
        # Re-seed after lifespan init_db so API services see the same database state
        if await User.get(test_user.id) is None:
            await test_user.insert()
        if await Profile.find_one(Profile.user_id == test_user.id) is None:
            profile = make_profile(user_id=test_user.id)
            await profile.insert()
        if await Portfolio.find_one(Portfolio.user_id == test_user.id) is None:
            profile_doc = await Profile.find_one(Profile.user_id == test_user.id)
            portfolio = make_portfolio(user_id=test_user.id, profile_id=profile_doc.id)
            await portfolio.insert()

        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client

    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer test_token"}
