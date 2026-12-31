"""A project management key works only inside its own project.

Cases covered (agreed scope of the change):

* a ``manage`` key is refused (403) on everything that is not project data — the
  account, organizations and their members, the project list, billing, server
  config — checked on a named list and by sweeping every route that resolves the
  caller without a project scope;
* a ``manage`` key cannot manage API keys or delete its project (sign-in only);
* a ``manage`` key keeps editing its own project and reading the catalogs the MCP
  server needs (node types, model/voice/avatar providers);
* a ``manage`` key never inherits a platform admin's cross-project access;
* only an owner of the project's organization can create a ``manage`` key; any
  member can still create a ``run`` key.
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio

from assemblix_api.core.api_key_access import (
    KEY_SIGN_IN_REQUIRED_DETAIL,
    MANAGE_KEY_OWNER_ONLY_DETAIL,
    SIGN_IN_ONLY_ROUTES,
    UNSCOPED_KEY_ROUTES,
)
from tests.fixtures.workflows import linear_agent_workflow

_ID = "00000000-0000-4000-8000-000000000000"


def _fill(template: str, auth_user: SimpleNamespace) -> str:
    """Point ``{org}`` / ``{project}`` at the key's own organization and project."""
    return template.replace("{org}", str(auth_user.organization_id)).replace(
        "{project}", str(auth_user.project_id)
    )


# ---------------------------------------------------------------------------
# Outside the project: refused, even for the key's own organization
# ---------------------------------------------------------------------------

# Everything here is account- or organization-level, or a destructive step kept for
# a signed-in user. ``{org}`` / ``{project}`` are the key's OWN organization and
# project: the refusal does not depend on whose data is addressed.
OUT_OF_PROJECT_ENDPOINTS: list[tuple[str, str]] = [
    # the owner's account
    ("GET", "/api/auth/me"),
    ("PATCH", "/api/auth/me"),
    # organizations and their members
    ("GET", "/api/organizations/"),
    ("GET", "/api/organizations/{org}"),
    ("PATCH", "/api/organizations/{org}"),
    ("PUT", "/api/organizations/current"),
    ("GET", "/api/organizations/{org}/members"),
    ("POST", "/api/organizations/{org}/members"),
    ("DELETE", f"/api/organizations/{{org}}/members/{_ID}"),
    # other projects of the organization
    ("GET", "/api/projects/"),
    ("POST", "/api/projects/"),
    # deleting the project itself
    ("DELETE", "/api/projects/{project}"),
    # API keys
    ("GET", "/api/api-keys/?project_id={project}"),
    ("POST", "/api/api-keys/"),
    ("GET", f"/api/api-keys/{_ID}"),
    ("DELETE", f"/api/api-keys/{_ID}"),
    # billing and server settings
    ("GET", "/api/billing/usage"),
    ("GET", "/api/billing/plan"),
    ("GET", "/api/billing/plans"),
    ("GET", "/api/billing/packs"),
    ("GET", "/api/billing/credits"),
    ("GET", "/api/billing/credits/transactions"),
    ("GET", "/api/config"),
]


@pytest.mark.parametrize(("method", "template"), OUT_OF_PROJECT_ENDPOINTS)
async def test_manage_key_is_refused_outside_its_project(
    client, auth_user, api_key, method: str, template: str
) -> None:
    """A management key gets 403 with the sign-in message outside project data."""
    # Arrange
    path = _fill(template, auth_user)

    # Act
    resp = await client.request(method, path, headers=api_key.headers)

    # Assert
    assert resp.status_code == 403
    assert resp.json()["detail"] == KEY_SIGN_IN_REQUIRED_DETAIL


@pytest.mark.parametrize(("method", "template"), OUT_OF_PROJECT_ENDPOINTS)
async def test_run_key_is_refused_outside_its_project(
    client, auth_user, run_api_key, method: str, template: str
) -> None:
    """A run key gets the same sign-in message there (not "use a management key")."""
    # Arrange
    path = _fill(template, auth_user)

    # Act
    resp = await client.request(method, path, headers=run_api_key.headers)

    # Assert
    assert resp.status_code == 403
    assert resp.json()["detail"] == KEY_SIGN_IN_REQUIRED_DETAIL


async def test_manage_key_cannot_add_an_organization_owner(
    client, db_session: Any, auth_user, api_key, user_factory
) -> None:
    """A management key cannot add a member (let alone an owner) to its organization."""
    # Arrange
    from assemblix_api.database.repositories.organization_user_repository import (
        OrganizationUserRepository,
    )

    outsider = await user_factory()
    payload = {"email": outsider.user.email, "isOwner": True}

    # Act
    resp = await client.post(
        f"/api/organizations/{auth_user.organization_id}/members",
        json=payload,
        headers=api_key.headers,
    )

    # Assert
    assert resp.status_code == 403
    assert not await OrganizationUserRepository(db_session).is_user_in_organization(
        outsider.user.id, auth_user.organization_id
    )


