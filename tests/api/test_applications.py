"""Tests for application profile and logging APIs."""

import jwt
import pytest
from fastapi import status
from httpx import AsyncClient

from api.main import app as fastapi_app
from api.middleware.auth import get_current_active_user, get_current_user
from config.settings import settings
from core.database.record import RecordId
from core.models.profile import Profile
from core.schemas.application_preferences import DemographicConsent
from tests.factories import make_cover_letter, make_resume


def _jwt_for_user(user) -> str:
    return jwt.encode(
        {"sub": user.email},
        settings.auth.jwt_secret_key.get_secret_value(),
        algorithm=settings.auth.jwt_algorithm,
    )


@pytest.mark.asyncio
async def test_application_profile_uses_profile_contact_not_resume_llm(
    postgres_db, async_client: AsyncClient, test_user, test_profile, test_portfolio
):
    profile = test_profile
    profile.personal_information.full_name = "Profile Name"
    profile.personal_information.email = "profile@example.com"
    await profile.save()

    resume = make_resume(
        user_id=test_user.id,
        profile_id=test_profile.id,
        portfolio_id=test_portfolio.id,
        content={
            "personal_information": {
                "full_name": "LLM Wrong Name",
                "email": "wrong@example.com",
            }
        },
    )
    await resume.insert()

    resp = await async_client.get(
        "/api/v1/applications/profile",
        params={"resume_id": str(resume.id)},
    )
    assert resp.status_code == status.HTTP_200_OK
    data = resp.json()
    assert data["contact"]["full_name"] == "Profile Name"
    assert data["contact"]["email"] == "profile@example.com"


@pytest.mark.asyncio
async def test_demographics_require_consent(
    postgres_db, async_client: AsyncClient, test_user
):
    token = _jwt_for_user(test_user)
    resp = await async_client.put(
        "/api/v1/profiles/me/application-preferences/demographics",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "gender": "male",
            "race_ethnicity": [],
            "veteran_status": "not_a_veteran",
            "disability_status": "no",
        },
    )
    assert resp.status_code == status.HTTP_409_CONFLICT


@pytest.mark.asyncio
async def test_demographics_stored_encrypted(
    postgres_db, async_client: AsyncClient, test_user, test_profile
):
    profile = test_profile
    profile.application_preferences.demographic_consent = DemographicConsent(
        consented=True
    )
    await profile.save()

    token = _jwt_for_user(test_user)
    payload = {
        "gender": "female",
        "race_ethnicity": ["asian"],
        "veteran_status": "not_a_veteran",
        "disability_status": "no",
    }
    resp = await async_client.put(
        "/api/v1/profiles/me/application-preferences/demographics",
        headers={"Authorization": f"Bearer {token}"},
        json=payload,
    )
    assert resp.status_code == status.HTTP_200_OK

    refreshed = await Profile.get(test_profile.id)
    assert refreshed is not None
    assert refreshed.demographics_encrypted is not None
    assert "female" not in refreshed.demographics_encrypted


