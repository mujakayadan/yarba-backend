"""Unit tests for modern 2-tier LLM configuration, fast-tier routing, and retired-model auto-upgrade."""

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import litellm
import pytest
from beanie import PydanticObjectId
from pydantic import BaseModel

from config.settings import LLMSettings, settings
from core.schemas.job_schemas import JobInfoSchema
from core.services import llm_service as llm_service_module
from core.services.job_service import JobService
from core.services.llm_service import LLMService, is_retired_model
from core.services.portfolio_bullet_service import (
    PortfolioBulletService,
    _BulletsLLMOutput,
)


class _DummyOutput(BaseModel):
    value: str


def _make_profile(model_name: str | None = None, temperature: float | None = None):
    profile = MagicMock()
    profile.user_id = PydanticObjectId()
    llm_prefs: dict[str, object] = {}
    if model_name is not None:
        llm_prefs["model_name"] = model_name
    if temperature is not None:
        llm_prefs["temperature"] = temperature
    profile.system_preferences = MagicMock(llm=llm_prefs)
    profile.api_keys = {}
    return profile


def _patch_profile_lookup(monkeypatch: pytest.MonkeyPatch, profile: MagicMock) -> None:
    """Patch Profile in llm_service so tests are order-independent without Beanie init."""
    mock_profile_cls = MagicMock()
    mock_profile_cls.user_id = MagicMock()
    mock_profile_cls.find_one = AsyncMock(return_value=profile)
    monkeypatch.setattr(llm_service_module, "Profile", mock_profile_cls)


def _make_mock_response(content: str = '{"value": "ok"}') -> MagicMock:
    response = MagicMock()
    response.choices = [MagicMock(message=MagicMock(content=content, tool_calls=None))]
    response.usage = None
    return response


