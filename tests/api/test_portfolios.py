"""API tests for portfolios endpoints."""

from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from fastapi import status
from httpx import AsyncClient

from api.deps import get_document_parser_service
from api.main import app as fastapi_app
from core.models.portfolio import Portfolio
from core.models.profile import Profile
from core.models.user import User
from tests.factories import make_portfolio, make_profile, make_user


@pytest.mark.asyncio
async def test_get_my_portfolio_and_not_found(
    async_client: AsyncClient,
    auth_headers: dict[str, str],
    test_user: User,
    test_profile: Profile,
    test_portfolio: Portfolio,
) -> None:
    await test_portfolio.delete()
    missing = await async_client.get("/api/v1/portfolios/", headers=auth_headers)
    assert missing.status_code == status.HTTP_404_NOT_FOUND

    portfolio = make_portfolio(user_id=test_user.id, profile_id=test_profile.id)
    await portfolio.insert()

    found = await async_client.get("/api/v1/portfolios/", headers=auth_headers)
    assert found.status_code == status.HTTP_200_OK
    assert found.json()["user_id"] == str(test_user.id)


@pytest.mark.asyncio
async def test_create_portfolio_blocks_foreign_profile_and_allows_own(
    async_client: AsyncClient,
    auth_headers: dict[str, str],
    test_profile: Profile,
) -> None:
    existing = await Portfolio.find_one({"user_id": test_profile.user_id})
    assert existing
    await existing.delete()
    other = make_user(email="foreign@example.com", username="foreignuser")
    await other.insert()
    other_profile = make_profile(user_id=other.id)
    await other_profile.insert()

    forbidden = await async_client.post(
        "/api/v1/portfolios/",
        json={"profile_id": str(other_profile.id)},
        headers=auth_headers,
    )
    assert forbidden.status_code == status.HTTP_403_FORBIDDEN

    created = await async_client.post(
        "/api/v1/portfolios/",
        json={"profile_id": str(test_profile.id), "sections": []},
        headers=auth_headers,
    )
    assert created.status_code == status.HTTP_201_CREATED
    assert created.json()["profile_id"] == str(test_profile.id)


@pytest.mark.asyncio
async def test_portfolio_crud_sections_and_ownership(
    async_client: AsyncClient,
    auth_headers: dict[str, str],
    test_portfolio: Portfolio,
    test_profile: Profile,
) -> None:
    fetched = await async_client.get(
        f"/api/v1/portfolios/{test_portfolio.id}", headers=auth_headers
    )
    assert fetched.status_code == status.HTTP_200_OK

    by_profile = await async_client.get(
        f"/api/v1/portfolios/by-profile/{test_profile.id}", headers=auth_headers
    )
    assert by_profile.status_code == status.HTTP_200_OK

    sections_resp = await async_client.put(
        f"/api/v1/portfolios/{test_portfolio.id}/sections",
        json=[
            {
                "id": "sec-skills",
                "title": "Skills",
                "layout": "grouped_tags",
                "order": 0,
                "enabled": True,
                "groups": [{"label": "Backend", "tags": ["Python", "FastAPI"]}],
            }
        ],
        headers=auth_headers,
    )
    assert sections_resp.status_code == status.HTTP_200_OK
    assert sections_resp.json()["sections"][0]["groups"][0]["label"] == "Backend"

    other = make_user(email="stranger@example.com", username="strangeruser")
    await other.insert()
    stranger_portfolio = make_portfolio(user_id=other.id, profile_id=test_profile.id)
    await stranger_portfolio.insert()

    denied = await async_client.get(
        f"/api/v1/portfolios/{stranger_portfolio.id}", headers=auth_headers
    )
    assert denied.status_code == status.HTTP_403_FORBIDDEN

    deleted = await async_client.delete(
        f"/api/v1/portfolios/{test_portfolio.id}", headers=auth_headers
    )
    assert deleted.status_code == status.HTTP_204_NO_CONTENT


