"""Plain SMTP sender (standard library, run in a worker thread)."""

from __future__ import annotations

import asyncio
import smtplib
import ssl
from email.message import EmailMessage as MimeMessage
from email.utils import formataddr

from .base import EmailMessage, EmailSendError

_TIMEOUT_SECONDS = 15.0

SECURITY_SSL = "ssl"
SECURITY_STARTTLS = "starttls"
SECURITY_NONE = "none"
SMTP_SECURITY_MODES = frozenset({SECURITY_SSL, SECURITY_STARTTLS, SECURITY_NONE})


class SmtpSender:
    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        security: str,
        from_email: str,
        from_name: str,
    ) -> None:
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._security = security.strip().lower()
        self._from_email = from_email
        self._from_name = from_name

    def _build(self, message: EmailMessage) -> MimeMessage:
        mime = MimeMessage()
        mime["From"] = formataddr((self._from_name, self._from_email))
        mime["To"] = message.to
        mime["Subject"] = message.subject
        mime.set_content(message.text)
        mime.add_alternative(message.html, subtype="html")
        return mime

    def _send_blocking(self, mime: MimeMessage) -> None:
        context = ssl.create_default_context()
        if self._security == SECURITY_SSL:
            with smtplib.SMTP_SSL(
                self._host, self._port, timeout=_TIMEOUT_SECONDS, context=context
            ) as smtp:
                self._login_and_send(smtp, mime)
            return
        with smtplib.SMTP(self._host, self._port, timeout=_TIMEOUT_SECONDS) as smtp:
            if self._security == SECURITY_STARTTLS:
                smtp.starttls(context=context)
            self._login_and_send(smtp, mime)

    def _login_and_send(self, smtp: smtplib.SMTP, mime: MimeMessage) -> None:
        if self._username:
            smtp.login(self._username, self._password)
        smtp.send_message(mime)

    async def send(self, message: EmailMessage) -> None:
        mime = self._build(message)
        try:
            await asyncio.to_thread(self._send_blocking, mime)
        except (smtplib.SMTPException, OSError) as e:
            raise EmailSendError(f"SMTP send failed: {type(e).__name__}") from e
