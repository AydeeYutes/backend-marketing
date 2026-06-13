"""Celery application + RedBeat schedule.

Why RedBeat (not the default file-based beat): the schedule lives in Redis with a
distributed lock, so we can run a redundant beat without double-firing, and there
is no single on-disk schedule file to lose. Combined with Flower this gives the
robustness + monitoring the stack is built around.

Workers are SYNCHRONOUS (sync SQLAlchemy engine) — never asyncio in a task.
"""

from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from src.core.config import settings
from src.core.logging import configure_logging

configure_logging()

celery_app = Celery(
    "ecommerce_intel",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=[
        "src.workers.crawl_tasks",
        "src.workers.score_tasks",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    # --- Robustness ---
    task_acks_late=True,                  # redeliver if a worker dies mid-task
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,         # fair dispatch for long crawl tasks
    task_track_started=True,              # visible "STARTED" state in Flower
    broker_connection_retry_on_startup=True,
    result_expires=3600,
    # --- RedBeat scheduler ---
    beat_scheduler="redbeat.RedBeatScheduler",
    redbeat_redis_url=settings.redbeat_redis_url,
    redbeat_lock_timeout=90,
    beat_max_loop_interval=15,
)

celery_app.conf.beat_schedule = {
    # Amazon best-sellers crawl every 6 hours.
    "crawl-amazon-bestsellers": {
        "task": "src.workers.crawl_tasks.crawl_amazon_bestsellers",
        "schedule": crontab(minute=0, hour="*/6"),
    },
    # Shopify storefront catalogs every 6 hours (offset from Amazon).
    "crawl-shopify-stores": {
        "task": "src.workers.crawl_tasks.crawl_shopify_stores",
        "schedule": crontab(minute=15, hour="*/6"),
    },
    # Recompute trend scores for active products, offset from the crawl.
    "recompute-active-trend-scores": {
        "task": "src.workers.score_tasks.recompute_active_trend_scores",
        "schedule": crontab(minute=30, hour="*/6"),
    },
}
