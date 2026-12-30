"""Tests for LLM service."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.database.record import RecordId
from core.models.profile import Profile
from core.services.llm_service import LLMService


@pytest.fixture
def sample_profile():
    user_id = RecordId()
    profile = MagicMock()
    profile.user_id = user_id
    profile.email = "test@example.com"
    profile.system_preferences = MagicMock(llm={})
    profile.api_keys = {}
    return profile


@pytest.mark.asyncio
@patch("core.services.llm_service.litellm")
async def test_llm_init(mock_litellm):
    llm = LLMService()
    assert llm.model == "gpt-6.2-sol"
    assert llm.temperature == 0.1

    llm = LLMService(
        model="custom-model",
        temperature=0.7,
    )
    assert llm.model == "custom-model"
    assert llm.temperature == 0.7


@pytest.mark.asyncio
@patch("core.services.llm_service.litellm")
async def test_configure_for_user(
    mock_litellm, postgres_db, sample_profile, monkeypatch
):
    user_id = sample_profile.user_id
    find_mock = AsyncMock(return_value=sample_profile)
    monkeypatch.setattr(Profile, "find_one", find_mock)

    llm = LLMService()
    await llm.configure_for_user(user_id)

    find_mock.assert_awaited_once()


@pytest.mark.asyncio
@patch("core.services.llm_service.acompletion", new_callable=AsyncMock)
@patch("core.services.llm_service.litellm")
async def test_get_completion(mock_litellm, mock_acompletion, sample_profile):
    mock_response = MagicMock()
    mock_response.choices = [MagicMock(message=MagicMock(content='{"ok": true}'))]
    mock_response.usage = MagicMock(
        prompt_tokens=10, completion_tokens=5, total_tokens=15
    )
    mock_acompletion.return_value = mock_response

    llm = LLMService()
    llm.check_usage_limits = AsyncMock(return_value={"can_use": True})
    result = await llm.get_completion(
        prompt="Hello",
        user_id=str(sample_profile.user_id),
        tags=["test"],
    )

    assert "llm_output" in result
    mock_acompletion.assert_awaited()


@pytest.mark.asyncio
@patch("core.services.llm_service.acompletion", new_callable=AsyncMock)
@patch("core.services.llm_service.litellm")
async def test_get_completion_json_mode(mock_litellm, mock_acompletion, sample_profile):
    mock_response = MagicMock()
    mock_response.choices = [
        MagicMock(
            message=MagicMock(
                content='{"personal_information": {"full_name": "Test", "email": "a@b.com"}, '
                '"sections": [{"title": "Summary", "layout": "summary", "text": "Summary"}]}'
            )
        )
    ]
    mock_response.usage = MagicMock(
        prompt_tokens=10, completion_tokens=50, total_tokens=60
    )
    mock_acompletion.return_value = mock_response

    llm = LLMService()
    llm.check_usage_limits = AsyncMock(return_value={"can_use": True})
    result = await llm.get_completion(
        prompt="Generate resume JSON",
        user_id=str(sample_profile.user_id),
        json_response=True,
    )

    assert "llm_output" in result


@pytest.mark.asyncio
@patch("core.services.llm_service.acompletion", new_callable=AsyncMock)
async def test_gateway_routes_structured_requests_and_charges_serving_model(
    mock_acompletion,
):
    from pydantic import BaseModel

    class Example(BaseModel):
        ok: bool

    response = MagicMock(model="google/gemini-3.8-flash")
    response.choices = [
        MagicMock(message=MagicMock(content='{"ok":true}', tool_calls=[]))
    ]
    response.usage = MagicMock(
        prompt_tokens=2, completion_tokens=3, total_tokens=5, cost=0
    )
    mock_acompletion.return_value = response
    service = LLMService()
    service._track_usage = AsyncMock()
    service.check_usage_limits = AsyncMock(return_value={"can_use": True})
    service._resolve_user_runtime_config = AsyncMock(
        return_value=("claude-sonnet-5-5", 0.1)
    )
    parsed, _ = await service.get_structured_completion(
        prompt="check", schema_model=Example, user_id="example"
    )
    assert parsed == Example(ok=True)
    sent = mock_acompletion.await_args.kwargs
    assert sent["api_base"] == "https://ai-gateway.vercel.sh/v1"
    assert sent["model"] == "openai/anthropic/claude-sonnet-5.5"
    assert sent["response_format"] is Example
    assert sent["extra_body"]["providerOptions"]["gateway"] == {
        "zeroDataRetention": True,
        "models": ["google/gemini-3.8-flash"],
    }
    assert service._track_usage.await_args.kwargs["model"] == response.model


def test_gateway_rejects_unknown_models_and_missing_credentials(monkeypatch):
    from config.settings import settings
    from core.services.ai_gateway import gateway_options

    with pytest.raises(ValueError):
        gateway_options("arbitrary/provider")
    monkeypatch.setattr(settings.llm, "gateway_api_key", None)
    with pytest.raises(RuntimeError):
        gateway_options("gpt-6-luna")
