"""Tests for resume endpoints."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import status
from httpx import AsyncClient

from core.database.record import RecordId
from core.models.resume import Resume


@pytest.mark.asyncio
async def test_create_resume(async_client: AsyncClient, auth_headers: dict):
    """Test creating a resume."""
    response = await async_client.post(
        "/api/v1/resumes",
        json={
            "job_description": "Senior Python developer role.",
            "compile_pdf": False,
        },
        headers=auth_headers,
    )

    assert response.status_code == status.HTTP_202_ACCEPTED, response.text
    body = response.json()
    assert body["state"] == "queued"
    assert "job_id" in body


@pytest.mark.asyncio
async def test_get_resumes(
    async_client: AsyncClient, auth_headers: dict, test_resume: Resume
):
    """Test getting paginated resumes."""
    response = await async_client.get(
        "/api/v1/resumes",
        headers=auth_headers,
    )

    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert "items" in body
    assert body["total"] >= 1
    assert any(item["id"] == str(test_resume.id) for item in body["items"])


@pytest.mark.asyncio
async def test_get_resume(
    async_client: AsyncClient, auth_headers: dict, test_resume: Resume
):
    """Test getting a resume by ID."""
    response = await async_client.get(
        f"/api/v1/resumes/{test_resume.id}",
        headers=auth_headers,
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["id"] == str(test_resume.id)
    assert response.json()["title"] == test_resume.title


@pytest.mark.asyncio
async def test_get_resume_not_found(async_client: AsyncClient, auth_headers: dict):
    """Test getting a non-existent resume."""
    missing_id = RecordId()
    response = await async_client.get(
        f"/api/v1/resumes/{missing_id}",
        headers=auth_headers,
    )

    assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.asyncio
async def test_update_resume(
    async_client: AsyncClient, auth_headers: dict, test_resume: Resume
):
    """Test updating a resume."""
    response = await async_client.put(
        f"/api/v1/resumes/{test_resume.id}",
        json={
            "job_title": "Staff Engineer",
            "company_name": "Acme Corp",
        },
        headers=auth_headers,
    )

    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert body["id"] == str(test_resume.id)
    assert body["job_title"] == "Staff Engineer"
    assert body["company_name"] == "Acme Corp"
    assert body["title"] == test_resume.title


@pytest.mark.asyncio
async def test_update_resume_title_only(
    async_client: AsyncClient, auth_headers: dict, test_resume: Resume
):
    """Test updating only the resume title without changing company or job title."""
    new_title = "MBN Industrial Applied Ai Computer Vision Engineer"
    response = await async_client.put(
        f"/api/v1/resumes/{test_resume.id}",
        json={"title": new_title},
        headers=auth_headers,
    )

    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert body["title"] == new_title
    assert body["job_title"] == test_resume.job_title
    assert body["company_name"] == test_resume.company_name


@pytest.mark.asyncio
async def test_update_resume_not_found(async_client: AsyncClient, auth_headers: dict):
    """Test updating a non-existent resume."""
    missing_id = RecordId()
    response = await async_client.put(
        f"/api/v1/resumes/{missing_id}",
        json={"job_title": "Updated"},
        headers=auth_headers,
    )

    assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.asyncio
async def test_delete_resume(
    async_client: AsyncClient, auth_headers: dict, test_resume: Resume
):
    """Test deleting a resume."""
    response = await async_client.delete(
        f"/api/v1/resumes/{test_resume.id}",
        headers=auth_headers,
    )

    assert response.status_code == status.HTTP_204_NO_CONTENT

    get_response = await async_client.get(
        f"/api/v1/resumes/{test_resume.id}",
        headers=auth_headers,
    )
    assert get_response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.asyncio
async def test_delete_resume_not_found(async_client: AsyncClient, auth_headers: dict):
    """Test deleting a non-existent resume."""
    missing_id = RecordId()
    response = await async_client.delete(
        f"/api/v1/resumes/{missing_id}",
        headers=auth_headers,
    )

    assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.asyncio
async def test_get_resume_pdf(
    async_client: AsyncClient,
    auth_headers: dict,
    test_resume: Resume,
    monkeypatch: pytest.MonkeyPatch,
):
    """Test resume PDF URL endpoint when PDF key already exists."""
    monkeypatch.setattr(
        "api.routers.resumes.get_storage_provider",
        lambda: MagicMock(
            get_url=MagicMock(return_value="https://example.com/resume.pdf")
        ),
    )
    test_resume.resume_pdf_key = "resumes/test.pdf"
    await test_resume.save()

    response = await async_client.get(
        f"/api/v1/resumes/{test_resume.id}/pdf",
        headers=auth_headers,
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["pdf_url"] == "https://example.com/resume.pdf"


@pytest.mark.asyncio
async def test_download_resume_pdf(
    async_client: AsyncClient,
    auth_headers: dict,
    test_resume: Resume,
    monkeypatch: pytest.MonkeyPatch,
):
    """Test resume PDF download endpoint streams bytes from storage."""
    pdf_bytes = b"%PDF-1.4 test resume"
    monkeypatch.setattr(
        "api.routers.resumes.get_storage_provider",
        lambda: MagicMock(
            get_file=AsyncMock(return_value=pdf_bytes),
        ),
    )
    test_resume.resume_pdf_key = "resumes/test.pdf"
    await test_resume.save()

    response = await async_client.get(
        f"/api/v1/resumes/{test_resume.id}/pdf/download",
        headers=auth_headers,
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.content == pdf_bytes
    assert response.headers["content-type"] == "application/pdf"
    assert "attachment" in response.headers["content-disposition"]


@pytest.mark.asyncio
async def test_duplicate_resume_success(
    async_client: AsyncClient,
    auth_headers: dict,
    test_resume: Resume,
):
    """Duplicating an owned resume clones content/match_analysis with (Copy) title and clears PDF key."""
    from core.schemas.resume_schemas import MatchAnalysis

    test_resume.title = "A" * 198
    test_resume.template_id = "modern"
    test_resume.company_name = "Acme Corp"
    test_resume.job_title = "Staff Engineer"
    test_resume.resume_pdf_key = "resumes/original.pdf"
    test_resume.match_analysis = MatchAnalysis(
        score=91,
        matched_keywords=["Python"],
        missing_skills=["Rust"],
        tailoring_notes=["Keep concise"],
    )
    await test_resume.save()

    response = await async_client.post(
        f"/api/v1/resumes/{test_resume.id}/duplicate",
        headers=auth_headers,
    )

    assert response.status_code == status.HTTP_201_CREATED, response.text
    body = response.json()
    assert body["id"] != str(test_resume.id)
    assert body["title"].endswith(" (Copy)")
    assert len(body["title"]) <= 200
    assert body["template_id"] == "modern"
    assert body["company_name"] == "Acme Corp"
    assert body["job_title"] == "Staff Engineer"
    assert body["content"] == test_resume.content
    assert body["match_analysis"]["score"] == 91
    assert body["has_pdf"] is False

    copied = await Resume.get(RecordId(body["id"]))
    assert copied is not None
    assert copied.resume_pdf_key is None

    original = await Resume.get(test_resume.id)
    assert original is not None
    assert original.resume_pdf_key == "resumes/original.pdf"


@pytest.mark.asyncio
async def test_duplicate_resume_enforces_ownership(
    async_client: AsyncClient,
    auth_headers: dict,
):
    """Duplicating a resume owned by another user returns 404."""
    from tests.factories import make_user

    other = make_user(username="other", email="other@example.com")
    await other.insert()
    other_resume = Resume(
        user_id=other.id,
        profile_id=RecordId(),
        portfolio_id=RecordId(),
        title="Secret Resume",
    )
    await other_resume.insert()

    response = await async_client.post(
        f"/api/v1/resumes/{other_resume.id}/duplicate",
        headers=auth_headers,
    )

    assert response.status_code == status.HTTP_404_NOT_FOUND
