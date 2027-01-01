"""Debug SSE streams when several debug runs are in progress at once.

Case: two projects start a debug run at the same moment. Each response carries the
events of its own run, from start to completion, and nothing of the other run.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from tests.fixtures.workflows import linear_agent_workflow


async def _project_with_draft(api_client, email: str) -> SimpleNamespace:
    reg = await api_client.post("/api/auth/register", json={"email": email, "password": "pass1234"})
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['accessToken']}"}
    project_id = reg.json()["projectId"]
    nodes, edges = linear_agent_workflow()
    created = await api_client.post(
        "/api/workflows/",
        json={"projectId": project_id, "name": "Draft", "nodes": nodes, "edges": edges},
        headers=headers,
    )
    assert created.status_code == 201
    return SimpleNamespace(
        workflow_id=created.json()["id"], headers={**headers, "X-Project-Id": project_id}
    )


async def _debug_run(api_client, project: SimpleNamespace, message: str) -> str:
    resp = await api_client.post(
        f"/api/workflows/{project.workflow_id}/execute/debug",
        json={"input": {"message": message}},
        headers=project.headers,
    )
    assert resp.status_code == 200
    return resp.text


def _execution_ids(body: str) -> set[str]:
    return {
        json.loads(line[len("data: ") :])["execution_id"]
        for line in body.splitlines()
        if line.startswith("data: ")
    }


async def test_concurrent_debug_runs_stream_their_own_events(api_client, mock_llm) -> None:
    """Two debug runs started together → each SSE response follows only its own run."""
    # Arrange
    mock_llm.set_response("ok")
    first = await _project_with_draft(api_client, "first@example.com")
    second = await _project_with_draft(api_client, "second@example.com")

    # Act
    first_body, second_body = await asyncio.wait_for(
        asyncio.gather(
            _debug_run(api_client, first, "message-one"),
            _debug_run(api_client, second, "message-two"),
        ),
        timeout=15.0,
    )

    # Assert
    assert "message-one" in first_body and "message-two" not in first_body
    assert "message-two" in second_body and "message-one" not in second_body
    assert "event: execution_complete" in first_body
    assert "event: execution_complete" in second_body
    assert len(_execution_ids(first_body)) == 1
    assert len(_execution_ids(second_body)) == 1
    assert _execution_ids(first_body) != _execution_ids(second_body)
