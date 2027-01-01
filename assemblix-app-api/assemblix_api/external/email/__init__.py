"""Outgoing transactional email.

One small seam (``EmailSender``) with two providers behind it: the Unisender Go web
API and plain SMTP. Mail is optional — ``build_email_sender`` returns ``None`` when
no provider is configured, and features that need mail turn themselves off.
"""

from __future__ import annotations

from typing import Any

import structlog

from .base import EmailMessage, EmailSender, EmailSendError
from .smtp import SMTP_SECURITY_MODES, SmtpSender
from .unisender_go import UnisenderGoSender

logger = structlog.get_logger(__name__)

PROVIDER_UNISENDER_GO = "unisender_go"
PROVIDER_SMTP = "smtp"


def build_email_sender(settings: Any) -> EmailSender | None:
    """Return the configured sender, or ``None`` when mail is off or incomplete."""
    provider = (settings.email_provider or "").strip().lower()
    if not provider:
        return None

    if not settings.email_from:
        logger.warning("email.not_configured", provider=provider, missing="EMAIL_FROM")
        return None

    # Mail carries links into the web app, and their host is never guessed.
    if not settings.app_public_url.strip():
        logger.warning("email.not_configured", provider=provider, missing="APP_PUBLIC_URL")
        return None

    if provider == PROVIDER_UNISENDER_GO:
        if not settings.unisender_go_api_key:
            logger.warning(
                "email.not_configured", provider=provider, missing="UNISENDER_GO_API_KEY"
            )
            return None
        return UnisenderGoSender(
            api_key=settings.unisender_go_api_key,
            api_url=settings.unisender_go_api_url,
            from_email=settings.email_from,
            from_name=settings.email_from_name,
            skip_unsubscribe=settings.unisender_go_skip_unsubscribe,
            disable_tracking=settings.unisender_go_disable_tracking,
        )

    if provider == PROVIDER_SMTP:
        if not settings.smtp_host:
            logger.warning("email.not_configured", provider=provider, missing="SMTP_HOST")
            return None
        # A typo here must not silently mean "send the password unencrypted".
        if settings.smtp_security.strip().lower() not in SMTP_SECURITY_MODES:
            logger.warning("email.unknown_smtp_security", value=settings.smtp_security)
            return None
        return SmtpSender(
            host=settings.smtp_host,
            port=settings.smtp_port,
            username=settings.smtp_username,
            password=settings.smtp_password,
            security=settings.smtp_security,
            from_email=settings.email_from,
            from_name=settings.email_from_name,
        )

    logger.warning("email.unknown_provider", provider=provider)
    return None


__all__ = [
    "EmailMessage",
    "EmailSendError",
    "EmailSender",
    "SmtpSender",
    "UnisenderGoSender",
    "build_email_sender",
]