@pytest.mark.asyncio
async def test_apply_credentials_stored_encrypted(
    postgres_db, async_client: AsyncClient, test_user, test_profile
):
    token = _jwt_for_user(test_user)
    resp = await async_client.put(
        "/api/v1/profiles/me/application-preferences/apply-credentials",
        headers={"Authorization": f"Bearer {token}"},
        json={"password": "CareersSitePass1!"},
    )
    assert resp.status_code == status.HTTP_204_NO_CONTENT

    refreshed = await Profile.get(test_profile.id)
    assert refreshed is not None
    assert refreshed.apply_credentials_encrypted is not None
    assert "CareersSitePass1" not in refreshed.apply_credentials_encrypted

    status_resp = await async_client.get(
        "/api/v1/profiles/me/application-preferences/apply-credentials",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert status_resp.status_code == status.HTTP_200_OK
    assert status_resp.json() == {"configured": True}


@pytest.mark.asyncio
async def test_apply_credentials_in_profile_for_jwt(
    postgres_db, async_client: AsyncClient, test_user, test_profile, test_portfolio
):
    token = _jwt_for_user(test_user)
    await async_client.put(
        "/api/v1/profiles/me/application-preferences/apply-credentials",
        headers={"Authorization": f"Bearer {token}"},
        json={"password": "CareersSitePass1!"},
    )

    resume = make_resume(
        user_id=test_user.id,
        profile_id=test_profile.id,
        portfolio_id=test_portfolio.id,
    )
    await resume.insert()

    resp = await async_client.get(
        "/api/v1/applications/profile",
        params={"resume_id": str(resume.id)},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.json()["apply_account_password"] == "CareersSitePass1!"


@pytest.mark.asyncio
async def test_create_application_log(
    postgres_db, async_client: AsyncClient, test_resume
):
    resp = await async_client.post(
        "/api/v1/applications",
        json={
            "job_url": "https://boards.greenhouse.io/example/jobs/1",
            "company_name": "Example Co",
            "job_title": "Engineer",
            "resume_id": str(test_resume.id),
            "status": "draft",
        },
    )
    assert resp.status_code == status.HTTP_201_CREATED
    body = resp.json()
    assert body["status"] == "draft"
    assert body["platform"] == "boards.greenhouse.io"


@pytest.mark.asyncio
async def test_manual_application_tracking_jwt_and_patch(
    postgres_db,
    async_client: AsyncClient,
    test_user,
    test_resume,
    test_cover_letter,
):
    """Regular web JWT users can log and update applications across manual tracking statuses."""
    fastapi_app.dependency_overrides.pop(get_current_user, None)
    fastapi_app.dependency_overrides.pop(get_current_active_user, None)
    token = _jwt_for_user(test_user)
    headers = {"Authorization": f"Bearer {token}"}

    create_resp = await async_client.post(
        "/api/v1/applications",
        headers=headers,
        json={
            "job_url": "https://jobs.lever.co/acme/123",
            "company_name": "Acme",
            "job_title": "Backend Engineer",
            "resume_id": str(test_resume.id),
            "cover_letter_id": str(test_cover_letter.id),
            "status": "saved",
            "notes": "Referral from Alice",
        },
    )
    assert create_resp.status_code == status.HTTP_201_CREATED, create_resp.text
    created = create_resp.json()
    app_id = created["id"]
    assert created["status"] == "saved"
    assert created["notes"] == "Referral from Alice"
    assert created["platform"] == "jobs.lever.co"
    assert created["cover_letter_id"] == str(test_cover_letter.id)

    for manual_status in ("applied", "interviewing", "offer", "rejected", "withdrawn"):
        patch_resp = await async_client.patch(
            f"/api/v1/applications/{app_id}",
            headers=headers,
            json={"status": manual_status},
        )
        assert patch_resp.status_code == status.HTTP_200_OK, patch_resp.text
        assert patch_resp.json()["status"] == manual_status

    detail_patch = await async_client.patch(
        f"/api/v1/applications/{app_id}",
        headers=headers,
        json={
            "company_name": "Acme Corp",
            "job_title": "Senior Backend Engineer",
            "job_url": "https://www.greenhouse.io/jobs/999",
            "notes": "Final round scheduled",
            "metadata": {"source": "manual_web"},
        },
    )
    assert detail_patch.status_code == status.HTTP_200_OK, detail_patch.text
    updated = detail_patch.json()
    assert updated["company_name"] == "Acme Corp"
    assert updated["job_title"] == "Senior Backend Engineer"
    assert updated["platform"] == "greenhouse.io"
    assert updated["notes"] == "Final round scheduled"
    assert updated["metadata"]["source"] == "manual_web"
    assert updated["status"] == "withdrawn"


@pytest.mark.asyncio
async def test_application_ownership_check_for_resume_and_cover_letter(
    postgres_db,
    async_client: AsyncClient,
    test_user,
    test_resume,
):
    """Creating or updating an application with another user's resume or cover letter returns 404."""
    from tests.factories import make_user

    other = make_user(username="other", email="other@example.com")
    await other.insert()
    other_user_id = other.id
    foreign_resume = make_resume(
        user_id=other_user_id,
        profile_id=RecordId(),
        portfolio_id=RecordId(),
    )
    await foreign_resume.insert()

    foreign_cover_letter = make_cover_letter(
        user_id=other_user_id,
        resume_id=foreign_resume.id,
    )
    await foreign_cover_letter.insert()

    bad_resume_resp = await async_client.post(
        "/api/v1/applications",
        json={
            "company_name": "Acme",
            "resume_id": str(foreign_resume.id),
            "status": "saved",
        },
    )
    assert bad_resume_resp.status_code == status.HTTP_404_NOT_FOUND

    bad_cl_resp = await async_client.post(
        "/api/v1/applications",
        json={
            "company_name": "Acme",
            "resume_id": str(test_resume.id),
            "cover_letter_id": str(foreign_cover_letter.id),
            "status": "saved",
        },
    )
    assert bad_cl_resp.status_code == status.HTTP_404_NOT_FOUND

    create_ok = await async_client.post(
        "/api/v1/applications",
        json={"company_name": "Acme", "status": "saved"},
    )
    assert create_ok.status_code == status.HTTP_201_CREATED
    app_id = create_ok.json()["id"]

    patch_bad_resume = await async_client.patch(
        f"/api/v1/applications/{app_id}",
        json={"resume_id": str(foreign_resume.id)},
    )
    assert patch_bad_resume.status_code == status.HTTP_404_NOT_FOUND
