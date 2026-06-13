"""CLIP embedding tasks. TODO(phase3): not implemented in Phase 1."""

from __future__ import annotations

from src.workers.celery_app import celery_app


@celery_app.task(name="src.workers.embedding_tasks.embed_product_image")
def embed_product_image(product_id: str) -> None:
    raise NotImplementedError("Embeddings land in Phase 3.")
