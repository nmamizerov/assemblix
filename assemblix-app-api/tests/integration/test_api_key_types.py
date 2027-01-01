"""API key types: run-only keys vs project management keys.

Cases covered (agreed scope of the change):

* creating a key — the type defaults to ``run``, ``manage`` must be asked for
  explicitly, an unknown type is rejected, and the type is returned on create/list/get;
* keys that existed before the type column was added become ``run`` keys and keep
  working (same secret, same row);
* a ``run`` key is refused (403) on everything except the run surface — checked both
  on a named list of sensitive endpoints and by sweeping every route of the app;
* a ``run`` key cannot mint or delete keys (no privilege escalation);
* a ``manage`` key keeps access to its project's data, and can also run workflows
  (what it is refused outside the project is in ``test_api_key_project_scope.py``);
* a deactivated key stays rejected whatever its type;
* JWT callers are unaffected.

The run surface itself (execute, audio execute, task polling, stream, voice session)
is exercised end-to-end with a ``run`` key in ``test_api_key_run_surface.py``.
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text

from assemblix_api.core.api_key_access import (
    KEY_SIGN_IN_REQUIRED_DETAIL,
    KEY_TYPE_FORBIDDEN_DETAIL,
    RUN_KEY_ROUTES,
)
from assemblix_api.enums import APIKeyType

# ---------------------------------------------------------------------------
# Creating keys
# ---------------------------------------------------------------------------


async def test_create_key_defaults_to_run_type(client, auth_user, auth_headers) -> None:
    """POST /api/api-keys/ without a type → a run-only key."""
    # Arrange
    payload = {"projectId": str(auth_user.project_id), "name": "widget"}

    # Act
    resp = await client.post("/api/api-keys/", json=payload, headers=auth_headers)

    # Assert
    assert resp.status_code == 201
    assert resp.json()["keyType"] == "run"


async def test_create_manage_key_when_requested(client, auth_user, auth_headers) -> None:
    """POST /api/api-keys/ with keyType=manage → a project management key."""
    # Arrange
    payload = {"projectId": str(auth_user.project_id), "name": "mcp", "keyType": "manage"}

    # Act
    resp = await client.post("/api/api-keys/", json=payload, headers=auth_headers)

    # Assert
    assert resp.status_code == 201
    assert resp.json()["keyType"] == "manage"


async def test_create_key_rejects_unknown_type(client, auth_user, auth_headers) -> None:
    """An unknown keyType is a validation error, not a silently created key."""
    # Arrange
    payload = {"projectId": str(auth_user.project_id), "name": "x", "keyType": "admin"}

    # Act
    resp = await client.post("/api/api-keys/", json=payload, headers=auth_headers)

    # Assert
    assert resp.status_code == 422


async def test_list_keys_reports_each_key_type(
    client, auth_user, auth_headers, api_key, run_api_key
) -> None:
    """GET /api/api-keys/ returns the type of every key."""
    # Act
    resp = await client.get(
        f"/api/api-keys/?project_id={auth_user.project_id}", headers=auth_headers
    )

    # Assert
    assert resp.status_code == 200
    types_by_id = {k["id"]: k["keyType"] for k in resp.json()["keys"]}
    assert types_by_id == {
        str(api_key.record.id): "manage",
        str(run_api_key.record.id): "run",
    }


async def test_get_key_reports_key_type(client, auth_headers, run_api_key) -> None:
    """GET /api/api-keys/{id} returns the key's type."""
    # Act
    resp = await client.get(f"/api/api-keys/{run_api_key.record.id}", headers=auth_headers)

    # Assert
    assert resp.status_code == 200
    assert resp.json()["keyType"] == "run"


# ---------------------------------------------------------------------------
# Keys that existed before the type column
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def legacy_key(db_session: Any, run_api_key: SimpleNamespace) -> SimpleNamespace:
    """A key row written the way pre-existing rows were: no ``key_type`` supplied.

    Inserts a second row with raw SQL that omits ``key_type`` (so the column's
    server default applies, exactly as it does to rows that predate the column),
    reusing the hash of a freshly minted key under a different prefix.
    """
    from assemblix_api.services.api_key_service import APIKeyService, _password_hash

    plain = APIKeyService.generate_api_key()
    key_id = uuid4()
    await db_session.execute(
        text(
            "INSERT INTO api_keys "
            "(id, project_id, name, key_hash, prefix, request_count, is_active, "
            " created_at, updated_at) "
            "VALUES (:id, :project_id, 'legacy', :key_hash, :prefix, 0, true, now(), now())"
        ),
        {
            "id": key_id,
            "project_id": run_api_key.record.project_id,
            "key_hash": _password_hash.hash(plain),
            "prefix": APIKeyService.get_key_prefix(plain),
        },
    )
    await db_session.flush()
    return SimpleNamespace(id=key_id, plain=plain, headers={"Authorization": f"Bearer {plain}"})


