"""Sign-in attempts are limited per account as well as per client address."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio


@pytest_asyncio.fixture
async def other_user(user_factory: Any) -> SimpleNamespace:
    """A second, unrelated user."""
    return await user_factory()


@pytest.fixture
def fresh_rate_limit_window():
    """Start each test from an empty rate-limit window."""
    from assemblix_api.api.rest import auth

    auth._rate_limit_backend = None
    yield
    auth._rate_limit_backend = None


@pytest_asyncio.fixture
async def exhausted_account(client, auth_user, fresh_rate_limit_window) -> SimpleNamespace:
    """``auth_user`` after 10 failed sign-ins, each from a different address."""
    for i in range(10):
        await client.post(
            "/api/auth/login",
            json={"email": auth_user.user.email, "password": "wrong-password"},
            headers={"X-Forwarded-For": f"203.0.113.{i + 1}"},
        )
    return auth_user


async def test_login_limited_per_account_across_addresses(client, exhausted_account) -> None:
    """The 11th attempt on one account is refused even from a fresh address."""
    # Act
    resp = await client.post(
        "/api/auth/login",
        json={"email": exhausted_account.user.email, "password": exhausted_account.password},
        headers={"X-Forwarded-For": "203.0.113.200"},
    )

    # Assert
    assert resp.status_code == 429


async def test_account_limit_ignores_email_case(client, exhausted_account) -> None:
    """Changing the letter case of the email does not open a new window."""
    # Act
    resp = await client.post(
        "/api/auth/login",
        json={"email": exhausted_account.user.email.upper(), "password": "wrong-password"},
        headers={"X-Forwarded-For": "203.0.113.201"},
    )

    # Assert
    assert resp.status_code == 429


async def test_account_limit_does_not_affect_other_accounts(
    client, exhausted_account, other_user
) -> None:
    """Exhausting one account's window leaves another account able to sign in."""
    # Act
    resp = await client.post(
        "/api/auth/login",
        json={"email": other_user.user.email, "password": other_user.password},
        headers={"X-Forwarded-For": "203.0.113.202"},
    )

    # Assert
    assert resp.status_code == 200