async def test_manage_key_cannot_mint_another_key(client, auth_user, api_key) -> None:
    """A management key cannot create keys, so a leaked one cannot multiply."""
    # Arrange
    payload = {"projectId": str(auth_user.project_id), "name": "spare", "keyType": "manage"}

    # Act
    resp = await client.post("/api/api-keys/", json=payload, headers=api_key.headers)

    # Assert
    assert resp.status_code == 403
    assert resp.json()["detail"] == KEY_SIGN_IN_REQUIRED_DETAIL


def _resolves_unscoped_user(route: Any) -> bool:
    """True when the route's dependency tree contains ``get_current_user``."""
    from assemblix_api.dependencies import get_current_user

    stack = [route.dependant]
    while stack:
        dependant = stack.pop()
        if dependant.call is get_current_user:
            return True
        stack.extend(dependant.dependencies)
    return False


async def test_manage_key_is_refused_wherever_the_caller_is_resolved_without_a_project(
    client, app, api_key
) -> None:
    """Sweep: a key never acts as a user outside ``UNSCOPED_KEY_ROUTES``.

    ``get_current_user`` resolves a key to the organization owner with no project
    scope. This is the deny-by-default guarantee for it: a route that uses it and is
    added later is closed to API keys unless it is listed in ``UNSCOPED_KEY_ROUTES``
    on purpose.
    """
    from fastapi.routing import APIRoute

    # Arrange — every (method, path template) that resolves an unscoped user.
    targets = sorted(
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute) and _resolves_unscoped_user(route)
        for method in route.methods - {"HEAD", "OPTIONS"}
        if (method, route.path) not in UNSCOPED_KEY_ROUTES
    )

    # Act
    leaks: list[str] = []
    for method, template in targets:
        path = re.sub(r"\{[^}]+\}", _ID, template)
        resp = await client.request(method, path, headers=api_key.headers)
        if resp.status_code != 403 or resp.json().get("detail") != KEY_SIGN_IN_REQUIRED_DETAIL:
            leaks.append(f"{method} {template} -> {resp.status_code}")

    # Assert
    assert len(targets) >= 15  # the sweep really covered the account-level API
    assert leaks == []


async def test_scope_tables_name_real_routes(app) -> None:
    """Every entry of the two scope tables names a real route (guards against drift)."""
    from fastapi.routing import APIRoute

    # Arrange
    existing = {
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }

    # Act
    missing = (SIGN_IN_ONLY_ROUTES | UNSCOPED_KEY_ROUTES) - existing

    # Assert
    assert missing == set()


# ---------------------------------------------------------------------------
# Inside the project: a management key keeps working
# ---------------------------------------------------------------------------

IN_PROJECT_ENDPOINTS: list[tuple[str, str]] = [
    # project data
    ("GET", "/api/workflows/"),
    ("GET", "/api/voice-agents/"),
    ("GET", "/api/credentials/"),
    ("GET", "/api/executions/"),
    ("GET", "/api/projects/state"),
    ("GET", "/api/projects/{project}"),
    # catalogs the MCP server reads to author workflows and voice agents
    ("GET", "/api/nodes"),
    ("GET", "/api/llm/providers"),
    ("GET", "/api/voice/providers"),
    ("GET", "/api/avatar/providers"),
]


@pytest.mark.parametrize(("method", "template"), IN_PROJECT_ENDPOINTS)
async def test_manage_key_works_inside_its_project(
    client, auth_user, api_key, method: str, template: str
) -> None:
    """A management key reads its project's data and the authoring catalogs."""
    # Arrange
    path = _fill(template, auth_user)

    # Act
    resp = await client.request(method, path, headers=api_key.headers)

    # Assert
    assert resp.status_code == 200


async def test_manage_key_renames_its_project(client, auth_user, api_key) -> None:
    """Editing the project itself stays available to a management key."""
    # Act
    resp = await client.patch(
        f"/api/projects/{auth_user.project_id}", json={"name": "Renamed"}, headers=api_key.headers
    )

    # Assert
    assert resp.status_code == 200
    assert resp.json()["name"] == "Renamed"


