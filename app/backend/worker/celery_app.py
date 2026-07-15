"""Celery application used by OMAI background workers."""

from celery import Celery  # type: ignore[import-untyped]

from app.backend.core.config import settings

celery_app = Celery(
    "worker",
    broker=str(settings.celery_broker_url),
    backend=str(settings.celery_result_backend),
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
)
