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
from core.models.portfolio import Portfolio, PortfolioSection, SectionEntry, TagGroup
from core.models.profile import PersonalInformation, Profile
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
    assert "update_portfolio" in body["tools"]
    assert "audit_portfolio_bullets" in body["tools"]
    assert "upsert_portfolio_entry" in body["tools"]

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
        "audit_portfolio_bullets",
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


async def _call_mcp_tool(
    async_client: AsyncClient,
    *,
    name: str,
    arguments: dict,
    headers: dict[str, str],
    rpc_id: int = 1,
) -> dict:
    resp = await async_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": rpc_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        headers=headers,
    )
    assert resp.status_code == 200
    return resp.json()["result"]


@pytest.mark.asyncio
async def test_mcp_update_portfolio_scope_enforcement(
    async_client: AsyncClient,
    test_user,
    test_profile,
    test_portfolio,
) -> None:
    fastapi_app.dependency_overrides.pop(get_current_user, None)
    fastapi_app.dependency_overrides.pop(get_current_active_user, None)

    now = datetime.now(UTC)
    readonly_pat = generate_token(AGENT_TOKEN_PREFIX)
    await AgentAccessToken(
        token_hash=hash_token(readonly_pat),
        user_id=test_user.id,
        label="readonly-profile",
        scopes=["profiles:read"],
        is_active=True,
        created_at=now,
        updated_at=now,
    ).insert()
    readonly_headers = {"Authorization": f"Bearer {readonly_pat}"}

    list_readonly = await async_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers=readonly_headers,
    )
    assert list_readonly.status_code == 200
    readonly_names = {t["name"] for t in list_readonly.json()["result"]["tools"]}
    assert "get_portfolio" in readonly_names
    assert "update_portfolio" not in readonly_names

    denied = await _call_mcp_tool(
        async_client,
        name="update_portfolio",
        arguments={"life_story": "Should not be written"},
        headers=readonly_headers,
        rpc_id=2,
    )
    assert denied["isError"] is True
    assert "profiles:write" in denied["content"][0]["text"]

    unchanged_profile = await Profile.find_one(Profile.table.c.user_id == test_user.id)
    assert unchanged_profile is not None
    assert unchanged_profile.life_story == test_profile.life_story

    write_pat = generate_token(AGENT_TOKEN_PREFIX)
    await AgentAccessToken(
        token_hash=hash_token(write_pat),
        user_id=test_user.id,
        label="write-profile",
        scopes=["profiles:write"],
        is_active=True,
        created_at=now,
        updated_at=now,
    ).insert()
    write_headers = {"Authorization": f"Bearer {write_pat}"}

    list_write = await async_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        headers=write_headers,
    )
    assert list_write.status_code == 200
    write_tools = {t["name"]: t for t in list_write.json()["result"]["tools"]}
    assert "update_portfolio" in write_tools
    assert (
        "personal_information"
        in write_tools["update_portfolio"]["inputSchema"]["properties"]
    )

    allowed = await _call_mcp_tool(
        async_client,
        name="update_portfolio",
        arguments={"life_story": "Updated via PAT"},
        headers=write_headers,
        rpc_id=4,
    )
    assert allowed["isError"] is False
    payload = json.loads(allowed["content"][0]["text"])
    assert payload["life_story"] == "Updated via PAT"
    assert "updated_at" in payload


