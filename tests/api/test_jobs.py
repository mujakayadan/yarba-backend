"""API tests for job extraction router."""

from unittest.mock import AsyncMock

import pytest
from fastapi import status
from httpx import AsyncClient

from api.deps import get_job_service
from api.main import app as fastapi_app
from core.models.job_extractor import JobDetails


@pytest.mark.asyncio
async def test_extract_job_requires_auth(async_client: AsyncClient) -> None:
    fastapi_app.dependency_overrides.clear()
    resp = await async_client.post(
        "/api/v1/jobs/extract/", params={"url": "https://example.com/jobs/1"}
    )
    assert resp.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.asyncio
async def test_extract_job_success_and_not_found(
    async_client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    mock_job_service = AsyncMock()
    mock_job_service.extract_job_details_from_url = AsyncMock(
        return_value=JobDetails(
            description="Senior Python Backend Engineer",
            extraction_time="0.25 seconds",
            extraction_metadata={"source": "json_ld"},
        )
    )
    fastapi_app.dependency_overrides[get_job_service] = lambda: mock_job_service

    ok_resp = await async_client.post(
        "/api/v1/jobs/extract/",
        params={"url": "https://example.com/jobs/1"},
        headers=auth_headers,
    )
    assert ok_resp.status_code == status.HTTP_200_OK
    assert ok_resp.json()["description"] == "Senior Python Backend Engineer"

    mock_job_service.extract_job_details_from_url = AsyncMock(return_value=None)
    missing_resp = await async_client.post(
        "/api/v1/jobs/extract/",
        params={"url": "https://example.com/jobs/missing"},
        headers=auth_headers,
    )
    assert missing_resp.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.asyncio
async def test_extract_job_maps_validation_errors(
    async_client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    mock_job_service = AsyncMock()
    mock_job_service.extract_job_details_from_url = AsyncMock(
        side_effect=ValueError("Blocked non-public IP")
    )
    fastapi_app.dependency_overrides[get_job_service] = lambda: mock_job_service

    bad_resp = await async_client.post(
        "/api/v1/jobs/extract/",
        params={"url": "https://example.com/jobs/1"},
        headers=auth_headers,
    )
    assert bad_resp.status_code == status.HTTP_400_BAD_REQUEST
