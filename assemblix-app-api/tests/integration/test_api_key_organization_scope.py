"""Organization-wide run keys: one run-only key for every project of an organization.

Cases covered (agreed scope of the change):

* creating a key — ``scope=organization`` gives a run-only key bound to the
  organization of the given project; it can never be a ``manage`` key; only the
  organization owner, signed in, may create one (not another member, not an API key);
* the secret is returned once, on creation only;
* such a key runs workflows of every project of its organization, including a project
  created after the key, polls the result of those runs and mints voice-agent sessions;
* a workflow, run or voice agent of **another** organization answers 404 — the same
  answer as for an id that does not exist;
* outside the run surface the key is refused like any other run key (403);
* project keys are unchanged: they keep working in their project and stay refused
  in a sibling project of the same organization;
* the key shows up in the key list of every project of the organization, marked with
  its scope; only the owner can delete it, and a deleted key stops working.
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest_asyncio

from assemblix_api.core.api_key_access import ORGANIZATION_KEY_TARGETS, RUN_KEY_ROUTES
from assemblix_api.database.repositories.voice_agent_repository import VoiceAgentRepository
from tests.fixtures.workflows import linear_agent_workflow

_VOICE_AGENT_CONFIG = {
    "instructions": [{"role": "system", "content": "Answer calls."}],
    "voice": {"provider": "openai", "model": "gpt-realtime-2.1", "voiceId": "alloy"},
}


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _register(api_client, email: str) -> SimpleNamespace:
    """Register a user; return their session headers, default project and organization."""
    reg = await api_client.post("/api/auth/register", json={"email": email, "password": "pass1234"})
    assert reg.status_code == 201, reg.text
    jwt_headers = _bearer(reg.json()["accessToken"])
    project_id = reg.json()["projectId"]
    project = await api_client.get(f"/api/projects/{project_id}", headers=jwt_headers)
    assert project.status_code == 200, project.text
    return SimpleNamespace(
        email=email,
        jwt_headers=jwt_headers,
        project_id=project_id,
        organization_id=project.json()["organizationId"],
    )


async def _create_project(api_client, account: SimpleNamespace, name: str) -> str:
    """Create one more project in the account's organization; return its id."""
    resp = await api_client.post("/api/projects/", json={"name": name}, headers=account.jwt_headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _publish_workflow(api_client, account: SimpleNamespace, project_id: str) -> str:
    """Create and publish a START→AGENT→END workflow in ``project_id``; return its id."""
    nodes, edges = linear_agent_workflow()
    create_resp = await api_client.post(
        "/api/workflows/",
        json={"projectId": project_id, "name": "Playable", "nodes": nodes, "edges": edges},
        headers=account.jwt_headers,
    )
    assert create_resp.status_code == 201, create_resp.text
    workflow_id = create_resp.json()["id"]
    publish_resp = await api_client.post(
        f"/api/workflows/{workflow_id}/publish", headers=account.jwt_headers
    )
    assert publish_resp.status_code == 200, publish_resp.text
    return workflow_id


async def _create_key(api_client, headers: dict, project_id: str, **extra) -> SimpleNamespace:
    """Create a key through the API; return its id and ready Bearer headers."""
    resp = await api_client.post(
        "/api/api-keys/",
        json={"projectId": project_id, "name": "integration", **extra},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return SimpleNamespace(id=resp.json()["id"], headers=_bearer(resp.json()["apiKey"]))


@pytest_asyncio.fixture
async def owner(api_client, mock_llm) -> SimpleNamespace:
    """An organization owner with an organization-wide run key.

    The key is created from the default project, where one workflow is published.
    """
    mock_llm.set_response("agent reply")
    account = await _register(api_client, "owner@example.com")
    account.workflow_id = await _publish_workflow(api_client, account, account.project_id)
    account.org_key = await _create_key(
        api_client, account.jwt_headers, account.project_id, scope="organization"
    )
    return account


@pytest_asyncio.fixture
async def stranger(api_client, mock_llm) -> SimpleNamespace:
    """Another organization, with its own published workflow."""
    mock_llm.set_response("agent reply")
    account = await _register(api_client, "stranger@example.com")
    account.workflow_id = await _publish_workflow(api_client, account, account.project_id)
    return account


@pytest_asyncio.fixture
async def member(api_client, owner) -> SimpleNamespace:
    """A second user added to the owner's organization as an ordinary member."""
    account = await _register(api_client, "member@example.com")
    add = await api_client.post(
        f"/api/organizations/{owner.organization_id}/members",
        json={"email": account.email},
        headers=owner.jwt_headers,
    )
    assert add.status_code == 201, add.text
    return account


# ---------------------------------------------------------------------------
# Creating an organization key
# ---------------------------------------------------------------------------


async def test_owner_creates_organization_key(api_client) -> None:
    """scope=organization → a run-only key bound to the project's organization."""
    # Arrange
    account = await _register(api_client, "creator@example.com")
    payload = {"projectId": account.project_id, "name": "all sims", "scope": "organization"}

    # Act
    resp = await api_client.post("/api/api-keys/", json=payload, headers=account.jwt_headers)

    # Assert
    assert resp.status_code == 201
    body = resp.json()
    assert body["scope"] == "organization"
    assert body["keyType"] == "run"
    assert body["organizationId"] == account.organization_id
    assert body["projectId"] is None
    assert body["apiKey"].startswith("sk_")


async def test_key_scope_defaults_to_project(api_client) -> None:
    """Without a scope the key is a project key, as before."""
    # Arrange
    account = await _register(api_client, "default@example.com")
    payload = {"projectId": account.project_id, "name": "one project"}

    # Act
    resp = await api_client.post("/api/api-keys/", json=payload, headers=account.jwt_headers)

    # Assert
    assert resp.status_code == 201
    assert resp.json()["scope"] == "project"
    assert resp.json()["projectId"] == account.project_id
    assert resp.json()["organizationId"] is None


async def test_organization_key_cannot_be_a_manage_key(api_client) -> None:
    """scope=organization with keyType=manage is a validation error."""
    # Arrange
    account = await _register(api_client, "greedy@example.com")
    payload = {
        "projectId": account.project_id,
        "name": "too much",
        "scope": "organization",
        "keyType": "manage",
    }

    # Act
    resp = await api_client.post("/api/api-keys/", json=payload, headers=account.jwt_headers)

    # Assert
    assert resp.status_code == 422


async def test_member_cannot_create_organization_key(api_client, owner, member) -> None:
    """A member who is not the organization owner is refused."""
    # Arrange
    payload = {"projectId": owner.project_id, "name": "mine", "scope": "organization"}

    # Act
    resp = await api_client.post("/api/api-keys/", json=payload, headers=member.jwt_headers)

    # Assert
    assert resp.status_code == 403


async def test_manage_key_cannot_create_organization_key(api_client, owner) -> None:
    """An API key — even a project management key — cannot mint an organization key."""
    # Arrange
    manage_key = await _create_key(
        api_client, owner.jwt_headers, owner.project_id, keyType="manage"
    )
    payload = {"projectId": owner.project_id, "name": "escalate", "scope": "organization"}

    # Act
    resp = await api_client.post("/api/api-keys/", json=payload, headers=manage_key.headers)

    # Assert
    assert resp.status_code == 403


async def test_organization_key_secret_is_not_listed(api_client, owner) -> None:
    """The key list never carries the secret of an organization key."""
    # Act
    resp = await api_client.get(
        f"/api/api-keys/?project_id={owner.project_id}", headers=owner.jwt_headers
    )

    # Assert
    assert resp.status_code == 200
    assert all("apiKey" not in key for key in resp.json()["keys"])


# ---------------------------------------------------------------------------
# Running with an organization key
# ---------------------------------------------------------------------------


async def test_organization_key_runs_workflow(api_client, owner) -> None:
    """The key runs a published workflow of its organization."""
    # Act
    resp = await api_client.post(
        f"/api/workflows/{owner.workflow_id}/execute",
        json={"input": {"message": "hi"}},
        headers=owner.org_key.headers,
    )

    # Assert
    assert resp.status_code == 200
    assert resp.json()["status"] == "completed"
    assert resp.json()["output"]["message"] == "agent reply"


async def test_organization_key_runs_workflow_of_project_created_later(api_client, owner) -> None:
    """A project added to the organization after the key was made is covered too."""
    # Arrange
    new_project_id = await _create_project(api_client, owner, "Added later")
    workflow_id = await _publish_workflow(api_client, owner, new_project_id)

    # Act
    resp = await api_client.post(
        f"/api/workflows/{workflow_id}/execute",
        json={"input": {"message": "hi"}},
        headers=owner.org_key.headers,
    )

    # Assert
    assert resp.status_code == 200
    assert resp.json()["status"] == "completed"


async def test_organization_key_polls_task_result(api_client, owner) -> None:
    """The key can read the result of a run it started."""
    # Arrange
    run = await api_client.post(
        f"/api/workflows/{owner.workflow_id}/execute",
        json={"input": {"message": "hi"}},
        headers=owner.org_key.headers,
    )
    execution_id = run.json()["executionId"]

    # Act
    resp = await api_client.get(
        f"/api/workflows/task/{execution_id}", headers=owner.org_key.headers
    )

    # Assert
    assert resp.status_code == 200
    assert resp.json()["status"] == "completed"


async def test_organization_key_mints_voice_agent_session(client, db_session, auth_user) -> None:
    """The key mints a session token for a voice agent of its organization."""
    # Arrange
    agent = await VoiceAgentRepository(db_session).create(
        project_id=auth_user.project_id, name="Receptionist", config=_VOICE_AGENT_CONFIG
    )
    org_key = await _create_key(
        client, _bearer(auth_user.token), str(auth_user.project_id), scope="organization"
    )

    # Act
    resp = await client.post(f"/api/voice-agents/{agent.id}/sessions", headers=org_key.headers)

    # Assert
    assert resp.status_code == 200
    assert resp.json()["token"]


# ---------------------------------------------------------------------------
# Another organization is out of reach
# ---------------------------------------------------------------------------


async def test_organization_key_cannot_run_foreign_workflow(api_client, owner, stranger) -> None:
    """A workflow of another organization answers 404."""
    # Act
    resp = await api_client.post(
        f"/api/workflows/{stranger.workflow_id}/execute",
        json={"input": {"message": "hi"}},
        headers=owner.org_key.headers,
    )

    # Assert
    assert resp.status_code == 404


async def test_organization_key_gets_same_answer_for_unknown_workflow(api_client, owner) -> None:
    """An id that does not exist answers 404 too, so the key cannot probe for ids."""
    # Act
    resp = await api_client.post(
        f"/api/workflows/{uuid4()}/execute",
        json={"input": {"message": "hi"}},
        headers=owner.org_key.headers,
    )

    # Assert
    assert resp.status_code == 404


async def test_organization_key_cannot_read_foreign_run(api_client, owner, stranger) -> None:
    """The result of a run that belongs to another organization answers 404."""
    # Arrange
    stranger_key = await _create_key(api_client, stranger.jwt_headers, stranger.project_id)
    run = await api_client.post(
        f"/api/workflows/{stranger.workflow_id}/execute",
        json={"input": {"message": "hi"}},
        headers=stranger_key.headers,
    )
    execution_id = run.json()["executionId"]

    # Act
    resp = await api_client.get(
        f"/api/workflows/task/{execution_id}", headers=owner.org_key.headers
    )

    # Assert
    assert resp.status_code == 404


async def test_organization_key_cannot_follow_foreign_stream(api_client, owner, stranger) -> None:
    """The event stream of a run that belongs to another organization answers 404."""
    # Arrange
    stranger_key = await _create_key(api_client, stranger.jwt_headers, stranger.project_id)
    run = await api_client.post(
        f"/api/workflows/{stranger.workflow_id}/execute",
        json={"input": {"message": "hi"}},
        headers=stranger_key.headers,
    )
    execution_id = run.json()["executionId"]

    # Act
    resp = await api_client.get(
        f"/api/executions/{execution_id}/stream", headers=owner.org_key.headers
    )

    # Assert
    assert resp.status_code == 404


async def test_organization_key_cannot_call_foreign_voice_agent(
    client, db_session, auth_user, user_factory
) -> None:
    """A voice agent of another organization answers 404."""
    # Arrange
    other = await user_factory()
    agent = await VoiceAgentRepository(db_session).create(
        project_id=other.project_id, name="Receptionist", config=_VOICE_AGENT_CONFIG
    )
    org_key = await _create_key(
        client, _bearer(auth_user.token), str(auth_user.project_id), scope="organization"
    )

    # Act
    resp = await client.post(f"/api/voice-agents/{agent.id}/sessions", headers=org_key.headers)

    # Assert
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Still a run-only key
# ---------------------------------------------------------------------------


async def test_organization_key_cannot_list_workflows(api_client, owner) -> None:
    """Reading workflow definitions is refused, as for any run key."""
    # Act
    resp = await api_client.get(
        f"/api/workflows/?project_id={owner.project_id}", headers=owner.org_key.headers
    )

    # Assert
    assert resp.status_code == 403


async def test_organization_key_cannot_list_projects(api_client, owner) -> None:
    """The key cannot enumerate the projects it reaches."""
    # Act
    resp = await api_client.get("/api/projects/", headers=owner.org_key.headers)

    # Assert
    assert resp.status_code == 403


async def test_organization_key_cannot_create_keys(api_client, owner) -> None:
    """The key cannot mint other keys."""
    # Arrange
    payload = {"projectId": owner.project_id, "name": "child"}

    # Act
    resp = await api_client.post("/api/api-keys/", json=payload, headers=owner.org_key.headers)

    # Assert
    assert resp.status_code == 403


def test_every_run_route_names_its_target() -> None:
    """Each run-surface route says which object decides the organization.

    An organization key is checked against the organization of the workflow, run or
    voice agent in the path; a run route without such a mapping refuses the key.
    """
    # Act
    unmapped = RUN_KEY_ROUTES - set(ORGANIZATION_KEY_TARGETS)

    # Assert
    assert unmapped == set()


# ---------------------------------------------------------------------------
# Project keys are unchanged
# ---------------------------------------------------------------------------


async def test_project_key_stays_out_of_sibling_project(api_client, owner) -> None:
    """A project run key is still refused in another project of the same organization."""
    # Arrange
    sibling_project_id = await _create_project(api_client, owner, "Sibling")
    project_key = await _create_key(api_client, owner.jwt_headers, sibling_project_id)

    # Act
    resp = await api_client.post(
        f"/api/workflows/{owner.workflow_id}/execute",
        json={"input": {"message": "hi"}},
        headers=project_key.headers,
    )

    # Assert
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# Listing and revoking
# ---------------------------------------------------------------------------


async def test_organization_key_is_listed_in_every_project(api_client, owner) -> None:
    """The key appears, marked with its scope, in the key list of any project of the org."""
    # Arrange
    other_project_id = await _create_project(api_client, owner, "Other")

    # Act
    resp = await api_client.get(
        f"/api/api-keys/?project_id={other_project_id}", headers=owner.jwt_headers
    )

    # Assert
    assert resp.status_code == 200
    scopes_by_id = {key["id"]: key["scope"] for key in resp.json()["keys"]}
    assert scopes_by_id == {owner.org_key.id: "organization"}


async def test_organization_key_is_not_listed_in_another_organization(
    api_client, owner, stranger
) -> None:
    """Another organization does not see the key."""
    # Act
    resp = await api_client.get(
        f"/api/api-keys/?project_id={stranger.project_id}", headers=stranger.jwt_headers
    )

    # Assert
    assert resp.status_code == 200
    assert resp.json()["keys"] == []


async def test_member_cannot_delete_organization_key(api_client, owner, member) -> None:
    """Only the organization owner can revoke an organization key."""
    # Act
    resp = await api_client.delete(f"/api/api-keys/{owner.org_key.id}", headers=member.jwt_headers)

    # Assert
    assert resp.status_code == 403


async def test_stranger_cannot_delete_organization_key(api_client, owner, stranger) -> None:
    """A user of another organization cannot revoke the key."""
    # Act
    resp = await api_client.delete(
        f"/api/api-keys/{owner.org_key.id}", headers=stranger.jwt_headers
    )

    # Assert
    assert resp.status_code == 403


async def test_deleted_organization_key_stops_working(api_client, owner) -> None:
    """After the owner deletes the key it no longer authenticates."""
    # Arrange
    deleted = await api_client.delete(
        f"/api/api-keys/{owner.org_key.id}", headers=owner.jwt_headers
    )
    assert deleted.status_code == 204

    # Act
    resp = await api_client.post(
        f"/api/workflows/{owner.workflow_id}/execute",
        json={"input": {"message": "hi"}},
        headers=owner.org_key.headers,
    )

    # Assert
    assert resp.status_code == 401
