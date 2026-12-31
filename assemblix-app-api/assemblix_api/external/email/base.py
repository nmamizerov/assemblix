"""Email message and sender protocol."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    text: str
    html: str


class EmailSendError(Exception):
    """The provider did not accept the message.

    The text must be safe to log: it never contains the message body, which may
    carry one-time links.
    """


@runtime_checkable
class EmailSender(Protocol):
    """Sends one message. Raises ``EmailSendError`` when it was not accepted."""

    async def send(self, message: EmailMessage) -> None: ...
