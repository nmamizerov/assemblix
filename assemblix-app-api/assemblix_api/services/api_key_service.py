"""API Key Service."""

from __future__ import annotations

import secrets
from uuid import UUID

import structlog
from fastapi import HTTPException, status
from pwdlib import PasswordHash

from assemblix_api.core.api_key_access import (
    KEY_SIGN_IN_REQUIRED_DETAIL,
    KEY_TYPE_FORBIDDEN_DETAIL,
)
from assemblix_api.database.models.api_key import APIKey
from assemblix_api.database.models.user import User
from assemblix_api.database.repositories.api_key_repository import APIKeyRepository
from assemblix_api.database.repositories.organization_repository import (
    OrganizationRepository,
)
from assemblix_api.database.repositories.project_repository import ProjectRepository
from assemblix_api.database.repositories.user_repository import UserRepository
from assemblix_api.enums import APIKeyType

logger = structlog.get_logger(__name__)

_password_hash = PasswordHash.recommended()


class APIKeyService:
    def __init__(
        self,
        api_key_repository: APIKeyRepository,
        user_repository: UserRepository,
        project_repository: ProjectRepository,
        organization_repository: OrganizationRepository,
        *,
        allowed_key_types: frozenset[APIKeyType] | None = None,
        unscoped_allowed: bool = False,
    ):
        """
        The two keyword arguments are the current request's key policy (from
        ``core.api_key_access``); a valid key that does not meet it is refused with
        403 when it is verified.

        ``allowed_key_types`` — the key types the endpoint accepts; an empty set means
        it accepts no API key. ``None`` means the service is used outside a request
        (scripts, tests), so no type check is made; the DI factory always passes a set.

        ``unscoped_allowed`` — whether the endpoint lets a key be resolved to a user
        with no project scope (``verify_api_key``); only routes listed for it do.
        Ignored, like the type check, when ``allowed_key_types`` is ``None``.
        """
        self._api_keys = api_key_repository
        self._users = user_repository
        self._projects = project_repository
        self._organizations = organization_repository
        self._allowed_key_types = allowed_key_types
        self._unscoped_allowed = unscoped_allowed

    @staticmethod
    def generate_api_key() -> str:
        """Generate a random API key in the format sk_<32 hex chars>."""
        random_bytes = secrets.token_bytes(16)
        hex_string = random_bytes.hex()
        return f"sk_{hex_string}"

    @staticmethod
    def get_key_prefix(api_key: str) -> str:
        """Extract a display prefix ("sk_xxxxx...", first 11 chars) from an API key."""
        if len(api_key) < 11:
            return api_key
        return api_key[:11] + "..."

    async def create_api_key(
        self,
        project_id: UUID,
        name: str,
        key_type: APIKeyType,
    ) -> tuple[APIKey, str]:
        """
        Create a new API key of the given type for a project.

        Returns (APIKey, plain_key); the plain-text key is exposed only here, once.
        """
        plain_key = self.generate_api_key()
        key_hash = _password_hash.hash(plain_key)
        prefix = self.get_key_prefix(plain_key)

        api_key = await self._api_keys.create(
            project_id=project_id,
            name=name,
            key_hash=key_hash,
            prefix=prefix,
            key_type=key_type.value,
        )

        return api_key, plain_key

    async def resolve_context(self, plain_key: str) -> tuple[User, APIKey] | None:
        """Resolve a plain key to ``(owner_user, api_key)``.

        Resolves key -> project -> organization -> owner. Increments usage as a
        side effect. Returns ``None`` if the key is invalid/inactive or any link
        in the chain is missing. The caller is expected to keep the request inside
        ``api_key.project_id`` (see ``AuthContext``).
        """
        api_key = await self.get_api_key_object(plain_key)
        if not api_key:
            return None
        return await self._owner_context(api_key)

    async def verify_api_key(self, plain_key: str) -> User | None:
        """Validate an API key and resolve it to its organization's owner.

        The result carries no project scope, so this is refused (403) on every
        route that is not listed in ``UNSCOPED_KEY_ROUTES``.
        """
        api_key = await self._verified_key(plain_key, as_user=True)
        if not api_key:
            return None
        ctx = await self._owner_context(api_key)
        return ctx[0] if ctx else None

    async def get_api_key_object(self, plain_key: str) -> APIKey | None:
        """Resolve a plain API key to its APIKey object if valid and active.

        Raises 403 when the key is valid but may not call the current endpoint
        (see ``core.api_key_access``).
        """
        return await self._verified_key(plain_key, as_user=False)

    async def _owner_context(self, api_key: APIKey) -> tuple[User, APIKey] | None:
        """Count the use of a verified key and load the owner of its organization."""
        await self._api_keys.increment_usage(api_key.id)

        project = await self._projects.get_by_id(api_key.project_id)
        if not project:
            return None

        organization = await self._organizations.get_by_id(project.organization_id)
        if not organization:
            return None

        user = await self._users.get_by_id(organization.owner_id)
        if not user:
            return None

        return user, api_key

    async def _verified_key(self, plain_key: str, *, as_user: bool) -> APIKey | None:
        """Look the key up, verify its hash, then apply the request's key policy."""
        if not plain_key.startswith("sk_") or len(plain_key) != 35:
            return None

        prefix = self.get_key_prefix(plain_key)

        api_key = await self._api_keys.get_by_prefix(prefix)
        if not api_key or not api_key.is_active:
            return None

        try:
            is_valid = _password_hash.verify(plain_key, api_key.key_hash)
        except Exception:
            return None

        if not is_valid:
            return None

        self._ensure_key_allowed(api_key, as_user=as_user)
        return api_key

    def _ensure_key_allowed(self, api_key: APIKey, *, as_user: bool) -> None:
        """Refuse a verified key that the current endpoint does not accept.

        ``as_user`` — the key is about to be resolved to a user with no project scope.
        """
        if self._allowed_key_types is None:
            return

        if not self._allowed_key_types or (as_user and not self._unscoped_allowed):
            logger.warning(
                "api_key.sign_in_required",
                api_key_id=str(api_key.id),
                key_type=api_key.key_type,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=KEY_SIGN_IN_REQUIRED_DETAIL,
            )

        try:
            key_type: APIKeyType | None = APIKeyType(api_key.key_type)
        except ValueError:
            # An unrecognised stored value grants nothing.
            key_type = None

        if key_type in self._allowed_key_types:
            return

        logger.warning(
            "api_key.type_not_allowed",
            api_key_id=str(api_key.id),
            key_type=api_key.key_type,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=KEY_TYPE_FORBIDDEN_DETAIL,
        )

    async def list_project_keys(
        self,
        project_id: UUID,
        *,
        include_inactive: bool = False,
    ) -> list[APIKey]:
        keys = await self._api_keys.get_by_project_id(
            project_id,
            include_inactive=include_inactive,
        )
        return list(keys)

    async def delete_api_key(self, key_id: UUID, project_id: UUID) -> None:
        api_key = await self._api_keys.get_by_id(key_id)

        if not api_key:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="API ключ не найден",
            )

        if api_key.project_id != project_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Недостаточно прав для удаления этого ключа",
            )

        await self._api_keys.delete(key_id)

    async def get_key_details(self, key_id: UUID, project_id: UUID) -> APIKey:
        api_key = await self._api_keys.get_by_id(key_id)

        if not api_key:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="API ключ не найден",
            )

        if api_key.project_id != project_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Недостаточно прав для просмотра этого ключа",
            )

        return api_key
