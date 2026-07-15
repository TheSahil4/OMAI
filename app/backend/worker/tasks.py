"""Small infrastructure tasks used to verify worker dispatch."""

from app.backend.worker.celery_app import celery_app


@celery_app.task(name="omai.health.ping")  # type: ignore[untyped-decorator]
def ping() -> dict[str, str]:
    """Confirm that a Celery worker can receive and execute a task."""
    return {"status": "ok"}
