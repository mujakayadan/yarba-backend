"""Tests for GitHub public repo context in portfolio chat and opt-in voice synthesis."""

from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import AsyncClient
from pydantic import SecretStr

from config.settings import settings
from core.models.portfolio import PortfolioSection, SectionEntry
from core.models.portfolio_website import PortfolioWebsite, WebsiteConfig
from core.services.github_repo_context_service import (
    MAX_README_CHARS,
    GitHubRepoContextService,
    extract_github_login,
)
from core.services.portfolio_voice_service import PortfolioVoiceService


def test_extract_github_login_variants() -> None:
    assert extract_github_login("https://github.com/MujaKayadan") == "mujakayadan"
    assert extract_github_login("https://github.com/mujakayadan/yarba") == "mujakayadan"
    assert extract_github_login("github.com/mujakayadan/") == "mujakayadan"
    assert extract_github_login("@mujakayadan") == "mujakayadan"
    assert extract_github_login("mujakayadan") == "mujakayadan"
    assert extract_github_login("https://gitlab.com/mujakayadan") is None
    assert extract_github_login("") is None
    assert extract_github_login(None) is None


@pytest.mark.asyncio
async def test_github_repo_context_filters_forks_trims_readme_and_caches() -> None:
    GitHubRepoContextService.clear_cache()

    long_readme = "# Project\n\n" + ("A" * 2500)
    repos_payload = [
        {
            "name": "genoformer",
            "description": "Genomic foundation model",
            "topics": ["ml", "genomics"],
            "language": "Python",
            "stargazers_count": 42,
            "pushed_at": "2026-12-20T00:00:00Z",
            "html_url": "https://github.com/mujakayadan/genoformer",
            "fork": False,
            "archived": False,
        },
        {
            "name": "forked-repo",
            "description": "Should be skipped",
            "fork": True,
            "archived": False,
        },
    ]

    def _mock_response(url: str, status_code: int = 200, json_data=None, text_data=""):
        req = httpx.Request("GET", url)
        if json_data is not None:
            return httpx.Response(status_code, json=json_data, request=req)
        return httpx.Response(status_code, text=text_data, request=req)

    mock_get = AsyncMock(
        side_effect=[
            _mock_response(
                "https://api.github.com/users/mujakayadan/repos",
                json_data=repos_payload,
            ),
            _mock_response(
                "https://api.github.com/repos/mujakayadan/genoformer/readme",
                text_data=long_readme,
            ),
        ]
    )

    with patch("httpx.AsyncClient.get", mock_get):
        svc = GitHubRepoContextService()
        first = await svc.get_repo_digest("https://github.com/mujakayadan")
        second = await svc.get_repo_digest("https://github.com/mujakayadan")

    assert len(first) == 1
    assert first[0]["name"] == "genoformer"
    assert len(first[0]["readme_excerpt"]) <= MAX_README_CHARS
    assert first[0]["readme_excerpt"].endswith("...")
    assert second == first
    # Second call served from 6-hour cache (only 2 HTTP calls total: repos + readme)
    assert mock_get.await_count == 2


@pytest.mark.asyncio
async def test_github_repo_context_graceful_degrade_on_rate_limit() -> None:
    GitHubRepoContextService.clear_cache()

    req = httpx.Request("GET", "https://api.github.com/users/ratelimited/repos")
    resp = httpx.Response(403, json={"message": "API rate limit exceeded"}, request=req)

    with patch("httpx.AsyncClient.get", AsyncMock(return_value=resp)):
        svc = GitHubRepoContextService()
        result = await svc.get_repo_digest("ratelimited")

    assert result == []