class TestLLMSettingsModernStack:
    """Verify 2-tier settings defaults, env var aliases, and LiteLLM model_cost coverage."""

    def test_default_and_fast_models(self) -> None:
        assert settings.llm.default_model == "gpt-6.2-sol"
        assert settings.llm.fast_model == "gpt-6-luna"

    def test_env_var_overrides(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LLM_DEFAULT_MODEL", "gpt-6.1-terra")
        monkeypatch.setenv("LLM_FAST_MODEL", "gemini/gemini-3.1-flash-lite")
        cfg = LLMSettings()
        assert cfg.default_model == "gpt-6.1-terra"
        assert cfg.fast_model == "gemini/gemini-3.1-flash-lite"

    def test_legacy_default_model_env_alias(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("LLM_DEFAULT_MODEL", raising=False)
        monkeypatch.setenv("DEFAULT_MODEL", "claude-sonnet-5-5")
        cfg = LLMSettings()
        assert cfg.default_model == "claude-sonnet-5-5"

    def test_json_compatible_models_are_modern_and_recognized_by_litellm(self) -> None:
        expected = {
            "gpt-6.2-sol",
            "gpt-6.1-terra",
            "gpt-6-luna",
            "gemini/gemini-3.1-flash-lite",
            "gemini/gemini-3.8-flash",
            "claude-haiku-5-5",
            "claude-sonnet-5-5",
        }
        configured = set(settings.llm.json_compatible_models)
        assert expected.issubset(configured)
        for retired in (
            "gpt-4",
            "gpt-4-turbo",
            "gpt-4o",
            "gpt-4.1-mini-2025-04-14",
            "claude-3-opus",
            "claude-3-sonnet",
            "gemini-1.5-pro",
        ):
            assert retired not in configured
        for model_id in expected:
            assert model_id in litellm.model_cost, (
                f"{model_id} missing from litellm.model_cost"
            )

    def test_llm_service_defaults_to_settings_default_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings.llm, "default_model", "gpt-6.1-terra")
        llm = LLMService()
        assert llm.model == "gpt-6.1-terra"


class TestRetiredModelAutoUpgrade:
    """Verify retired MongoDB profile models transparently upgrade to modern defaults."""

    @pytest.mark.parametrize(
        "retired_model",
        [
            "gpt-4",
            "gpt-4-turbo",
            "gpt-4o",
            "gpt-4o-mini",
            "gpt-4.1",
            "gpt-4.1-mini-2025-04-14",
            "gpt-5",
            "gpt-5-mini",
            "gpt-5-nano",
            "o3",
            "o3-mini",
            "openai/gpt-4.1",
            "GPT-4.1",
        ],
    )
    def test_is_retired_model_true(self, retired_model: str) -> None:
        assert is_retired_model(retired_model) is True

    @pytest.mark.parametrize(
        "modern_model",
        [
            "gpt-6.2-sol",
            "gpt-6.1-terra",
            "gpt-6-luna",
            "gpt-5.4",
            "gpt-5.4-mini",
            "claude-sonnet-5-5",
            "claude-haiku-5-5",
            "gemini/gemini-3.8-flash",
            "gemini/gemini-3.1-flash-lite",
            None,
            "",
        ],
    )
    def test_is_retired_model_false(self, modern_model: str | None) -> None:
        assert is_retired_model(modern_model) is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "retired_model",
        [
            "gpt-4.1",
            "gpt-4o",
            "gpt-4o-mini",
            "gpt-4",
            "gpt-4-turbo",
            "gpt-5",
            "gpt-5-mini",
            "gpt-5-nano",
            "o3-mini",
        ],
    )
    async def test_resolve_user_config_upgrades_retired_model_with_log(
        self,
        retired_model: str,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        profile = _make_profile(model_name=retired_model)
        _patch_profile_lookup(monkeypatch, profile)

        llm = LLMService()
        with caplog.at_level(logging.INFO):
            resolved_model, _, _ = await llm._resolve_user_runtime_config(
                profile.user_id
            )

        assert resolved_model == settings.llm.default_model
        assert any(
            retired_model in rec.getMessage()
            and settings.llm.default_model in rec.getMessage()
            for rec in caplog.records
        )

    @pytest.mark.asyncio
    async def test_resolve_user_config_preserves_modern_user_override(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        profile = _make_profile(model_name="claude-sonnet-5-5", temperature=0.4)
        _patch_profile_lookup(monkeypatch, profile)

        llm = LLMService()
        resolved_model, resolved_temp, _ = await llm._resolve_user_runtime_config(
            profile.user_id
        )
        assert resolved_model == "claude-sonnet-5-5"
        assert resolved_temp == 0.4


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["gpt-6.2-sol", "gpt-6-luna", "openai/gpt-6.1-terra"])
@patch("core.services.llm_service.acompletion", new_callable=AsyncMock)
async def test_gpt6_uses_model_sampling(
    mock_acompletion: AsyncMock, model: str
) -> None:
    mock_acompletion.return_value = _make_mock_response('{"value": "ok"}')
    await LLMService().get_structured_completion(
        prompt="Extract", schema_model=_DummyOutput, model=model, temperature=0.1
    )
    assert "temperature" not in mock_acompletion.await_args.kwargs


class TestFastTierModelRouting:
    """Verify 2-tier routing between default_model and fast_model."""

    @pytest.mark.asyncio
    @patch("core.services.llm_service.acompletion", new_callable=AsyncMock)
    async def test_fast_tier_without_user_routes_to_fast_model(
        self, mock_acompletion: AsyncMock
    ) -> None:
        mock_acompletion.return_value = _make_mock_response("hello")
        llm = LLMService()
        await llm.get_chat_completion(
            messages=[{"role": "user", "content": "hi"}],
            tier="fast",
        )
        assert mock_acompletion.await_args.kwargs["model"] == settings.llm.fast_model

    @pytest.mark.asyncio
    @patch("core.services.llm_service.acompletion", new_callable=AsyncMock)
    async def test_fast_tier_with_default_or_retired_profile_routes_to_fast_model(
        self,
        mock_acompletion: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        mock_acompletion.return_value = _make_mock_response('{"value": "ok"}')
        llm = LLMService()
        llm.check_usage_limits = AsyncMock(return_value={"can_use": True})

        for saved_model in (None, settings.llm.default_model, "gpt-4.1", "gpt-5-mini"):
            profile = _make_profile(model_name=saved_model)
            _patch_profile_lookup(monkeypatch, profile)
            await llm.get_structured_completion(
                prompt="Extract",
                schema_model=_DummyOutput,
                tier="fast",
                user_id=str(profile.user_id),
            )
            assert (
                mock_acompletion.await_args.kwargs["model"] == settings.llm.fast_model
            )

    @pytest.mark.asyncio
    @patch("core.services.llm_service.acompletion", new_callable=AsyncMock)
    async def test_fast_tier_honors_explicit_modern_user_override(
        self,
        mock_acompletion: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        mock_acompletion.return_value = _make_mock_response("ok")
        profile = _make_profile(model_name="gemini/gemini-3.8-flash")
        _patch_profile_lookup(monkeypatch, profile)

        llm = LLMService()
        llm.check_usage_limits = AsyncMock(return_value={"can_use": True})
        await llm.get_chat_completion(
            messages=[{"role": "user", "content": "hi"}],
            tier="fast",
            user_id=str(profile.user_id),
        )
        assert mock_acompletion.await_args.kwargs["model"] == "gemini/gemini-3.8-flash"

    @pytest.mark.asyncio
    @patch("core.services.llm_service.acompletion", new_callable=AsyncMock)
    async def test_explicit_model_arg_overrides_tier_and_profile(
        self,
        mock_acompletion: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        mock_acompletion.return_value = _make_mock_response("ok")
        profile = _make_profile(model_name="claude-sonnet-5-5")
        _patch_profile_lookup(monkeypatch, profile)

        llm = LLMService()
        llm.check_usage_limits = AsyncMock(return_value={"can_use": True})
        await llm.get_completion(
            prompt="hi",
            model="gpt-6.1-terra",
            tier="fast",
            user_id=str(profile.user_id),
        )
        assert mock_acompletion.await_args.kwargs["model"] == "gpt-6.1-terra"


class TestUtilityCallersUseFastTier:
    """Verify lightweight utility services request tier='fast'."""

    @pytest.mark.asyncio
    async def test_job_service_extract_job_info_uses_fast_tier(self) -> None:
        mock_llm = MagicMock(spec=LLMService)
        mock_llm.get_structured_completion = AsyncMock(
            return_value=(
                JobInfoSchema(company_name="Acme", job_title="Engineer"),
                None,
            )
        )
        mock_prompts = MagicMock()
        mock_prompts.format_prompt = AsyncMock(return_value="formatted prompt")

        svc = JobService(llm_service=mock_llm, prompt_service=mock_prompts)
        info = await svc.extract_job_info("Acme is hiring an Engineer.")

        assert info == {"company_name": "Acme", "job_title": "Engineer"}
        assert mock_llm.get_structured_completion.await_args.kwargs["tier"] == "fast"

    @pytest.mark.asyncio
    async def test_portfolio_bullet_service_uses_fast_tier(self) -> None:
        mock_llm = MagicMock(spec=LLMService)
        mock_llm.get_structured_completion = AsyncMock(
            return_value=(
                _BulletsLLMOutput(
                    bullets=[
                        "Built an automated FastAPI service with Redis caching to cut response latency by 40%."
                    ]
                ),
                None,
            )
        )
        svc = PortfolioBulletService(llm_service=mock_llm)

        await svc.polish_bullets(
            entry_title="Backend Engineer",
            bullets=["Built FastAPI service with Redis caching cutting latency 40%."],
        )
        assert mock_llm.get_structured_completion.await_args.kwargs["tier"] == "fast"

        await svc.draft_bullets_from_context(
            entry_title="YARBA",
            raw_context="Built FastAPI service with Redis caching cutting latency 40%.",
        )
        assert mock_llm.get_structured_completion.await_args.kwargs["tier"] == "fast"
