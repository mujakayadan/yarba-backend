"""End-to-end job tests with PostgreSQL and real Typst."""

import asyncio
import json
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from core.database.record import RecordId
from core.models.resume import Resume
from core.models.resume_job import ResumeJob
from core.schemas.resume_schemas import ResumeOutputSchema
from core.services import resume_worker
from core.services.resume_jobs import claim, control, now, owned

PAYLOAD = {"job_description": "Build distributed systems.", "target_pages": 2}
ROOT = "/api/v1/jobs"


@pytest.fixture
def worker(monkeypatch):
    service = resume_worker.generation_service()
    service.job_service.extract_job_info = AsyncMock(
        return_value={"company_name": "Example"}
    )
    service.llm_service.configure_for_user = AsyncMock(return_value={})
    content = ResumeOutputSchema(summary="Python", sections=[])
    service.llm_service.get_structured_completion = AsyncMock(
        return_value=(content, {})
    )
    storage = AsyncMock()
    storage.save_resume_pdf.return_value = "resume.pdf"
    monkeypatch.setattr(resume_worker, "generation_service", lambda: service)
    monkeypatch.setattr(resume_worker, "get_storage_provider", lambda: storage)
    return service, storage


async def test_publish_and_replay(async_client, worker, test_user):
    headers = {"Idempotency-Key": "same"}

    async def send():
        return await async_client.post("/api/v1/resumes", json=PAYLOAD, headers=headers)

    first = await send()
    assert first.status_code == 202, first.text
    jid = first.json()["job_id"]
    assert (await send()).json()["job_id"] == jid
    assert (
        await async_client.post(
            "/api/v1/resumes", json={**PAYLOAD, "target_pages": 1}, headers=headers
        )
    ).status_code == 409
    assert await Resume.get(RecordId(jid)) is None
    assert await owned(RecordId(), RecordId(jid)) is None
    assert await resume_worker.run_one()
    result = await async_client.get(f"{ROOT}/{jid}")
    assert result.json()["state"] == "completed", result.text
    assert (await Resume.get(RecordId(jid))).resume_pdf_key == "resume.pdf"
    assert worker[1].save_resume_pdf.call_args.args[0].startswith(b"%PDF")
    replay = await async_client.get(
        f"{ROOT}/{jid}/events", headers={"Last-Event-ID": "2"}
    )
    events = [
        json.loads(line[6:])
        for line in replay.text.splitlines()
        if line.startswith("data: ")
    ]
    assert events[0]["sequence"] == 3
    assert events[-1]["state"] == "completed"
    assert "fitting" in {item["state"] for item in events}
    assert (await async_client.get(ROOT)).json()[0]["job_id"] == jid


async def test_cancel_and_recovery(async_client, test_user):
    job = (await async_client.post("/api/v1/resumes", json=PAYLOAD)).json()
    jid = RecordId(job["job_id"])
    first = await claim()
    assert not await claim()
    await ResumeJob.find({"id": jid}).update_many(
        {"available": now() - timedelta(seconds=1)}
    )
    second = await claim()
    assert second["lease"] != first["lease"]
    assert not await control(RecordId(), jid, retry=False)
    assert (await async_client.post(f"{ROOT}/{jid}/cancel")).json()[
        "state"
    ] == "cancelled"
    assert not await claim()
    assert (await async_client.post(f"{ROOT}/{jid}/retry")).status_code == 409


async def test_failure_then_retry(async_client, worker):
    service, _ = worker
    service.llm_service.get_structured_completion.side_effect = ValueError(
        "private input"
    )
    jid = (
        await async_client.post(
            "/api/v1/resumes", json={**PAYLOAD, "compile_pdf": False}
        )
    ).json()["job_id"]
    await resume_worker.run_one()
    assert not await Resume.get(RecordId(jid))
    failed = await async_client.get(f"{ROOT}/{jid}")
    assert failed.json()["state"] == "failed" and "private input" not in failed.text
    service.llm_service.get_structured_completion.side_effect = None
    assert (await async_client.post(f"{ROOT}/{jid}/retry")).status_code == 200
    await resume_worker.run_one()
    assert (await async_client.get(f"{ROOT}/{jid}")).json()["state"] == "completed"


