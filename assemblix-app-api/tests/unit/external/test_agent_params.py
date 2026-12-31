"""Regression coverage for agent generation settings at the model boundary."""

from unittest.mock import AsyncMock

import pytest

from assemblix_api.external.llm.agent_params import InvalidModelOptions, validate_params
from assemblix_api.external.llm.litellm_model import build_litellm_model
from assemblix_api.external.llm.model_catalog import list_provider_descriptors
from assemblix_api.nodes.agent_node import AgentNode
from assemblix_api.schemas.agent_options import agent_options
from assemblix_api.schemas.node import AgentNodeConfig
from tests.unit.nodes._helpers import build_node, make_context, node_input


@pytest.mark.parametrize(
    "params",
    [
        {"unknown_setting": "private-value"},
        {"temperature": True},
        {"temperature": "0.4"},
        {"temperature": float("nan")},
        {"top_p": 1.1},
        {"max_tokens": 1.5},
        {"max_tokens": -1},
        {"max_tokens": 10**9},
        {"max_tokens": 1, "max_completion_tokens": 1},
        {"temperature": float("inf")},
        {"temperature": {"value": 0.5}},
        {"response_format": {"type": "text"}},
        {"response_format": "unknown"},
        {"seed": 5},
    ],
)
def test_reject_invalid_options(params: dict) -> None:
    """Invalid options fail without including their contents in the error."""
    # Arrange
    provider, model = "openai", "gpt-4.1-mini"

    # Act
    with pytest.raises(InvalidModelOptions) as error:
        validate_params(provider, model, params)

    # Assert
    assert str(error.value) == "Invalid agent model options"


def test_registered_models_support_default_settings() -> None:
    """All configured providers accept a minimal text agent."""
    # Arrange
    targets = [(p.name, m.id) for p in list_provider_descriptors() for m in p.models]

    # Act
    options = [validate_params(p, m, {"response_format": "text"}) for p, m in targets]

    # Assert
    assert options and all(o == {"response_format": "text"} for o in options)


def test_fallback_uses_only_compatible_options() -> None:
    """A fallback gets its own provider and model specific subset."""
    # Arrange
    params = validate_params("openai", "gpt-4.1-mini", {"temperature": 0.4, "presence_penalty": 1})

    # Act
    fallback = validate_params("gemini", "gemini-2.5-flash", params, fallback=True)

    # Assert
    assert fallback == {"temperature": 0.4}
    assert params["presence_penalty"] == 1


def test_factory_checks_callers_outside_the_graph(mock_llm) -> None:
    """A caller of the shared model factory cannot forward an arbitrary option."""
    # Arrange
    params = {"unused_option": 1}

    # Act
    with pytest.raises(InvalidModelOptions):
        build_litellm_model("openai", "gpt-4.1-mini", "test", params=params)

    # Assert
    assert mock_llm.call_count == 0


@pytest.mark.parametrize(
    "override",
    [
        {"params": {"unlisted": 42}},
        {"fallbackModels": [{"provider": "gemini", "model": "not-in-catalog"}]},
    ],
)
async def test_stored_agent_fails_before_credential_resolution(override, mock_llm) -> None:
    """A bad primary or fallback stops even a previously saved agent."""
    # Arrange
    cfg = {"provider": "openai", "model": "gpt-4.1-mini", "instructions": [], **override}
    node = build_node(AgentNode, "agent", cfg)
    resolver = AsyncMock()
    context = make_context(credential_service=object(), credential_resolver=resolver)

    # Act
    with pytest.raises(InvalidModelOptions):
        await node.execute(node_input({"message": "Hello"}, context))

    # Assert
    resolver.resolve.assert_not_awaited()
    assert mock_llm.call_count == 0


@pytest.mark.parametrize("kind", ["size", "depth"])
def test_response_schema_limits(kind) -> None:
    """Reject excessive schema size or depth before converting structured output."""
    # Arrange
    schema: dict = {"description": "a" * 65537} if kind == "size" else {}
    if kind == "depth":
        for _ in range(32):
            schema = {"items": schema}
    config = AgentNodeConfig.model_validate(
        {"provider": "openai", "model": "gpt-4.1", "instructions": [], "responseSchema": schema}
    )

    # Act
    with pytest.raises(InvalidModelOptions) as error:
        agent_options(config)

    # Assert
    assert str(error.value) == "Invalid agent model options"


@pytest.mark.parametrize(
    "params, expected", [({}, "json_object"), ({"response_format": "text"}, "text")]
)
def test_response_format_compatibility(params, expected) -> None:
    """An explicit setting takes precedence over the legacy field."""
    # Arrange
    config = AgentNodeConfig.model_validate(
        {
            "provider": "openai",
            "model": "gpt-4.1",
            "instructions": [],
            "responseFormat": "json_object",
            "params": params,
        }
    )

    # Act
    primary, _ = agent_options(config)

    # Assert
    assert primary["response_format"] == expected
