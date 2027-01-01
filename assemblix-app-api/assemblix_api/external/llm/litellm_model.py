# /external/llm/litellm_model.py
"""In-process litellm adapter for Pydantic AI (option C of the Phase 2 refactor).

Pydantic AI's `LiteLLMProvider` is designed for a separate LiteLLM Proxy service, but
we need in-process translation (like Dify/n8n). So we subclass `OpenAIChatModel` and
swap the HTTP client for a shim that routes `chat.completions.create(...)` to
`litellm.acompletion(...)`. All message/tool/response mapping (OpenAI format) is reused
from `OpenAIChatModel` — litellm also speaks the OpenAI format.

Caveat: `litellm.ModelResponse` is not an instance of `openai.types.chat.ChatCompletion`,
but pydantic-ai requires exactly that → we revalidate via `.model_validate(resp.model_dump())`.
"""

from __future__ import annotations

import contextlib
import contextvars
import os
from collections.abc import Iterator
from typing import Any, cast

import litellm
from openai import AsyncOpenAI, NotGiven, Omit
from openai.types.chat import ChatCompletion, ChatCompletionChunk
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

from assemblix_api.core.settings import get_settings
from assemblix_api.external.llm.agent_params import SAMPLING_FIELDS, validate_params
from assemblix_api.external.llm.provider_config import get_provider_config, reject_env_reference
from assemblix_api.external.voice.providers.yandex import split_credential

# litellm must not flood our logs with debug output.
litellm.set_verbose = False
litellm.suppress_debug_info = True

# Per-run accumulator for litellm's own cost figure (`response_cost` in
# `_hidden_params`). The shim revalidates the litellm response into an OpenAI
# ChatCompletion, which drops `_hidden_params`, so we capture the cost here and
# hand the sum to AgentRunner. A ContextVar isolates concurrent runs; the same
# bucket is shared across every completion of one run (tool loop + FallbackModel).
_response_cost_var: contextvars.ContextVar[list[float] | None] = contextvars.ContextVar(
    "litellm_response_cost", default=None
)


@contextlib.contextmanager
def collect_response_cost() -> Iterator[list[float]]:
    """Collect per-completion litellm costs for the duration of one agent run."""
    bucket: list[float] = []
    token = _response_cost_var.set(bucket)
    try:
        yield bucket
    finally:
        _response_cost_var.reset(token)


def _record_response_cost(resp: object) -> None:
    """Append litellm's `response_cost` to the active bucket, if any and positive."""
    bucket = _response_cost_var.get()
    if bucket is None:
        return
    hidden = getattr(resp, "_hidden_params", None) or {}
    cost = hidden.get("response_cost") if isinstance(hidden, dict) else None
    if isinstance(cost, (int, float)) and cost > 0:
        bucket.append(float(cost))


def _strip_sentinels(kwargs: dict[str, Any]) -> dict[str, Any]:
    """Drop OpenAI sentinels (OMIT/NOT_GIVEN) and None that pydantic-ai substitutes
    for omitted parameters — litellm does not understand them."""
    return {
        k: v for k, v in kwargs.items() if v is not None and not isinstance(v, (Omit, NotGiven))
    }


class _Completions:
    def __init__(
        self,
        defaults: dict[str, Any],
        env_overrides: dict[str, str],
        api_key_env_var: str | None,
        api_key: str | None,
    ):
        self._defaults = defaults
        self._env_overrides = env_overrides
        self._api_key_env_var = api_key_env_var
        self._api_key = api_key

    async def create(self, **kwargs: Any) -> ChatCompletion | _StreamShim:
        # Apply provider env-overrides and env-based auth before the call.
        for env_name, value in self._env_overrides.items():
            os.environ[env_name] = value
        if self._api_key_env_var and self._api_key:
            os.environ[self._api_key_env_var] = self._api_key

        merged = {**_strip_sentinels(kwargs), **self._defaults}
        if merged.get("stream"):
            # Streaming: OpenAIChatModel does `async with response:` then iterates and closes
            # the object. litellm's CustomStreamWrapper has none of those, so wrap it.
            return _StreamShim(await litellm.acompletion(**merged))
        resp = await litellm.acompletion(**merged)
        # Capture litellm's own cost before revalidation drops `_hidden_params`.
        _record_response_cost(resp)
        # litellm.ModelResponse → real openai ChatCompletion (pydantic-ai isinstance check).
        # warnings=False: the litellm schema is slightly wider than the openai types; without
        # this it emits UserWarning.
        return ChatCompletion.model_validate(resp.model_dump(warnings=False))