async def test_mcp_stream(async_client, worker):
    async def process():
        async with asyncio.timeout(6):
            while not await resume_worker.run_one():
                await asyncio.sleep(0.05)

    task = asyncio.create_task(process())
    payload = {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "tools/call",
        "params": {
            "name": "create_resume",
            "arguments": {**PAYLOAD, "compile_pdf": False},
            "_meta": {"progressToken": 0},
        },
    }
    async with asyncio.timeout(12):
        response = await async_client.post(
            "/mcp",
            json=payload,
            headers={"Accept": "application/json, text/event-stream"},
        )
        await task
    messages = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    assert messages[0]["params"]["progressToken"] == 0
    assert all(m["method"] == "notifications/progress" for m in messages[:-1])
    assert messages[-1]["id"] == 7
    data = json.loads(messages[-1]["result"]["content"][0]["text"])
    assert data["state"] == "completed"
    payload["params"] = {
        "name": "get_resume_job",
        "arguments": {"job_id": data["job_id"]},
    }
    result = await async_client.post("/mcp", json=payload)
    assert not result.json()["result"]["isError"]
    payload["params"] = {
        "name": "regenerate_resume",
        "arguments": {"resume_id": data["resume_id"], "generate_pdf": False},
        "_meta": {"progressToken": "regeneration"},
    }
    task = asyncio.create_task(process())
    response = await async_client.post(
        "/mcp", json=payload, headers={"Accept": "application/json, text/event-stream"}
    )
    await task
    events = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    assert events[0]["params"]["progressToken"] == "regeneration"
    outcome = json.loads(events[-1]["result"]["content"][0]["text"])
    assert (
        outcome["resume_id"] == data["resume_id"]
        and outcome["job_id"] != data["job_id"]
    )


async def test_retry_uses_checkpoint_and_publishes_once(async_client, worker):
    service, storage = worker
    storage.save_resume_pdf.side_effect = RuntimeError("temporary failure")
    jid = (await async_client.post("/api/v1/resumes", json=PAYLOAD)).json()["job_id"]
    await resume_worker.run_one()
    calls = service.llm_service.get_structured_completion.await_count
    assert not await Resume.get(RecordId(jid))
    assert (await async_client.get(f"{ROOT}/{jid}")).json()["retryable"]
    storage.save_resume_pdf.side_effect = None
    await async_client.post(f"{ROOT}/{jid}/retry")
    await resume_worker.run_one()
    assert service.llm_service.get_structured_completion.await_count == calls
    assert (await async_client.get(f"{ROOT}/{jid}")).json()["state"] == "completed"
    assert not await resume_worker.run_one()


async def test_application_waits_for_worker(async_client, worker, test_user):
    from core.services.resume_with_pdf_orchestrator import create_resume_with_pdf

    async with asyncio.timeout(8):
        task = asyncio.create_task(
            create_resume_with_pdf(
                user_id=test_user.id,
                job_description=PAYLOAD["job_description"],
                job_description_url=None,
                compile_pdf=False,
            )
        )
        while not await resume_worker.run_one():
            await asyncio.sleep(0.05)
        resume = await task
    assert resume.user_id == test_user.id
    assert resume.content and not resume.resume_pdf_key


async def test_live_stream_delivers_before_worker_and_resumes(async_client, worker):
    """A buffering HTTP stack would time out before the first event."""
    import socket

    import httpx
    import uvicorn

    from api.main import app

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(app, lifespan="off", log_config=None, access_log=False)
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with (
                asyncio.timeout(15),
                httpx.AsyncClient(
                    base_url=f"http://127.0.0.1:{port}", trust_env=False
                ) as client,
            ):
                while not server.started:
                    await asyncio.sleep(0.02)
                response = await client.post("/api/v1/resumes", json=PAYLOAD)
                assert response.status_code == 202
                jid = response.json()["job_id"]
                path = f"{ROOT}/{jid}/events"
                async with client.stream("GET", path) as stream:
                    assert stream.headers["content-type"].startswith(
                        "text/event-stream"
                    )
                    assert await anext(stream.aiter_lines()) == "id: 1"
                    assert not await Resume.get(RecordId(jid))
                async with client.stream(
                    "GET", path, headers={"Last-Event-ID": "1"}
                ) as stream:
                    assert await resume_worker.run_one()
                    body = await stream.aread()
                    assert body.startswith(b"id: 2")
                    assert b'"state":"completed"' in body
        finally:
            server.should_exit = True
            await task


