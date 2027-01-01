"""Password recovery by email: POST /api/auth/forgot-password and /reset-password.

Cases covered:

* asking for a link with a known address sends exactly one email to it, whose link
  starts with the configured public URL (never the request's Host) and carries the token;
* an unknown address, a deactivated account and an account without a password get the
  very same answer and no email;
* only a hash of the token is stored;
* the link sets a new password: the new one logs in, the old one does not, and every
  session opened before the reset stops working;
* a link works once; an expired link, a made-up token and a link replaced by a newer
  request are refused; a refused reset leaves the password as it was;
* a deactivated account cannot be brought back with a link issued earlier;
* the new password must be at least 8 characters;
* requests are limited per address without changing the answer;
* when no mail provider is configured both endpoints answer 404 and the public
  auth config reports the feature as off.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select, update

from assemblix_api.core.settings import get_settings
from assemblix_api.database.models.password_reset_token import PasswordResetToken
from assemblix_api.database.models.user import User

FORGOT = "/api/auth/forgot-password"
RESET = "/api/auth/reset-password"
NEW_PASSWORD = "recovered-pass-789"
PUBLIC_URL = "https://app.example.test"


class _FakeSender:
    """Collects messages instead of sending them."""

    def __init__(self) -> None:
        self.sent: list[Any] = []

    async def send(self, message: Any) -> None:
        self.sent.append(message)


def _token_from(message: Any) -> str:
    match = re.search(r"#token=([A-Za-z0-9_-]+)", message.text)
    assert match, message.text
    return match.group(1)


@pytest.fixture
def mailbox(app: Any, monkeypatch: pytest.MonkeyPatch) -> _FakeSender:
    """Mail is configured: outgoing messages land in ``mailbox.sent``."""
    from assemblix_api.dependencies import get_email_sender
    from assemblix_api.services import password_reset_service

    # The object the service holds: other tests may have rebuilt the settings cache.
    monkeypatch.setattr(password_reset_service.settings, "app_public_url", PUBLIC_URL)
    sender = _FakeSender()
    app.dependency_overrides[get_email_sender] = lambda: sender
    return sender


@pytest.fixture
def no_mail(app: Any) -> None:
    """No mail provider is configured."""
    from assemblix_api.dependencies import get_email_sender

    app.dependency_overrides[get_email_sender] = lambda: None


@pytest_asyncio.fixture
async def link(client: Any, auth_user: SimpleNamespace, mailbox: _FakeSender) -> SimpleNamespace:
    """A recovery link that was just emailed to ``auth_user``.

    Returns ``SimpleNamespace(token, message)``.
    """
    resp = await client.post(FORGOT, json={"email": auth_user.user.email})
    assert resp.status_code == 204, resp.text
    message = mailbox.sent[-1]
    return SimpleNamespace(token=_token_from(message), message=message)


@pytest_asyncio.fixture
async def recovered(client: Any, link: SimpleNamespace) -> None:
    """``auth_user`` has already set ``NEW_PASSWORD`` through the link."""
    resp = await client.post(RESET, json={"token": link.token, "newPassword": NEW_PASSWORD})
    assert resp.status_code == 204, resp.text


# ---------------------------------------------------------------------------
# Asking for a link
# ---------------------------------------------------------------------------


async def test_known_address_gets_one_email(client, auth_user, mailbox) -> None:
    """A known address → 204 and exactly one email addressed to it."""
    # Arrange
    payload = {"email": auth_user.user.email}

    # Act
    resp = await client.post(FORGOT, json=payload)

    # Assert
    assert resp.status_code == 204
    assert [m.to for m in mailbox.sent] == [auth_user.user.email]


async def test_link_uses_configured_public_url(client, auth_user, mailbox) -> None:
    """The link's host comes from server settings, not from the request."""
    # Arrange
    payload = {"email": auth_user.user.email}
    headers = {"Host": "evil.example.net", "X-Forwarded-Host": "evil.example.net"}

    # Act
    await client.post(FORGOT, json=payload, headers=headers)

    # Assert
    text = mailbox.sent[0].text
    assert f"{PUBLIC_URL}/auth/reset-password#token=" in text
    assert "evil.example.net" not in text
    assert "evil.example.net" not in mailbox.sent[0].html


async def test_unknown_address_gets_same_answer_and_no_email(client, mailbox) -> None:
    """An address nobody registered → the same 204, nothing sent."""
    # Arrange
    payload = {"email": "nobody-here@example.com"}

    # Act
    resp = await client.post(FORGOT, json=payload)

    # Assert
    assert resp.status_code == 204
    assert resp.content == b""
    assert mailbox.sent == []


async def test_deactivated_account_gets_no_email(client, auth_user, mailbox, db_session) -> None:
    """A deactivated account → the same 204, nothing sent."""
    # Arrange
    await db_session.execute(
        update(User).where(User.id == auth_user.user.id).values(is_active=False)
    )

    # Act
    resp = await client.post(FORGOT, json={"email": auth_user.user.email})

    # Assert
    assert resp.status_code == 204
    assert mailbox.sent == []


async def test_account_without_password_gets_no_email(client, mailbox, db_session) -> None:
    """An OAuth-only account has no password to recover → 204, nothing sent."""
    # Arrange
    from assemblix_api.database.repositories.user_repository import UserRepository

    user = await UserRepository(db_session).create_oauth_user(
        email="oauth-only@example.com", auth_provider="google", provider_user_id="g-1"
    )

    # Act
    resp = await client.post(FORGOT, json={"email": user.email})

    # Assert
    assert resp.status_code == 204
    assert mailbox.sent == []


