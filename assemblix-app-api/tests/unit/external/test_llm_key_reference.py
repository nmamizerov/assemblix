"""A stored credential must never be a reference litellm resolves on the server
(`os.environ/NAME`, `oidc/...`): the resolved secret would be sent to the provider."""

from __future__ import annotations

import pytest

from assemblix_api.external.llm.litellm_model import build_litellm_model
from assemblix_api.external.llm.provider_config import is_secret_reference, reject_env_reference


@pytest.mark.parametrize(
    "reference",
    ["os.environ/DATABASE_URL", " OS.ENVIRON/HOME", "oidc/github/audience"],
)
def test_model_factory_refuses_reference_as_api_key(reference: str) -> None:
    """build_litellm_model refuses a server-side reference as the API key."""
    # Act / Assert
    with pytest.raises(ValueError, match="environment reference"):
        build_litellm_model("openai", "gpt-4.1", reference)


def test_literal_key_is_returned_unchanged() -> None:
    """An ordinary key passes through."""
    # Act
    result = reject_env_reference("plain-literal-value")

    # Assert
    assert result == "plain-literal-value"


def test_non_string_is_not_a_reference() -> None:
    """Only strings can be references."""
    # Act
    result = is_secret_reference(42)

    # Assert
    assert result is False
