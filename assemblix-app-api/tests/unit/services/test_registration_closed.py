"""Closed registration: no new accounts, existing users still log in."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from assemblix_api.dto.requests.auth import RegisterOrLoginRequest
from assemblix_api.services import oauth_service, user_service


def _user_service(users: AsyncMock) -> user_service.UserService:
    service = object.__new__(user_service.UserService)
    service._users = users
    return service


@pytest.fixture
def closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(user_service.settings, "registration_enabled", False)
    monkeypatch.setattr(oauth_service.settings, "registration_enabled", False)


async def test_password_registration_is_refused(closed: None) -> None:
    users = AsyncMock()
    users.get_by_email.return_value = None
    service = _user_service(users)

    with pytest.raises(HTTPException) as direct:
        await service.register_user(email="new@example.com", password="pass1234")
    with pytest.raises(HTTPException) as universal:
        await service.register_or_login(
            data=RegisterOrLoginRequest(email="new@example.com", password="pass1234")
        )

    assert direct.value.status_code == universal.value.status_code == 403
    users.create_user.assert_not_called()


async def test_existing_user_still_logs_in(closed: None) -> None:
    users = AsyncMock()
    users.get_by_email.return_value = SimpleNamespace(
        id=uuid4(),
        email="old@example.com",
        auth_provider=None,
        password_hash=user_service._password_hash.hash("pass1234"),
        is_active=True,
        current_organization_id=uuid4(),
        token_version=0,
    )

    result = await _user_service(users).register_or_login(
        data=RegisterOrLoginRequest(email="old@example.com", password="pass1234")
    )

    assert result.action == "logged_in"


@pytest.mark.parametrize("known", [True, False])
async def test_oauth_only_admits_existing_users(
    closed: None, monkeypatch: pytest.MonkeyPatch, known: bool
) -> None:
    info = SimpleNamespace(
        email="o@example.com", email_verified=True, provider="google", provider_user_id="1"
    )
    provider = SimpleNamespace(verify_token=AsyncMock(return_value=info))
    monkeypatch.setattr(oauth_service.OAuthProviderRegistry, "get", lambda _name: provider)
    users = AsyncMock()
    existing = SimpleNamespace(id=uuid4(), email="o@example.com", token_version=0)
    users.get_by_provider.return_value = existing if known else None
    users.get_by_email.return_value = None
    service = object.__new__(oauth_service.OAuthService)
    service._users = users

    if known:
        user, _token = await service.authenticate("google", "token")
        assert user is existing
    else:
        with pytest.raises(HTTPException) as exc:
            await service.authenticate("google", "token")
        assert exc.value.status_code == 403
    users.create_oauth_user.assert_not_called()
