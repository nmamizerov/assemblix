"""Which API key type may call which endpoint.

API keys come in two types (``enums.APIKeyType``). A ``manage`` key has full API
access to its project. A ``run`` key — the default, and what every key created
before key types existed is — may call **only** the routes listed in
``RUN_KEY_ROUTES``.

The rule is deny-by-default: a route that is not in the table refuses run keys, so
a newly added endpoint is closed to them until someone lists it here on purpose.
The check itself lives in ``APIKeyService`` (every ``sk_`` token is verified there),
which the DI layer builds with the set of types allowed for the matched route.
"""

from __future__ import annotations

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

KEY_TYPE_FORBIDDEN_DETAIL = (
    "This API key can only run workflows and voice agents. "
    "Use a project management key for this endpoint."
)

_ALL_KEY_TYPES: frozenset[APIKeyType] = frozenset(APIKeyType)
_MANAGE_ONLY: frozenset[APIKeyType] = frozenset({APIKeyType.MANAGE})


def allowed_key_types(method: str | None, route_path: str | None) -> frozenset[APIKeyType]:
    """Key types accepted by the route ``(method, route_path)``.

    ``route_path`` is the route's path *template* (``/api/workflows/{workflow_id}/execute``),
    not the request URL. Unknown or missing values fall back to manage-only.
    """
    if method and route_path and (method.upper(), route_path) in RUN_KEY_ROUTES:
        return _ALL_KEY_TYPES
    return _MANAGE_ONLY


def allowed_key_types_for(conn: HTTPConnection) -> frozenset[APIKeyType]:
    """Key types accepted by the route this request was matched to."""
    route = conn.scope.get("route")
    return allowed_key_types(conn.scope.get("method"), getattr(route, "path", None))
