"""API tests for profiles endpoints."""

import pytest
from cryptography.fernet import Fernet
from fastapi import status
from httpx import AsyncClient
from pydantic import SecretStr

from config.settings import settings
from core.models.profile import Profile
from core.models.user import User
from core.services.auth_service import AuthService
from tests.factories import make_profile, make_user


@pytest.mark.asyncio
async def test_get_my_profile_auto_creates_when_missing(
    async_client: AsyncClient,
    auth_headers: dict[str, str],
    test_user: User,
    test_profile: Profile,
) -> None:
    await test_profile.delete()
    response = await async_client.get("/api/v1/profiles/me", headers=auth_headers)
    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert body["user_id"] == str(test_user.id)


@pytest.mark.asyncio
async def test_patch_and_get_personal_info_and_life_story(
    async_client: AsyncClient,
    auth_headers: dict[str, str],
    test_profile: Profile,
) -> None:
    patch_resp = await async_client.patch(
        "/api/v1/profiles/me/personal-information",
        json={"full_name": "Ada Lovelace", "location": "London, UK"},
        headers=auth_headers,
    )
    assert patch_resp.status_code == status.HTTP_200_OK
    assert patch_resp.json()["personal_information"]["full_name"] == "Ada Lovelace"

    info_resp = await async_client.get(
        "/api/v1/profiles/me/personal-information", headers=auth_headers
    )
    assert info_resp.status_code == status.HTTP_200_OK
    assert info_resp.json()["full_name"] == "Ada Lovelace"

    story_resp = await async_client.patch(
        "/api/v1/profiles/me/life-story",
        json={"life_story": "Built the first analytical engine programs."},
        headers=auth_headers,
    )
    assert story_resp.status_code == status.HTTP_200_OK
    assert "analytical engine" in story_resp.json()["life_story"]


@pytest.mark.asyncio
async def test_get_profile_by_id_enforces_visibility_and_validates_id(
    async_client: AsyncClient,
    auth_headers: dict[str, str],
    test_profile: Profile,
) -> None:
    bad_resp = await async_client.get(
        "/api/v1/profiles/not-an-objectid", headers=auth_headers
    )
    assert bad_resp.status_code == status.HTTP_400_BAD_REQUEST

    own_resp = await async_client.get(
        f"/api/v1/profiles/{test_profile.id}", headers=auth_headers
    )
    assert own_resp.status_code == status.HTTP_200_OK

    other = make_user(email="other-prof@example.com", username="otherprof")
    await other.insert()
    other_profile = make_profile(user_id=other.id)
    await other_profile.insert()

    forbidden = await async_client.get(
        f"/api/v1/profiles/{other_profile.id}", headers=auth_headers
    )
    assert forbidden.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.asyncio
async def test_application_preferences_consent_and_demographics_lifecycle(
    async_client: AsyncClient,
    auth_headers: dict[str, str],
    test_profile: Profile,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        settings.auth,
        "application_data_encryption_key",
        SecretStr(Fernet.generate_key().decode()),
    )

    blocked = await async_client.put(
        "/api/v1/profiles/me/application-preferences/demographics",
        json={"veteran_status": "not_a_veteran"},
        headers=auth_headers,
    )
    assert blocked.status_code == status.HTTP_409_CONFLICT

    consent_resp = await async_client.put(
        "/api/v1/profiles/me/application-preferences/consent",
        json={"consented": True},
        headers=auth_headers,
    )
    assert consent_resp.status_code == status.HTTP_200_OK
    assert consent_resp.json()["demographic_consent"]["consented"] is True

    saved = await async_client.put(
        "/api/v1/profiles/me/application-preferences/demographics",
        json={"veteran_status": "not_a_veteran"},
        headers=auth_headers,
    )
    assert saved.status_code == status.HTTP_200_OK

    fetched = await async_client.get(
        "/api/v1/profiles/me/application-preferences/demographics",
        headers=auth_headers,
    )
    assert fetched.status_code == status.HTTP_200_OK
    assert fetched.json()["veteran_status"] == "not_a_veteran"

    deleted = await async_client.delete(
        "/api/v1/profiles/me/application-preferences/demographics",
        headers=auth_headers,
    )
    assert deleted.status_code == status.HTTP_204_NO_CONTENT


@pytest.mark.asyncio
async def test_update_prompt_and_system_preferences(
    async_client: AsyncClient,
    test_profile: Profile,
    test_user: User,
) -> None:
    token = AuthService().create_access_token(data={"sub": test_user.email})
    headers = {"Authorization": f"Bearer {token}"}

    prompt_resp = await async_client.put(
        "/api/v1/profiles/me/preferences/prompt",
        json={"career_summary": {"min_words": 20, "max_words": 35}},
        headers=headers,
    )
    assert prompt_resp.status_code == status.HTTP_200_OK

    sys_resp = await async_client.put(
        "/api/v1/profiles/me/preferences/system",
        json={"features": {"check_clearance": False}},
        headers=headers,
    )
    assert sys_resp.status_code == status.HTTP_200_OK
    assert sys_resp.json()["system_preferences"]["features"]["check_clearance"] is False
