"""FastAPI entry point for the OMAI backend."""

import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated, cast

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from redis.asyncio import Redis
from starlette.responses import Response

from app.backend.api.ai import router as ai_router
from app.backend.api.automation import router as automation_router
from app.backend.api.memory import router as memory_router
from app.backend.api.orchestration import router as orchestration_router
from app.backend.api.prompting import router as prompting_router
from app.backend.api.rag import router as rag_router
from app.backend.api.voice import router as voice_router
from app.backend.api.vision import router as vision_router
from app.backend.api.websocket import router as websocket_router
from app.backend.core.config import settings
from app.backend.core.system_log import SystemLog
from app.backend.memory.bootstrap import get_memory_service
from app.backend.orchestration.bootstrap import get_agent_orchestrator
from app.backend.runtime.bootstrap import get_runtime_manager
from app.backend.voice.bootstrap import get_voice_pipeline
from app.backend.worker.tasks import ping

system_log = SystemLog(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Verify runtime readiness during startup and close runtimes cleanly."""
    manager = get_runtime_manager()
    await manager.initialize()
    memory = get_memory_service()
    await memory.start_background()
    yield
    await get_agent_orchestrator().shutdown()
    await memory.shutdown()
    rag_bootstrap = sys.modules.get("app.backend.rag.bootstrap")
    if rag_bootstrap is not None:
        get_rag_service = getattr(rag_bootstrap, "get_rag_service", None)
        if get_rag_service is not None and get_rag_service.cache_info().currsize:
            await get_rag_service().shutdown()
    await get_voice_pipeline().shutdown()
    automation_bootstrap = sys.modules.get("app.backend.automation.bootstrap")
    if automation_bootstrap is not None:
        get_automation_service = getattr(automation_bootstrap, "get_automation_service", None)
        if get_automation_service is not None and get_automation_service.cache_info().currsize:
            await get_automation_service().shutdown()
    await manager.shutdown()


app = FastAPI(title="AI OS Backend", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.parsed_cors_origins,
    allow_credentials=True,
    allow_methods=["DELETE", "GET", "POST", "PUT"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
)
app.include_router(websocket_router)
app.include_router(ai_router)
app.include_router(orchestration_router)
app.include_router(memory_router)
app.include_router(rag_router)
app.include_router(prompting_router)
app.include_router(voice_router)
app.include_router(vision_router)
app.include_router(automation_router)


@app.middleware("http")
async def enforce_ai_request_size(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """Reject oversized AI payloads before model adapters receive them."""
    if request.url.path.startswith("/api/v1/vision"):
        request_limit = settings.vision_max_upload_bytes + 1_000_000
    elif request.url.path.startswith("/api/v1/automation"):
        request_limit = settings.ai_max_request_bytes
    elif request.url.path.startswith(
        ("/api/v1/ai", "/api/v1/orchestration", "/api/v1/memory", "/api/v1/prompts", "/api/v1/voice")
    ):
        request_limit = settings.ai_max_request_bytes
    else:
        request_limit = None
    if request_limit is not None:
        content_length = request.headers.get("content-length")
        if content_length is not None and (
            not content_length.isdigit() or int(content_length) > request_limit
        ):
            return JSONResponse(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                content={"detail": "AI request too large"},
            )
        body = await request.body()
        if len(body) > request_limit:
            return JSONResponse(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                content={"detail": "AI request too large"},
            )
    return await call_next(request)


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
