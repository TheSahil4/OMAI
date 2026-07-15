"""Small infrastructure tasks used to verify worker dispatch."""

from app.backend.worker.celery_app import celery_app


@celery_app.task(name="omai.health.ping")  # type: ignore[untyped-decorator]
def ping() -> dict[str, str]:
    """Confirm that a Celery worker can receive and execute a task."""
    return {"status": "ok"}


@celery_app.task(name="omai.agent.execute")  # type: ignore[untyped-decorator]
def execute_agent_request(payload: dict[str, object]) -> dict[str, object]:
    """Accept a validated transport payload for execution by a micro-agent worker."""
    task_id = payload.get("task_id")
    instruction = payload.get("instruction")
    if not isinstance(task_id, str) or not task_id:
        raise ValueError("task_id is required")
    if not isinstance(instruction, str) or not instruction:
        raise ValueError("instruction is required")
    return {"task_id": task_id, "status": "accepted"}
