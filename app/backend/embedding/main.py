"""Lazy CPU-first embedding microservice for the existing Stage 8 adapter."""

import asyncio
import math
from enum import StrEnum
from typing import Any

from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field

from app.backend.core.config import settings
from app.backend.core.system_log import SystemLog


class EmbeddingState(StrEnum):
    INITIALIZING = "INITIALIZING"
    READY = "READY"
    DEGRADED = "DEGRADED"


class EmbeddingRequest(BaseModel):
    request_id: str = Field(min_length=1, max_length=128)
    texts: list[str] = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=256)


class EmbeddingResponse(BaseModel):
    request_id: str
    model: str
    dimension: int
    vectors: list[list[float]]


class LocalEmbeddingRuntime:
    def __init__(self) -> None:
        self._model: Any | None = None
        self._lock = asyncio.Lock()
        self._state = EmbeddingState.INITIALIZING
        self._error: str | None = None
        self._dimension: int | None = None
        self._log = SystemLog("omai.embedding")

    async def ensure_ready(self) -> None:
        if self._model is not None and self._state is EmbeddingState.READY:
            return
        async with self._lock:
            if self._model is not None and self._state is EmbeddingState.READY:
                return
            try:
                model = await asyncio.to_thread(self._load_model)
                vectors = await asyncio.to_thread(model.encode, ["health probe"], normalize_embeddings=True)
                probe = [float(value) for value in vectors[0]]
                if not probe or not all(math.isfinite(value) for value in probe):
                    raise ValueError("Embedding model produced an invalid probe vector")
                self._model = model
                self._dimension = len(probe)
                self._state = EmbeddingState.READY
                self._error = None
                self._log.event(
                    "embedding_runtime_ready",
                    metadata={"model": settings.embedding_model_id, "dimension": self._dimension},
                )
            except Exception as exc:
                self._state = EmbeddingState.DEGRADED
                self._error = type(exc).__name__
                self._log.failure("embedding_runtime_initialization_failed", exc)
                raise RuntimeError("Embedding runtime is unavailable") from exc

    def _load_model(self) -> Any:
        from sentence_transformers import SentenceTransformer

        return SentenceTransformer(
            settings.embedding_model_id,
            device=settings.embedding_device,
            cache_folder=str(settings.embedding_cache_directory),
            local_files_only=settings.embedding_local_files_only,
            trust_remote_code=False,
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        await self.ensure_ready()
        assert self._model is not None
        vectors = await asyncio.to_thread(
            self._model.encode,
            texts,
            batch_size=settings.embedding_max_batch_size,
            normalize_embeddings=True,
        )
        result = [[float(value) for value in vector] for vector in vectors]
        if not result or any(not vector or not all(math.isfinite(value) for value in vector) for vector in result):
            raise ValueError("Embedding model produced invalid vectors")
        return result

    def health(self) -> dict[str, object]:
        return {
            "status": self._state.value,
            "can_accept": self._state is EmbeddingState.READY,
            "model": settings.embedding_model_id,
            "dimension": self._dimension,
            "device": settings.embedding_device,
            "error": self._error,
        }


runtime = LocalEmbeddingRuntime()
app = FastAPI(title="OMAI Embedding Service", version="0.1.0")


@app.get("/health")
async def health() -> dict[str, object]:
    try:
        await asyncio.wait_for(runtime.ensure_ready(), timeout=settings.embedding_load_timeout_seconds)
    except (TimeoutError, RuntimeError):
        return runtime.health()
    return runtime.health()


@app.post("/v1/embeddings", response_model=EmbeddingResponse)
async def embeddings(request: EmbeddingRequest) -> EmbeddingResponse:
    accepted_models = {settings.ai_embedding_model, settings.embedding_model_id}
    if request.model not in accepted_models:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Embedding model is unsupported")
    try:
        vectors = await asyncio.wait_for(
            runtime.embed(request.texts), timeout=settings.embedding_request_timeout_seconds
        )
    except TimeoutError as exc:
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="Embedding request timed out") from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Embedding service unavailable"
        ) from exc
    return EmbeddingResponse(
        request_id=request.request_id,
        model=settings.embedding_model_id,
        dimension=len(vectors[0]),
        vectors=vectors,
    )
