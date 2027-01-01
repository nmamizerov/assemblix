"""Which API key may call which endpoint.

API keys come in two types (``enums.APIKeyType``), and both are confined to the
key's own project:

* a ``run`` key — the default, and what every key created before key types
  existed is — may call **only** the routes listed in ``RUN_KEY_ROUTES``;
* a ``manage`` key may read and edit the data of its project. It is not a stand-in
  for a signed-in user: it cannot touch the account, organizations and their
  members, other projects, billing, or API keys.

Three rules implement this, all deny-by-default:

1. A route that is not in ``RUN_KEY_ROUTES`` refuses run keys.
2. A route that resolves the caller as a *user* with no project scope
   (``dependencies.get_current_user``) refuses every API key, unless it is listed
   in ``UNSCOPED_KEY_ROUTES``. A key resolves to the owner of its organization, so
   without this rule it would act with the owner's rights across the organization.
3. A route in ``SIGN_IN_ONLY_ROUTES`` refuses every API key even though it is
   project-scoped.

One kind of run key is wider than a project: an organization-wide key
(``enums.APIKeyScope.ORGANIZATION``) runs workflows and voice agents of every
project of one organization. It is still a ``run`` key, so rule 1 applies to it
unchanged, and ``ORGANIZATION_KEY_TARGETS`` says what it is checked against.

So a newly added endpoint is closed to run keys, and closed to all keys when it is
written against ``get_current_user``, until someone lists it here on purpose. The
checks live in ``APIKeyService`` (every ``sk_`` token is verified there), which the
DI layer builds with the policy of the matched route.
"""

from __future__ import annotations

from enum import Enum

from starlette.requests import HTTPConnection

from assemblix_api.enums import APIKeyType

# (HTTP method, full route path template) — everything a run-only key may call:
# start a run, and read the result of a run. Keep this list short. Anything that
# lists, edits or reveals project data (workflow definitions, credentials, run
# history and traces, sessions, keys, the account) does not belong here.
RUN_KEY_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        # Run a published workflow (text / audio input).
        ("POST", "/api/workflows/{workflow_id}/execute"),
        ("POST", "/api/workflows/{workflow_id}/execute/audio"),
        # Read the result of a run by its id: polling and the SSE stream.
        ("GET", "/api/workflows/task/{execution_id}"),
        ("GET", "/api/executions/{execution_id}/stream"),
        # Mint a short-lived token for one call with a voice agent.
        ("POST", "/api/voice-agents/{agent_id}/sessions"),
    }
)

# Routes written against ``get_current_user`` that a management key may still call.
# Only two kinds belong here: read-only catalogs that carry no account data, and
# routes that take their project from the key through another dependency.
UNSCOPED_KEY_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        # Catalogs used to author workflows and voice agents (the MCP server reads them).
        ("GET", "/api/nodes"),
        ("GET", "/api/llm/providers"),
        ("GET", "/api/llm/providers/{provider_name}/models"),
        ("GET", "/api/llm/providers/{provider_name}/schema"),
        ("GET", "/api/voice/providers"),
        ("GET", "/api/voice/providers/{provider_name}/models"),
        ("GET", "/api/voice/providers/{provider_name}/system-voices"),
        ("GET", "/api/avatar/providers"),
        ("GET", "/api/avatar/providers/{provider_name}/models"),
        # Draft runs: the project comes from the key, and the workflow must belong to it.
        ("POST", "/api/workflows/{workflow_id}/execute/debug"),
        ("POST", "/api/workflows/{workflow_id}/execute/debug/audio"),
    }
)

# Project-scoped routes that still need a signed-in user: a key must not be able to
# mint, list or revoke keys, nor delete the project it belongs to.
SIGN_IN_ONLY_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/api-keys/"),
        ("POST", "/api/api-keys/"),
        ("GET", "/api/api-keys/{key_id}"),
        ("DELETE", "/api/api-keys/{key_id}"),
        ("DELETE", "/api/projects/{project_id}"),
    }
)


class KeyTarget(str, Enum):
    """The object in a run route's path whose project decides access."""

    WORKFLOW = "workflow"
    EXECUTION = "execution"
    VOICE_AGENT = "voice_agent"


