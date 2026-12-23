"""Tests for the YARBA remote Streamable HTTP MCP endpoint (/mcp)."""

import base64
import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient

from api.main import app as fastapi_app
from api.middleware.auth import get_current_active_user, get_current_user
from core.models.agent_access_token import AgentAccessToken
from core.models.portfolio import PortfolioSection, SectionEntry
from core.models.resume import Resume
from core.utils.tokens import AGENT_TOKEN_PREFIX, generate_token, hash_token


@pytest.mark.asyncio
async def test_mcp_discovery_and_auth_required(async_client: AsyncClient) -> None:
    disc = await async_client.get("/mcp")
    assert disc.status_code == 200
    body = disc.json()
    assert body["name"] == "yarba-mcp"
    assert body["transport"] == "streamable-http"
    assert "create_resume" in body["tools"]
    assert "get_resume_pdf" in body["tools"]

    fastapi_app.dependency_overrides.pop(get_current_user, None)
    fastapi_app.dependency_overrides.pop(get_current_active_user, None)

    unauth = await async_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert unauth.status_code == 401


@pytest.mark.asyncio
async def test_mcp_initialize_ping_and_scoped_tools_list(
    async_client: AsyncClient,
    test_user,
    auth_headers,
) -> None:
    # 1. initialize + ping + notification with human JWT
    init_resp = await async_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        headers=auth_headers,
    )
    assert init_resp.status_code == 200
    init_data = init_resp.json()["result"]
    assert init_data["serverInfo"]["name"] == "yarba-mcp"
    assert init_data["capabilities"] == {"tools": {}}

    notif_resp = await async_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers=auth_headers,
    )
    assert notif_resp.status_code == 202

    ping_resp = await async_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
        headers=auth_headers,
    )
    assert ping_resp.status_code == 200
    assert ping_resp.json()["result"] == {}

    # 2. Scoped PAT only sees tools within its granted scopes (real PAT auth)
    fastapi_app.dependency_overrides.pop(get_current_user, None)
    fastapi_app.dependency_overrides.pop(get_current_active_user, None)

    raw_pat = generate_token(AGENT_TOKEN_PREFIX)
    now = datetime.now(UTC)
    await AgentAccessToken(
        token_hash=hash_token(raw_pat),
        user_id=test_user.id,
        label="readonly-mcp",
        scopes=["profiles:read", "resumes:read"],
        is_active=True,
        created_at=now,
        updated_at=now,
    ).insert()
    pat_headers = {"Authorization": f"Bearer {raw_pat}"}

    list_resp = await async_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        headers=pat_headers,
    )
    assert list_resp.status_code == 200
    tool_names = {t["name"] for t in list_resp.json()["result"]["tools"]}
    assert tool_names == {
        "get_portfolio",
        "list_resume_templates",
        "list_resumes",
        "get_resume",
        "get_resume_pdf",
    }

    # Calling a write tool with read-only PAT returns isError=True with missing scope
    denied = await async_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "create_resume",
                "arguments": {
                    "job_description": "Senior AI Engineer role description."
                },
            },
        },
        headers=pat_headers,
    )
    assert denied.status_code == 200
    res = denied.json()["result"]
    assert res["isError"] is True
    assert "resumes:write" in res["content"][0]["text"]


@pytest.mark.asyncio
async def test_mcp_get_portfolio_and_get_resume_pdf(
    async_client: AsyncClient,
    test_user,
    test_profile,
    test_portfolio,
    auth_headers,
    caplog,
) -> None:
    test_portfolio.sections = [
        PortfolioSection(
            id="exp-1",
            title="Work Experience",
            layout="timeline",
            order=0,
            enabled=True,
            entries=[SectionEntry(title="Sr. AI Engineer", subtitle="Acme")],
        )
    ]
    await test_portfolio.save()

    with caplog.at_level("INFO", logger="api.routers.mcp"):
        port_resp = await async_client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {"name": "get_portfolio", "arguments": {}},
            },
            headers=auth_headers,
        )
    assert port_resp.status_code == 200
    assert any(
        "MCP tools/call ok tool=get_portfolio" in rec.message for rec in caplog.records
    )
    port_result = port_resp.json()["result"]
    assert port_result["isError"] is False
    port_payload = json.loads(port_result["content"][0]["text"])
    assert port_payload["sections"][0]["title"] == "Work Experience"

    # Stored PDF returned directly with pdf_url + pdf_base64
    resume = Resume(
        user_id=test_user.id,
        profile_id=test_profile.id,
        portfolio_id=test_portfolio.id,
        title="Acme Sr AI Engineer",
        company_name="Acme",
        job_title="Sr AI Engineer",
        template_id="editorial",
        resume_pdf_key="resumes/test.pdf",
        content={"sections": []},
    )
    await resume.insert()

    fake_storage = MagicMock()
    fake_storage.get_file = AsyncMock(return_value=b"%PDF-1.4\nfake-bytes")
    fake_storage.get_url = MagicMock(
        return_value="https://cdn.yarba.app/resumes/test.pdf"
    )

    with patch("api.routers.mcp.get_storage_provider", return_value=fake_storage):
        pdf_resp = await async_client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "get_resume_pdf",
                    "arguments": {"resume_id": str(resume.id), "include_base64": True},
                },
            },
            headers=auth_headers,
        )

    assert pdf_resp.status_code == 200
    pdf_result = pdf_resp.json()["result"]
    assert pdf_result["isError"] is False
    pdf_payload = json.loads(pdf_result["content"][0]["text"])
    assert pdf_payload["pdf_url"] == "https://cdn.yarba.app/resumes/test.pdf"
    assert pdf_payload["size_bytes"] == len(b"%PDF-1.4\nfake-bytes")
    assert base64.b64decode(pdf_payload["pdf_base64"]) == b"%PDF-1.4\nfake-bytes"
