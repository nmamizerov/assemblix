"""Model option checks for new graphs, existing drafts and queued runs."""

from uuid import uuid4

import pytest
from fastapi import HTTPException

from assemblix_api.database.repositories.voice_agent_repository import VoiceAgentRepository
from assemblix_api.database.repositories.workflow_repository import WorkflowRepository
from assemblix_api.dependencies import build_executor
from assemblix_api.enums import ExecutionErrorType, ExecutionStatus
from tests.fixtures.workflows import linear_agent_workflow


@pytest.mark.parametrize("params", [{"unlisted": "private-value"}, ["private-value"]])
async def test_reject_invalid_agent_on_create(params, client, auth_user, auth_headers) -> None:
    """Neither the model policy nor the request parser echoes rejected values."""
    # Arrange
    nodes, edges = linear_agent_workflow()
    nodes[1]["config"]["params"] = params
    payload = {"projectId": str(auth_user.project_id), "nodes": nodes, "edges": edges}

    # Act
    response = await client.post("/api/workflows/", json=payload, headers=auth_headers)

    # Assert
    assert response.status_code == 422
    assert "private-value" not in response.text


@pytest.fixture
async def legacy_graph(db_session, auth_user):
    """Existing graphs may predate the current option policy."""
    nodes, edges = linear_agent_workflow()
    nodes[1]["config"]["params"] = {"unlisted": "private-value"}
    return await WorkflowRepository(db_session).create(
        project_id=auth_user.project_id,
        name="Old draft",
        slug=str(uuid4()),
        nodes=nodes,
        edges=edges,
    )


async def test_draft_review_and_repair(client, auth_headers, legacy_graph) -> None:
    """An editor can open a draft without accidentally saving a masked version."""
    # Arrange
    path = f"/api/workflows/{legacy_graph.id}"

    # Act
    response = await client.get(path, headers=auth_headers)
    nodes = response.json()["nodes"]
    config = nodes[1]["config"]
    autosave = await client.patch(path, headers=auth_headers, json={"nodes": nodes})

    # Assert
    assert "private-value" not in response.text
    assert config["paramsRequireReview"] is True
    assert autosave.status_code == 422
    assert legacy_graph.nodes[1]["config"]["params"] == {"unlisted": "private-value"}

    # Act
    config.pop("paramsRequireReview")
    config["params"] = {"temperature": 0.6}
    repaired = await client.patch(path, headers=auth_headers, json={"nodes": nodes})

    # Assert
    assert repaired.status_code == 200
    assert repaired.json()["nodes"][1]["config"]["params"]["temperature"] == 0.6


@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("PATCH", "", {"name": "Rename"}),
        ("POST", "/publish", {}),
        ("POST", "/copy", {}),
        ("POST", "/execute/debug", {"input": {"message": "Hello"}}),
    ],
)
async def test_invalid_draft_is_blocked(
    method, suffix, body, client, auth_headers, legacy_graph, mock_llm
) -> None:
    """A stored graph is checked even if its nodes were omitted from the request."""
    # Arrange
    path = f"/api/workflows/{legacy_graph.id}{suffix}"
    headers = {**auth_headers, "X-Project-Id": str(legacy_graph.project_id)}

    # Act
    response = await client.request(method, path, headers=headers, json=body)

    # Assert
    assert response.status_code == 422
    assert response.json()["detail"] == {"code": "invalid_agent_options", "nodeIndex": 1}
    assert mock_llm.call_count == 0


async def test_queued_graph_fails_before_preparation(legacy_graph, db_session, mock_llm) -> None:
    """The worker persists a terminal failure without preparing or resuming nodes."""
    # Arrange
    executor = await build_executor(db_session)
    queued = await executor._execution_service.create_queued(legacy_graph.id, None, {})

    # Act
    result = await executor.execute(legacy_graph, {}, execution_id=queued.id)
    await db_session.refresh(queued)

    # Assert
    assert queued.status == ExecutionStatus.FAILED
    assert queued.error_type == ExecutionErrorType.CONFIGURATION_ERROR
    assert queued.error_message == "Invalid agent model options"
    assert result.metadata.steps_count == queued.steps_count == 0
    assert mock_llm.call_count == 0


async def test_cascade_rejects_unlisted_options(
    client, auth_user, auth_headers, db_session, voice_session_service
) -> None:
    """An old voice brain is checked before session setup and masked on read."""
    # Arrange
    config = {
        "mode": "cascade",
        "instructions": [{"role": "system", "content": "Hello"}],
        "tts": {
            "provider": "yandex",
            "model": "yandex-tts-v3-chunk",
            "voiceId": "alena",
            "realtime": True,
        },
        "cascade": {
            "stt": {"provider": "yandex"},
            "brain": {
                "type": "prompt",
                "provider": "openai",
                "model": "gpt-4.1-mini",
                "params": {"unlisted": "private-value"},
            },
        },
    }
    agent = await VoiceAgentRepository(db_session).create(
        project_id=auth_user.project_id, name="Test", config=config
    )

    # Act
    created = await client.post(
        "/api/voice-agents/",
        headers=auth_headers,
        json={"projectId": str(auth_user.project_id), "name": "Test", "config": config},
    )
    read = await client.get(f"/api/voice-agents/{agent.id}", headers=auth_headers)
    with pytest.raises(HTTPException) as exc:
        await voice_session_service.build_setup(
            voice_agent_id=agent.id, project_id=auth_user.project_id
        )

    # Assert
    assert created.status_code == exc.value.status_code == 422
    assert read.json()["config"]["cascade"]["brain"]["paramsRequireReview"] is True
    assert "private-value" not in read.text + created.text
