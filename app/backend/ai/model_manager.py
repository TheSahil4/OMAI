"""Central model lifecycle and heavy-resource lock manager."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field

from app.backend.ai.schemas import ModelStatus, ResourceStatus


@dataclass
class ModelRegistration:
    name: str
    capabilities: tuple[str, ...]
    heavy_gpu: bool = True
    status: ModelStatus = ModelStatus.UNLOADED
    queue_depth: int = 0
    metadata: dict[str, str] = field(default_factory=dict)
    idle_unload_seconds: float | None = 300.0


class ModelManager:
    """Serialize incompatible GPU lifecycle operations without estimating VRAM itself."""

    def __init__(self) -> None:
        self._models: dict[str, ModelRegistration] = {}
        self._resource_lock = asyncio.Lock()
        self._listeners: list[Callable[[str, ModelStatus], None]] = []
        self._idle_tasks: dict[str, asyncio.Task[None]] = {}

    def register(self, registration: ModelRegistration) -> None:
        if registration.name in self._models:
            raise ValueError(f"Model already registered: {registration.name}")
        self._models[registration.name] = registration

    def contains(self, name: str) -> bool:
        return name in self._models

    async def load(self, name: str) -> None:
        model = self._get(name)
        async with self._resource_lock:
            if model.heavy_gpu:
                active_statuses = {ModelStatus.READY, ModelStatus.BUSY, ModelStatus.LOADING}
                conflicts = [
                    item
                    for item in self._models.values()
                    if item.name != name and item.heavy_gpu and item.status in active_statuses
                ]
                if conflicts:
                    raise RuntimeError("An incompatible heavy GPU model is active")
            model.status = ModelStatus.LOADING
            self._emit(name, model.status)

    async def mark_ready(self, name: str) -> None:
        self._get(name).status = ModelStatus.READY
        self._emit(name, ModelStatus.READY)
        self.touch(name)

    async def unload(self, name: str) -> None:
        model = self._get(name)
        async with self._resource_lock:
            model.status = ModelStatus.UNLOADING
            self._emit(name, model.status)
            model.status = ModelStatus.UNLOADED
            self._emit(name, model.status)

    def status(self, name: str) -> ResourceStatus:
        model = self._get(name)
        return ResourceStatus(
            service_status=model.status,
            loaded_model=name if model.status != ModelStatus.UNLOADED else None,
            queue_depth=model.queue_depth,
            can_accept=model.status == ModelStatus.READY,
            capabilities=model.capabilities,
        )

    def set_queue_depth(self, name: str, depth: int) -> None:
        if depth < 0:
            raise ValueError("Queue depth cannot be negative")
        self._get(name).queue_depth = depth

    def subscribe(self, listener: Callable[[str, ModelStatus], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return unsubscribe

    def touch(self, name: str) -> None:
        model = self._get(name)
        existing = self._idle_tasks.pop(name, None)
        if existing is not None:
            existing.cancel()
        if model.idle_unload_seconds is not None:
            self._idle_tasks[name] = asyncio.create_task(self._idle_unload(name, model.idle_unload_seconds))

    async def _idle_unload(self, name: str, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
            if self._get(name).status is ModelStatus.READY:
                await self.unload(name)
        except asyncio.CancelledError:
            return

    def _emit(self, name: str, status: ModelStatus) -> None:
        for listener in tuple(self._listeners):
            listener(name, status)

    def _get(self, name: str) -> ModelRegistration:
        try:
            return self._models[name]
        except KeyError as exc:
            raise ValueError(f"Unknown model: {name}") from exc
