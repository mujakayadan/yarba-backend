"""Tests for Wave 1 prod-safety guardrails, security fixes, and bug fixes."""

from __future__ import annotations

import socket
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch

import jwt
import pytest
from beanie import PydanticObjectId
from fastapi import HTTPException, status
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from api.main import app as fastapi_app
from api.schemas.cover_letter import CoverLetterUpdate
from api.schemas.resume import ResumeUpdate
from config.settings import AuthSettings, DatabaseSettings, Settings, settings
from core.exceptions.base import DeploymentException
from core.job_extractor.url_utils import validate_safe_external_url
from core.latex.utils.safety import sanitize_latex
from core.models.cover_letter import CoverLetter
from core.models.portfolio import Portfolio
from core.models.portfolio_website import PortfolioWebsite
from core.models.resume import Resume
from core.repositories.profile_repository import ProfileRepository
from core.repositories.resume_repository import ResumeRepository
from core.repositories.user_repository import UserRepository
from core.services.llm_service import LLMService
from core.services.portfolio_website_service import PortfolioWebsiteService
from core.services.resume_service import ResumeService
from tests.factories import make_user
from utils.storage import LocalStorageProvider


def test_resume_update_ignores_resume_pdf_key() -> None:
    payload = ResumeUpdate.model_validate(
        {"title": "Updated", "resume_pdf_key": "resumes/victim.pdf"}
    )
    dumped = payload.model_dump(exclude_unset=True)
    assert "resume_pdf_key" not in dumped
    assert dumped == {"title": "Updated"}


@pytest.mark.asyncio
async def test_resume_service_update_resume_enforces_allowlist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resume = Resume(
        id=PydanticObjectId(),
        user_id=PydanticObjectId(),
        profile_id=PydanticObjectId(),
        portfolio_id=PydanticObjectId(),
        title="Original",
        resume_pdf_key="resumes/original.pdf",
    )
    monkeypatch.setattr(Resume, "save_changes", AsyncMock())
    resume_repo = AsyncMock(spec=ResumeRepository)
    resume_repo.get_by_id = AsyncMock(return_value=resume)
    service = ResumeService(
        resume_repository=resume_repo,
        user_repository=AsyncMock(spec=UserRepository),
    )

    updated = await service.update_resume(
        resume_id=resume.id,
        user_id=resume.user_id,
        update_data={
            "title": "New Title",
            "resume_pdf_key": "resumes/other-user.pdf",
            "user_id": PydanticObjectId(),
        },
    )

    assert updated.title == "New Title"
    assert updated.resume_pdf_key == "resumes/original.pdf"


