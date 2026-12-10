"""Tests for inbound email webhooks."""

import base64
import hashlib
import hmac
import json
from unittest.mock import AsyncMock

import pytest
from fastapi import status
from httpx import AsyncClient

from core.models.inbound_email import InboundEmail

TEST_WEBHOOK_SECRET = (
    "whsec_" + base64.b64encode(b"test-webhook-secret-32bytes-ok!!").decode()
)


def _sign_webhook(payload_bytes: bytes, secret: str) -> dict[str, str]:
    raw_secret = secret[6:] if secret.startswith("whsec_") else secret
    secret_bytes = base64.b64decode(raw_secret)
    msg_id = "msg_test_webhook_1"
    timestamp = "1700000000"
    signed = f"{msg_id}.{timestamp}.{payload_bytes.decode('utf-8')}"
    sig = base64.b64encode(
        hmac.new(secret_bytes, signed.encode("utf-8"), hashlib.sha256).digest()
    ).decode("utf-8")
    return {
        "Content-Type": "application/json",
        "svix-id": msg_id,
        "svix-timestamp": timestamp,
        "svix-signature": f"v1,{sig}",
    }


@pytest.fixture
def configure_webhook_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    from config.settings import settings

    monkeypatch.setattr(
        settings.resend.webhook_secret,
        "get_secret_value",
        lambda: TEST_WEBHOOK_SECRET,
    )


@pytest.fixture
def enable_email_webhook(monkeypatch: pytest.MonkeyPatch) -> None:
    from config.settings import settings

    monkeypatch.setattr(settings.features, "enable_email_to_resume", True)


@pytest.mark.asyncio
async def test_resend_webhook_disabled_returns_404(
    async_client: AsyncClient,
    configure_webhook_secret: None,
    monkeypatch: pytest.MonkeyPatch,
):
    from config.settings import settings

    monkeypatch.setattr(settings.features, "enable_email_to_resume", False)
    payload = {
        "type": "email.received",
        "data": {
            "email_id": "email-123",
            "from": "user@example.com",
            "to": ["inbound@resend.dev"],
            "subject": "Job posting",
        },
    }
    raw = json.dumps(payload).encode("utf-8")
    response = await async_client.post(
        "/api/v1/webhooks/resend",
        content=raw,
        headers=_sign_webhook(raw, TEST_WEBHOOK_SECRET),
    )
    assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.asyncio
async def test_resend_webhook_missing_secret_fails_closed(
    async_client: AsyncClient,
    enable_email_webhook: None,
    monkeypatch: pytest.MonkeyPatch,
):
    from config.settings import settings

    monkeypatch.setattr(settings.resend.webhook_secret, "get_secret_value", lambda: "")
    raw = json.dumps({"type": "email.sent", "data": {"email_id": "email-123"}}).encode(
        "utf-8"
    )
    response = await async_client.post(
        "/api/v1/webhooks/resend",
        content=raw,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE


@pytest.mark.asyncio
async def test_resend_webhook_invalid_json_returns_400(
    async_client: AsyncClient,
    enable_email_webhook: None,
    configure_webhook_secret: None,
):
    raw = b"{not-valid-json"
    response = await async_client.post(
        "/api/v1/webhooks/resend",
        content=raw,
        headers=_sign_webhook(raw, TEST_WEBHOOK_SECRET),
    )
    assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.asyncio
async def test_resend_webhook_accepts_email_received(
    async_client: AsyncClient,
    enable_email_webhook: None,
    configure_webhook_secret: None,
    monkeypatch: pytest.MonkeyPatch,
):
    captured: list[str] = []

    async def fake_job(email_id: str) -> None:
        captured.append(email_id)

    monkeypatch.setattr(
        "api.routers.webhooks._run_inbound_email_job",
        fake_job,
    )

    payload = {
        "type": "email.received",
        "data": {
            "email_id": "email-abc-123",
            "from": "user@example.com",
            "to": ["inbound@resend.dev"],
            "subject": "Senior Engineer role",
        },
    }
    raw = json.dumps(payload).encode("utf-8")
    response = await async_client.post(
        "/api/v1/webhooks/resend",
        content=raw,
        headers=_sign_webhook(raw, TEST_WEBHOOK_SECRET),
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["status"] == "accepted"
    assert captured == ["email-abc-123"]


@pytest.mark.asyncio
async def test_resend_webhook_ignores_other_events(
    async_client: AsyncClient,
    enable_email_webhook: None,
    configure_webhook_secret: None,
):
    raw = json.dumps({"type": "email.sent", "data": {"email_id": "email-123"}}).encode(
        "utf-8"
    )
    response = await async_client.post(
        "/api/v1/webhooks/resend",
        content=raw,
        headers=_sign_webhook(raw, TEST_WEBHOOK_SECRET),
    )
    assert response.status_code == status.HTTP_200_OK
    assert response.json()["status"] == "ignored"


@pytest.mark.asyncio
async def test_email_resume_service_skips_duplicate(
    beanie_db,
    enable_email_webhook: None,
):
    from core.services.email_resume_service import EmailResumeService

    mock_resend = AsyncMock()
    mock_resend.get_received_email = AsyncMock()

    service = EmailResumeService(
        user_repository=AsyncMock(),
        profile_service=AsyncMock(),
        portfolio_service=AsyncMock(),
        resume_service=AsyncMock(),
        resume_generation_service=AsyncMock(),
        resend_client=mock_resend,
    )

    assert await service.claim_inbound_email("dup-id", "user@example.com") is True
    assert await service.claim_inbound_email("dup-id", "user@example.com") is False

    await service.process_inbound_email("dup-id")
    mock_resend.get_received_email.assert_not_called()

    record = await InboundEmail.find_one(InboundEmail.email_id == "dup-id")
    assert record is not None
