"""Shared API dependencies: auth + DB session.

``get_current_user`` verifies the Clerk JWT (signature first), then upserts a
local users row keyed by the verified ``clerk_user_id`` (the ``sub`` claim). The
verified user is what handlers depend on — never a raw token claim.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth import verify_token
from src.core.db import get_db
from src.core.errors import UnauthorizedError
from src.models.user import User

DbSession = Annotated[AsyncSession, Depends(get_db)]


def _extract_bearer(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise UnauthorizedError("Missing or malformed Authorization header.")
    return authorization[7:].strip()


async def get_current_user(
    db: DbSession,
    authorization: Annotated[str | None, Header()] = None,
) -> User:
    token = _extract_bearer(authorization)
    claims = await verify_token(token)

    result = await db.execute(
        select(User).where(User.clerk_user_id == claims.sub)
    )
    user = result.scalar_one_or_none()

    if user is None:
        # First time we've seen this verified Clerk user — provision locally.
        user = User(
            clerk_user_id=claims.sub,
            email=claims.email or f"{claims.sub}@unknown.clerk",
        )
        db.add(user)
        await db.flush()

    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
