"""Qdrant client wrapper — STUB for Phase 1.

Per the stack notes, Qdrant is included in docker-compose and we expose a thin
client wrapper, but no embedding/search logic is built until Phase 3. The client
is created lazily so the API never hard-depends on Qdrant being up in Phase 1.
"""

from __future__ import annotations

from qdrant_client import QdrantClient

from src.core.config import settings

_client: QdrantClient | None = None

PRODUCT_COLLECTION = "product_image_embeddings"


def get_qdrant() -> QdrantClient:
    global _client
    if _client is None:
        _client = QdrantClient(url=settings.qdrant_url)
    return _client


def upsert_embedding(product_id: str, vector: list[float]) -> None:
    raise NotImplementedError("Vector upsert lands in Phase 3.")


def search_similar(vector: list[float], limit: int = 20) -> list[str]:
    raise NotImplementedError("Vector search lands in Phase 3.")
