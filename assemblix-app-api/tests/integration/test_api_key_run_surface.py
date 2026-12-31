"""The run surface, end-to-end with a run-only API key.

A run key is the default key type and the one every pre-existing key becomes. It must
keep doing everything an integration that only *plays* a workflow or a voice agent
needs — these tests are the "nothing an integration relies on breaks" half of the
key-type change (the "everything else is refused" half is ``test_api_key_types.py``):

* ``POST /api/workflows/{id}/execute``       — run a published workflow;
* ``POST /api/workflows/{id}/execute/audio`` — run it from an audio message;
* ``GET  /api/workflows/task/{executionId}`` — poll an async run;
* ``GET  /api/executions/{executionId}/stream`` — follow a run's SSE stream;
* ``POST /api/voice-agents/{id}/sessions``   — mint a voice-agent session token.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest_asyncio

from assemblix_api.database.repositories.voice_agent_repository import VoiceAgentRepository
from tests.fixtures.workflows import agent_config, edge, linear_agent_workflow, node


async def _register_with_run_key(api_client, email: str) -> SimpleNamespace:
    """Register a user and mint a key the default way (no type → run-only)."""
    reg = await api_client.post("/api/auth/register", json={"email": email, "password": "pass1234"})
    assert reg.status_code == 201
    jwt_headers = {"Authorization": f"Bearer {reg.json()['accessToken']}"}
    project_id = reg.json()["projectId"]

    key_resp = await api_client.post(
        "/api/api-keys/",
        json={"projectId": project_id, "name": "integration"},
        headers=jwt_headers,
    )
    assert key_resp.status_code == 201
    assert key_resp.json()["keyType"] == "run"
    key_headers = {"Authorization": f"Bearer {key_resp.json()['apiKey']}"}
    return SimpleNamespace(jwt_headers=jwt_headers, key_headers=key_headers, project_id=project_id)


async def _publish_workflow(
    api_client, account: SimpleNamespace, nodes: list[dict], edges: list[dict]
) -> str:
    """Create and publish a workflow as the signed-in user; return its id."""
    create_resp = await api_client.post(
        "/api/workflows/",
        json={"projectId": account.project_id, "name": "Playable", "nodes": nodes, "edges": edges},
        headers=account.jwt_headers,
    )
    assert create_resp.status_code == 201
    workflow_id = create_resp.json()["id"]
    publish_resp = await api_client.post(
        f"/api/workflows/{workflow_id}/publish", headers=account.jwt_headers
    )
    assert publish_resp.status_code == 200
    return workflow_id


@pytest_asyncio.fixture
async def playable(api_client, mock_llm) -> SimpleNamespace:
    """A published START→AGENT→END workflow plus a run key for its project."""
    mock_llm.set_response("agent reply")
    account = await _register_with_run_key(api_client, "player@example.com")
    nodes, edges = linear_agent_workflow()
    account.workflow_id = await _publish_workflow(api_client, account, nodes, edges)
    return account


@pytest_asyncio.fixture
async def streamable(api_client, mock_llm) -> SimpleNamespace:
    """A published workflow whose agent streams, plus a run key for its project."""
    mock_llm.set_stream(["Hello", " world"])
    account = await _register_with_run_key(api_client, "streamer-run@example.com")
    nodes, edges = linear_agent_workflow()
    for n in nodes:
        if n["type"] == "agent":
            n["config"]["stream"] = True
    account.workflow_id = await _publish_workflow(api_client, account, nodes, edges)
    return account


@pytest_asyncio.fixture
async def voice_playable(api_client, mock_llm) -> SimpleNamespace:
    """A published START(accepts voice)→transcribe→AGENT→END workflow plus a run key."""
    mock_llm.set_response("agent reply")
    account = await _register_with_run_key(api_client, "voice-run@example.com")
    agent_cfg = agent_config(instructions="Reply to the user.")
    nodes = [
        node(
            "start",
            "start",
            {"acceptVoice": True, "voiceModel": {"provider": "openai", "model": "whisper-1"}},
        ),
        node(
            "transcribe",
            "transcribe",
            {"voiceModel": {"provider": "openai", "model": "whisper-1"}},
        ),
        node("agent", "agent", agent_cfg),
        node("end", "end", {}),
    ]
    edges = [edge("start", "transcribe"), edge("transcribe", "agent"), edge("agent", "end")]
    account.workflow_id = await _publish_workflow(api_client, account, nodes, edges)
    return account


async def test_run_key_executes_published_workflow(api_client, playable) -> None:
    """A run key runs a published workflow and gets the completed result."""
    # Act
    resp = await api_client.post(
        f"/api/workflows/{playable.workflow_id}/execute",
        json={"input": {"message": "hi"}, "createSession": True},
        headers=playable.key_headers,
    )

    # Assert
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "completed"
    assert body["output"]["message"] == "agent reply"
    assert body["sessionId"]


async def _wait_until_finished(api_client, execution_id: str, headers: dict) -> None:
    """Block until an async run has left the ``running`` state (bounded)."""
    for _ in range(100):
        resp = await api_client.get(f"/api/workflows/task/{execution_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        if resp.json()["status"] != "running":
            return
        await asyncio.sleep(0.1)
    raise AssertionError("the async run did not finish in time")


async def test_run_key_polls_task_result(api_client, playable) -> None:
    """A run key can poll the result of an async (task=true) run it started."""
    # Arrange — start an async run and let it finish (observed as the signed-in user).
    run = await api_client.post(
        f"/api/workflows/{playable.workflow_id}/execute",
        json={"input": {"message": "hi"}, "task": True},
        headers=playable.key_headers,
    )
    execution_id = run.json()["executionId"]
    owner_headers = {**playable.jwt_headers, "X-Project-Id": playable.project_id}
    await _wait_until_finished(api_client, execution_id, owner_headers)

    # Act
    resp = await api_client.get(f"/api/workflows/task/{execution_id}", headers=playable.key_headers)

    # Assert
    assert resp.status_code == 200
    assert resp.json()["status"] == "completed"
    assert resp.json()["output"]["message"] == "agent reply"


async def test_run_key_follows_execution_stream(api_client, streamable) -> None:
    """A run key can subscribe to the SSE stream of a run it started."""
    # Arrange — task=true returns the execution id immediately
    run = await api_client.post(
        f"/api/workflows/{streamable.workflow_id}/execute",
        json={"input": {"message": "hi"}, "task": True, "stream": True},
        headers=streamable.key_headers,
    )
    execution_id = run.json()["executionId"]

    # Act
    stream = await asyncio.wait_for(
        api_client.get(f"/api/executions/{execution_id}/stream", headers=streamable.key_headers),
        timeout=30.0,
    )

    # Assert
    assert stream.status_code == 200
    assert "event: stream_delta" in stream.text
    assert "event: execution_complete" in stream.text


async def test_run_key_executes_from_audio(api_client, voice_playable, mocker: Any) -> None:
    """A run key can run a voice-accepting workflow from an audio blob."""

    # Arrange — mock the transcription seam.
    async def _fake_transcription(**_: Any) -> SimpleNamespace:
        return SimpleNamespace(text="spoken message", language="en", duration=1.0)

    mocker.patch(
        "assemblix_api.external.voice.transcription.litellm.atranscription",
        side_effect=_fake_transcription,
    )

    # Act
    resp = await api_client.post(
        f"/api/workflows/{voice_playable.workflow_id}/execute/audio",
        files={"file": ("clip.webm", b"fake-audio", "audio/webm")},
        data={"payload": json.dumps({"input": {}, "createSession": True})},
        headers=voice_playable.key_headers,
    )

    # Assert
    assert resp.status_code == 200
    assert resp.json()["status"] == "completed"


async def test_run_key_mints_voice_agent_session(
    client, db_session, auth_user, run_api_key
) -> None:
    """A run key can mint a session token for an active voice agent in its project."""
    # Arrange
    agent = await VoiceAgentRepository(db_session).create(
        project_id=auth_user.project_id,
        name="Receptionist",
        config={
            "instructions": [{"role": "system", "content": "Answer calls."}],
            "voice": {"provider": "openai", "model": "gpt-realtime-2.1", "voiceId": "alloy"},
        },
    )

    # Act
    resp = await client.post(f"/api/voice-agents/{agent.id}/sessions", headers=run_api_key.headers)

    # Assert
    assert resp.status_code == 200
    assert resp.json()["token"]


async def test_run_key_cannot_read_the_trace_of_its_own_run(api_client, playable) -> None:
    """The per-step trace of a run (prompts, node inputs/outputs) is management data."""
    # Arrange
    run = await api_client.post(
        f"/api/workflows/{playable.workflow_id}/execute",
        json={"input": {"message": "hi"}},
        headers=playable.key_headers,
    )
    execution_id = run.json()["executionId"]

    # Act
    resp = await api_client.get(f"/api/executions/{execution_id}", headers=playable.key_headers)

    # Assert
    assert resp.status_code == 403
