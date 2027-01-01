"""Changing your own password: POST /api/auth/change-password.

Cases covered:

* the right current password and a valid new one → 200 and a fresh access token;
* afterwards the new password logs in and the old one does not;
* every token issued before the change stops working, the token returned by the
  change keeps working, and other users' tokens are untouched;
* a wrong current password → 400 (not 401, which would sign the web app out) and
  the password stays as it was;
* the new password must be at least 8 characters and differ from the current one;
* an account without a password (OAuth sign-in) cannot set one here;
* the endpoint needs a signed-in session: anonymous callers and API keys of either
  type are refused;
* repeated attempts are limited per account, right password or not.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest_asyncio

from assemblix_api.core.api_key_access import KEY_SIGN_IN_REQUIRED_DETAIL
from assemblix_api.core.settings import get_settings

URL = "/api/auth/change-password"
NEW_PASSWORD = "new-password-456"


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _payload(current: str, new: str = NEW_PASSWORD) -> dict[str, str]:
    return {"currentPassword": current, "newPassword": new}


@pytest_asyncio.fixture
async def changed(client: Any, auth_user: SimpleNamespace, auth_headers: dict) -> SimpleNamespace:
    """A user whose password was just changed.

    Returns ``SimpleNamespace(user, old_token, new_token, old_password)``.
    """
    resp = await client.post(URL, json=_payload(auth_user.password), headers=auth_headers)
    assert resp.status_code == 200, resp.text
    return SimpleNamespace(
        user=auth_user.user,
        old_token=auth_user.token,
        new_token=resp.json()["accessToken"],
        old_password=auth_user.password,
    )


@pytest_asyncio.fixture
async def oauth_user(db_session: Any) -> SimpleNamespace:
    """A signed-in user who registered through OAuth and has no password."""
    from assemblix_api.database.repositories.user_repository import UserRepository
    from assemblix_api.services.user_service import UserService

    repository = UserRepository(db_session)
    user = await repository.create_oauth_user(
        email=f"oauth-{uuid.uuid4().hex[:8]}@example.com",
        auth_provider="google",
        provider_user_id=uuid.uuid4().hex,
    )
    token = UserService(repository).create_access_token(user)
    return SimpleNamespace(user=user, headers=_bearer(token))


# ---------------------------------------------------------------------------
# Successful change
# ---------------------------------------------------------------------------


async def test_change_password_returns_new_token(client, auth_user, auth_headers) -> None:
    """The right current password and a valid new one → 200 + a fresh token."""
    # Arrange
    payload = _payload(auth_user.password)

    # Act
    resp = await client.post(URL, json=payload, headers=auth_headers)

    # Assert
    assert resp.status_code == 200
    body = resp.json()
    assert body["accessToken"]
    assert body["accessToken"] != auth_user.token
    assert body["tokenType"] == "bearer"


async def test_new_password_logs_in_after_change(client, changed) -> None:
    """After the change the new password logs in."""
    # Arrange
    payload = {"email": changed.user.email, "password": NEW_PASSWORD}

    # Act
    resp = await client.post("/api/auth/login", json=payload)

    # Assert
    assert resp.status_code == 200
    assert resp.json()["accessToken"]


async def test_old_password_is_refused_after_change(client, changed) -> None:
    """After the change the old password no longer logs in."""
    # Arrange
    payload = {"email": changed.user.email, "password": changed.old_password}

    # Act
    resp = await client.post("/api/auth/login", json=payload)

    # Assert
    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


async def test_token_issued_before_change_stops_working(client, changed) -> None:
    """A token issued before the change is rejected afterwards."""
    # Act
    resp = await client.get("/api/auth/me", headers=_bearer(changed.old_token))

    # Assert
    assert resp.status_code == 401


async def test_token_returned_by_change_keeps_working(client, changed) -> None:
    """The token returned by the change authenticates the same user."""
    # Act
    resp = await client.get("/api/auth/me", headers=_bearer(changed.new_token))

    # Assert
    assert resp.status_code == 200
    assert resp.json()["email"] == changed.user.email


async def test_token_from_login_after_change_works(client, changed) -> None:
    """A token obtained by logging in with the new password is accepted."""
    # Arrange
    login = await client.post(
        "/api/auth/login", json={"email": changed.user.email, "password": NEW_PASSWORD}
    )
    token = login.json()["accessToken"]

    # Act
    resp = await client.get("/api/auth/me", headers=_bearer(token))

    # Assert
    assert resp.status_code == 200


async def test_other_users_token_is_not_affected(client, changed, user_factory) -> None:
    """Changing one user's password leaves another user's session alone."""
    # Arrange
    other = await user_factory()

    # Act
    resp = await client.get("/api/auth/me", headers=_bearer(other.token))

    # Assert
    assert resp.status_code == 200
    assert resp.json()["email"] == other.user.email


# ---------------------------------------------------------------------------
# Rejected requests
# ---------------------------------------------------------------------------


async def test_wrong_current_password_is_rejected(client, auth_headers) -> None:
    """A wrong current password → 400, never 401."""
    # Arrange
    payload = _payload("not-the-password")

    # Act
    resp = await client.post(URL, json=payload, headers=auth_headers)

    # Assert
    assert resp.status_code == 400


async def test_wrong_current_password_leaves_password_unchanged(
    client, auth_user, auth_headers
) -> None:
    """After a refused change the original password still logs in."""
    # Arrange
    await client.post(URL, json=_payload("not-the-password"), headers=auth_headers)
    payload = {"email": auth_user.user.email, "password": auth_user.password}

    # Act
    resp = await client.post("/api/auth/login", json=payload)

    # Assert
    assert resp.status_code == 200


async def test_wrong_current_password_keeps_session(client, auth_headers) -> None:
    """A refused change does not sign the caller out."""
    # Arrange
    await client.post(URL, json=_payload("not-the-password"), headers=auth_headers)

    # Act
    resp = await client.get("/api/auth/me", headers=auth_headers)

    # Assert
    assert resp.status_code == 200


async def test_new_password_shorter_than_8_is_rejected(client, auth_user, auth_headers) -> None:
    """A new password under 8 characters is a validation error."""
    # Arrange
    payload = _payload(auth_user.password, "short12")

    # Act
    resp = await client.post(URL, json=payload, headers=auth_headers)

    # Assert
    assert resp.status_code == 422


async def test_new_password_of_8_characters_is_accepted(client, auth_user, auth_headers) -> None:
    """Exactly 8 characters is enough."""
    # Arrange
    payload = _payload(auth_user.password, "exactly8")

    # Act
    resp = await client.post(URL, json=payload, headers=auth_headers)

    # Assert
    assert resp.status_code == 200


async def test_new_password_equal_to_current_is_rejected(client, auth_user, auth_headers) -> None:
    """The new password must differ from the current one."""
    # Arrange
    payload = _payload(auth_user.password, auth_user.password)

    # Act
    resp = await client.post(URL, json=payload, headers=auth_headers)

    # Assert
    assert resp.status_code == 422


async def test_account_without_password_cannot_set_one(client, oauth_user) -> None:
    """An OAuth-only account has no current password to confirm → 400."""
    # Arrange
    payload = _payload("anything-at-all")

    # Act
    resp = await client.post(URL, json=payload, headers=oauth_user.headers)

    # Assert
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Who may call it
# ---------------------------------------------------------------------------


async def test_anonymous_caller_is_refused(client) -> None:
    """No Authorization header → not authenticated."""
    # Arrange
    payload = _payload("testpass123")

    # Act
    resp = await client.post(URL, json=payload)

    # Assert
    assert resp.status_code in (401, 403)


async def test_manage_api_key_cannot_change_password(client, auth_user, api_key) -> None:
    """A project management key acts for the owner but may not change their password."""
    # Arrange
    payload = _payload(auth_user.password)

    # Act
    resp = await client.post(URL, json=payload, headers=api_key.headers)

    # Assert
    assert resp.status_code == 403


async def test_manage_api_key_attempt_leaves_password_unchanged(client, auth_user, api_key) -> None:
    """After a key's refused attempt the original password still logs in."""
    # Arrange
    await client.post(URL, json=_payload(auth_user.password), headers=api_key.headers)
    payload = {"email": auth_user.user.email, "password": auth_user.password}

    # Act
    resp = await client.post("/api/auth/login", json=payload)

    # Assert
    assert resp.status_code == 200


