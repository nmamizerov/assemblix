"""Unisender Go (transactional) web API sender.

Unisender Go is a separate product from the classic Unisender mailing service, with
its own account and API keys. Reference: https://godocs.unisender.ru/web-api-ref
"""

from __future__ import annotations

from typing import Any

import httpx

from .base import EmailMessage, EmailSendError

_TIMEOUT_SECONDS = 15.0


class UnisenderGoSender:
    def __init__(
        self,
        *,
        api_key: str,
        api_url: str,
        from_email: str,
        from_name: str,
        skip_unsubscribe: bool = False,
        disable_tracking: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._url = f"{api_url.rstrip('/')}/email/send.json"
        self._from_email = from_email
        self._from_name = from_name
        self._skip_unsubscribe = skip_unsubscribe
        self._disable_tracking = disable_tracking
        self._transport = transport

    def _payload(self, message: EmailMessage) -> dict[str, Any]:
        body: dict[str, Any] = {
            "recipients": [{"email": message.to}],
            "subject": message.subject,
            "from_email": self._from_email,
            "from_name": self._from_name,
            "body": {"html": message.html, "plaintext": message.text},
        }
        # Both switches are refused by the API until Unisender support enables
        # them for the account, so they are sent only when configured.
        if self._skip_unsubscribe:
            body["skip_unsubscribe"] = 1
        if self._disable_tracking:
            body["track_links"] = 0
            body["track_read"] = 0
        return {"message": body}

    async def send(self, message: EmailMessage) -> None:
        try:
            async with httpx.AsyncClient(
                timeout=_TIMEOUT_SECONDS, transport=self._transport
            ) as client:
                response = await client.post(
                    self._url,
                    json=self._payload(message),
                    headers={"X-API-KEY": self._api_key},
                )
        except httpx.HTTPError as e:
            raise EmailSendError(f"Unisender Go request failed: {type(e).__name__}") from e

        try:
            data = response.json()
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}

        if response.status_code != 200 or data.get("status") != "success":
            # Only the numeric code: the API's message may echo the request.
            raise EmailSendError(
                f"Unisender Go refused the message: HTTP {response.status_code}, "
                f"API code {data.get('code')}"
            )

        failed = data.get("failed_emails")
        if isinstance(failed, dict) and message.to in failed:
            raise EmailSendError(f"Unisender Go rejected the recipient: {failed[message.to]}")
