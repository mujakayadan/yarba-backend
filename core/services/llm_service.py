"""Service for LLM operations using LiteLLM as a unified abstraction layer."""

import asyncio
import json
import re
from datetime import UTC, datetime
from typing import Any, Literal, cast

import litellm
from beanie.odm.fields import PydanticObjectId
from jinja2 import StrictUndefined, Template
from litellm import (
    acompletion,
    completion_cost,
    get_supported_openai_params,
    model_cost,
    supports_response_schema,
)
from litellm.exceptions import (
    APIConnectionError,
    APIError,
    InternalServerError,
    RateLimitError,
    ServiceUnavailableError,
)
from litellm.exceptions import (
    Timeout as LiteLLMTimeout,
)
from litellm.utils import supports_prompt_caching
from pydantic import BaseModel

from config.logging_config import get_logger
from config.settings import settings
from core.models.cover_letter import CoverLetter
from core.models.profile import Profile
from core.models.resume import Resume
from core.utils.object_id import coerce_object_id

logger = get_logger(__name__)

_TRANSIENT_ERRORS: tuple[type[Exception], ...] = (
    RateLimitError,
    APIConnectionError,
    LiteLLMTimeout,
    ServiceUnavailableError,
    InternalServerError,
    TimeoutError,
)

_PROVIDER_KEY_ENV_MAP = {
    "OPENAI_API_KEY": "openai",
    "ANTHROPIC_API_KEY": "anthropic",
    "GEMINI_API_KEY": "google",
    "MISTRAL_API_KEY": "mistral",
    "COHERE_API_KEY": "cohere",
}

LLMTier = Literal["default", "fast"]

_RETIRED_MODEL_EXACT = frozenset({"gpt-4", "gpt-5", "o3"})
_RETIRED_MODEL_PREFIXES = (
    "gpt-4-",
    "gpt-4.",
    "gpt-4o",
    "gpt-5-",
    "o3-",
)


def is_retired_model(model: str | None) -> bool:
    """Return True when *model* matches a retired OpenAI model ID (gpt-4*, gpt-5, o3)."""
    if not model or not isinstance(model, str):
        return False
    normalized = model.strip().lower()
    if normalized.startswith("openai/"):
        normalized = normalized.removeprefix("openai/")
    return normalized in _RETIRED_MODEL_EXACT or normalized.startswith(
        _RETIRED_MODEL_PREFIXES
    )


def _is_transient_error(exc: Exception) -> bool:
    if isinstance(exc, _TRANSIENT_ERRORS):
        return True
    if isinstance(exc, APIError):
        status_code = getattr(exc, "status_code", None)
        return isinstance(status_code, int) and 500 <= status_code < 600
    return False


def _apply_usage_stats(
    usage_obj: Any,
    *,
    tokens_used: int,
    input_tokens: int,
    output_tokens: int,
    cost: float,
    model_name: str,
    operation_type: str,
    now: datetime,
    track_monthly: bool = False,
) -> None:
    usage_obj.total_tokens += tokens_used
    usage_obj.total_input_tokens += input_tokens
    usage_obj.total_output_tokens += output_tokens
    usage_obj.total_cost += cost
    usage_obj.last_used = now

    for bucket, key in (
        (usage_obj.usage_by_model, model_name),
        (usage_obj.usage_by_operation, operation_type),
    ):
        if key not in bucket:
            bucket[key] = {"tokens": 0, "cost": 0.0}
        bucket[key]["tokens"] += tokens_used
        bucket[key]["cost"] += cost

    if track_monthly:
        month_key = now.strftime("%Y-%m")
        usage_obj.current_month_tokens += tokens_used
        usage_obj.current_month_cost += cost
        if month_key not in usage_obj.monthly_history:
            usage_obj.monthly_history[month_key] = {"tokens": 0, "cost": 0.0}
        usage_obj.monthly_history[month_key]["tokens"] += tokens_used
        usage_obj.monthly_history[month_key]["cost"] += cost