async def test_regeneration_preserves_original_on_failure_and_reuses_id(
    async_client, worker
):
    service, storage = worker
    rid = (await async_client.post("/api/v1/resumes", json=PAYLOAD)).json()["job_id"]
    await resume_worker.run_one()
    url = f"/api/v1/resumes/{rid}"
    before = (await async_client.get(url)).json()
    assert before["has_pdf"]
    headers = {"Idempotency-Key": "regenerate"}
    r = await async_client.post(url + "/regenerate", headers=headers)
    assert r.status_code == 202
    jid = r.json()["job_id"]
    assert jid != rid
    assert (await async_client.post(url + "/regenerate", headers=headers)).json()[
        "job_id"
    ] == jid
    service.llm_service.get_structured_completion.side_effect = ValueError("provider")
    await resume_worker.run_one()
    assert (await async_client.get(url)).json() == before
    assert (await async_client.get(f"{ROOT}/{jid}")).json()["state"] == "failed"
    service.llm_service.get_structured_completion.side_effect = None
    generated = await Resume.get(RecordId(rid))
    timestamp = now()
    generated.llm_usage.last_used = timestamp
    await generated.save()
    storage.save_resume_pdf.return_value = "new.pdf"
    await async_client.post(f"{ROOT}/{jid}/retry")
    await resume_worker.run_one()
    assert (await async_client.get(f"{ROOT}/{jid}")).json()["resume_id"] == rid
    regenerated = await Resume.get(RecordId(rid))
    assert regenerated.resume_pdf_key == "new.pdf"
    assert regenerated.llm_usage.last_used == timestamp
    storage.delete_file.assert_not_awaited()
    assert not await Resume.get(RecordId(jid))


async def test_regeneration_rejects_stale_edits(async_client, worker):
    rid = (await async_client.post("/api/v1/resumes", json=PAYLOAD)).json()["job_id"]
    await resume_worker.run_one()
    url = f"/api/v1/resumes/{rid}"
    jid = (await async_client.post(url + "/regenerate")).json()["job_id"]
    await Resume.find({"id": rid}).update_many(
        {"title": "Edited", "updated_at": now() + timedelta(seconds=1)},
    )
    await resume_worker.run_one()
    assert (await async_client.get(f"{ROOT}/{jid}")).json()["state"] == "failed"
    assert (await async_client.get(url)).json()["title"] == "Edited"


async def test_dismiss_only_failed_jobs_and_allow_retry(async_client, worker):
    worker[0].llm_service.get_structured_completion.side_effect = ValueError(
        "private input"
    )
    jid = (await async_client.post("/api/v1/resumes", json=PAYLOAD)).json()["job_id"]
    url = f"{ROOT}/{jid}"
    assert (await async_client.post(url + "/dismiss")).status_code == 404
    await resume_worker.run_one()
    assert "tailoring" in (await async_client.get(url)).json()["message"]
    assert (await async_client.post(url + "/dismiss")).status_code == 204
    assert not (await async_client.get(ROOT)).json()
    assert (await async_client.get(url)).json()["retryable"]
    assert (await async_client.post(url + "/retry")).json()["state"] == "queued"
    assert (await async_client.get(ROOT)).json()[0]["job_id"] == jid


@pytest.mark.parametrize("corrected", [True, False])
async def test_unknown_evidence_retries_once(async_client, worker, corrected):
    mock = worker[0].llm_service.get_structured_completion
    invalid = (
        ResumeOutputSchema.model_validate(
            {
                "summary": "Python",
                "sections": [{"section_id": "unknown", "entries": []}],
            }
        ),
        {},
    )
    mock.side_effect = [invalid, mock.return_value if corrected else invalid]
    jid = (
        await async_client.post(
            "/api/v1/resumes", json={**PAYLOAD, "compile_pdf": False}
        )
    ).json()["job_id"]
    await resume_worker.run_one()
    result = (await async_client.get(f"{ROOT}/{jid}")).json()
    assert mock.await_count == 2
    assert "corrected selection" in mock.call_args.kwargs["prompt"]
    assert result["state"] == ("completed" if corrected else "failed")
    if not corrected:
        assert "verified" in result["message"]
        assert not await Resume.get(RecordId(jid))


async def test_mcp_verification_is_private_and_transient(async_client, worker):
    async def call(name, args):
        response = await async_client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": args},
            },
        )
        return json.loads(response.json()["result"]["content"][0]["text"])

    job = await call("create_resume", {**PAYLOAD, "verification": True})
    assert not (await async_client.get(ROOT)).json()
    await resume_worker.run_one()
    result = await call(
        "get_resume_job", {"job_id": job["job_id"], "include_pdf_base64": True}
    )
    assert result["verification"] and result["pdf_base64"].startswith("JVBER")
    assert result["resume_id"] is None
    assert not await Resume.get(RecordId(job["job_id"]))
    worker[1].save_resume_pdf.assert_not_awaited()
    assert not (await async_client.get(ROOT)).json()