class _StreamShim:
    """Adapts a litellm streaming wrapper to what OpenAIChatModel consumes.

    OpenAIChatModel does `async with response:` then async-iterates the object and calls
    `await source.close()`. litellm's CustomStreamWrapper implements none of those, so we
    wrap it: iterate its ModelResponseStream chunks and revalidate each into a real
    ChatCompletionChunk (pydantic-ai reads chunks via attribute access, not model_dump).
    """

    def __init__(self, litellm_stream: Any):
        self._stream = litellm_stream

    async def __aenter__(self) -> _StreamShim:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    def __aiter__(self) -> _StreamShim:
        return self

    async def __anext__(self) -> ChatCompletionChunk:
        chunk = await self._stream.__anext__()
        return ChatCompletionChunk.model_validate(chunk.model_dump(warnings=False))

    async def close(self) -> None:
        # Best-effort: litellm may attach `response_cost` to the wrapper after the
        # stream is drained. If absent, nothing is recorded and cost falls back to
        # the registry prices in compute_cost.
        _record_response_cost(self._stream)
        aclose = getattr(self._stream, "aclose", None)
        if aclose is not None:
            await aclose()


class _Chat:
    def __init__(self, completions: _Completions):
        self.completions = completions


class _ShimClient:
    """Minimal slice of AsyncOpenAI that OpenAIChatModel touches."""

    def __init__(self, completions: _Completions):
        self.chat = _Chat(completions)
        # OpenAIChatModel/OpenAIProvider read client.base_url only for logging/
        # representation. The real HTTP requests are made by litellm inside create(), not
        # by this client, so this is a placeholder marker that goes nowhere.
        self.base_url = "litellm://in-process"


class LiteLLMModel(OpenAIChatModel):
    """Pydantic AI model that executes requests via in-process `litellm.acompletion`."""

    def __init__(
        self,
        litellm_model: str,
        *,
        api_key: str | None = None,
        api_base: str | None = None,
        ssl_verify: bool = True,
        env_overrides: dict[str, str] | None = None,
        api_key_env_var: str | None = None,
        extra_headers: dict[str, str] | None = None,
        response_format: dict[str, Any] | None = None,
        sampling: dict[str, Any] | None = None,
        timeout: float | None = None,
        num_retries: int | None = None,
    ) -> None:
        defaults: dict[str, Any] = {"drop_params": True}
        # Only forward `ssl_verify` when verification must be DISABLED (e.g. a provider with
        # self-signed certs). litellm 1.80.x does not list `ssl_verify` in `all_litellm_params`,
        # so a forwarded value leaks into the provider request body — OpenAI then 400s with
        # "Unrecognized request argument supplied: ssl_verify". True is litellm's own default,
        # so omitting it keeps verification on without the leak.
        if not ssl_verify:
            defaults["ssl_verify"] = ssl_verify
        if api_key:
            defaults["api_key"] = api_key
        if api_base:
            defaults["api_base"] = api_base
        if extra_headers:
            defaults["extra_headers"] = extra_headers
        # Reliability (Phase 3): litellm handles per-call timeout and transient-error retries
        # itself — we only forward the knobs. `num_retries` retries retryable errors with
        # backoff; `timeout` caps a single completion (seconds). See plan: we deliberately do
        # NOT set `retry_strategy` (a Router-level feature, not guaranteed on bare acompletion).
        if timeout is not None:
            defaults["timeout"] = timeout
        if num_retries is not None:
            defaults["num_retries"] = num_retries
        # response_format always goes into the litellm call (litellm will drop it itself if
        # the provider does not support it, thanks to drop_params=True).
        if response_format:
            defaults["response_format"] = response_format
        # This constructor receives only the projection produced by the factory.
        # The set of possible keyword names stays independent of transport settings.
        if sampling:
            for name in SAMPLING_FIELDS.intersection(sampling):
                defaults[name] = sampling[name]

        completions = _Completions(
            defaults=defaults,
            env_overrides=env_overrides or {},
            api_key_env_var=api_key_env_var,
            api_key=api_key,
        )
        shim = _ShimClient(completions)
        # model_name = the prefixed litellm name ("openai/gpt-4o") — the same one
        # that goes into litellm.acompletion(model=...). The shim replaces AsyncOpenAI via
        # duck typing (OpenAIChatModel touches only .chat.completions.create / .base_url).
        super().__init__(
            litellm_model,
            provider=OpenAIProvider(openai_client=cast(AsyncOpenAI, shim)),
        )