async def test_run_api_key_cannot_change_password(client, auth_user, run_api_key) -> None:
    """A run-only key is told to sign in, like any key outside its own project."""
    # Arrange
    payload = _payload(auth_user.password)

    # Act
    resp = await client.post(URL, json=payload, headers=run_api_key.headers)

    # Assert
    assert resp.status_code == 403
    assert resp.json()["detail"] == KEY_SIGN_IN_REQUIRED_DETAIL


# ---------------------------------------------------------------------------
# Attempt limit
# ---------------------------------------------------------------------------


async def test_attempts_are_limited_per_account(client, auth_user, auth_headers) -> None:
    """Once the limit of attempts is used up, even the right password gets 429."""
    # Arrange
    limit = get_settings().password_change_rate_limit_per_5min
    for _ in range(limit):
        await client.post(URL, json=_payload("not-the-password"), headers=auth_headers)

    # Act
    resp = await client.post(URL, json=_payload(auth_user.password), headers=auth_headers)

    # Assert
    assert resp.status_code == 429


async def test_attempt_limit_does_not_block_another_account(
    client, auth_headers, user_factory
) -> None:
    """One account running out of attempts does not lock out another."""
    # Arrange
    limit = get_settings().password_change_rate_limit_per_5min
    for _ in range(limit + 1):
        await client.post(URL, json=_payload("not-the-password"), headers=auth_headers)
    other = await user_factory()

    # Act
    resp = await client.post(URL, json=_payload(other.password), headers=_bearer(other.token))

    # Assert
    assert resp.status_code == 200