@pytest.mark.asyncio
async def test_public_voice_opt_in_validation_and_synthesis(
    async_client: AsyncClient,
    test_user,
    test_portfolio,
) -> None:
    PortfolioVoiceService.clear_clips()

    website = PortfolioWebsite(
        user_id=test_user.id,
        portfolio_id=test_portfolio.id,
        subdomain="voicetest",
        is_published=True,
        config=WebsiteConfig(
            chatbot_enabled=True,
            voice_enabled=False,
            voice_provider_voice_id=None,
        ),
    )
    await website.insert()

    # 1. Opt-in disabled -> 403
    denied = await async_client.post(
        "/api/v1/public/portfolio/voice",
        json={"subdomain": "voicetest", "text": "Hello from YARBA"},
    )
    assert denied.status_code == 403

    # 2. Text > 600 chars -> 422
    too_long = await async_client.post(
        "/api/v1/public/portfolio/voice",
        json={"subdomain": "voicetest", "text": "x" * 601},
    )
    assert too_long.status_code == 422

    # 3. Opt-in enabled + ElevenLabs mocked -> 200 audio/mpeg
    website.config.voice_enabled = True
    website.config.voice_provider_voice_id = "voice_abc_123"
    await website.save()

    fake_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00fake-mp3-bytes"
    mock_http_client = AsyncMock()
    mock_http_client.__aenter__.return_value = mock_http_client
    mock_http_client.post.return_value = httpx.Response(
        200,
        content=fake_mp3,
        request=httpx.Request(
            "POST", "https://api.elevenlabs.io/v1/text-to-speech/voice_abc_123"
        ),
    )

    with (
        patch.object(
            settings.integrations,
            "elevenlabs_api_key",
            SecretStr("test-elevenlabs-key"),
        ),
        patch(
            "core.services.portfolio_voice_service.httpx.AsyncClient",
            return_value=mock_http_client,
        ),
    ):
        ok = await async_client.post(
            "/api/v1/public/portfolio/voice",
            json={"subdomain": "voicetest", "text": "Hello from YARBA"},
        )

    assert ok.status_code == 200
    assert ok.headers["content-type"] == "audio/mpeg"
    assert ok.content == fake_mp3


@pytest.mark.asyncio
async def test_public_chat_conversation_mode_injects_github_and_returns_audio_url(
    async_client: AsyncClient,
    test_user,
    test_profile,
    test_portfolio,
) -> None:
    GitHubRepoContextService.clear_cache()
    PortfolioVoiceService.clear_clips()

    test_profile.personal_information.github = "https://github.com/mujakayadan"
    await test_profile.save()

    test_portfolio.sections = [
        PortfolioSection(
            id="s1",
            title="Projects",
            layout="bullets",
            order=0,
            enabled=True,
            entries=[SectionEntry(title="YARBA")],
        )
    ]
    await test_portfolio.save()

    website = PortfolioWebsite(
        user_id=test_user.id,
        portfolio_id=test_portfolio.id,
        subdomain="convtest",
        is_published=True,
        config=WebsiteConfig(
            chatbot_enabled=True,
            chatbot_github_context_enabled=True,
            voice_enabled=True,
            voice_provider_voice_id="voice_conv_123",
        ),
    )
    await website.insert()

    captured_messages: list[dict] = []

    async def _fake_completion(messages, **_kwargs):
        captured_messages.extend(messages)
        return {"llm_output": "I built GenoFormer for genomic modeling."}

    fake_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00conversation-clip"
    mock_http_client = AsyncMock()
    mock_http_client.__aenter__.return_value = mock_http_client
    mock_http_client.post.return_value = httpx.Response(
        200,
        content=fake_mp3,
        request=httpx.Request(
            "POST", "https://api.elevenlabs.io/v1/text-to-speech/voice_conv_123"
        ),
    )

    with (
        patch.object(
            GitHubRepoContextService,
            "get_repo_digest",
            AsyncMock(
                return_value=[
                    {
                        "name": "genoformer",
                        "description": "Genomic foundation model",
                        "language": "Python",
                    }
                ]
            ),
        ),
        patch.object(
            settings.integrations,
            "elevenlabs_api_key",
            SecretStr("test-elevenlabs-key"),
        ),
        patch(
            "core.services.portfolio_voice_service.httpx.AsyncClient",
            return_value=mock_http_client,
        ),
        patch(
            "core.services.llm_service.LLMService.get_chat_completion",
            side_effect=_fake_completion,
        ),
    ):
        chat_resp = await async_client.post(
            "/api/v1/public/portfolio/chat",
            json={
                "subdomain": "convtest",
                "message": "Tell me about GenoFormer",
                "mode": "conversation",
            },
        )

    assert chat_resp.status_code == 200
    body = chat_resp.json()
    assert body["response"] == "I built GenoFormer for genomic modeling."
    assert body["conversation_id"]
    assert body["audio_url"]
    assert "/api/v1/public/portfolio/voice/clips/" in body["audio_url"]
    assert "github_repositories" in captured_messages[0]["content"]
    assert "genoformer" in captured_messages[0]["content"]
    assert "Conversation (voice) mode" in captured_messages[0]["content"]

    # Clip endpoint serves the synthesized MP3
    clip_path = body["audio_url"].split("/api/v1", 1)[1]
    clip_resp = await async_client.get(f"/api/v1{clip_path}")
    assert clip_resp.status_code == 200
    assert clip_resp.headers["content-type"] == "audio/mpeg"
    assert clip_resp.content == fake_mp3
