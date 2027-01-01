"""Application settings."""

import os
from functools import lru_cache

from dotenv import load_dotenv
from pydantic import field_validator
from pydantic_settings import BaseSettings

load_dotenv()

_REDIS_SCHEMES = ("redis://", "rediss://", "unix://")


class Settings(BaseSettings):
    """Application configuration."""

    app_name: str = "Assemblix API"
    app_version: str = "0.1.0"
    debug: bool = False

    # PostgreSQL database settings
    database_url: str = os.getenv(
        "DATABASE_URL", "postgresql://agent-flux:agent-flux@localhost:5412/agent-flux"
    )

    # SQLAlchemy connection-pool tuning — override via env for worker-tier deploys.
    db_echo: bool = False  # Log SQL queries to stdout.
    db_pool_size: int = int(os.getenv("DB_POOL_SIZE", "10"))  # Persistent connections per process.
    db_max_overflow: int = int(os.getenv("DB_MAX_OVERFLOW", "20"))  # Extra burst connections.
    db_pool_timeout: int = int(
        os.getenv("DB_POOL_TIMEOUT", "30")
    )  # Seconds to wait for a free connection.
    # Disable asyncpg's prepared-statement cache. Required when the async engine
    # talks to a transaction-mode pooler (PgBouncer/Supavisor), which multiplexes
    # server connections and breaks prepared statements (DuplicatePreparedStatementError).
    # Keep False for the self-host default (direct Postgres, prepared statements on).
    db_disable_statement_cache: bool = (
        os.getenv("DB_DISABLE_STATEMENT_CACHE", "false").lower() == "true"
    )

    # Intentional bind on all interfaces for containerized / self-host deploys.
    host: str = "0.0.0.0"  # nosec B104
    port: int = 8000

    # CORS: comma-separated list of allowed origins.
    cors_allowed_origins: str = os.getenv(
        "CORS_ALLOWED_ORIGINS",
        "http://localhost:5173,http://localhost:3000",
    )
    # Public URL of the web app, used to build deep links in outbound messages
    # (e.g. failure notifications). Blank = first CORS origin.
    app_public_url: str = os.getenv("APP_PUBLIC_URL", "")

    @property
    def resolved_app_public_url(self) -> str:
        url = self.app_public_url.strip() or self.cors_allowed_origins.split(",")[0].strip()
        return url.rstrip("/")

    # Auth / JWT
    # Required secret — the app refuses to start without it (see validate_security_config).
    jwt_secret_key: str = os.getenv("JWT_SECRET_KEY", "")
    jwt_algorithm: str = os.getenv("JWT_ALGORITHM", "HS256")
    access_token_expire_minutes: int = int(
        os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "1440")  # 24 hours
    )

    # When false, no new accounts can be created (password or OAuth); existing
    # users keep logging in. Open by default so a fresh install can sign up.
    registration_enabled: bool = os.getenv("REGISTRATION_ENABLED", "true").lower() == "true"

    # Encryption
    encryption_key: str = os.getenv(
        "ENCRYPTION_KEY",
        "",  # Must be set in .env for security
    )

    # LLM Config
    openai_api_base_url: str = os.getenv("OPENAI_API_BASE_URL", "https://api.openai.com/v1")
    gemini_api_base_url: str = os.getenv(
        "GEMINI_API_BASE_URL", "https://gemini-proxy.skillslab.center"
    )
    yandex_ai_studio_api_base_url: str = os.getenv(
        "YANDEX_AI_STUDIO_API_BASE_URL", "https://ai.api.cloud.yandex.net/v1"
    )

    # Tools Config
    tavily_api_key: str = os.getenv(
        "TAVILY_API_KEY",
        "",  # Get free API key from https://tavily.com
    )

    # System API Keys (for the FREE plan and as a fallback for PRO/BUSINESS)
    system_openai_api_key: str = os.getenv("SYSTEM_OPENAI_API_KEY", "")
    system_gemini_api_key: str = os.getenv("SYSTEM_GEMINI_API_KEY", "")
    system_deepseek_api_key: str = os.getenv("SYSTEM_DEEPSEEK_API_KEY", "")
    # Yandex AI Studio needs an API key and a folder id (both, or neither).
    system_yandex_ai_studio_api_key: str = os.getenv("SYSTEM_YANDEX_AI_STUDIO_API_KEY", "")
    system_yandex_ai_studio_folder_id: str = os.getenv("SYSTEM_YANDEX_AI_STUDIO_FOLDER_ID", "")

    # Credit System Config (all prices in USD!)
    credit_value_usd: float = float(
        os.getenv("CREDIT_VALUE_USD", "0.0001")
    )  # Price of 1 credit in USD
    credit_margin_percent: int = int(os.getenv("CREDIT_MARGIN_PERCENT", "10"))  # LLM margin (%)
    request_fee_usd: float = float(
        os.getenv("REQUEST_FEE_USD", "0.0001")
    )  # Price per request in USD
    voice_platform_fee_usd_per_minute: float = float(
        os.getenv("VOICE_PLATFORM_FEE_USD_PER_MINUTE", "0.02")
    )  # Charged on every conversation minute, own keys included

    # OAuth Config
    google_oauth_client_id: str = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "")
    google_oauth_client_secret: str = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "")
    github_oauth_client_id: str = os.getenv("GITHUB_OAUTH_CLIENT_ID", "")
    github_oauth_client_secret: str = os.getenv("GITHUB_OAUTH_CLIENT_SECRET", "")

    # Billing / Payments
    # Paid billing is an Enterprise feature, off by default for self-host:
    # when false the /payments router is not mounted (see api/rest/__init__.py).
    billing_enabled: bool = os.getenv("BILLING_ENABLED", "false").lower() == "true"

    # Payment Provider Config
    payment_provider: str = os.getenv("PAYMENT_PROVIDER", "paddle")  # paddle

    # Paddle Billing (Merchant of Record)
    paddle_api_key: str = os.getenv("PADDLE_API_KEY", "")
    paddle_webhook_secret: str = os.getenv("PADDLE_WEBHOOK_SECRET", "")
    paddle_environment: str = os.getenv("PADDLE_ENVIRONMENT", "sandbox")
    paddle_price_pro: str = os.getenv("PADDLE_PRICE_PRO", "")
    paddle_price_business: str = os.getenv("PADDLE_PRICE_BUSINESS", "")
    # One-off credit packs. A pack is offered for sale only while its price id is set.
    paddle_price_pack_s: str = os.getenv("PADDLE_PRICE_PACK_S", "")
    paddle_price_pack_m: str = os.getenv("PADDLE_PRICE_PACK_M", "")
    paddle_price_pack_l: str = os.getenv("PADDLE_PRICE_PACK_L", "")

    # Host URL for webhooks
    host_url: str = os.getenv("HOST_URL", "http://localhost:8000")

    # Notifications
    # Custom base URL for the Telegram Bot API (e.g. a proxy / local server).
    # Empty falls back to the standard https://api.telegram.org.
    telegram_api_base_url: str = os.getenv("TELEGRAM_API_BASE_URL", "")

    # SSRF: allow the HTTP node to reach internal/private addresses. For self-host
    # setups where workflows call local services. Off by default.
    http_node_allow_internal: bool = (
        os.getenv("HTTP_NODE_ALLOW_INTERNAL", "false").lower() == "true"
    )

    # Task execution timeout (seconds). If a workflow with task=False does not finish
    # within this time, a 202 TaskExecutionResponse is returned and execution continues
    # in the background.
    task_timeout_seconds: int = int(os.getenv("TASK_TIMEOUT_SECONDS", "60"))

    # Phase 4: how long to wait for in-flight executions to finish on SIGTERM.
    graceful_shutdown_timeout_seconds: int = int(
        os.getenv("GRACEFUL_SHUTDOWN_TIMEOUT_SECONDS", "30")
    )

    # Horizontal scaling knobs (tunable per-deploy without rebuilding the image).
    # Max workflow jobs a single Arq worker process runs concurrently. Workflows are
    # I/O-bound (LLM/HTTP awaits), so a worker holds many cheaply; raise for more
    # per-process throughput, or add worker replicas. Keep <= DB pool unless the
    # executor uses short-lived per-node sessions (see queue/jobs.py).
    worker_max_jobs: int = int(os.getenv("WORKER_MAX_JOBS", "10"))
    # Number of uvicorn worker processes for the API tier (uvicorn --workers).
    web_concurrency: int = int(os.getenv("WEB_CONCURRENCY", "1"))
    # Whether the worker exposes its own Prometheus scrape port. Disable when running
    # multiple worker replicas on one host to avoid METRICS_PORT bind collisions.
    worker_metrics_enabled: bool = os.getenv("WORKER_METRICS_ENABLED", "true").lower() == "true"
    # Cross-worker concurrency caps (Redis-backed; require REDIS_URL). 0 = unlimited.
    # org cap: max concurrent agent (LLM) calls for one organization — stops one tenant
    # from starving the worker pool. provider cap: max concurrent calls to one LLM
    # provider (openai/gemini/...) — protects shared provider rate limits.
    org_max_concurrency: int = int(os.getenv("ORG_MAX_CONCURRENCY", "0"))
    provider_max_concurrency: int = int(os.getenv("PROVIDER_MAX_CONCURRENCY", "0"))
    # How long to wait for a free concurrency slot before proceeding anyway (backpressure,
    # never fails the workflow). Also bounds the slot TTL safety net.
    concurrency_acquire_timeout_seconds: float = float(
        os.getenv("CONCURRENCY_ACQUIRE_TIMEOUT_SECONDS", "30")
    )

    # Phase 4: Redis is optional. When unset, the app runs single-process with
    # in-memory rate-limit and debug streams (default self-host mode).
    redis_url: str | None = os.getenv("REDIS_URL") or None
    execution_queue_enabled: bool = os.getenv("EXECUTION_QUEUE_ENABLED", "false").lower() == "true"
    debug_events_use_redis: bool = os.getenv("DEBUG_EVENTS_USE_REDIS", "false").lower() == "true"
    # Streaming: how long an execution's replayable event buffer is retained after it
    # completes, and the max events kept per execution (ring / Redis Stream MAXLEN).
    stream_buffer_ttl_seconds: int = int(os.getenv("STREAM_BUFFER_TTL_SECONDS", "600"))
    stream_buffer_max_events: int = int(os.getenv("STREAM_BUFFER_MAX_EVENTS", "2000"))
    execution_checkpointing_enabled: bool = (
        os.getenv("EXECUTION_CHECKPOINTING_ENABLED", "false").lower() == "true"
    )
    login_rate_limit_per_5min: int = int(os.getenv("LOGIN_RATE_LIMIT_PER_5MIN", "10"))
    # Same window, counted per account (email) whatever address the attempts come
    # from — stops a password being guessed from many addresses. 0 = off.
    login_rate_limit_per_account_5min: int = int(
        os.getenv("LOGIN_RATE_LIMIT_PER_ACCOUNT_5MIN", "10")
    )
    # Password-change attempts allowed per account in 5 minutes (right or wrong).
    password_change_rate_limit_per_5min: int = int(
        os.getenv("PASSWORD_CHANGE_RATE_LIMIT_PER_5MIN", "5")
    )

    # Outgoing email. Optional: with no provider set, features that need mail
    # (password recovery) are switched off. Providers: "unisender_go" or "smtp".
    email_provider: str = os.getenv("EMAIL_PROVIDER", "")
    email_from: str = os.getenv("EMAIL_FROM", "")
    email_from_name: str = os.getenv("EMAIL_FROM_NAME", "Assemblix")
    # Unisender Go (transactional) — a separate product from classic Unisender,
    # with its own account and API key.
    unisender_go_api_key: str = os.getenv("UNISENDER_GO_API_KEY", "")
    unisender_go_api_url: str = os.getenv(
        "UNISENDER_GO_API_URL", "https://goapi.unisender.ru/ru/transactional/api/v1"
    )
    # Both must first be enabled for the account by Unisender support; until then
    # the API refuses them, so they are off by default.
    unisender_go_skip_unsubscribe: bool = (
        os.getenv("UNISENDER_GO_SKIP_UNSUBSCRIBE", "false").lower() == "true"
    )
    unisender_go_disable_tracking: bool = (
        os.getenv("UNISENDER_GO_DISABLE_TRACKING", "false").lower() == "true"
    )
    smtp_host: str = os.getenv("SMTP_HOST", "")
    smtp_port: int = int(os.getenv("SMTP_PORT", "465"))
    smtp_username: str = os.getenv("SMTP_USERNAME", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    smtp_security: str = os.getenv("SMTP_SECURITY", "ssl")  # ssl | starttls | none

    # Password recovery by email.
    password_reset_token_ttl_minutes: int = int(os.getenv("PASSWORD_RESET_TOKEN_TTL_MINUTES", "30"))
    # Recovery emails per address per hour; further requests get the same answer
    # but send nothing.
    password_reset_rate_limit_per_hour: int = int(
        os.getenv("PASSWORD_RESET_RATE_LIMIT_PER_HOUR", "3")
    )

    # Global wall-clock limit for a single workflow run (seconds). Guards against
    # never-ending workflows (agent loops, slow external calls).
    workflow_execution_timeout_seconds: int = int(
        os.getenv("WORKFLOW_EXECUTION_TIMEOUT_SECONDS", "1800")  # 30 minutes
    )

    # CEL: timeout for evaluating a single expression (seconds) — CPU-DoS protection.
    cel_evaluation_timeout_seconds: float = float(os.getenv("CEL_EVALUATION_TIMEOUT_SECONDS", "5"))

    # Execution reliability (Phase 3): retries / timeouts for LLM and HTTP calls.
    # These are node-level defaults; every node may override them in its own config.
    # Timeout for a single LLM call (seconds) — forwarded to litellm `timeout`.
    llm_request_timeout_seconds: float = float(os.getenv("LLM_REQUEST_TIMEOUT_SECONDS", "60"))
    # How many times litellm retries a transient error of one LLM call (litellm `num_retries`).
    llm_num_retries: int = int(os.getenv("LLM_NUM_RETRIES", "2"))
    # Ceiling for the whole agent loop of a single agent node (seconds, wall-clock).
    # Must be <= workflow_execution_timeout_seconds.
    agent_run_timeout_seconds: float = float(os.getenv("AGENT_RUN_TIMEOUT_SECONDS", "300"))
    # How many times to retry transient HTTP-node failures (via tenacity).
    http_node_num_retries: int = int(os.getenv("HTTP_NODE_NUM_RETRIES", "2"))

    # Limits for uploading documents to the knowledge base.
    kb_max_upload_bytes: int = int(
        os.getenv("KB_MAX_UPLOAD_BYTES", str(25 * 1024 * 1024))  # 25 MB
    )
    kb_max_pdf_pages: int = int(os.getenv("KB_MAX_PDF_PAGES", "500"))
    kb_pdf_parse_timeout_seconds: float = float(os.getenv("KB_PDF_PARSE_TIMEOUT_SECONDS", "30"))

    # Max size of an inbound audio blob transcribed by the /execute/audio endpoints.
    # Kept under the provider transcription ceiling (OpenAI Whisper caps at 25 MB).
    voice_max_upload_bytes: int = int(
        os.getenv("VOICE_MAX_UPLOAD_BYTES", str(20 * 1024 * 1024))  # 20 MB
    )

    # ElevenLabs (voice output). Optional platform key for the hosted build; when
    # unset, only user-supplied credentials work (self-host default).
    system_elevenlabs_api_key: str = os.getenv("SYSTEM_ELEVENLABS_API_KEY", "")
    # ElevenLabs API base URL. Override to route through a proxy/gateway.
    elevenlabs_api_base_url: str = os.getenv(
        "ELEVENLABS_API_BASE_URL", "https://api.elevenlabs.io/v1"
    )
    # TypeSafe (Jev node) API base URL. Override to route through a proxy/gateway.
    typesafe_api_base_url: str = os.getenv("TYPESAFE_API_BASE_URL", "https://api.typesafe.ai")
    # Hard ceiling on characters sent to TTS per END node (bounds payload + cost).
    voice_output_max_chars: int = int(os.getenv("VOICE_OUTPUT_MAX_CHARS", "2000"))

    # Streaming voice (phase 2b). Transient audio ring / Redis audio-stream MAXLEN — bounds
    # memory so heavy PCM never starves the replayable text/control history.
    stream_audio_buffer_max_chunks: int = int(os.getenv("STREAM_AUDIO_BUFFER_MAX_CHUNKS", "50"))
    # ElevenLabs realtime WebSocket base URL (stream-input). Override for a proxy/gateway.
    elevenlabs_ws_base_url: str = os.getenv("ELEVENLABS_WS_BASE_URL", "wss://api.elevenlabs.io/v1")
    # PCM wire format for realtime audio (avatar-native; the debug player decodes via Web Audio).
    voice_session_max_seconds: float = float(os.getenv("VOICE_SESSION_MAX_SECONDS", "600"))
    # Realtime (speech-to-speech) endpoints for Voice Agents, kept separate from the
    # chat/transcription base URLs above. A REST gateway is not automatically a
    # WebSocket gateway: an LLM proxy that serves /v1/chat/completions answers the
    # realtime path with 404. Leave empty to reach the provider directly, and only
    # set these once a gateway is known to proxy the WebSocket route.
    #   OpenAI   → wss://<base>/realtime
    #   Gemini   → wss://<base>/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent
    openai_realtime_base_url: str = os.getenv("OPENAI_REALTIME_BASE_URL", "")
    gemini_live_base_url: str = os.getenv("GEMINI_LIVE_BASE_URL", "")
    voice_realtime_output_format: str = os.getenv("VOICE_REALTIME_OUTPUT_FORMAT", "pcm_16000")
    # ElevenLabs chunk_length_schedule — server-side batching to natural boundaries.
    voice_realtime_chunk_schedule: list[int] = [50, 120, 200, 300]

    # anam.ai (avatar output). BYO-key only this phase — no platform key. Override
    # the base URL to route through a proxy/gateway.
    anam_api_base_url: str = os.getenv("ANAM_API_BASE_URL", "https://api.anam.ai")

    # bitHuman (avatar output, cloud mode). BYO-key only, like anam.
    bithuman_api_base_url: str = os.getenv("BITHUMAN_API_BASE_URL", "https://api.bithuman.ai")
    bithuman_runtime_url: str = os.getenv(
        "BITHUMAN_RUNTIME_URL", "https://auth.api.bithuman.ai/v1/runtime-tokens/request"
    )

    # LiveAvatar (HeyGen, LITE mode). BYO-key only. Sandbox sessions are free (~1 min,
    # one stock avatar) — for development only.
    liveavatar_api_base_url: str = os.getenv(
        "LIVEAVATAR_API_BASE_URL", "https://api.liveavatar.com"
    )
    liveavatar_sandbox: bool = os.getenv("LIVEAVATAR_SANDBOX", "false").lower() == "true"

    # LiveKit: the media plane for voice-agent avatar calls. All four must be set.
    # LIVEKIT_URL is what the API itself dials (may be an in-network http:// URL);
    # LIVEKIT_PUBLIC_URL is handed to browsers and to avatar vendors.
    livekit_url: str = os.getenv("LIVEKIT_URL", "")
    livekit_public_url: str = os.getenv("LIVEKIT_PUBLIC_URL", "")
    livekit_api_key: str = os.getenv("LIVEKIT_API_KEY", "")
    livekit_api_secret: str = os.getenv("LIVEKIT_API_SECRET", "")
    avatar_join_timeout_seconds: float = float(os.getenv("AVATAR_JOIN_TIMEOUT_SECONDS", "45"))

    @property
    def livekit_enabled(self) -> bool:
        return all(
            (
                self.livekit_url,
                self.livekit_public_url,
                self.livekit_api_key,
                self.livekit_api_secret,
            )
        )

    # Yandex SpeechKit (voice input + output). Needs two secrets: an API key and a
    # folder id. Both are optional platform values for the hosted build; when unset,
    # only user-supplied credentials work (self-host default).
    system_yandex_speechkit_api_key: str = os.getenv("SYSTEM_YANDEX_SPEECHKIT_API_KEY", "")
    system_yandex_speechkit_folder_id: str = os.getenv("SYSTEM_YANDEX_SPEECHKIT_FOLDER_ID", "")
    # SpeechKit REST base URLs. Override to route through a proxy/gateway.
    yandex_tts_api_base_url: str = os.getenv(
        "YANDEX_TTS_API_BASE_URL", "https://tts.api.cloud.yandex.net/speech/v1"
    )
    yandex_stt_api_base_url: str = os.getenv(
        "YANDEX_STT_API_BASE_URL", "https://stt.api.cloud.yandex.net/speech/v1"
    )
    # SpeechKit v3 realtime synthesis is gRPC ("host:port"), not REST. Override for a
    # proxy/gateway.
    yandex_tts_v3_grpc_endpoint: str = os.getenv(
        "YANDEX_TTS_V3_GRPC_ENDPOINT", "tts.api.cloud.yandex.net:443"
    )
    yandex_stt_v3_grpc_endpoint: str = os.getenv(
        "YANDEX_STT_V3_GRPC_ENDPOINT", "stt.api.cloud.yandex.net:443"
    )
    # Silero VAD + Smart Turn ONNX files; `make turn-models` fills the default.
    turn_models_dir: str = os.getenv("TURN_MODELS_DIR", "models/turn")

    @field_validator("voice_realtime_chunk_schedule", mode="before")
    @classmethod
    def _parse_chunk_schedule(cls, v: object) -> object:
        """Accept a CSV env override (e.g. "50,120,200") for the chunk schedule."""
        if isinstance(v, str):
            return [int(x) for x in v.split(",") if x.strip()]
        return v

    # Phase 5: Observability / Prometheus metrics.
    # When true, the /metrics endpoint and worker scrape port are enabled.
    metrics_enabled: bool = os.getenv("METRICS_ENABLED", "true").lower() == "true"
    # Port the worker process exposes for Prometheus scraping (standalone HTTP server).
    metrics_port: int = int(os.getenv("METRICS_PORT", "9000"))

    @field_validator("redis_url", mode="after")
    @classmethod
    def _normalise_redis_url(cls, value: str | None) -> str | None:
        """Treat any non-Redis-scheme value as unset (single-process default).

        Docker Compose's env_file parser keeps inline ``# ...`` comments as part
        of the value, so a blank-but-commented ``REDIS_URL=`` line arrives as a
        comment string. Guard against that (and stray whitespace) so the app
        doesn't try to open a bogus connection.
        """
        raw = (value or "").strip()
        return raw if raw.startswith(_REDIS_SCHEMES) else None

    class Config:
        # Single source of truth is the repo-root `.env` (one dir up from the
        # api package, where `make dev` / scripts run). A local `.env` in the
        # api dir, if present, takes precedence as an override.
        env_file = ("../.env", ".env")
        case_sensitive = False
        extra = "allow"


@lru_cache
def get_settings() -> Settings:
    return Settings()


def validate_security_config(settings: Settings) -> None:
    """Fail-fast validation of critical secrets, called on application startup.

    Raises RuntimeError if:
    - JWT_SECRET_KEY is empty or shorter than 32 chars (token forgery risk);
    - ENCRYPTION_KEY is empty or not a valid Fernet key (otherwise credentials
      could be stored in plaintext / fail to decrypt).
    """
    if not settings.jwt_secret_key or len(settings.jwt_secret_key) < 32:
        raise RuntimeError(
            "JWT_SECRET_KEY is missing or too short (min 32 chars). "
            'Generate one: python -c "import secrets; print(secrets.token_urlsafe(48))"'
        )

    if not settings.encryption_key:
        raise RuntimeError(
            "ENCRYPTION_KEY is required. Generate one: python generate_encryption_key.py"
        )

    try:
        from cryptography.fernet import Fernet

        Fernet(settings.encryption_key.encode())
    except Exception as exc:
        raise RuntimeError(
            "ENCRYPTION_KEY is not a valid Fernet key. "
            "Generate one: python generate_encryption_key.py"
        ) from exc
