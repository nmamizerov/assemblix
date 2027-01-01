"""Resolve the real client address of a request that arrived through reverse proxies."""

from __future__ import annotations


def resolve_client_ip(forwarded_for: str | None, peer: str | None) -> str:
    """Return the client address: the first ``X-Forwarded-For`` entry, else the TCP peer.

    The API is expected to run behind a trusted reverse proxy that sets (and does not
    pass through from the outside) ``X-Forwarded-For``. Without the header the TCP peer
    is used — behind a proxy that is the proxy itself, not the client.
    """
    if forwarded_for:
        first = forwarded_for.split(",")[0].strip()
        if first:
            return first
    return peer or "unknown"