@pytest.mark.asyncio
async def test_jwt_deactivated_user_rejected(beanie_db) -> None:
    inactive_user = make_user(email="inactive@example.com")
    inactive_user.is_active = False
    await inactive_user.insert()

    token = jwt.encode(
        {"sub": inactive_user.email, "typ": "access"},
        settings.auth.jwt_secret_key.get_secret_value(),
        algorithm=settings.auth.jwt_algorithm,
    )

    fastapi_app.dependency_overrides.clear()
    transport = ASGITransport(app=fastapi_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/api/v1/resumes",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.asyncio
async def test_purpose_scoped_jwt_rejected_for_bearer_auth(beanie_db) -> None:
    active_user = make_user(email="active@example.com")
    await active_user.insert()

    export_token = jwt.encode(
        {"sub": active_user.email, "purpose": "account_export"},
        settings.auth.jwt_secret_key.get_secret_value(),
        algorithm=settings.auth.jwt_algorithm,
    )

    fastapi_app.dependency_overrides.clear()
    transport = ASGITransport(app=fastapi_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/api/v1/resumes",
            headers={"Authorization": f"Bearer {export_token}"},
        )

    assert response.status_code == status.HTTP_401_UNAUTHORIZED


def test_sanitize_latex_preserves_dollar_amounts() -> None:
    result = sanitize_latex("Saved $50K to $10K annually")
    assert result == r"Saved \$50K to \$10K annually"


def test_assert_safe_environment_blocks_prod_targets_in_non_prod(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ALLOW_PROD_ACCESS", raising=False)

    unsafe_db = Settings(
        _env_file=None,
        app_env="local",
        database=DatabaseSettings(
            _env_file=None, url="mongodb://localhost:27017", name="rbt"
        ),
        auth=AuthSettings(_env_file=None, api_base_url="http://localhost:8000"),
        frontend_url="http://localhost:3000",
    )
    with pytest.raises(RuntimeError, match="rbt"):
        unsafe_db.assert_safe_environment()

    unsafe_atlas = Settings(
        _env_file=None,
        app_env="staging",
        database=DatabaseSettings(
            _env_file=None,
            url="mongodb+srv://user:pass@cluster0.example.mongodb.net/",
            name="staging_db",
        ),
        auth=AuthSettings(_env_file=None, api_base_url="http://localhost:8000"),
        frontend_url="http://localhost:3000",
    )
    with pytest.raises(RuntimeError, match="Atlas"):
        unsafe_atlas.assert_safe_environment()

    unsafe_url = Settings(
        _env_file=None,
        app_env="local",
        database=DatabaseSettings(
            _env_file=None, url="mongodb://localhost:27017", name="local_db"
        ),
        auth=AuthSettings(_env_file=None, api_base_url="https://api.yarba.app"),
        frontend_url="http://localhost:3000",
    )
    with pytest.raises(RuntimeError, match="yarba.app"):
        unsafe_url.assert_safe_environment()

    monkeypatch.setenv("ALLOW_PROD_ACCESS", "1")
    unsafe_db.assert_safe_environment()


def test_assert_safe_environment_blocks_unsafe_production_settings() -> None:
    bad_secret_prod = Settings(
        _env_file=None,
        app_env="production",
        debug=False,
        database=DatabaseSettings(
            _env_file=None, url="mongodb://localhost:27017", name="rbt"
        ),
        auth=AuthSettings(_env_file=None, jwt_secret_key=SecretStr("your-secret-key")),
    )
    with pytest.raises(RuntimeError, match="jwt_secret_key"):
        bad_secret_prod.assert_safe_environment()

    debug_prod = Settings(
        _env_file=None,
        app_env="production",
        debug=True,
        database=DatabaseSettings(
            _env_file=None, url="mongodb://localhost:27017", name="rbt"
        ),
        auth=AuthSettings(
            _env_file=None,
            jwt_secret_key=SecretStr("real-prod-secret-32-characters-long"),
        ),
    )
    with pytest.raises(RuntimeError, match="debug"):
        debug_prod.assert_safe_environment()


def test_ssrf_blocks_private_loopback_and_metadata_urls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for blocked in (
        "file:///etc/passwd",
        "http://127.0.0.1:8080/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal",
        "http://localhost:8000/docs",
    ):
        with pytest.raises(ValueError):
            validate_safe_external_url(blocked)

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
        ],
    )
    with pytest.raises(ValueError, match="non-public"):
        validate_safe_external_url("https://rebind.example.com/job")

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    assert validate_safe_external_url("https://example.com/jobs/123") == (
        "https://example.com/jobs/123"
    )


def test_cover_letter_update_blocks_cross_user_relation_fields() -> None:
    schema = CoverLetterUpdate.model_validate(
        {
            "content": "Hello",
            "profile_id": str(PydanticObjectId()),
            "portfolio_id": str(PydanticObjectId()),
            "resume_id": str(PydanticObjectId()),
        }
    )
    dumped = schema.model_dump(exclude_unset=True)
    assert dumped == {"content": "Hello"}


