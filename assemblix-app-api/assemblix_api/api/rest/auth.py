"""
Auth REST endpoints: registration and login.
"""

from __future__ import annotations

import hashlib
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from assemblix_api.billing.rate_limit_backends import (
    InMemoryRateLimitBackend,
    RateLimitBackend,
    RedisRateLimitBackend,
)
from assemblix_api.core.client_ip import resolve_client_ip
from assemblix_api.core.redis_client import get_redis, is_redis_enabled
from assemblix_api.core.settings import get_settings
from assemblix_api.database.models.user import User
from assemblix_api.dependencies import (
    get_current_user,
    get_db_session,
    get_email_sender,
    get_oauth_service,
    get_password_reset_service,
    get_session_user,
    get_user_service,
)
from assemblix_api.dto.requests.auth import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    LoginRequest,
    OAuthTokenRequest,
    RegisterOrLoginRequest,
    RegisterRequest,
    ResetPasswordRequest,
    UpdateUserRequest,
)
from assemblix_api.dto.responses.auth import (
    AuthConfigResponse,
    RegisterOrLoginResponse,
    RegisterResponse,
    TokenResponse,
    UserPublic,
)
from assemblix_api.enums import OAuthProvider
from assemblix_api.external.email import EmailSender
from assemblix_api.services.oauth_service import OAuthService
from assemblix_api.services.password_reset_service import PasswordResetService, deliver
from assemblix_api.services.user_service import UserService

settings = get_settings()

router = APIRouter(prefix="/auth", tags=["auth"])

# Process-level singleton — created once so the in-memory sliding window
# is not reset between requests. Reset to None only in tests.
_rate_limit_backend: RateLimitBackend | None = None


async def _get_rate_limit_backend() -> RateLimitBackend:
    """Return the process-wide rate-limit backend, initialising it on first call."""
    global _rate_limit_backend
    if _rate_limit_backend is None:
        if is_redis_enabled():
            redis = await get_redis()
            _rate_limit_backend = RedisRateLimitBackend(redis)
        else:
            _rate_limit_backend = InMemoryRateLimitBackend()
    return _rate_limit_backend


def _client_ip(request: Request) -> str:
    """Derive the real client IP, honouring the X-Forwarded-For header.

    Takes the first (leftmost) entry from X-Forwarded-For when present; falls
    back to the TCP peer address.  This trusts the proxy's XFF header, which is
    acceptable because the app is expected to run behind a trusted reverse proxy
    — matching the behaviour of the prior core/login_rate_limit.py module.
    """
    return resolve_client_ip(
        request.headers.get("X-Forwarded-For"),
        request.client.host if request.client else None,
    )


async def _enforce_account_rate_limit(backend: RateLimitBackend, email: str) -> None:
    """Count one sign-in attempt against the account, whatever address it came from.

    The per-address limit alone does not stop a password being guessed from many
    addresses. Raises 429 when the account's window is exceeded.
    """
    limit = settings.login_rate_limit_per_account_5min
    if limit <= 0:
        return
    allowed = await backend.hit(
        key=f"auth:account:{email.strip().lower()}", limit=limit, window_seconds=300
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many attempts, try again later",
            headers={"Retry-After": "300"},
        )


async def _enforce_login_rate_limit(
    backend: RateLimitBackend,
    ip: str,
    limit: int,
    window_seconds: int = 300,
) -> None:
    """Check one auth attempt from *ip* against *backend*.

    Raises HTTPException 429 when the backend denies the hit (window exceeded).
    Default window is 300 s (5 minutes), matching the original 10/5 min policy.
    """
    allowed = await backend.hit(key=f"auth:{ip}", limit=limit, window_seconds=window_seconds)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many attempts, try again later",
            headers={"Retry-After": "300"},
        )


@router.post(
    "/register",
    response_model=RegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(
    payload: RegisterRequest,
    request: Request,
    user_service: UserService = Depends(get_user_service),
) -> RegisterResponse:
    """Register a new user and return an access token with default org/project IDs."""
    ip = _client_ip(request)
    backend = await _get_rate_limit_backend()
    await _enforce_login_rate_limit(backend, ip=ip, limit=settings.login_rate_limit_per_5min)
    user, token, organization_id, project_id = await user_service.register_and_login(
        email=str(payload.email),
        password=payload.password,
        full_name=payload.full_name,
        company_name=payload.company_name,
        is_test=payload.is_test,
        utm_source=payload.utm_source,
        utm_medium=payload.utm_medium,
        utm_campaign=payload.utm_campaign,
        utm_content=payload.utm_content,
        utm_term=payload.utm_term,
    )
    return RegisterResponse(
        access_token=token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
        organization_id=organization_id,
        project_id=project_id,
    )


@router.post(
    "/register-or-login",
    response_model=RegisterOrLoginResponse,
    status_code=status.HTTP_200_OK,
)
async def register_or_login(
    payload: RegisterOrLoginRequest,
    request: Request,
    user_service: UserService = Depends(get_user_service),
) -> RegisterOrLoginResponse:
    """Universal auth endpoint: register a new user or log in an existing one.

    Outcomes: registered, logged_in, account_exists, oauth_account.
    """
    ip = _client_ip(request)
    backend = await _get_rate_limit_backend()
    await _enforce_login_rate_limit(backend, ip=ip, limit=settings.login_rate_limit_per_5min)
    await _enforce_account_rate_limit(backend, str(payload.email))
    result = await user_service.register_or_login(data=payload)
    return RegisterOrLoginResponse(
        action=result.action,
        access_token=result.token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60 if result.token else None,
        organization_id=result.organization_id,
        project_id=result.project_id,
        provider=result.provider,
    )


@router.post(
    "/login",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
)
async def login(
    payload: LoginRequest,
    request: Request,
    user_service: UserService = Depends(get_user_service),
) -> TokenResponse:
    """Authenticate a user and return an access token."""
    ip = _client_ip(request)
    backend = await _get_rate_limit_backend()
    await _enforce_login_rate_limit(backend, ip=ip, limit=settings.login_rate_limit_per_5min)
    await _enforce_account_rate_limit(backend, str(payload.email))
    token = await user_service.login(email=str(payload.email), password=payload.password)
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
    )


