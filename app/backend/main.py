"""FastAPI entry point for the OMAI backend."""

from typing import Annotated, cast

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from redis.asyncio import Redis

from app.backend.api.websocket import router as websocket_router
from app.backend.core.config import settings
from app.backend.worker.tasks import ping

app = FastAPI(title="AI OS Backend", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.parsed_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
)
app.include_router(websocket_router)


class TaskDispatchResponse(BaseModel):
    """Public acknowledgement returned after task dispatch."""

    task_id: str
    status: str


async def get_redis() -> Redis:
    """Build a request-scoped asynchronous Redis client."""
    return cast(Redis, Redis.from_url(str(settings.redis_url), decode_responses=True))


@app.get("/health/live", tags=["health"])
async def liveness() -> dict[str, str]:
    """Confirm that the API process can serve requests."""
    return {"status": "ok"}


@app.get("/health/ready", tags=["health"])
async def readiness(redis: Annotated[Redis, Depends(get_redis)]) -> dict[str, str]:
    """Confirm that required Redis infrastructure is reachable."""
    try:
        await redis.ping()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis is unavailable",
        ) from exc
    finally:
        await redis.aclose()
    return {"status": "ready"}


@app.post(
    "/api/v1/tasks/ping",
    response_model=TaskDispatchResponse,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["tasks"],
)
async def dispatch_ping() -> TaskDispatchResponse:
    """Dispatch a worker health task without blocking the API process."""
    result = ping.delay()
    return TaskDispatchResponse(task_id=str(result.id), status="queued")