@pytest.mark.asyncio
async def test_cover_letter_pdf_upload_and_delete_pass_flat_kwargs(
    async_client: AsyncClient,
    auth_headers: dict[str, str],
    test_cover_letter: CoverLetter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_storage = MagicMock(
        delete_file=AsyncMock(return_value=True),
        save_cover_letter_pdf=AsyncMock(return_value="cover-letters/uploaded.pdf"),
        get_url=MagicMock(return_value="https://example.com/uploaded.pdf"),
    )
    monkeypatch.setattr(
        "api.routers.cover_letters.get_storage_provider",
        lambda: mock_storage,
    )

    mock_service = AsyncMock()
    mock_service.get_cover_letter_by_id = AsyncMock(return_value=test_cover_letter)
    mock_service.update_cover_letter = AsyncMock(return_value=test_cover_letter)

    from api.dependencies.services import get_cover_letter_service

    fastapi_app.dependency_overrides[get_cover_letter_service] = lambda: mock_service

    upload_resp = await async_client.post(
        f"/api/v1/cover-letters/{test_cover_letter.id}/upload-pdf",
        headers=auth_headers,
        files={
            "file": ("letter.pdf", BytesIO(b"%PDF-1.4 sample"), "application/pdf"),
        },
    )
    assert upload_resp.status_code == status.HTTP_200_OK
    mock_service.update_cover_letter.assert_awaited_with(
        cover_letter_id=test_cover_letter.id,
        user_id=test_cover_letter.user_id,
        cover_letter_pdf_key="cover-letters/uploaded.pdf",
    )

    test_cover_letter.cover_letter_pdf_key = "cover-letters/uploaded.pdf"
    mock_service.update_cover_letter.reset_mock()

    delete_resp = await async_client.delete(
        f"/api/v1/cover-letters/{test_cover_letter.id}/pdf",
        headers=auth_headers,
    )
    assert delete_resp.status_code == status.HTTP_200_OK
    mock_service.update_cover_letter.assert_awaited_with(
        cover_letter_id=test_cover_letter.id,
        user_id=test_cover_letter.user_id,
        cover_letter_pdf_key=None,
    )


@pytest.mark.asyncio
async def test_patch_portfolio_certifications(
    async_client: AsyncClient,
    auth_headers: dict[str, str],
    test_portfolio: Portfolio,
) -> None:
    response = await async_client.patch(
        f"/api/v1/portfolios/{test_portfolio.id}/certifications",
        json=["AWS Solutions Architect", "CKA"],
        headers=auth_headers,
    )
    assert response.status_code == status.HTTP_200_OK
    assert response.json()["certifications"] == ["AWS Solutions Architect", "CKA"]


@pytest.mark.asyncio
async def test_healthz_and_readyz(async_client: AsyncClient) -> None:
    health_resp = await async_client.get("/healthz")
    assert health_resp.status_code == status.HTTP_200_OK
    assert health_resp.json() == {"status": "ok"}

    ready_resp = await async_client.get("/readyz")
    assert ready_resp.status_code == status.HTTP_200_OK
    assert ready_resp.json() == {"status": "ready"}


@pytest.mark.asyncio
async def test_local_storage_blocks_path_traversal() -> None:
    provider = LocalStorageProvider()
    with pytest.raises(HTTPException) as exc_info:
        await provider.get_file("../../etc/passwd")
    assert exc_info.value.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.asyncio
async def test_llm_service_provider_mapping_and_zero_temperature() -> None:
    llm = LLMService(profile_repository=AsyncMock(spec=ProfileRepository))
    assert llm._get_provider_from_model("o3-mini") == "openai"
    assert llm._get_provider_from_model("o1-preview") == "openai"
    assert llm._get_provider_from_model("o4-mini") == "openai"
    assert llm._get_provider_from_model("llama-3.3-70b") == "meta"

    mock_response = MagicMock()
    mock_response.choices = [MagicMock(message=MagicMock(content="ok"))]
    mock_response.usage = MagicMock(
        prompt_tokens=1, completion_tokens=1, total_tokens=2
    )

    with patch(
        "core.services.llm_service.acompletion",
        new_callable=AsyncMock,
        return_value=mock_response,
    ) as mock_acompletion:
        await llm.get_completion(prompt="hi", temperature=0.0)

    call_kwargs = mock_acompletion.await_args.kwargs
    assert call_kwargs["temperature"] == 0.0
    assert call_kwargs["timeout"] == 60


@pytest.mark.asyncio
async def test_sync_deploy_sets_failed_status_on_deployment_exception() -> None:
    website = MagicMock(spec=PortfolioWebsite)
    website.id = PydanticObjectId()
    website.portfolio_id = PydanticObjectId()
    website.user_id = PydanticObjectId()
    website.subdomain = "testsite"
    website.config = MagicMock()
    website.deployment = MagicMock(started_at=None)

    website_repo = AsyncMock()
    website_repo.get_by_id = AsyncMock(return_value=website)
    website_repo.update_deployment_status = AsyncMock(return_value=website)

    portfolio_repo = AsyncMock()
    portfolio_repo.get_by_id = AsyncMock(return_value=MagicMock())

    user_repo = AsyncMock()
    user_repo.get_by_id = AsyncMock(return_value=MagicMock())

    profile_repo = AsyncMock()
    profile_repo.get_by_user_id = AsyncMock(return_value=MagicMock())

    aws_service = AsyncMock()
    aws_service.deploy_website = AsyncMock(side_effect=DeploymentException("S3 down"))

    generator = AsyncMock()
    generator.generate_website = AsyncMock(return_value={"index.html": "<html/>"})

    service = PortfolioWebsiteService(
        website_repository=website_repo,
        portfolio_repository=portfolio_repo,
        user_repository=user_repo,
        profile_repository=profile_repo,
        aws_deployment_service=aws_service,
        website_generator_service=generator,
    )

    with pytest.raises(DeploymentException, match="S3 down"):
        await service._deploy_website_sync(website.id)

    last_call = website_repo.update_deployment_status.await_args_list[-1]
    assert last_call.args[1] == "failed"
    assert last_call.kwargs["error_message"] == "S3 down"