@router.get(
    "/me",
    response_model=UserPublic,
    status_code=status.HTTP_200_OK,
)
async def get_current_user_info(
    current_user: Annotated[User, Depends(get_current_user)],
) -> UserPublic:
    """Return the authenticated user. Requires a Bearer token."""
    return UserPublic.model_validate(current_user)


@router.patch(
    "/me",
    response_model=UserPublic,
    status_code=status.HTTP_200_OK,
)
async def update_current_user(
    payload: UpdateUserRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    user_service: UserService = Depends(get_user_service),
) -> UserPublic:
    """
    Update the current user. Requires a Bearer token.

    Only the provided fields are updated (full_name, company_name, onboarding).
    """
    updated_user = await user_service.update_user(
        current_user,
        full_name=payload.full_name,
        company_name=payload.company_name,
        onboarding=payload.onboarding,
    )
    return UserPublic.model_validate(updated_user)


@router.post(
    "/change-password",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
)
async def change_password(
    payload: ChangePasswordRequest,
    current_user: Annotated[User, Depends(get_session_user)],
    user_service: UserService = Depends(get_user_service),
) -> TokenResponse:
    """
    Change the current user's password. Requires a session token, not an API key.

    The current password must be supplied. On success every access token issued
    earlier stops working and a fresh one is returned for the calling session.
    Attempts are limited per account.
    """
    backend = await _get_rate_limit_backend()
    allowed = await backend.hit(
        key=f"auth:change-password:{current_user.id}",
        limit=settings.password_change_rate_limit_per_5min,
        window_seconds=300,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many attempts, try again later",
            headers={"Retry-After": "300"},
        )
    token = await user_service.change_password(
        current_user,
        current_password=payload.current_password,
        new_password=payload.new_password,
    )
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
    )


def _require_mail(email_sender: EmailSender | None) -> EmailSender:
    """Password recovery exists only on servers with outgoing mail configured."""
    if email_sender is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Password recovery is not available on this server",
        )
    return email_sender


@router.get(
    "/config",
    response_model=AuthConfigResponse,
    status_code=status.HTTP_200_OK,
)
async def get_auth_config(
    email_sender: EmailSender | None = Depends(get_email_sender),
) -> AuthConfigResponse:
    """Public sign-in options: lets the login page hide what the server cannot do."""
    return AuthConfigResponse(password_reset_enabled=email_sender is not None)


@router.post("/forgot-password", status_code=status.HTTP_204_NO_CONTENT)
async def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db_session),
    email_sender: EmailSender | None = Depends(get_email_sender),
    password_reset_service: PasswordResetService = Depends(get_password_reset_service),
) -> Response:
    """
    Email a one-time password recovery link.

    Always answers 204, whether or not the address belongs to an account, so the
    endpoint cannot be used to find out who is registered. The mail is sent after
    the response. Requests are limited per IP (429) and per address (silently).
    """
    sender = _require_mail(email_sender)
    backend = await _get_rate_limit_backend()
    await _enforce_login_rate_limit(
        backend, ip=_client_ip(request), limit=settings.login_rate_limit_per_5min
    )

    email = str(payload.email)
    address_key = hashlib.sha256(email.lower().encode()).hexdigest()[:32]
    within_limit = await backend.hit(
        key=f"auth:forgot-password:{address_key}",
        limit=settings.password_reset_rate_limit_per_hour,
        window_seconds=3600,
    )
    if within_limit:
        message = await password_reset_service.request_reset(
            email=email, accept_language=request.headers.get("Accept-Language")
        )
        if message is not None:
            # Background tasks run before the session dependency commits: make the
            # link valid first, and do not hold a transaction while mail is sent.
            await session.commit()
            background_tasks.add_task(deliver, sender, message)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/reset-password", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    email_sender: EmailSender | None = Depends(get_email_sender),
    password_reset_service: PasswordResetService = Depends(get_password_reset_service),
) -> Response:
    """
    Set a new password with the token from a recovery link.

    The token works once and expires. On success every earlier session of the
    account stops working; the user signs in again with the new password.
    """
    _require_mail(email_sender)
    backend = await _get_rate_limit_backend()
    await _enforce_login_rate_limit(
        backend, ip=_client_ip(request), limit=settings.login_rate_limit_per_5min
    )
    await password_reset_service.reset_password(
        token=payload.token, new_password=payload.new_password
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/oauth/{provider}",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
)
async def oauth_authenticate(
    provider: OAuthProvider,
    payload: OAuthTokenRequest,
    oauth_service: OAuthService = Depends(get_oauth_service),
) -> TokenResponse:
    """
    Authenticate via an OAuth provider.

    The frontend sends the provider's ID token; the backend verifies it and
    creates or finds the matching user.

    Supported providers:
    - google: Google Sign-In
    """
    user, token = await oauth_service.authenticate(provider.value, payload.id_token)
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
    )
