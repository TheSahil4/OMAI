"""Celery application used by OMAI background workers."""

from celery import Celery  # type: ignore[import-untyped]

from app.backend.core.config import settings

celery_app = Celery(
    "omai",
    broker=str(settings.celery_broker_url),
    backend=str(settings.celery_result_backend),
    include=["app.backend.worker.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    result_expires=3600,
)