def build_litellm_model(
    provider: str,
    model: str,
    api_key: str,
    *,
    response_format: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    timeout: float | None = None,
    num_retries: int | None = None,
) -> LiteLLMModel:
    """Build a `LiteLLMModel` for (provider, model), applying transport quirks.

    What the factory does per provider (the data lives in `provider_config.py`):
    - **openai**: `openai/` prefix + `api_base` from `openai_api_base_url`.
    - **deepseek**: only the `deepseek/` prefix (OpenAI-compatible endpoint).
    - **yandex_ai_studio**: OpenAI-compatible endpoint (`openai/` prefix + `api_base`
      from `yandex_ai_studio_api_base_url`). The credential is `"<folderId>:<apiKey>"`;
      the model becomes `gpt://<folderId>/<model>` and the folder is sent as the
      `OpenAI-Project` header.
    - **gemini**: `gemini/` prefix and the server-configured Gemini URL.
      Thinking settings are validated against the selected model's schema.

    Args:
        provider: provider key ("openai"/"deepseek"/"gemini"/...).
        model: the "bare" model id without prefix ("gpt-4o", "deepseek-chat").
        api_key: key for the call (system or user).
        response_format: optional litellm response_format (json_object / json_schema).
        params: optional node sampling parameters (temperature/max_tokens/thinking/...).
        timeout: per-call timeout in seconds (litellm `timeout`); defaults to
            `llm_request_timeout_seconds`.
        num_retries: how many times litellm retries a transient error of a single call
            (litellm `num_retries`); defaults to `llm_num_retries`.

    Returns:
        LiteLLMModel — a Pydantic AI model that executes calls via in-process
        `litellm.acompletion` (see the class above).
    """
    sampling = validate_params(provider, model, params if params is not None else {})
    # Workflow agents resolve structured output separately. The cascade brain
    # also uses this factory, so accept only the catalog format selector here.
    if sampling.pop("response_format", "text") == "json_object" and response_format is None:
        response_format = {"type": "json_object"}
    cfg = get_provider_config(provider)
    settings = get_settings()
    # The key comes from a stored user credential: refuse litellm's server-side
    # reference forms (os.environ/NAME, oidc/...) before it can resolve them.
    api_key = reject_env_reference(api_key)

    extra_headers: dict[str, str] | None = None
    if cfg.folder_scoped:
        folder_id, api_key = split_credential(api_key)
        model = f"gpt://{folder_id}/{model}"
        extra_headers = {"OpenAI-Project": folder_id}

    litellm_model = f"{cfg.litellm_prefix}{model}"
    api_base = getattr(settings, cfg.api_base_setting) if cfg.api_base_setting else None
    ssl_verify = getattr(settings, cfg.ssl_verify_setting) if cfg.ssl_verify_setting else True
    env_overrides = {
        env_name: getattr(settings, attr) for env_name, attr in cfg.settings_env_overrides.items()
    }

    return LiteLLMModel(
        litellm_model,
        api_key=api_key,
        api_base=api_base,
        ssl_verify=ssl_verify,
        env_overrides=env_overrides,
        api_key_env_var=cfg.api_key_env_var,
        extra_headers=extra_headers,
        response_format=response_format,
        sampling=sampling,
        timeout=timeout if timeout is not None else settings.llm_request_timeout_seconds,
        num_retries=num_retries if num_retries is not None else settings.llm_num_retries,
    )