@pytest.mark.asyncio
async def test_parse_portfolio_document_validates_and_parses(
    async_client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    invalid = await async_client.post(
        "/api/v1/portfolios/parse-document",
        headers=auth_headers,
        files={"file": ("bad.txt", BytesIO(b"not a pdf"), "text/plain")},
    )
    assert invalid.status_code in {
        status.HTTP_400_BAD_REQUEST,
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
    }

    mock_parser = AsyncMock()
    mock_parser.parse_to_portfolio_data = AsyncMock(
        return_value={
            "sections": [
                {
                    "id": "sec-1",
                    "title": "Skills",
                    "layout": "grouped_tags",
                    "order": 0,
                    "enabled": True,
                    "groups": [{"label": "Langs", "tags": ["Python"]}],
                }
            ]
        }
    )
    fastapi_app.dependency_overrides[get_document_parser_service] = lambda: mock_parser

    parsed = await async_client.post(
        "/api/v1/portfolios/parse-document",
        headers=auth_headers,
        files={"file": ("resume.pdf", BytesIO(b"%PDF-1.4 sample"), "application/pdf")},
    )
    assert parsed.status_code == status.HTTP_200_OK
    assert parsed.json()["sections"][0]["groups"][0]["label"] == "Langs"

    # Browsers sometimes send DOCX as application/octet-stream; PK magic bytes must still pass.
    docx_octet = await async_client.post(
        "/api/v1/portfolios/parse-document",
        headers=auth_headers,
        files={
            "file": (
                "resume.docx",
                BytesIO(b"PK\x03\x04sample-docx-zip"),
                "application/octet-stream",
            )
        },
    )
    assert docx_octet.status_code == status.HTTP_200_OK

    spoofed = await async_client.post(
        "/api/v1/portfolios/parse-document",
        headers=auth_headers,
        files={
            "file": (
                "fake.docx",
                BytesIO(b"not-a-zip"),
                "application/octet-stream",
            )
        },
    )
    assert spoofed.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.asyncio
async def test_parse_portfolio_documents_and_transcript_endpoints(
    async_client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    mock_parser = AsyncMock()
    mock_parser.parse_files_to_portfolio_data = AsyncMock(
        return_value={
            "sections": [
                {
                    "id": "sec-core",
                    "title": "Skills",
                    "layout": "grouped_tags",
                    "order": 0,
                    "enabled": True,
                    "groups": [{"label": "Core", "tags": ["FastAPI", "React"]}],
                }
            ]
        }
    )
    mock_parser.parse_transcript_files = AsyncMock(
        return_value={
            "id": "sec-edu",
            "title": "Education",
            "layout": "timeline",
            "order": 0,
            "enabled": True,
            "entries": [
                {
                    "title": "BS in Computer Science",
                    "subtitle": "State University",
                    "period": "2020 - 2024",
                    "location": "Austin, TX",
                    "meta": "GPA: 3.9",
                    "bullets": ["CS 101: Algorithms (A)"],
                }
            ],
        }
    )
    fastapi_app.dependency_overrides[get_document_parser_service] = lambda: mock_parser

    multi_resp = await async_client.post(
        "/api/v1/portfolios/parse-documents",
        headers=auth_headers,
        files=[
            ("files", ("resume.pdf", BytesIO(b"%PDF-1.4 resume"), "application/pdf")),
            (
                "files",
                (
                    "cv.docx",
                    BytesIO(b"PK\x03\x04docx-payload"),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ),
            ),
        ],
    )
    assert multi_resp.status_code == status.HTTP_200_OK
    assert multi_resp.json()["sections"][0]["groups"][0]["tags"] == ["FastAPI", "React"]

    too_many = await async_client.post(
        "/api/v1/portfolios/parse-documents",
        headers=auth_headers,
        files=[
            ("files", (f"doc{i}.pdf", BytesIO(b"%PDF-1.4"), "application/pdf"))
            for i in range(11)
        ],
    )
    assert too_many.status_code == status.HTTP_400_BAD_REQUEST

    transcript_resp = await async_client.post(
        "/api/v1/portfolios/parse-transcript",
        headers=auth_headers,
        files=[
            (
                "files",
                ("transcript.pdf", BytesIO(b"%PDF-1.4 transcript"), "application/pdf"),
            ),
        ],
    )
    assert transcript_resp.status_code == status.HTTP_200_OK
    body = transcript_resp.json()
    assert body["source_files"] == ["transcript.pdf"]
    assert body["section"]["title"] == "Education"
    assert body["section"]["entries"][0]["subtitle"] == "State University"
    assert body["section"]["entries"][0]["bullets"] == ["CS 101: Algorithms (A)"]
