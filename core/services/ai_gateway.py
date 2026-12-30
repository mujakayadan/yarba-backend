"""Vercel AI Gateway routing shared by the API and the local apply agent."""

from typing import Any

from config.settings import settings

_MODELS = {
    "gpt-6.2-sol": "openai/gpt-6.2-sol",
    "gpt-6.1-terra": "openai/gpt-6.1-terra",
    "gpt-6-luna": "openai/gpt-6-luna",
    "claude-sonnet-5-5": "anthropic/claude-sonnet-5.5",
    "claude-haiku-5-5": "anthropic/claude-haiku-5.5",
    "gemini/gemini-3.1-flash-lite": "google/gemini-3.1-flash-lite",
    "gemini/gemini-3.8-flash": "google/gemini-3.8-flash",
}


def gateway_options(model: str, *, fast: bool = False) -> dict[str, Any]:
    key = settings.llm.gateway_api_key
    if not key or not key.get_secret_value().strip():
        raise RuntimeError("AI Gateway is not configured")
    primary = _MODELS.get(model, model)
    if primary not in _MODELS.values():
        raise ValueError("Unsupported AI model")
    alternatives = (
        ("google/gemini-3.1-flash-lite", "anthropic/claude-haiku-5.5")
        if fast
        else ("anthropic/claude-sonnet-5.5", "google/gemini-3.8-flash")
    )
    return {
        # LiteLLM strips the first prefix when selecting the OpenAI transport.
        "model": "openai/" + primary,
        "api_base": "https://ai-gateway.vercel.sh/v1",
        "api_key": key.get_secret_value(),
        "num_retries": 0,
        "extra_body": {
            "providerOptions": {
                "gateway": {
                    "zeroDataRetention": True,
                    "models": [name for name in alternatives if name != primary],
                }
            }
        },
    }