async def test_only_token_hash_is_stored(link, db_session) -> None:
    """The database keeps the SHA-256 of the token, never the token itself."""
    # Act
    rows = (await db_session.execute(select(PasswordResetToken))).scalars().all()

    # Assert
    assert [row.token_hash for row in rows] == [hashlib.sha256(link.token.encode()).hexdigest()]


async def test_requests_are_limited_per_address(client, auth_user, mailbox) -> None:
    """Past the per-address limit the answer stays 204 but no more mail goes out."""
    # Arrange
    limit = get_settings().password_reset_rate_limit_per_hour
    for _ in range(limit):
        await client.post(FORGOT, json={"email": auth_user.user.email})

    # Act
    resp = await client.post(FORGOT, json={"email": auth_user.user.email})

    # Assert
    assert resp.status_code == 204
    assert len(mailbox.sent) == limit


# ---------------------------------------------------------------------------
# Using the link
# ---------------------------------------------------------------------------


async def test_link_sets_new_password(client, link) -> None:
    """A fresh link and a valid new password → 204."""
    # Arrange
    payload = {"token": link.token, "newPassword": NEW_PASSWORD}

    # Act
    resp = await client.post(RESET, json=payload)

    # Assert
    assert resp.status_code == 204


async def test_new_password_logs_in_after_reset(client, auth_user, recovered) -> None:
    """After the reset the new password logs in."""
    # Act
    resp = await client.post(
        "/api/auth/login", json={"email": auth_user.user.email, "password": NEW_PASSWORD}
    )

    # Assert
    assert resp.status_code == 200


async def test_old_password_is_refused_after_reset(client, auth_user, recovered) -> None:
    """After the reset the old password no longer logs in."""
    # Act
    resp = await client.post(
        "/api/auth/login",
        json={"email": auth_user.user.email, "password": auth_user.password},
    )

    # Assert
    assert resp.status_code == 401


async def test_sessions_opened_before_reset_stop_working(client, auth_headers, recovered) -> None:
    """A token issued before the reset is rejected afterwards."""
    # Act
    resp = await client.get("/api/auth/me", headers=auth_headers)

    # Assert
    assert resp.status_code == 401


async def test_link_works_only_once(client, link, recovered) -> None:
    """A link that was already used is refused."""
    # Arrange
    payload = {"token": link.token, "newPassword": "another-pass-000"}

    # Act
    resp = await client.post(RESET, json=payload)

    # Assert
    assert resp.status_code == 400


async def test_expired_link_is_refused(client, link, db_session) -> None:
    """A link past its lifetime is refused."""
    # Arrange
    past = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
    await db_session.execute(update(PasswordResetToken).values(expires_at=past))

    # Act
    resp = await client.post(RESET, json={"token": link.token, "newPassword": NEW_PASSWORD})

    # Assert
    assert resp.status_code == 400


async def test_made_up_token_is_refused(client, mailbox) -> None:
    """A token the server never issued is refused."""
    # Arrange
    payload = {"token": "x" * 43, "newPassword": NEW_PASSWORD}

    # Act
    resp = await client.post(RESET, json=payload)

    # Assert
    assert resp.status_code == 400


async def test_newer_request_replaces_older_link(client, auth_user, link) -> None:
    """Asking again invalidates the link sent before."""
    # Arrange
    await client.post(FORGOT, json={"email": auth_user.user.email})

    # Act
    resp = await client.post(RESET, json={"token": link.token, "newPassword": NEW_PASSWORD})

    # Assert
    assert resp.status_code == 400


async def test_refused_reset_leaves_password_unchanged(client, auth_user, mailbox) -> None:
    """After a refused reset the original password still logs in."""
    # Arrange
    await client.post(RESET, json={"token": "y" * 43, "newPassword": NEW_PASSWORD})

    # Act
    resp = await client.post(
        "/api/auth/login",
        json={"email": auth_user.user.email, "password": auth_user.password},
    )

    # Assert
    assert resp.status_code == 200


async def test_deactivated_account_cannot_use_earlier_link(
    client, auth_user, link, db_session
) -> None:
    """Deactivating an account also kills a link issued before that."""
    # Arrange
    await db_session.execute(
        update(User).where(User.id == auth_user.user.id).values(is_active=False)
    )

    # Act
    resp = await client.post(RESET, json={"token": link.token, "newPassword": NEW_PASSWORD})

    # Assert
    assert resp.status_code == 400


async def test_short_new_password_is_rejected(client, link) -> None:
    """A new password under 8 characters is a validation error."""
    # Arrange
    payload = {"token": link.token, "newPassword": "short12"}

    # Act
    resp = await client.post(RESET, json=payload)

    # Assert
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Feature switch
# ---------------------------------------------------------------------------


async def test_forgot_password_is_404_without_mail(client, auth_user, no_mail) -> None:
    """No mail provider → the endpoint does not exist for callers."""
    # Act
    resp = await client.post(FORGOT, json={"email": auth_user.user.email})

    # Assert
    assert resp.status_code == 404


async def test_reset_password_is_404_without_mail(client, no_mail) -> None:
    """No mail provider → resetting is off as well."""
    # Act
    resp = await client.post(RESET, json={"token": "z" * 43, "newPassword": NEW_PASSWORD})

    # Assert
    assert resp.status_code == 404


async def test_auth_config_reports_feature_off(client, no_mail) -> None:
    """GET /api/auth/config is public and says recovery is off."""
    # Act
    resp = await client.get("/api/auth/config")

    # Assert
    assert resp.status_code == 200
    assert resp.json() == {"passwordResetEnabled": False}


async def test_auth_config_reports_feature_on(client, mailbox) -> None:
    """With mail configured the public auth config says recovery is on."""
    # Act
    resp = await client.get("/api/auth/config")

    # Assert
    assert resp.status_code == 200
    assert resp.json() == {"passwordResetEnabled": True}
