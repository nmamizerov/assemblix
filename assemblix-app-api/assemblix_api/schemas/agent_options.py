"""Validate the complete stored graph before dispatch or execution."""

from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from assemblix_api.enums import NodeType
from assemblix_api.external.llm.agent_params import InvalidModelOptions, validate_params
from assemblix_api.schemas.node import AgentNodeConfig


def agent_options(config: AgentNodeConfig) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Resolve the full chain before any credentials are fetched."""
    if config.params_require_review:
        raise InvalidModelOptions()
    if config.response_schema:
        _check_response_schema(config.response_schema)
    primary = validate_params(config.provider.value, config.model, config.params)
    fallbacks = [
        validate_params(target.provider.value, target.model, primary, fallback=True)
        for target in config.fallback_models
    ]
    for options in fallbacks:
        options.pop("response_format", None)
    return primary, fallbacks


def _check_response_schema(schema: dict) -> None:
    """Bound the recursive structured-output conversion before processing a graph."""
    stack: list[tuple[Any, int]] = [(schema, 1)]
    while stack:
        item, depth = stack.pop()
        if depth > 32:
            raise InvalidModelOptions()
        if isinstance(item, dict):
            stack.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            stack.extend((child, depth + 1) for child in item)
    try:
        if len(json.dumps(schema, ensure_ascii=False, allow_nan=False).encode()) > 65536:
            raise InvalidModelOptions()
    except (ValueError, TypeError):
        raise InvalidModelOptions() from None


def validate_agent_nodes(nodes: list[dict[str, Any]]) -> None:
    for index, node in enumerate(nodes):
        if node.get("type") == NodeType.AGENT:
            try:
                config = AgentNodeConfig.model_validate(node.get("config"))
                agent_options(config)
            except (ValidationError, InvalidModelOptions):
                raise InvalidModelOptions(index) from None