async def test_existing_key_becomes_run_key(client, auth_headers, legacy_key) -> None:
    """A row written without a type (a pre-existing key) is reported as run-only."""
    # Act
    resp = await client.get(f"/api/api-keys/{legacy_key.id}", headers=auth_headers)

    # Assert
    assert resp.status_code == 200
    assert resp.json()["keyType"] == "run"
    assert resp.json()["isActive"] is True


async def test_existing_key_is_refused_on_management_endpoint(client, legacy_key) -> None:
    """A pre-existing key can no longer read the project's credentials."""
    # Act
    resp = await client.get("/api/credentials/", headers=legacy_key.headers)

    # Assert
    assert resp.status_code == 403
    assert resp.json()["detail"] == KEY_TYPE_FORBIDDEN_DETAIL


async def test_existing_key_still_authenticates_on_run_endpoint(client, legacy_key) -> None:
    """A pre-existing key is still a valid key on the run surface.

    The workflow id is unknown, so the call ends in 404 — past authentication and
    past the key-type check, which is the point: not 401 and not 403.
    """
    # Act
    resp = await client.post(
        f"/api/workflows/{uuid4()}/execute",
        json={"input": {"message": "hi"}},
        headers=legacy_key.headers,
    )

    # Assert
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Run keys are refused outside the run surface
# ---------------------------------------------------------------------------

_ID = "00000000-0000-4000-8000-000000000000"

# Endpoints a leaked run key must never reach. Path ids are placeholders: the key
# type is checked while authenticating, before any lookup by id.
SENSITIVE_ENDPOINTS: list[tuple[str, str]] = [
    # credentials (provider secrets)
    ("GET", "/api/credentials/"),
    ("GET", f"/api/credentials/{_ID}"),
    ("POST", "/api/credentials/"),
    ("PATCH", f"/api/credentials/{_ID}"),
    ("DELETE", f"/api/credentials/{_ID}"),
    # workflow authoring
    ("GET", "/api/workflows/"),
    ("GET", f"/api/workflows/{_ID}"),
    ("POST", "/api/workflows/"),
    ("PATCH", f"/api/workflows/{_ID}"),
    ("DELETE", f"/api/workflows/{_ID}"),
    ("POST", f"/api/workflows/{_ID}/publish"),
    ("POST", f"/api/workflows/{_ID}/copy"),
    ("POST", f"/api/workflows/{_ID}/move"),
    # draft (debug) runs
    ("POST", f"/api/workflows/{_ID}/execute/debug"),
    ("POST", f"/api/workflows/{_ID}/execute/debug/audio"),
    # run history and traces
    ("GET", "/api/executions/"),
    ("GET", "/api/executions/in-flight"),
    ("GET", f"/api/executions/{_ID}"),
    # conversations and per-client state
    ("GET", "/api/chat-sessions/"),
    ("GET", f"/api/chat-sessions/{_ID}"),
    ("DELETE", f"/api/chat-sessions/{_ID}"),
    # the project itself (keys, organizations and the account are refused to every
    # key type, with a different message: see test_api_key_project_scope.py)
    ("GET", f"/api/projects/{_ID}"),
    ("PATCH", f"/api/projects/{_ID}"),
    ("GET", "/api/projects/state"),
    ("PUT", "/api/projects/state"),
    # knowledge bases, voice agents, templates, notifications
    ("GET", "/api/knowledge-bases/"),
    ("DELETE", f"/api/knowledge-bases/{_ID}"),
    ("GET", "/api/voice-agents/"),
    ("POST", "/api/voice-agents/"),
    ("PATCH", f"/api/voice-agents/{_ID}"),
    ("DELETE", f"/api/voice-agents/{_ID}"),
    ("GET", f"/api/voice-agents/{_ID}/sessions"),
    ("GET", "/api/node-templates/"),
    ("GET", "/api/notification-channels/"),
    # avatar session for a workflow (used by the web app, not by integrations)
    ("POST", f"/api/workflows/{_ID}/avatar/session"),
]


@pytest.mark.parametrize(("method", "path"), SENSITIVE_ENDPOINTS)
async def test_run_key_is_refused_on_sensitive_endpoint(
    client, run_api_key, method: str, path: str
) -> None:
    """A run key gets 403 with the key-type message on a management endpoint."""
    # Act
    resp = await client.request(method, path, headers=run_api_key.headers)

    # Assert
    assert resp.status_code == 403
    assert resp.json()["detail"] == KEY_TYPE_FORBIDDEN_DETAIL


def _concrete_path(template: str) -> str:
    """Fill every ``{param}`` of a route template with a placeholder id."""
    return re.sub(r"\{[^}]+\}", _ID, template)


