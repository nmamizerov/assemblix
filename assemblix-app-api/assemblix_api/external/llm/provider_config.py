# /external/llm/provider_config.py
"""Transport quirks of LLM providers (for the in-process litellm adapter).

These differences used to live in `LiteLLMConfig` inside each provider bootstrap.
Here they are collected declaratively: the litellm model prefix, the name of the
setting with `api_base`, the TLS verification flag, env-overrides and the env
variable for api_key.

Model parameters (temperature/visibility, etc.) do NOT live here — they are in
`models/<provider>.json` and are used for the UI schema and building ModelSettings.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ProviderConfig:
    """Static transport facts of a single provider."""

    litellm_prefix: str = ""
    # Name of the Settings attribute that provides api_base (None → litellm default).
    api_base_setting: str | None = None
    # Name of the bool setting for TLS verification (None → verify, True).
    ssl_verify_setting: str | None = None
    # Static env-overrides applied before the call: {ENV_VAR: settings_attr}.
    settings_env_overrides: dict[str, str] = field(default_factory=dict)
    # If set — api_key is duplicated into this env variable (for providers that
    # authenticate via env, not via the api_key kwarg).
    api_key_env_var: str | None = None
    # Yandex AI Studio: the credential is "<folderId>:<apiKey>"; the folder goes into
    # the model URI (gpt://<folderId>/<model>) and the OpenAI-Project header.
    folder_scoped: bool = False


PROVIDER_CONFIGS: dict[str, ProviderConfig] = {
    "openai": ProviderConfig(
        litellm_prefix="openai/",
        api_base_setting="openai_api_base_url",
    ),
    "anthropic": ProviderConfig(),
    "deepseek": ProviderConfig(litellm_prefix="deepseek/"),
    "gemini": ProviderConfig(
        litellm_prefix="gemini/",
        api_base_setting="gemini_api_base_url",
    ),
    "yandex_ai_studio": ProviderConfig(
        litellm_prefix="openai/",
        api_base_setting="yandex_ai_studio_api_base_url",
        folder_scoped=True,
    ),
}


def get_provider_config(provider: str) -> ProviderConfig:
    """Provider config; an unknown provider → the default one (no prefix)."""
    return PROVIDER_CONFIGS.get(provider, ProviderConfig())


def resolve_api_base(provider: str) -> str | None:
    """The configured transport base URL for ``provider``, or None for the default.

    One place, so every route to a provider — chat, transcription, a realtime
    conversation — goes through the same proxy. An empty setting means "unset";
    without that check a blank env var would be passed on as a base URL of "".
    """
    cfg = get_provider_config(provider)
    if not cfg.api_base_setting:
        return None
    from assemblix_api.core.settings import get_settings

    return getattr(get_settings(), cfg.api_base_setting, None) or None


def reject_env_reference(api_key: str) -> str:
    """Return ``api_key`` unchanged, refusing litellm's ``os.environ/NAME`` / ``oidc/`` syntax.

    litellm replaces a key of that form with the value of the server's environment
    variable NAME and sends it as the bearer token. A key comes from a stored user
    credential, so without this check a user could make the server send its own
    secrets (JWT secret, encryption key, database URL) to the provider address.
    """
    if is_secret_reference(api_key):
        raise ValueError("API key must be a literal value, not an environment reference")
    return api_key


def is_secret_reference(value: object) -> bool:
    """True for a string litellm would resolve from the server side: ``os.environ/NAME``
    (environment variable) or ``oidc/...`` (a workload identity token)."""
    return isinstance(value, str) and value.strip().lower().startswith(("os.environ", "oidc/"))