@pytest.mark.asyncio
async def test_mcp_update_portfolio_partial_patches_and_preservation(
    async_client: AsyncClient,
    test_user,
    test_profile,
    test_portfolio,
    auth_headers,
) -> None:
    profile = await Profile.find_one(Profile.table.c.user_id == test_user.id)
    assert profile is not None
    profile.personal_information = PersonalInformation(
        full_name="Ada Lovelace",
        email="ada@example.com",
        phone="+1-555-0100",
        address="London, UK",
        linkedin="https://linkedin.com/in/ada",
        github="https://github.com/ada",
        website="https://ada.dev",
        calendly_url="https://calendly.com/ada",
    )
    profile.life_story = "Original story"
    profile.api_keys = {"openai": "sk-secret-value"}
    profile.demographics_encrypted = "enc-demographics"
    profile.apply_credentials_encrypted = "enc-creds"
    await profile.save()

    portfolio = await Portfolio.find_one(Portfolio.table.c.user_id == test_user.id)
    assert portfolio is not None
    portfolio.sections = [
        PortfolioSection(
            id="sum-1",
            title="Career Summary",
            layout="summary",
            order=0,
            enabled=True,
            text="Systems engineer focused on compilers.",
        ),
        PortfolioSection(
            id="exp-1",
            title="Work Experience",
            layout="timeline",
            order=1,
            enabled=True,
            entries=[
                SectionEntry(
                    title="Senior Engineer",
                    subtitle="Analytical Engines",
                    location="London",
                    start_date="2023-01",
                    current=True,
                    description="Core runtime team",
                    bullets=["Built engine", "Wrote docs", "Mentored interns"],
                ),
                SectionEntry(
                    title="Junior Engineer",
                    subtitle="Babbage Co",
                    bullets=["Assisted proofs"],
                ),
            ],
        ),
        PortfolioSection(
            id="skills-1",
            title="Skills",
            layout="grouped_tags",
            order=2,
            enabled=True,
            groups=[
                TagGroup(label="Languages", tags=["Python", "Java"]),
                TagGroup(label="Infra", tags=["Docker"]),
            ],
        ),
    ]
    await portfolio.save()

    # 1. Partial personal_information update (preserves omitted fields and sections)
    pi_res = await _call_mcp_tool(
        async_client,
        name="update_portfolio",
        arguments={
            "personal_information": {
                "phone": "+1-555-0199",
                "website": None,
            }
        },
        headers=auth_headers,
        rpc_id=10,
    )
    assert pi_res["isError"] is False
    pi_payload = json.loads(pi_res["content"][0]["text"])
    assert pi_payload["personal_information"] == {
        "full_name": "Ada Lovelace",
        "email": "ada@example.com",
        "phone": "+1-555-0199",
        "address": "London, UK",
        "linkedin": "https://linkedin.com/in/ada",
        "github": "https://github.com/ada",
        "website": None,
        "calendly_url": "https://calendly.com/ada",
    }
    assert pi_payload["life_story"] == "Original story"
    assert [s["id"] for s in pi_payload["sections"]] == ["sum-1", "exp-1", "skills-1"]
    serialized_text = json.dumps(pi_payload)
    assert "sk-secret-value" not in serialized_text
    assert "enc-demographics" not in serialized_text
    assert "enc-creds" not in serialized_text

    # 2. Granular section, entry, bullet, and tag-group patches
    sec_res = await _call_mcp_tool(
        async_client,
        name="update_portfolio",
        arguments={
            "life_story": "Updated narrative.",
            "sections": [
                {
                    "id": "exp-1",
                    "entry_patches": [
                        {
                            "index": 0,
                            "title": "Staff Engineer",
                            "end_date": "2025-06",
                            "current": False,
                            "bullet_patches": [
                                {
                                    "op": "replace",
                                    "index": 0,
                                    "text": "Architected engine",
                                },
                                {"op": "delete", "index": 1},
                                {"op": "append", "text": "Cut latency by 40%"},
                            ],
                        },
                        {
                            "op": "append",
                            "title": "Research Intern",
                            "subtitle": "University Lab",
                            "bullets": ["Published benchmark"],
                        },
                    ],
                },
                {
                    "id": "skills-1",
                    "group_patches": [
                        {
                            "match_label": "Languages",
                            "add_tags": ["Rust", "Python"],
                            "remove_tags": ["Java"],
                        },
                        {
                            "op": "append",
                            "label": "Databases",
                            "tags": ["MongoDB"],
                        },
                    ],
                },
                {
                    "id": "pubs-1",
                    "op": "create",
                    "title": "Publications",
                    "layout": "bullets",
                    "entries": [{"title": "Notes on the Engine", "meta": "1843"}],
                },
            ],
        },
        headers=auth_headers,
        rpc_id=11,
    )
    assert sec_res["isError"] is False
    sec_payload = json.loads(sec_res["content"][0]["text"])
    assert sec_payload["life_story"] == "Updated narrative."

    # Untouched summary section preserved
    sections_by_id = {s["id"]: s for s in sec_payload["sections"]}
    assert sections_by_id["sum-1"]["text"] == "Systems engineer focused on compilers."

    # Work experience entry 0 preserved untouched fields & updated period + bullets
    exp_entries = sections_by_id["exp-1"]["entries"]
    assert len(exp_entries) == 3
    assert exp_entries[0]["title"] == "Staff Engineer"
    assert exp_entries[0]["subtitle"] == "Analytical Engines"
    assert exp_entries[0]["location"] == "London"
    assert exp_entries[0]["description"] == "Core runtime team"
    assert exp_entries[0]["period"] == "Jan 2023 - Jun 2025"
    assert exp_entries[0]["bullets"] == [
        "Architected engine",
        "Mentored interns",
        "Cut latency by 40%",
    ]
    assert exp_entries[1]["title"] == "Junior Engineer"
    assert exp_entries[2]["title"] == "Research Intern"

    # Skills groups patched without clobbering Infra
    skill_groups = sections_by_id["skills-1"]["groups"]
    assert skill_groups == [
        {"label": "Languages", "tags": ["Python", "Rust"]},
        {"label": "Infra", "tags": ["Docker"]},
        {"label": "Databases", "tags": ["MongoDB"]},
    ]

    # Newly created section appended at end
    assert [s["id"] for s in sec_payload["sections"]] == [
        "sum-1",
        "exp-1",
        "skills-1",
        "pubs-1",
    ]

    # 3. Reorder + disable + delete, and verify match with get_portfolio
    reorder_res = await _call_mcp_tool(
        async_client,
        name="update_portfolio",
        arguments={
            "sections": [
                {"id": "pubs-1", "order": 0},
                {"id": "sum-1", "enabled": False},
                {"id": "skills-1", "op": "delete"},
            ]
        },
        headers=auth_headers,
        rpc_id=12,
    )
    assert reorder_res["isError"] is False
    reorder_payload = json.loads(reorder_res["content"][0]["text"])
    assert [s["id"] for s in reorder_payload["sections"]] == ["pubs-1", "exp-1"]

    get_res = await _call_mcp_tool(
        async_client,
        name="get_portfolio",
        arguments={},
        headers=auth_headers,
        rpc_id=13,
    )
    get_payload = json.loads(get_res["content"][0]["text"])
    assert {
        "personal_information": reorder_payload["personal_information"],
        "life_story": reorder_payload["life_story"],
        "sections": reorder_payload["sections"],
    } == get_payload


