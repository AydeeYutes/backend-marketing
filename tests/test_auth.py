"""Clerk JWT verification: valid / expired / wrong-azp / bad-signature paths.

Uses a locally generated RSA keypair and monkeypatches the JWKS cache so the
verification logic runs fully offline (no Clerk network call).
"""

from __future__ import annotations

import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

import src.core.auth as auth_mod
from src.core.errors import UnauthorizedError

KID = "test-key-1"


def _make_keypair() -> tuple[Any, Any]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private_key, private_key.public_key()


PRIVATE_KEY, PUBLIC_KEY = _make_keypair()
OTHER_PRIVATE_KEY, _ = _make_keypair()


class _FakeCache:
    async def get_key(self, kid: str) -> Any:
        return PUBLIC_KEY


@pytest.fixture(autouse=True)
def _patch_cache_and_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth_mod, "_get_cache", lambda: _FakeCache())
    monkeypatch.setattr(
        auth_mod.settings, "clerk_authorized_parties", ["http://localhost:3000"]
    )


def _encode(payload: dict[str, Any], key: Any = PRIVATE_KEY) -> str:
    return jwt.encode(payload, key, algorithm="RS256", headers={"kid": KID})


def _base_payload(**overrides: Any) -> dict[str, Any]:
    payload = {
        "sub": "user_abc123",
        "azp": "http://localhost:3000",
        "exp": int(time.time()) + 300,
        "email": "dev@example.com",
    }
    payload.update(overrides)
    return payload


async def test_valid_token() -> None:
    claims = await auth_mod.verify_token(_encode(_base_payload()))
    assert claims.sub == "user_abc123"
    assert claims.azp == "http://localhost:3000"


async def test_expired_token_rejected() -> None:
    token = _encode(_base_payload(exp=int(time.time()) - 10))
    with pytest.raises(UnauthorizedError):
        await auth_mod.verify_token(token)


async def test_wrong_azp_rejected() -> None:
    token = _encode(_base_payload(azp="https://evil.example.com"))
    with pytest.raises(UnauthorizedError):
        await auth_mod.verify_token(token)


async def test_bad_signature_rejected() -> None:
    # Signed with a different private key than the cached public key.
    token = _encode(_base_payload(), key=OTHER_PRIVATE_KEY)
    with pytest.raises(UnauthorizedError):
        await auth_mod.verify_token(token)


async def test_missing_sub_rejected() -> None:
    payload = _base_payload()
    del payload["sub"]
    with pytest.raises(UnauthorizedError):
        await auth_mod.verify_token(_encode(payload))
