"""Unit tests for the client address resolver (core/client_ip.py)."""

from __future__ import annotations

from assemblix_api.core.client_ip import resolve_client_ip


def test_client_ip_prefers_first_forwarded_entry() -> None:
    """X-Forwarded-For present → its first entry is the client."""
    # Act
    result = resolve_client_ip("203.0.113.9, 172.21.0.2", "172.21.0.5")

    # Assert
    assert result == "203.0.113.9"


def test_client_ip_falls_back_to_peer() -> None:
    """No X-Forwarded-For → the TCP peer."""
    # Act
    result = resolve_client_ip(None, "172.21.0.5")

    # Assert
    assert result == "172.21.0.5"


def test_client_ip_unknown_without_header_and_peer() -> None:
    """Neither header nor peer → "unknown"."""
    # Act
    result = resolve_client_ip("", None)

    # Assert
    assert result == "unknown"