# An organization-wide key has no project of its own: on each request it takes the
# project of the object named in the path, and only if that project belongs to the
# key's organization. This table says, for every run route, which path parameter
# names that object and what it is. A run route that is missing here refuses
# organization keys.
ORGANIZATION_KEY_TARGETS: dict[tuple[str, str], tuple[KeyTarget, str]] = {
    ("POST", "/api/workflows/{workflow_id}/execute"): (KeyTarget.WORKFLOW, "workflow_id"),
    ("POST", "/api/workflows/{workflow_id}/execute/audio"): (KeyTarget.WORKFLOW, "workflow_id"),
    ("GET", "/api/workflows/task/{execution_id}"): (KeyTarget.EXECUTION, "execution_id"),
    ("GET", "/api/executions/{execution_id}/stream"): (KeyTarget.EXECUTION, "execution_id"),
    ("POST", "/api/voice-agents/{agent_id}/sessions"): (KeyTarget.VOICE_AGENT, "agent_id"),
}

KEY_TYPE_FORBIDDEN_DETAIL = (
    "This API key can only run workflows and voice agents. "
    "Use a project management key for this endpoint."
)

KEY_SIGN_IN_REQUIRED_DETAIL = (
    "API keys cannot call this endpoint: a key works only inside its own project. "
    "Sign in to the web app instead."
)

MANAGE_KEY_OWNER_ONLY_DETAIL = (
    "Only an owner of the organization can create a project management key."
)

ORGANIZATION_KEY_OWNER_ONLY_DETAIL = (
    "Only an owner of the organization can create or delete an organization-wide key."
)

# One answer for "no such object" and "not in this key's organization", so an
# organization-wide key cannot be used to find out which ids exist elsewhere.
ORGANIZATION_KEY_NOT_FOUND_DETAIL = "Not found"

_ALL_KEY_TYPES: frozenset[APIKeyType] = frozenset(APIKeyType)
_MANAGE_ONLY: frozenset[APIKeyType] = frozenset({APIKeyType.MANAGE})
_NO_KEY_TYPES: frozenset[APIKeyType] = frozenset()


def _route_key(method: str | None, route_path: str | None) -> tuple[str, str] | None:
    if not method or not route_path:
        return None
    return method.upper(), route_path


def allowed_key_types(method: str | None, route_path: str | None) -> frozenset[APIKeyType]:
    """Key types accepted by the route ``(method, route_path)``.

    ``route_path`` is the route's path *template* (``/api/workflows/{workflow_id}/execute``),
    not the request URL. Unknown or missing values fall back to manage-only. An empty
    set means the route accepts no API key at all.
    """
    key = _route_key(method, route_path)
    if key in RUN_KEY_ROUTES:
        return _ALL_KEY_TYPES
    if key in SIGN_IN_ONLY_ROUTES:
        return _NO_KEY_TYPES
    return _MANAGE_ONLY


def unscoped_key_allowed(method: str | None, route_path: str | None) -> bool:
    """Whether a key may be resolved to a user with no project scope on this route."""
    return _route_key(method, route_path) in UNSCOPED_KEY_ROUTES


def _matched_route(conn: HTTPConnection) -> tuple[str | None, str | None]:
    route = conn.scope.get("route")
    return conn.scope.get("method"), getattr(route, "path", None)


def allowed_key_types_for(conn: HTTPConnection) -> frozenset[APIKeyType]:
    """Key types accepted by the route this request was matched to."""
    return allowed_key_types(*_matched_route(conn))


def unscoped_key_allowed_for(conn: HTTPConnection) -> bool:
    """Whether the route this request was matched to is in ``UNSCOPED_KEY_ROUTES``."""
    return unscoped_key_allowed(*_matched_route(conn))


def organization_key_target_for(conn: HTTPConnection) -> tuple[KeyTarget, str] | None:
    """What an organization-wide key is checked against on this request.

    Returns the kind of object and the raw value of its path parameter, or ``None``
    when the matched route does not name one.
    """
    key = _route_key(*_matched_route(conn))
    if key is None:
        return None
    target = ORGANIZATION_KEY_TARGETS.get(key)
    if target is None:
        return None
    kind, param = target
    value = conn.path_params.get(param)
    if value is None:
        return None
    return kind, str(value)
