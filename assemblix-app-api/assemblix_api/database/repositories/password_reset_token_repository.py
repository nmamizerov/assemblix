"""Password reset token repository."""

from uuid import UUID

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from assemblix_api.database.models.password_reset_token import PasswordResetToken

from .base_repository import BaseRepository


class PasswordResetTokenRepository(BaseRepository[PasswordResetToken]):
    def __init__(self, session: AsyncSession):
        super().__init__(PasswordResetToken, session)

    async def consume(self, token_hash: str) -> PasswordResetToken | None:
        """Delete the token and return it; ``None`` if it is not there (any more)."""
        stmt = (
            delete(PasswordResetToken)
            .where(PasswordResetToken.token_hash == token_hash)
            .returning(PasswordResetToken)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def delete_for_user(self, user_id: UUID) -> None:
        """Remove every outstanding token of the user."""
        await self._session.execute(
            delete(PasswordResetToken).where(PasswordResetToken.user_id == user_id)
        )