class LLMService:
    """Unified stateless LiteLLM client with per-user keys, limits, and usage tracking."""

    def __init__(
        self,
        model: str | None = None,
        temperature: float = 0.1,
        enable_json_validation: bool = True,
    ):
        self.draft: Resume | None = None
        self.model = model or settings.llm.default_model
        self.temperature = temperature
        self.max_tokens = settings.llm.max_tokens
        self.enable_json_validation = enable_json_validation
        self.logger = get_logger(self.__class__.__name__)
        self._default_api_keys: dict[str, str | None] = {
            "openai": settings.llm.openai_api_key,
            "anthropic": settings.llm.anthropic_api_key,
            "google": settings.llm.gemini_api_key,
            "cohere": None,
            "mistral": None,
            "meta": None,
        }
        self._setup_litellm()
        self.logger.info(f"LLM service initialized with model: {self.model}")

    def _setup_litellm(self) -> None:
        if self.enable_json_validation:
            litellm.enable_json_schema_validation = True

        if not settings.llm.enable_cost_tracking:
            return

        if (
            settings.llm.use_litellm_model_cost_map
            and settings.llm.custom_model_cost_map_url
        ):
            try:
                litellm.register_model(
                    model_cost=settings.llm.custom_model_cost_map_url
                )
            except Exception as e:
                self.logger.warning(f"Error loading custom model cost map URL: {e}")

        for model_name, pricing in (settings.llm.model_pricing or {}).items():
            if settings.llm.use_litellm_model_cost_map and model_name in model_cost:
                continue
            in_cost = pricing.get("input_cost_per_token")
            out_cost = pricing.get("output_cost_per_token")
            if not (in_cost and out_cost):
                continue
            model_info: dict[str, Any] = {
                "input_cost_per_token": in_cost,
                "output_cost_per_token": out_cost,
            }
            if model_name.lower().startswith("azure/"):
                model_info["base_model"] = model_name
            try:
                litellm.register_model(model_name=model_name, model_info=model_info)
            except Exception as e:
                self.logger.warning(f"Error registering pricing for {model_name}: {e}")

    def _tier_default_model(self, tier: LLMTier = "default") -> str:
        return settings.llm.fast_model if tier == "fast" else self.model

    async def _resolve_user_runtime_config(
        self,
        user_id: str | PydanticObjectId | None,
        *,
        tier: LLMTier = "default",
    ) -> tuple[str, float, dict[str, str | None]]:
        model = self._tier_default_model(tier)
        temperature = self.temperature
        keys = dict(self._default_api_keys)
        if not user_id:
            return model, temperature, keys

        try:
            lookup_id = coerce_object_id(user_id)
            profile = await Profile.find_one(Profile.user_id == lookup_id)
        except Exception as e:
            self.logger.error(f"Error resolving LLM config for user {user_id}: {e}")
            return model, temperature, keys

        if not profile:
            return model, temperature, keys

        llm_prefs = getattr(getattr(profile, "system_preferences", None), "llm", None)
        if isinstance(llm_prefs, dict):
            saved_model = llm_prefs.get("model_name")
            if saved_model:
                if is_retired_model(saved_model):
                    target = (
                        settings.llm.fast_model
                        if tier == "fast"
                        else settings.llm.default_model
                    )
                    self.logger.info(
                        "Upgrading retired profile model %r to %r for user %s",
                        saved_model,
                        target,
                        user_id,
                    )
                    model = target
                elif tier == "fast" and saved_model == settings.llm.default_model:
                    model = settings.llm.fast_model
                else:
                    model = saved_model
            if llm_prefs.get("temperature") is not None:
                temperature = llm_prefs["temperature"]

        user_keys = getattr(profile, "api_keys", None)
        if isinstance(user_keys, dict):
            for env_name, provider_name in _PROVIDER_KEY_ENV_MAP.items():
                if user_keys.get(env_name):
                    keys[provider_name] = user_keys[env_name]

        return model, temperature, keys

    async def configure_for_user(self, user_id: PydanticObjectId) -> dict[str, Any]:
        """Resolve per-user LLM configuration without mutating instance state."""
        model, temperature, keys = await self._resolve_user_runtime_config(user_id)
        return {"model": model, "temperature": temperature, "api_keys": keys}

    def model_supports_json_mode(self, model: str | None = None) -> bool:
        try:
            params = get_supported_openai_params(model=model or self.model)
            return params is not None and "response_format" in params
        except Exception as e:
            self.logger.warning(f"Error checking JSON mode support: {e}")
            return False

    def model_supports_json_schema(self, model: str | None = None) -> bool:
        target = model or self.model
        try:
            return supports_response_schema(
                model=target, custom_llm_provider=self._get_provider_from_model(target)
            )
        except Exception as e:
            self.logger.warning(f"Error checking JSON schema support: {e}")
            return False

    async def check_usage_limits(self, user_id: str | None) -> dict[str, Any]:
        if not user_id or not settings.llm.enable_cost_tracking:
            return {"can_use": True}

        try:
            profile = await Profile.find_one(
                Profile.user_id == coerce_object_id(user_id)
            )
            if not profile:
                return {"can_use": False, "error": "Profile not found"}

            usage = profile.llm_usage
            now = datetime.now(UTC)
            if usage.last_used and usage.last_used.strftime("%Y-%m") != now.strftime(
                "%Y-%m"
            ):
                usage.current_month_tokens = 0
                usage.current_month_cost = 0.0
                await profile.save()

            quota_exceeded = (
                usage.monthly_quota is not None
                and usage.current_month_tokens >= usage.monthly_quota
            )
            cost_exceeded = (
                usage.monthly_cost_limit is not None
                and usage.current_month_cost >= usage.monthly_cost_limit
            )
            return {
                "can_use": not (quota_exceeded or cost_exceeded),
                "monthly_quota_exceeded": quota_exceeded,
                "monthly_cost_exceeded": cost_exceeded,
                "current_month_tokens": usage.current_month_tokens,
                "current_month_cost": usage.current_month_cost,
                "monthly_quota": usage.monthly_quota,
                "monthly_cost_limit": usage.monthly_cost_limit,
            }
        except Exception as e:
            self.logger.error(f"Error checking LLM usage limits: {e}")
            return {"can_use": True, "error": str(e)}

    async def _track_usage(
        self,
        *,
        user_id: str | None,
        model: str,
        input_tokens: int,
        output_tokens: int,
        total_tokens: int,
        cost: float,
        operation_type: str | list[str],
        resume_id: PydanticObjectId | None = None,
        cover_letter_id: PydanticObjectId | None = None,
    ) -> None:
        if not user_id or not settings.llm.enable_cost_tracking:
            return

        if isinstance(operation_type, list) and operation_type:
            op = next(
                (
                    t
                    for t in operation_type
                    if isinstance(t, str) and t.startswith("operation:")
                ),
                operation_type[0],
            )
        else:
            op = operation_type if isinstance(operation_type, str) else "unknown"

        try:
            now = datetime.now(UTC)
            profile = await Profile.find_one(
                Profile.user_id == coerce_object_id(user_id)
            )
            if profile:
                _apply_usage_stats(
                    profile.llm_usage,
                    tokens_used=total_tokens,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cost=cost,
                    model_name=model,
                    operation_type=op,
                    now=now,
                    track_monthly=True,
                )
                await profile.save()

            for doc_cls, doc_id in (
                (Resume, resume_id),
                (CoverLetter, cover_letter_id),
            ):
                draft = (
                    self.draft
                    if doc_cls is Resume and self.draft and self.draft.id == doc_id
                    else None
                )
                if doc_id and (doc := draft or await doc_cls.get(doc_id)):
                    _apply_usage_stats(
                        doc.llm_usage,
                        tokens_used=total_tokens,
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                        cost=cost,
                        model_name=model,
                        operation_type=op,
                        now=now,
                    )
                    doc.updated_at = now
                    if draft is None:
                        await doc.save()
        except Exception as e:
            self.logger.error(f"Error tracking LLM usage: {e}")

    async def _record_response_usage(
        self,
        *,
        response: litellm.ModelResponse,
        model: str,
        user_id: str | None,
        tags: list[str] | None,
        default_operation: str,
        resume_id: PydanticObjectId | None = None,
        cover_letter_id: PydanticObjectId | None = None,
    ) -> None:
        usage = getattr(response, "usage", None)
        if not usage or not hasattr(usage, "completion_tokens"):
            return

        input_tokens = getattr(usage, "prompt_tokens", 0)
        output_tokens = getattr(usage, "completion_tokens", 0)
        total_tokens = getattr(usage, "total_tokens", input_tokens + output_tokens)

        cost = getattr(response, "cost", None)
        if cost is None and settings.llm.enable_cost_tracking:
            try:
                cost = completion_cost(completion_response=response)
            except Exception as e:
                self.logger.warning(f"Error calculating completion cost: {e}")

        if not cost:
            return

        self.logger.info(
            f"Request cost: ${float(cost):.6f}, total tokens: {total_tokens} (in: {input_tokens}, out: {output_tokens})"
        )
        if not (user_id and settings.llm.enable_cost_tracking):
            return

        if resume_id is None and tags:
            for tag in tags:
                if isinstance(tag, str) and tag.startswith("resume_id:"):
                    try:
                        resume_id = PydanticObjectId(tag.split(":", 1)[1])
                        break
                    except Exception:
                        pass

        await self._track_usage(
            user_id=user_id,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            cost=float(cost),
            operation_type=tags if tags else default_operation,
            resume_id=resume_id,
            cover_letter_id=cover_letter_id,
        )

    async def _complete(
        self,
        *,
        messages: list[dict[str, Any]],
        model: str | None = None,
        tier: LLMTier = "default",
        temperature: float | None = None,
        max_tokens: int | None = None,
        user_id: str | None = None,
        tags: list[str] | None = None,
        response_format: Any = None,
        default_operation: str = "completion",
        resume_id: PydanticObjectId | None = None,
        cover_letter_id: PydanticObjectId | None = None,
        cache_system_prompt: bool = False,
    ) -> tuple[litellm.ModelResponse, str, dict[str, Any]]:
        """Execute a LiteLLM call with limit checks, retries on transient errors, and usage tracking."""
        if user_id and settings.llm.enable_cost_tracking:
            limits = await self.check_usage_limits(user_id)
            if not limits.get("can_use", True):
                reason = "usage limit exceeded"
                if limits.get("monthly_quota_exceeded"):
                    reason = "monthly token quota exceeded"
                elif limits.get("monthly_cost_exceeded"):
                    reason = "monthly cost limit exceeded"
                raise ValueError(
                    f"LLM usage limit exceeded for user {user_id}: {reason}"
                )

        user_model, user_temp, api_keys = await self._resolve_user_runtime_config(
            user_id, tier=tier
        )
        resolved_model = model or user_model
        resolved_temp = temperature if temperature is not None else user_temp
        resolved_max = max_tokens if max_tokens is not None else self.max_tokens
        provider = self._get_provider_from_model(resolved_model)
        effective_messages = (
            self._apply_system_prompt_cache_control(messages, resolved_model)
            if cache_system_prompt
            else messages
        )

        kwargs: dict[str, Any] = {
            "model": resolved_model,
            "messages": effective_messages,
            "max_tokens": resolved_max,
            "timeout": 60,
            "metadata": {
                "tags": tags,
                "user_id": str(user_id) if user_id else None,
            },
        }
        # GPT-6 reasoning rejects custom temperatures. Leave sampling to the model.
        if not resolved_model.removeprefix("openai/").startswith("gpt-6"):
            kwargs["temperature"] = resolved_temp
        if response_format is not None:
            kwargs["response_format"] = response_format
        if provider and api_keys.get(provider):
            kwargs["api_key"] = api_keys[provider]
        if user_id:
            kwargs["user"] = user_id

        retry_delay = 2
        max_retries = 2
        for attempt in range(max_retries + 1):
            try:
                response = cast("litellm.ModelResponse", await acompletion(**kwargs))
                await self._record_response_usage(
                    response=response,
                    model=resolved_model,
                    user_id=user_id,
                    tags=tags,
                    default_operation=default_operation,
                    resume_id=resume_id,
                    cover_letter_id=cover_letter_id,
                )
                content = response.choices[0].message.content or ""
                return response, content, kwargs
            except litellm.JSONSchemaValidationError as exc:
                self.logger.error(
                    "LLM returned invalid/truncated JSON for model=%s max_tokens=%s: %s",
                    resolved_model,
                    resolved_max,
                    exc,
                )
                raise ValueError(
                    "The AI response was incomplete or did not match the expected structure. "
                    "Please try again."
                ) from exc
            except Exception as exc:
                if attempt < max_retries and _is_transient_error(exc):
                    self.logger.warning(
                        f"Transient LLM error on attempt {attempt + 1}: {exc}. Retrying in {retry_delay}s..."
                    )
                    await asyncio.sleep(retry_delay)
                    retry_delay *= 2
                else:
                    raise

        raise RuntimeError("LLM completion failed after retries")

    async def get_completion(
        self,
        prompt: str,
        system_prompt: str | None = None,
        model: str | None = None,
        tier: LLMTier = "default",
        temperature: float | None = None,
        max_tokens: int | None = None,
        user_id: str | None = None,
        tags: list[str] | None = None,
        variables: dict[str, Any] | None = None,
        json_response: bool = False,
        resume_id: PydanticObjectId | None = None,
        cover_letter_id: PydanticObjectId | None = None,
        cache_system_prompt: bool = False,
    ) -> dict[str, str]:
        """Get a text or JSON-mode completion from the LLM."""
        substituted_prompt = prompt
        if variables:
            try:
                substituted_prompt = Template(prompt, undefined=StrictUndefined).render(
                    **variables
                )
                if leftover := re.findall(r"{{[^}]+}}", substituted_prompt):
                    self.logger.warning(f"Unsubstituted template vars: {leftover}")
            except Exception as exc:
                self.logger.error(f"Error rendering prompt template: {exc}")

        messages: list[dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": substituted_prompt})

        response_format = None
        if json_response and self.model_supports_json_mode(
            model or self._tier_default_model(tier)
        ):
            response_format = {"type": "json_object"}

        _, content, _ = await self._complete(
            messages=messages,
            model=model,
            tier=tier,
            temperature=temperature,
            max_tokens=max_tokens,
            user_id=user_id,
            tags=tags,
            response_format=response_format,
            default_operation="completion",
            resume_id=resume_id,
            cover_letter_id=cover_letter_id,
            cache_system_prompt=cache_system_prompt,
        )
        return {"substituted_prompt": substituted_prompt, "llm_output": content}

    async def get_chat_completion(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        tier: LLMTier = "default",
        temperature: float | None = None,
        max_tokens: int | None = None,
        user_id: str | None = None,
        tags: list[str] | None = None,
        cache_system_prompt: bool = False,
    ) -> dict[str, str]:
        """Get a multi-turn chat completion from the LLM."""
        _, content, _ = await self._complete(
            messages=messages,
            model=model,
            tier=tier,
            temperature=temperature,
            max_tokens=max_tokens,
            user_id=user_id,
            tags=tags,
            default_operation="chat_completion",
            cache_system_prompt=cache_system_prompt,
        )
        return {"llm_output": content}

    def _parse_structured_message(
        self,
        *,
        message: Any,
        schema_model: type[BaseModel],
        response_format: Any,
        fallback_to_text: bool,
    ) -> BaseModel | str:
        tool_calls = getattr(message, "tool_calls", None)
        if response_format == schema_model and tool_calls:
            try:
                fn = getattr(tool_calls[0], "function", None)
                if fn is not None:
                    return schema_model.model_validate(json.loads(fn.arguments))
            except Exception as exc:
                self.logger.warning(f"Failed parsing tool_call arguments: {exc}")

        raw = message.content
        if isinstance(raw, (dict, str)):
            try:
                payload = json.loads(raw) if isinstance(raw, str) else raw
                return schema_model.model_validate(payload)
            except Exception as exc:
                if fallback_to_text:
                    return str(raw)
                raise ValueError(f"Structured output validation failed: {exc}") from exc

        if fallback_to_text:
            return str(raw) if raw is not None else ""
        raise ValueError(f"Model returned empty/unexpected content type: {type(raw)}")

    async def get_structured_completion(
        self,
        prompt: str,
        schema_model: type[BaseModel],
        system_prompt: str | None = None,
        model: str | None = None,
        tier: LLMTier = "default",
        temperature: float | None = None,
        max_tokens: int | None = None,
        fallback_to_text: bool = True,
        user_id: str | None = None,
        tags: list[str] | None = None,
        cache_system_prompt: bool = False,
    ) -> tuple[BaseModel | str, litellm.ModelResponse | None]:
        """Get a structured Pydantic model completion using LiteLLM response_format."""
        target_model = model or self._tier_default_model(tier)
        supports_json = self.model_supports_json_mode(target_model)
        if not supports_json and not fallback_to_text:
            raise ValueError(
                f"Model {target_model} does not support JSON output and fallback is disabled"
            )

        response_format: Any = None
        if supports_json:
            response_format = (
                schema_model
                if self.model_supports_json_schema(target_model)
                else {"type": "json_object"}
            )

        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": system_prompt
                or "You are a helpful assistant designed to output JSON.",
            },
            {"role": "user", "content": prompt},
        ]

        response, _, used_kwargs = await self._complete(
            messages=messages,
            model=model,
            tier=tier,
            temperature=temperature,
            max_tokens=max_tokens,
            user_id=user_id,
            tags=tags,
            response_format=response_format,
            default_operation="structured_completion",
            cache_system_prompt=cache_system_prompt,
        )
        parsed = self._parse_structured_message(
            message=response.choices[0].message,
            schema_model=schema_model,
            response_format=used_kwargs.get("response_format"),
            fallback_to_text=fallback_to_text,
        )
        return parsed, response

    def _supports_prompt_caching(self, model: str) -> bool:
        """Return True when the model supports ephemeral cache_control blocks."""
        provider = self._get_provider_from_model(model)
        if provider == "anthropic":
            return True
        if provider == "openai":
            try:
                return bool(
                    supports_prompt_caching(model=model, custom_llm_provider=provider)
                )
            except Exception as exc:
                self.logger.debug(
                    f"Prompt caching support check failed for {model}: {exc}"
                )
                return False
        return False

    def _apply_system_prompt_cache_control(
        self, messages: list[dict[str, Any]], model: str
    ) -> list[dict[str, Any]]:
        """Wrap system prompt strings with cache_control blocks on supported models."""
        if not self._supports_prompt_caching(model):
            return messages
        formatted: list[dict[str, Any]] = []
        for msg in messages:
            if (
                msg.get("role") == "system"
                and isinstance(msg.get("content"), str)
                and msg["content"]
            ):
                formatted.append(
                    {
                        **msg,
                        "content": [
                            {
                                "type": "text",
                                "text": msg["content"],
                                "cache_control": {"type": "ephemeral"},
                            }
                        ],
                    }
                )
            else:
                formatted.append(msg)
        return formatted

    def _get_provider_from_model(self, model: str) -> str | None:
        model_lower = model.lower()
        base_name = model_lower.split("/", 1)[-1]
        if (
            "gpt" in model_lower
            or "text-embedding" in model_lower
            or base_name.startswith(("o1", "o3", "o4"))
        ):
            return "openai"
        if "claude" in model_lower:
            return "anthropic"
        if "gemini" in model_lower:
            return "google"
        if "command" in model_lower:
            return "cohere"
        if "llama" in model_lower:
            return "meta"
        if "mistral" in model_lower or "mixtral" in model_lower:
            return "mistral"
        if model_lower.startswith("azure/"):
            return "azure"
        return None