async def test_run_key_is_refused_on_every_route_outside_the_run_surface(
    client, app, run_api_key
) -> None:
    """Sweep: no authenticated route outside ``RUN_KEY_ROUTES`` accepts a run key.

    This is the deny-by-default guarantee — a route added later is closed to run
    keys unless it is listed in ``RUN_KEY_ROUTES`` on purpose. Routes that take no
    credentials at all (login, register, webhooks) are recognised by answering a
    request without an ``Authorization`` header with something other than 401/403.
    """
    from fastapi.routing import APIRoute

    # Arrange — every (method, path template) under /api that is not on the run surface.
    targets = sorted(
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute) and route.path.startswith("/api/")
        for method in route.methods - {"HEAD", "OPTIONS"}
        if (method, route.path) not in RUN_KEY_ROUTES
    )

    # A run key is told to use a management key, or - where no key is accepted at
    # all - to sign in. Either way it is a 403 raised while authenticating.
    refusals = {KEY_TYPE_FORBIDDEN_DETAIL, KEY_SIGN_IN_REQUIRED_DETAIL}

    # Act — probe each route anonymously (is it authenticated at all?) and with the run key.
    leaks: list[str] = []
    authenticated = 0
    for method, template in targets:
        path = _concrete_path(template)
        anonymous = await client.request(method, path)
        if anonymous.status_code not in (401, 403):
            continue  # takes no bearer credentials — the key is never looked at
        authenticated += 1
        resp = await client.request(method, path, headers=run_api_key.headers)
        if resp.status_code != 403 or resp.json().get("detail") not in refusals:
            leaks.append(f"{method} {template} -> {resp.status_code}")

    # Assert
    assert authenticated > 50  # the sweep really covered the API, not an empty list
    assert leaks == []


async def test_run_surface_routes_exist(app) -> None:
    """Every entry of ``RUN_KEY_ROUTES`` names a real route (guards against drift).

    If a run endpoint is renamed without updating the table, run keys silently lose
    it; this makes that a test failure instead of a production incident.
    """
    from fastapi.routing import APIRoute

    # Arrange
    existing = {
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }

    # Act
    missing = RUN_KEY_ROUTES - existing

    # Assert
    assert missing == set()


async def test_run_key_cannot_mint_a_manage_key(client, run_api_key) -> None:
    """A run key cannot escalate by creating a management key for its project."""
    # Arrange
    payload = {
        "projectId": str(run_api_key.record.project_id),
        "name": "escalation",
        "keyType": "manage",
    }

    # Act
    resp = await client.post("/api/api-keys/", json=payload, headers=run_api_key.headers)

    # Assert
    assert resp.status_code == 403
    assert resp.json()["detail"] == KEY_SIGN_IN_REQUIRED_DETAIL


# ---------------------------------------------------------------------------
# Manage keys, deactivated keys, JWT
# ---------------------------------------------------------------------------


async def test_manage_key_reads_project_credentials(client, api_key) -> None:
    """A management key keeps access to its project's data (what the MCP server relies on)."""
    # Act
    resp = await client.get("/api/credentials/", headers=api_key.headers)

    # Assert
    assert resp.status_code == 200


async def test_manage_key_authenticates_on_run_endpoint(client, api_key) -> None:
    """A management key is also accepted on the run surface (404: unknown workflow)."""
    # Act
    resp = await client.post(
        f"/api/workflows/{uuid4()}/execute",
        json={"input": {"message": "hi"}},
        headers=api_key.headers,
    )

    # Assert
    assert resp.status_code == 404


@pytest.mark.parametrize("key_type", [APIKeyType.RUN, APIKeyType.MANAGE])
async def test_deactivated_key_stays_rejected(
    client, db_session: Any, auth_user, key_type: APIKeyType
) -> None:
    """A deactivated key is 401 on the run surface whatever its type."""
    # Arrange
    from assemblix_api.database.repositories.api_key_repository import APIKeyRepository
    from tests.plugins.auth import _mint_api_key

    key = await _mint_api_key(db_session, auth_user.project_id, key_type)
    await APIKeyRepository(db_session).deactivate(key.record.id, auth_user.project_id)

    # Act
    resp = await client.post(
        f"/api/workflows/{uuid4()}/execute",
        json={"input": {"message": "hi"}},
        headers=key.headers,
    )

    # Assert
    assert resp.status_code == 401


async def test_jwt_caller_is_not_affected_by_key_types(client, auth_user, auth_headers) -> None:
    """A signed-in user (JWT) still reaches management endpoints."""
    # Act
    resp = await client.get(
        f"/api/credentials/?project_id={auth_user.project_id}", headers=auth_headers
    )

    # Assert
    assert resp.status_code == 200
