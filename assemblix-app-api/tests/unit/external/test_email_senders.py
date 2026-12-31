"""Outgoing mail: provider selection, the Unisender Go request and the SMTP message."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from assemblix_api.external.email import EmailMessage, EmailSendError, build_email_sender
from assemblix_api.external.email.smtp import SmtpSender
from assemblix_api.external.email.unisender_go import UnisenderGoSender

MESSAGE = EmailMessage(
    to="user@example.com",
    subject="Reset your password",
    text="Open https://app.example.test/auth/reset-password#token=secret-token",
    html="<a href='https://app.example.test/auth/reset-password#token=secret-token'>Reset</a>",
)


def _settings(**overrides: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "email_provider": "",
        "email_from": "noreply@example.test",
        "email_from_name": "Assemblix",
        "app_public_url": "https://app.example.test",
        "unisender_go_api_key": "",
        "unisender_go_api_url": "https://goapi.unisender.ru/ru/transactional/api/v1",
        "unisender_go_skip_unsubscribe": False,
        "unisender_go_disable_tracking": False,
        "smtp_host": "",
        "smtp_port": 465,
        "smtp_username": "",
        "smtp_password": "",
        "smtp_security": "ssl",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _unisender(handler: Any, **kwargs: Any) -> UnisenderGoSender:
    return UnisenderGoSender(
        api_key="test-key",
        api_url="https://goapi.unisender.ru/ru/transactional/api/v1",
        from_email="noreply@example.test",
        from_name="Assemblix",
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


# ---------------------------------------------------------------------------
# Provider selection
# ---------------------------------------------------------------------------


def test_no_provider_means_no_sender() -> None:
    """EMAIL_PROVIDER unset → mail is off."""
    # Act
    sender = build_email_sender(_settings())

    # Assert
    assert sender is None


def test_unisender_go_needs_key_and_from() -> None:
    """Unisender Go without an API key → mail is off rather than half-configured."""
    # Act
    sender = build_email_sender(_settings(email_provider="unisender_go"))

    # Assert
    assert sender is None


def test_unisender_go_selected_when_configured() -> None:
    """Provider, key and sender address → a Unisender Go sender."""
    # Act
    sender = build_email_sender(_settings(email_provider="unisender_go", unisender_go_api_key="k"))

    # Assert
    assert isinstance(sender, UnisenderGoSender)


def test_smtp_selected_when_configured() -> None:
    """Provider smtp with a host → an SMTP sender."""
    # Act
    sender = build_email_sender(_settings(email_provider="smtp", smtp_host="smtp.example.test"))

    # Assert
    assert isinstance(sender, SmtpSender)


def test_missing_from_address_means_no_sender() -> None:
    """Without EMAIL_FROM nothing can be sent."""
    # Act
    sender = build_email_sender(
        _settings(email_provider="smtp", smtp_host="smtp.example.test", email_from="")
    )

    # Assert
    assert sender is None


def test_missing_public_url_means_no_sender() -> None:
    """Without APP_PUBLIC_URL the emailed links would lead nowhere → mail is off."""
    # Act
    sender = build_email_sender(
        _settings(email_provider="unisender_go", unisender_go_api_key="k", app_public_url="")
    )

    # Assert
    assert sender is None


def test_unknown_smtp_security_means_no_sender() -> None:
    """A mistyped SMTP_SECURITY must not fall back to an unencrypted connection."""
    # Act
    sender = build_email_sender(
        _settings(email_provider="smtp", smtp_host="smtp.example.test", smtp_security="tls")
    )

    # Assert
    assert sender is None


def test_unknown_provider_means_no_sender() -> None:
    """A provider name we do not know → mail is off."""
    # Act
    sender = build_email_sender(_settings(email_provider="carrier-pigeon"))

    # Assert
    assert sender is None


# ---------------------------------------------------------------------------
# Unisender Go
# ---------------------------------------------------------------------------


async def test_unisender_go_request_shape() -> None:
    """The message goes to email/send.json with the key in X-API-KEY."""
    # Arrange
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": "success", "emails": ["user@example.com"]})

    sender = _unisender(handler)

    # Act
    await sender.send(MESSAGE)

    # Assert
    request = seen[0]
    assert str(request.url) == (
        "https://goapi.unisender.ru/ru/transactional/api/v1/email/send.json"
    )
    assert request.headers["X-API-KEY"] == "test-key"
    body = json.loads(request.content)["message"]
    assert body["recipients"] == [{"email": "user@example.com"}]
    assert body["from_email"] == "noreply@example.test"
    assert body["from_name"] == "Assemblix"
    assert body["subject"] == MESSAGE.subject
    assert body["body"] == {"html": MESSAGE.html, "plaintext": MESSAGE.text}
    assert "skip_unsubscribe" not in body
    assert "track_links" not in body


async def test_unisender_go_transactional_flags_are_opt_in() -> None:
    """The flags that need enabling by Unisender support are sent only when asked for."""
    # Arrange
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": "success", "emails": ["user@example.com"]})

    sender = _unisender(handler, skip_unsubscribe=True, disable_tracking=True)

    # Act
    await sender.send(MESSAGE)

    # Assert
    body = json.loads(seen[0].content)["message"]
    assert body["skip_unsubscribe"] == 1
    assert body["track_links"] == 0
    assert body["track_read"] == 0


async def test_unisender_go_error_does_not_leak_the_message() -> None:
    """An API error raises EmailSendError that names the code, not the mail body."""

    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401, json={"status": "error", "code": 102, "message": request.content.decode()}
        )

    sender = _unisender(handler)

    # Act
    with pytest.raises(EmailSendError) as exc:
        await sender.send(MESSAGE)

    # Assert
    assert "401" in str(exc.value)
    assert "102" in str(exc.value)
    assert "secret-token" not in str(exc.value)


async def test_unisender_go_rejected_recipient_is_an_error() -> None:
    """HTTP 200 with the address in failed_emails is still a failure."""

    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "success",
                "emails": [],
                "failed_emails": {"user@example.com": "unsubscribed"},
            },
        )

    sender = _unisender(handler)

    # Act
    with pytest.raises(EmailSendError) as exc:
        await sender.send(MESSAGE)

    # Assert
    assert "unsubscribed" in str(exc.value)


# ---------------------------------------------------------------------------
# SMTP
# ---------------------------------------------------------------------------


class _FakeSmtp:
    instances: list[_FakeSmtp] = []

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        self.host, self.port = host, port
        self.calls: list[str] = []
        self.login_args: tuple[str, str] | None = None
        self.message: Any = None
        _FakeSmtp.instances.append(self)

    def __enter__(self) -> _FakeSmtp:
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def starttls(self, **kwargs: Any) -> None:
        self.calls.append("starttls")

    def login(self, username: str, password: str) -> None:
        self.login_args = (username, password)

    def send_message(self, message: Any) -> None:
        self.message = message


@pytest.fixture
def fake_smtp(monkeypatch: pytest.MonkeyPatch) -> type[_FakeSmtp]:
    from assemblix_api.external.email import smtp as smtp_module

    _FakeSmtp.instances = []
    monkeypatch.setattr(smtp_module.smtplib, "SMTP", _FakeSmtp)
    monkeypatch.setattr(smtp_module.smtplib, "SMTP_SSL", _FakeSmtp)
    return _FakeSmtp


async def test_smtp_sends_multipart_message(fake_smtp: type[_FakeSmtp]) -> None:
    """The SMTP sender logs in and sends text + HTML from the configured address."""
    # Arrange
    sender = SmtpSender(
        host="smtp.example.test",
        port=465,
        username="noreply@example.test",
        password="app-password",
        security="ssl",
        from_email="noreply@example.test",
        from_name="Assemblix",
    )

    # Act
    await sender.send(MESSAGE)

    # Assert
    smtp = fake_smtp.instances[0]
    assert (smtp.host, smtp.port) == ("smtp.example.test", 465)
    assert smtp.login_args == ("noreply@example.test", "app-password")
    assert smtp.message["To"] == "user@example.com"
    assert smtp.message["From"] == "Assemblix <noreply@example.test>"
    assert smtp.message["Subject"] == MESSAGE.subject
    assert smtp.message.get_body(("plain",)).get_content().strip() == MESSAGE.text
    assert smtp.message.get_body(("html",)).get_content().strip() == MESSAGE.html


async def test_smtp_starttls_upgrades_the_connection(fake_smtp: type[_FakeSmtp]) -> None:
    """Security mode starttls issues STARTTLS before sending."""
    # Arrange
    sender = SmtpSender(
        host="smtp.example.test",
        port=587,
        username="",
        password="",
        security="starttls",
        from_email="noreply@example.test",
        from_name="Assemblix",
    )

    # Act
    await sender.send(MESSAGE)

    # Assert
    smtp = fake_smtp.instances[0]
    assert smtp.calls == ["starttls"]
    assert smtp.login_args is None
