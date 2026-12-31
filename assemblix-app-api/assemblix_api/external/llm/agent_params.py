"""Server-side policy for generation settings shared by text and voice agents."""

from __future__ import annotations

from typing import Annotated, Any, Literal, TypedDict

from pydantic import ConfigDict, Field, TypeAdapter, ValidationError, with_config

from assemblix_api.external.llm.base import ParamDef
from assemblix_api.external.llm.model_catalog import get_provider_descriptor
from assemblix_api.external.llm.schema_export import build_provider_schema


@with_config(ConfigDict(strict=True, extra="forbid", allow_inf_nan=False))
class GenerationOptions(TypedDict, total=False):
    """Only these scalar fields may cross the model boundary."""

    temperature: float
    top_p: float
    frequency_penalty: float
    presence_penalty: float
    max_tokens: int
    max_completion_tokens: int
    seed: Annotated[int, Field(ge=0, le=2**31 - 1)]
    thinking_budget: int
    reasoning_effort: str
    thinking_level: str
    response_format: Literal["text", "json_object"]


_OPTIONS = TypeAdapter(GenerationOptions)
SAMPLING_FIELDS = frozenset(GenerationOptions.__annotations__) - {"response_format"}

# Previously shipped model IDs still used by saved graphs. Use the corresponding
# non-reasoning / pre-Gen3 parameter schema without rewriting the requested model.
_LEGACY_SCHEMA = {
    ("openai", "gpt-4o"): "gpt-4.1",
    ("openai", "gpt-4o-mini"): "gpt-4.1-mini",
    ("gemini", "gemini-2.5-flash-lite"): "gemini-2.5-flash",
}


class InvalidModelOptions(ValueError):
    """Do not copy configuration values into errors, logs or execution results."""

    def __init__(self, node_index: int | None = None) -> None:
        self.node_index = node_index
        super().__init__("Invalid agent model options")


def _valid(field: ParamDef, value: Any, model: str, max_tokens: int) -> bool:
    if isinstance(value, str):
        return any(value == opt.value for opt in field.options or [])
    if field.name in {"max_tokens", "max_completion_tokens"} and value > max_tokens:
        return False
    if field.name == "thinking_budget" and value != -1:
        if model == "gemini-2.5-pro":
            return 128 <= value <= 32768
        return 0 <= value <= 24576
    return (field.min is None or value >= field.min) and (field.max is None or value <= field.max)


def display_model(provider: str, model: str) -> str:
    """A legacy draft must remain editable even if a model was removed."""
    try:
        validate_params(provider, model, {})
    except InvalidModelOptions:
        return ""
    return model


def validate_params(
    provider: str, model: str, params: dict[str, Any], *, fallback: bool = False
) -> dict[str, Any]:
    """Return a fresh projection. Fallbacks can omit incompatible primary settings."""
    if not isinstance(provider, str) or not isinstance(model, str):
        raise InvalidModelOptions()
    catalog = get_provider_descriptor(provider)
    if catalog is None or not isinstance(params, dict):
        raise InvalidModelOptions()
    schema_id = _LEGACY_SCHEMA.get((provider, model), model)
    metadata = catalog.find_model(schema_id)
    if metadata is None:
        raise InvalidModelOptions()
    try:
        options = _OPTIONS.validate_python(params)
    except ValidationError:
        raise InvalidModelOptions() from None
    if "max_tokens" in options and "max_completion_tokens" in options:
        raise InvalidModelOptions()
    fields = {p.name: p for p in build_provider_schema(catalog, schema_id).param_schema}
    result = {}
    for name, value in options.items():
        field = fields.get(name)
        if field is None or not _valid(field, value, schema_id, metadata.max_output_tokens):
            if fallback:
                continue
            raise InvalidModelOptions()
        result[name] = value
    return result
