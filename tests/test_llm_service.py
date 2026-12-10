"""Tests for LLM service."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from beanie import PydanticObjectId

from core.models.profile import Profile
from core.services.llm_service import LLMService


@pytest.fixture
def sample_profile():
    user_id = PydanticObjectId()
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
    assert llm.model == "gpt-4.1"
    assert llm.temperature == 0.1

    llm = LLMService(
        model="custom-model",
        temperature=0.7,
    )
    assert llm.model == "custom-model"
    assert llm.temperature == 0.7


@pytest.mark.asyncio
@patch("core.services.llm_service.litellm")
async def test_configure_for_user(mock_litellm, beanie_db, sample_profile, monkeypatch):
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
                '"career_summary": {"job_title": "Engineer", "default_summary": "Summary"}, '
                '"skills": [], "work_experience": [], "education": [], '
                '"projects": [], "publications": [], "awards": []}'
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
@pytest.mark.parametrize(
    "model_name",
    ["claude-sonnet-4-20250514", "claude-3-5-sonnet-20241022", "gpt-4.1"],
)
@patch("core.services.llm_service.acompletion", new_callable=AsyncMock)
@patch("core.services.llm_service.litellm")
async def test_prompt_caching_enabled_for_supported_models(
    mock_litellm, mock_acompletion, model_name
):
    mock_response = MagicMock()
    mock_response.choices = [MagicMock(message=MagicMock(content="ok"))]
    mock_response.usage = None
    mock_acompletion.return_value = mock_response

    llm = LLMService(model=model_name)
    llm.check_usage_limits = AsyncMock(return_value={"can_use": True})
    await llm.get_completion(
        prompt="User prompt",
        system_prompt="System instructions",
        cache_system_prompt=True,
    )

    sent_messages = mock_acompletion.await_args.kwargs["messages"]
    assert sent_messages[0] == {
        "role": "system",
        "content": [
            {
                "type": "text",
                "text": "System instructions",
                "cache_control": {"type": "ephemeral"},
            }
        ],
    }
    assert sent_messages[1] == {"role": "user", "content": "User prompt"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model_name", "cache_flag"),
    [
        ("gemini/gemini-2.5-flash", True),
        ("mistral-large-latest", True),
        ("custom-local-model", True),
        ("claude-sonnet-4-20250514", False),
    ],
)
@patch("core.services.llm_service.acompletion", new_callable=AsyncMock)
@patch("core.services.llm_service.litellm")
async def test_prompt_caching_fallback_to_plain_strings(
    mock_litellm, mock_acompletion, model_name, cache_flag
):
    mock_response = MagicMock()
    mock_response.choices = [MagicMock(message=MagicMock(content="ok"))]
    mock_response.usage = None
    mock_acompletion.return_value = mock_response

    llm = LLMService(model=model_name)
    llm.check_usage_limits = AsyncMock(return_value={"can_use": True})
    original_messages = [
        {"role": "system", "content": "System instructions"},
        {"role": "user", "content": "User prompt"},
    ]
    await llm.get_chat_completion(
        messages=original_messages,
        cache_system_prompt=cache_flag,
    )

    sent_messages = mock_acompletion.await_args.kwargs["messages"]
    assert sent_messages == original_messages
