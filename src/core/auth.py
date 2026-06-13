"""Clerk JWT verification — networkless after the first JWKS fetch.

Flow:
1. Fetch the instance JWKS once, cache it with a TTL (no per-request network).
2. Verify the RS256 signature against the cached key matched by ``kid``.
3. Validate ``exp`` / ``nbf`` (PyJWT) and ``azp`` against an allow-list of our
   known frontend origins — skipping ``azp`` opens a CSRF hole.
4. Never trust a claim before the signature verifies.

The verified ``sub`` (Clerk user id) is mapped to a local users row elsewhere
(see api/deps.py).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx
import jwt
from jwt.algorithms import RSAAlgorithm

from src.core.config import settings
from src.core.errors import UnauthorizedError
from src.core.logging import get_logger

logger = get_logger(__name__)


@dataclass
class VerifiedClaims:
    sub: str
    azp: str | None
    email: str | None
    raw: dict[str, Any]


class _JWKSCache:
    """Caches the JWKS key set, keyed by ``kid``, with a TTL refresh."""

    def __init__(self, jwks_url: str, ttl_seconds: int) -> None:
        self._jwks_url = jwks_url
        self._ttl = ttl_seconds
        self._keys: dict[str, Any] = {}
        self._fetched_at: float = 0.0

    async def _refresh(self) -> None:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(self._jwks_url)
            resp.raise_for_status()
            jwks = resp.json()
        self._keys = {
            key["kid"]: RSAAlgorithm.from_jwk(key) for key in jwks.get("keys", [])
        }
        self._fetched_at = time.monotonic()
        logger.info("jwks_refreshed", key_count=len(self._keys))

    async def get_key(self, kid: str) -> Any:
        expired = (time.monotonic() - self._fetched_at) > self._ttl
        if not self._keys or expired or kid not in self._keys:
            await self._refresh()
        key = self._keys.get(kid)
        if key is None:
            raise UnauthorizedError("Signing key not found for token.")
        return key


_jwks_cache: _JWKSCache | None = None


def _get_cache() -> _JWKSCache:
    global _jwks_cache
    if _jwks_cache is None:
        if not settings.clerk_jwks_url:
            raise UnauthorizedError("Auth is not configured (CLERK_JWKS_URL unset).")
        _jwks_cache = _JWKSCache(
            settings.clerk_jwks_url, settings.clerk_jwks_cache_ttl_seconds
        )
    return _jwks_cache


async def verify_token(token: str) -> VerifiedClaims:
    """Verify a Clerk JWT and return its claims, or raise UnauthorizedError."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Malformed token header.") from exc

    kid = header.get("kid")
    if not kid:
        raise UnauthorizedError("Token missing 'kid'.")

    key = await _get_cache().get_key(kid)

    try:
        # Signature + exp/nbf validated here. Clerk tokens carry no `aud`.
        claims: dict[str, Any] = jwt.decode(
            token,
            key=key,
            algorithms=["RS256"],
            options={"verify_aud": False, "require": ["exp", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Token expired.") from exc
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Invalid token.") from exc

    # azp (authorized party) allow-list — CSRF protection.
    azp = claims.get("azp")
    allowed = settings.clerk_authorized_parties
    if allowed and azp not in allowed:
        logger.warning("azp_rejected", azp=azp)
        raise UnauthorizedError("Unauthorized party (azp).")

    return VerifiedClaims(
        sub=claims["sub"],
        azp=azp,
        email=claims.get("email"),
        raw=claims,
    )
