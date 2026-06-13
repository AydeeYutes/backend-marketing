"""Integration test for GET /api/v1/discovery/feed against a real database.

Skips automatically if no Postgres is reachable (so unit runs stay green
locally); in CI an ephemeral Postgres/TimescaleDB makes it run for real.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.api.deps import get_current_user, get_db
from src.core.config import settings
from src.core.db import Base
from src.main import app
from src.models.product import Product
from src.models.user import User


async def _db_reachable() -> bool:
    try:
        engine = create_async_engine(settings.database_url)
        async with engine.connect():
            pass
        await engine.dispose()
        return True
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture
async def seeded_session() -> AsyncIterator[AsyncSession]:
    if not await _db_reachable():
        pytest.skip("No Postgres reachable for integration test.")

    engine = create_async_engine(settings.database_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        session.add(
            Product(
                canonical_title="High-momentum gadget",
                category="electronics",
                niche="electronics",
                current_trend_score=87.5,
            )
        )
        session.add(
            Product(
                canonical_title="Low-momentum gadget",
                category="electronics",
                niche="electronics",
                current_trend_score=3.0,
            )
        )
        await session.commit()
        yield session

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


async def test_feed_returns_ranked_products(seeded_session: AsyncSession) -> None:
    fake_user = User(
        id=uuid.uuid4(), clerk_user_id="user_test", email="t@example.com"
    )

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield seeded_session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = lambda: fake_user

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/v1/discovery/feed")
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] >= 2
    assert "pageSize" in body  # camelCase contract
    # Ranked by trend score descending.
    scores = [item["trendScore"] for item in body["items"]]
    assert scores == sorted(scores, reverse=True)
