"""FastAPI entry point for the OMAI backend."""

from fastapi import FastAPI

from app.backend.worker.celery_app import celery_app

app = FastAPI(title="AI OS Backend")


@app.get("/health")
async def health_check() -> dict[str, str]:
    """Report API availability and the configured task broker."""
    return {"status": "ok", "broker": str(celery_app.conf.broker_url)}
