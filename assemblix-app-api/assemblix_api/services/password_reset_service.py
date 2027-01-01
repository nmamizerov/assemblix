"""Password recovery by email: issue a one-time link, then set a new password with it."""

from __future__ import annotations

import hashlib
import html
import secrets
from datetime import UTC, datetime, timedelta

import structlog
from fastapi import HTTPException, status

from assemblix_api.core.settings import get_settings
from assemblix_api.database.repositories.password_reset_token_repository import (
    PasswordResetTokenRepository,
)
from assemblix_api.database.repositories.user_repository import UserRepository
from assemblix_api.external.email import EmailMessage, EmailSender, EmailSendError
from assemblix_api.services.user_service import hash_password

settings = get_settings()
logger = structlog.get_logger(__name__)

RESET_PAGE_PATH = "/auth/reset-password"

# (subject, intro, button, lifetime note, ignore note) per language.
_TEXTS: dict[str, tuple[str, str, str, str, str]] = {
    "en": (
        "Reset your Assemblix password",
        "We received a request to reset the password for your Assemblix account.",
        "Set a new password",
        "The link works once and expires in {minutes} minutes.",
        "If you did not ask for this, ignore this email: your password stays the same.",
    ),
    "ru": (
        "Восстановление пароля Assemblix",
        "Мы получили запрос на восстановление пароля для вашего аккаунта Assemblix.",
        "Задать новый пароль",
        "Ссылка действует один раз и перестанет работать через {minutes} мин.",
        "Если вы не запрашивали восстановление, просто проигнорируйте это письмо: "
        "пароль останется прежним.",
    ),
    "es": (
        "Restablece tu contraseña de Assemblix",
        "Hemos recibido una solicitud para restablecer la contraseña de tu cuenta de Assemblix.",
        "Crear una nueva contraseña",
        "El enlace funciona una sola vez y caduca en {minutes} minutos.",
        "Si no lo has solicitado, ignora este correo: tu contraseña no cambiará.",
    ),
}


def _utcnow() -> datetime:
    # Naive UTC, like every other timestamp column in the schema.
    return datetime.now(UTC).replace(tzinfo=None)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _pick_language(accept_language: str | None) -> str:
    code = (accept_language or "").split(",")[0].split("-")[0].strip().lower()
    return code if code in _TEXTS else "en"


def build_reset_email(*, to: str, link: str, minutes: int, language: str) -> EmailMessage:
    subject, intro, button, lifetime, ignore = _TEXTS[language]
    lifetime = lifetime.format(minutes=minutes)
    text = f"{intro}\n\n{button}: {link}\n\n{lifetime}\n{ignore}\n"
    safe_link = html.escape(link, quote=True)
    body = (
        f"<p>{html.escape(intro)}</p>"
        f'<p><a href="{safe_link}">{html.escape(button)}</a></p>'
        f"<p>{html.escape(lifetime)}<br>{html.escape(ignore)}</p>"
    )
    return EmailMessage(to=to, subject=subject, text=text, html=body)


async def deliver(sender: EmailSender, message: EmailMessage) -> None:
    """Send *message*; a failure is logged without its content and never raised."""
    try:
        await sender.send(message)
    except EmailSendError as e:
        logger.error("auth.password_reset_email_failed", reason=str(e))
    except Exception as e:  # a mail failure must not surface to the caller
        logger.error("auth.password_reset_email_failed", reason=type(e).__name__)


class PasswordResetService:
    def __init__(
        self,
        user_repository: UserRepository,
        token_repository: PasswordResetTokenRepository,
    ):
        self._users = user_repository
        self._tokens = token_repository

    async def request_reset(
        self, *, email: str, accept_language: str | None
    ) -> EmailMessage | None:
        """Issue a recovery link for *email* and return the message to send.

        Returns ``None`` — and the caller answers exactly the same — when there is
        nobody to write to: an unknown address, a deactivated account, or an account
        that signs in through an external provider and has no password.
        """
        user = await self._users.get_by_email(email)
        if user is None or not user.is_active or not user.password_hash:
            logger.info("auth.password_reset_skipped", known=user is not None)
            return None

        token = secrets.token_urlsafe(32)
        await self._tokens.delete_for_user(user.id)
        await self._tokens.create(
            user_id=user.id,
            token_hash=_hash_token(token),
            expires_at=_utcnow() + timedelta(minutes=settings.password_reset_token_ttl_minutes),
        )
        logger.info("auth.password_reset_requested", user_id=str(user.id))

        # The host comes from server settings, never from the request.
        link = f"{settings.app_public_url.strip().rstrip('/')}{RESET_PAGE_PATH}#token={token}"
        return build_reset_email(
            to=user.email,
            link=link,
            minutes=settings.password_reset_token_ttl_minutes,
            language=_pick_language(accept_language),
        )

    async def reset_password(self, *, token: str, new_password: str) -> None:
        """Set a new password with a recovery token and end all earlier sessions."""
        invalid = HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ссылка недействительна или устарела",
        )

        # Deleting the row is what makes the link one-time, even for parallel requests.
        record = await self._tokens.consume(_hash_token(token))
        if record is None or record.expires_at <= _utcnow():
            raise invalid

        user = await self._users.get_by_id(record.user_id)
        # A deactivated account must not come back through a link issued earlier.
        if user is None or not user.is_active:
            raise invalid

        await self._users.update(
            user,
            password_hash=hash_password(new_password),
            token_version=user.token_version + 1,
        )
        await self._tokens.delete_for_user(user.id)
        logger.info("auth.password_reset_completed", user_id=str(user.id))
