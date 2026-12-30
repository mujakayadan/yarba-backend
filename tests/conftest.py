"""Shared pytest fixtures for the Yarba backend test suite."""

from __future__ import annotations

import os
import secrets
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import AsyncMock

os.environ["AI_GATEWAY_API_KEY"] = secrets.token_urlsafe()
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("APP_ENV", "test")
os.environ["DATABASE_URL"] = os.getenv(
    "TEST_DATABASE_URL", "postgresql://localhost/yarba_test"
)
os.environ.setdefault("STORAGE_PROVIDER", "local")

import pytest
from httpx import ASGITransport, AsyncClient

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
from core.models.cover_letter import CoverLetter
from core.models.portfolio import Portfolio
from core.models.profile import Profile
from core.models.resume import Resume
from core.models.user import User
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
    profile = await Profile.find_one(Profile.table.c.user_id == resume.user_id)
    portfolio = await Portfolio.find_one(Portfolio.table.c.user_id == resume.user_id)
    return resume, profile, portfolio


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def mock_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provide stable test environment variables."""
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DEBUG", "True")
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


@pytest.fixture(scope="session")
async def schema():
    from core.database.init import engine
    from core.database.tables import metadata

    if engine.url.database != "yarba_test" or engine.url.host not in {
        "127.0.0.1",
        "localhost",
    }:
        raise RuntimeError("Tests require local yarba_test")
    from uuid import uuid4

    from sqlalchemy.schema import CreateSchema, DropSchema

    scope = "test_" + uuid4().hex
    engine.update_execution_options(schema_translate_map={None: scope})
    async with engine.begin() as conn:
        await conn.execute(CreateSchema(scope))
        await conn.run_sync(metadata.create_all)
    yield scope
    async with engine.begin() as conn:
        await conn.execute(DropSchema(scope, cascade=True))
    await engine.dispose()


@pytest.fixture
async def postgres_db(schema):
    from sqlalchemy import text

    from core.database.init import engine
    from core.database.tables import metadata

    async with engine.begin() as conn:
        await conn.execute(
            text("TRUNCATE " + ",".join(f"{schema}.{name}" for name in metadata.tables))
        )
    from core.services.legal_service import LegalService

    await LegalService().ensure_documents_seeded()
    return engine


@pytest.fixture
async def test_user(postgres_db) -> User:
    user = make_user()
    await user.insert()
    return user


@pytest.fixture
async def test_profile(test_user: User, postgres_db) -> Profile:
    profile = make_profile(user_id=test_user.id)
    await profile.insert()
    return profile


@pytest.fixture
async def test_portfolio(
    test_user: User, test_profile: Profile, postgres_db
) -> Portfolio:
    portfolio = make_portfolio(user_id=test_user.id, profile_id=test_profile.id)
    await portfolio.insert()
    return portfolio


@pytest.fixture
async def test_resume(
    test_user: User,
    test_profile: Profile,
    test_portfolio: Portfolio,
    postgres_db,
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
    postgres_db,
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
        if await Profile.find_one(Profile.table.c.user_id == test_user.id) is None:
            profile = make_profile(user_id=test_user.id)
            await profile.insert()
        if await Portfolio.find_one(Portfolio.table.c.user_id == test_user.id) is None:
            profile_doc = await Profile.find_one(
                Profile.table.c.user_id == test_user.id
            )
            portfolio = make_portfolio(user_id=test_user.id, profile_id=profile_doc.id)
            await portfolio.insert()

        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client

    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer test_token"}


if sys.platform == "win32":

    def pytest_asyncio_loop_factories():
        import asyncio

        return {"selector": asyncio.SelectorEventLoop}