@pytest.mark.asyncio
async def test_mcp_update_portfolio_validation_and_atomicity(
    async_client: AsyncClient,
    test_user,
    test_profile,
    test_portfolio,
    auth_headers,
) -> None:
    portfolio = await Portfolio.find_one(Portfolio.table.c.user_id == test_user.id)
    assert portfolio is not None
    portfolio.sections = [
        PortfolioSection(
            id="exp-1",
            title="Work Experience",
            layout="timeline",
            order=0,
            enabled=True,
            entries=[SectionEntry(title="Engineer", bullets=["One"])],
        )
    ]
    await portfolio.save()

    invalid_payloads = [
        {},
        {"unknown_key": 1},
        {"personal_information": {}},
        {"personal_information": {"email": "not-an-email"}},
        {"personal_information": {"email": None}},
        {"sections": []},
        {
            "sections": [
                {
                    "id": "exp-1",
                    "entry_patches": [{"index": 0, "start_date": "2025-13"}],
                }
            ]
        },
        {
            "sections": [
                {"id": "exp-1", "entry_patches": [{"index": 5, "title": "OOB"}]}
            ]
        },
        {
            "sections": [
                {
                    "id": "exp-1",
                    "entry_patches": [
                        {
                            "index": 0,
                            "bullet_patches": [
                                {"op": "replace", "index": 3, "text": "OOB"}
                            ],
                        }
                    ],
                }
            ]
        },
        {
            "sections": [
                {
                    "id": "exp-1",
                    "entry_patches": [
                        {
                            "index": 0,
                            "bullets": ["A"],
                            "bullet_patches": [{"op": "append", "text": "B"}],
                        }
                    ],
                }
            ]
        },
    ]

    for idx, bad_args in enumerate(invalid_payloads, start=20):
        res = await _call_mcp_tool(
            async_client,
            name="update_portfolio",
            arguments=bad_args,
            headers=auth_headers,
            rpc_id=idx,
        )
        assert res["isError"] is True, f"Expected error for payload {bad_args}"

    # Atomicity: valid personal_information + missing section id must not persist profile
    profile_before = await Profile.find_one(Profile.table.c.user_id == test_user.id)
    assert profile_before is not None
    original_phone = profile_before.personal_information.phone

    atomic_fail = await _call_mcp_tool(
        async_client,
        name="update_portfolio",
        arguments={
            "personal_information": {"phone": "+1-555-9999"},
            "sections": [{"id": "missing-sec", "title": "Nope"}],
        },
        headers=auth_headers,
        rpc_id=40,
    )
    assert atomic_fail["isError"] is True

    profile_after = await Profile.find_one(Profile.table.c.user_id == test_user.id)
    assert profile_after is not None
    assert profile_after.personal_information.phone == original_phone