# ---------------------------------------------------------------------------
# No cross-project access through a platform admin's key
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def foreign_workflow(client, user_factory) -> str:
    """A draft workflow in another user's project (another organization)."""
    other = await user_factory()
    nodes, edges = linear_agent_workflow()
    resp = await client.post(
        "/api/workflows/",
        json={
            "projectId": str(other.project_id),
            "name": "Foreign",
            "nodes": nodes,
            "edges": edges,
        },
        headers={"Authorization": f"Bearer {other.token}"},
    )
    assert resp.status_code == 201
    return resp.json()["id"]


async def test_admin_owned_manage_key_cannot_debug_run_a_foreign_workflow(
    client, db_session: Any, auth_user, api_key, foreign_workflow: str
) -> None:
    """A key stays in its project even when the organization owner is a platform admin."""
    # Arrange — the key's organization owner is a platform admin.
    auth_user.user.is_admin = True
    await db_session.flush()

    # Act
    resp = await client.post(
        f"/api/workflows/{foreign_workflow}/execute/debug",
        json={"input": {"message": "hi"}},
        headers=api_key.headers,
    )

    # Assert
    assert resp.status_code == 403


async def test_admin_owned_manage_key_cannot_read_a_foreign_project(
    client, db_session: Any, auth_user, api_key, user_factory
) -> None:
    """Same guarantee on a plain project read."""
    # Arrange
    other = await user_factory()
    auth_user.user.is_admin = True
    await db_session.flush()

    # Act
    resp = await client.get(f"/api/projects/{other.project_id}", headers=api_key.headers)

    # Assert
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# Who can create a management key
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def member(db_session: Any, auth_user, user_factory) -> SimpleNamespace:
    """A second user who is a plain member (not an owner) of ``auth_user``'s organization."""
    from assemblix_api.database.repositories.organization_user_repository import (
        OrganizationUserRepository,
    )

    account = await user_factory()
    await OrganizationUserRepository(db_session).create(
        organization_id=auth_user.organization_id, user_id=account.user.id, is_owner=False
    )
    await db_session.flush()
    account.headers = {"Authorization": f"Bearer {account.token}"}
    return account


async def test_member_cannot_create_a_manage_key(client, auth_user, member) -> None:
    """A plain member of the organization is refused a management key."""
    # Arrange
    payload = {"projectId": str(auth_user.project_id), "name": "mcp", "keyType": "manage"}

    # Act
    resp = await client.post("/api/api-keys/", json=payload, headers=member.headers)

    # Assert
    assert resp.status_code == 403
    assert resp.json()["detail"] == MANAGE_KEY_OWNER_ONLY_DETAIL


async def test_member_can_still_create_a_run_key(client, auth_user, member) -> None:
    """Run keys stay available to every member of the organization."""
    # Arrange
    payload = {"projectId": str(auth_user.project_id), "name": "widget"}

    # Act
    resp = await client.post("/api/api-keys/", json=payload, headers=member.headers)

    # Assert
    assert resp.status_code == 201
    assert resp.json()["keyType"] == "run"


async def test_co_owner_can_create_a_manage_key(
    client, db_session: Any, auth_user, user_factory
) -> None:
    """Every owner of the organization may create a management key, not just the first."""
    # Arrange
    from assemblix_api.database.repositories.organization_user_repository import (
        OrganizationUserRepository,
    )

    co_owner = await user_factory()
    await OrganizationUserRepository(db_session).create(
        organization_id=auth_user.organization_id, user_id=co_owner.user.id, is_owner=True
    )
    await db_session.flush()
    payload = {"projectId": str(auth_user.project_id), "name": "mcp", "keyType": "manage"}

    # Act
    resp = await client.post(
        "/api/api-keys/", json=payload, headers={"Authorization": f"Bearer {co_owner.token}"}
    )

    # Assert
    assert resp.status_code == 201
    assert resp.json()["keyType"] == "manage"


async def test_platform_admin_who_is_not_an_owner_cannot_create_a_manage_key(
    client, db_session: Any, auth_user, user_factory
) -> None:
    """Platform admin rights do not stand in for owning the organization."""
    # Arrange
    admin = await user_factory()
    admin.user.is_admin = True
    await db_session.flush()
    payload = {"projectId": str(auth_user.project_id), "name": "mcp", "keyType": "manage"}

    # Act
    resp = await client.post(
        "/api/api-keys/", json=payload, headers={"Authorization": f"Bearer {admin.token}"}
    )

    # Assert
    assert resp.status_code == 403
    assert resp.json()["detail"] == MANAGE_KEY_OWNER_ONLY_DETAIL


async def test_unknown_key_is_still_401_outside_the_project(client) -> None:
    """An invalid key is rejected as invalid (401), not as out of scope."""
    # Act
    resp = await client.get(
        "/api/organizations/", headers={"Authorization": f"Bearer sk_{uuid4().hex}"}
    )

    # Assert
    assert resp.status_code == 401
