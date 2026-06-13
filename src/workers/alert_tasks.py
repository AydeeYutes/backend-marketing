"""Watchlist alert / notification tasks. TODO(phase2): not implemented in Phase 1."""

from __future__ import annotations

from src.workers.celery_app import celery_app


@celery_app.task(name="src.workers.alert_tasks.dispatch_watchlist_alerts")
def dispatch_watchlist_alerts() -> None:
    raise NotImplementedError("Watchlist alerts land in Phase 2.")