@pytest.mark.asyncio
async def test_mcp_audit_portfolio_bullets_and_upsert_portfolio_entry(
    async_client: AsyncClient,
    test_user,
    test_portfolio,
) -> None:
    test_portfolio.sections = [
        PortfolioSection(
            id="proj-1",
            title="Projects",
            layout="bullets",
            order=0,
            enabled=True,
            entries=[
                SectionEntry(
                    title="YARBA",
                    source_key="github:alice/yarba",
                    bullets=["Utilized a AI/ML tool for optimal performance."],
                )
            ],
        )
    ]
    await test_portfolio.save()

    fastapi_app.dependency_overrides.pop(get_current_user, None)
    fastapi_app.dependency_overrides.pop(get_current_active_user, None)

    now = datetime.now(UTC)
    read_pat = generate_token(AGENT_TOKEN_PREFIX)
    await AgentAccessToken(
        token_hash=hash_token(read_pat),
        user_id=test_user.id,
        label="read-audit",
        scopes=["profiles:read"],
        is_active=True,
        created_at=now,
        updated_at=now,
    ).insert()

    write_pat = generate_token(AGENT_TOKEN_PREFIX)
    await AgentAccessToken(
        token_hash=hash_token(write_pat),
        user_id=test_user.id,
        label="write-upsert",
        scopes=["portfolios:write"],
        is_active=True,
        created_at=now,
        updated_at=now,
    ).insert()

    # 1. audit_portfolio_bullets succeeds with profiles:read
    audit_res = await _call_mcp_tool(
        async_client,
        name="audit_portfolio_bullets",
        arguments={},
        headers={"Authorization": f"Bearer {read_pat}"},
        rpc_id=100,
    )
    assert audit_res["isError"] is False
    audit_payload = json.loads(audit_res["content"][0]["text"])
    assert audit_payload["total_bullets"] == 1
    assert audit_payload["issue_counts"]["weak_verb"] == 1
    assert audit_payload["issue_counts"]["fluff"] == 1

    # 2. upsert_portfolio_entry denied with profiles:read only
    denied_upsert = await _call_mcp_tool(
        async_client,
        name="upsert_portfolio_entry",
        arguments={
            "source_key": "github:alice/yarba",
            "title": "YARBA",
            "bullets": [
                "Architected an async FastAPI backend with Pydantic validation and Redis queues, cutting latency by 40%."
            ],
        },
        headers={"Authorization": f"Bearer {read_pat}"},
        rpc_id=101,
    )
    assert denied_upsert["isError"] is True
    assert "portfolios:write" in denied_upsert["content"][0]["text"]

    # 3. upsert_portfolio_entry succeeds with portfolios:write and updates idempotently
    ok_upsert = await _call_mcp_tool(
        async_client,
        name="upsert_portfolio_entry",
        arguments={
            "source_key": "github:alice/yarba",
            "title": "YARBA Platform",
            "bullets": [
                "Architected an async FastAPI backend with Pydantic validation and Redis queues, cutting latency by 40%."
            ],
        },
        headers={"Authorization": f"Bearer {write_pat}"},
        rpc_id=102,
    )
    assert ok_upsert["isError"] is False
    upsert_payload = json.loads(ok_upsert["content"][0]["text"])
    assert upsert_payload["action"] == "updated"
    assert upsert_payload["entry"]["title"] == "YARBA Platform"
    assert upsert_payload["bullet_audit"]["score"] == 100
