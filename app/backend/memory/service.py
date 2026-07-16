"""User/session-isolated memory service with bounded degraded operation."""

import asyncio
from collections import OrderedDict
from datetime import UTC, datetime
from uuid import uuid4

from app.backend.core.system_log import SystemLog
from app.backend.memory.adapters import ExistingRAGAdapter, MemoryStoreAdapter, Neo4jGraphAdapter
from app.backend.memory.contracts import (
    GraphRelationship,
    MemoryCreate,
    MemoryHealth,
    MemoryRecord,
    MemorySearch,
    MemoryStatus,
    MemoryUpdate,
)
from app.backend.memory.sqlite_store import SQLiteMemoryStore


class MemoryAccessError(RuntimeError):
    pass


class MemoryService:
    def __init__(
        self,
        store: MemoryStoreAdapter,
        graph: Neo4jGraphAdapter,
        rag: ExistingRAGAdapter,
        *,
        persistent_store: SQLiteMemoryStore | None = None,
        cache_limit: int = 1_000,
        max_sync_attempts: int = 3,
        system_log: SystemLog | None = None,
    ) -> None:
        self.store = store
        self.graph = graph
        self.rag = rag
        self.persistent_store = persistent_store
        self.cache_limit = cache_limit
        self.max_sync_attempts = max_sync_attempts
        self.system_log = system_log or SystemLog("omai.memory")
        self._cache: OrderedDict[str, MemoryRecord] = OrderedDict()
        self._lock = asyncio.Lock()
        self._mem0_available = False
        self._neo4j_available = False
        self._rag_available = False
        self._persistent_available = False
        self._pending_sync = 0
        self._initialization_task: asyncio.Task[None] | None = None

    async def initialize(self) -> MemoryHealth:
        await self._initialize_persistent()
        await self._initialize_optional()
        return self.health()

    async def start_background(self) -> MemoryHealth:
        """Initialize durable local storage, then probe optional providers asynchronously."""
        await self._initialize_persistent()
        if self._initialization_task is None:
            self._initialization_task = asyncio.create_task(self._initialize_optional(), name="memory-providers")
        return self.health()

    async def _initialize_optional(self) -> None:
        mem0, neo4j, rag = await asyncio.gather(
            self.store.initialize(), self.graph.initialize(), self.rag.health(), return_exceptions=True
        )
        self._mem0_available = mem0 is True
        self._neo4j_available = neo4j is True
        self._rag_available = rag is True
        if self._mem0_available:
            await self.reconcile_pending()
        health = self.health()
        self.system_log.event(
            "memory_service_initialized",
            metadata={
                "status": health.status.value,
                "mem0_available": health.mem0_available,
                "neo4j_available": health.neo4j_available,
                "rag_available": health.rag_available,
            },
        )

    async def _initialize_persistent(self) -> None:
        if self.persistent_store is None:
            return
        try:
            self._persistent_available = await self.persistent_store.initialize()
            self._pending_sync = await self.persistent_store.count_pending()
        except Exception as exc:
            self._persistent_available = False
            self.system_log.failure("persistent_memory_initialization_failed", exc)

    async def add_memory(self, request: MemoryCreate) -> MemoryRecord:
        record = MemoryRecord(
            memory_id=str(uuid4()),
            user_id=request.user_id,
            session_id=request.session_id,
            memory_type=request.memory_type,
            content=request.content,
            metadata=request.metadata,
            pending_sync=not self._mem0_available,
            expires_at=request.expires_at,
        )
        if self._persistent_available and self.persistent_store is not None:
            await self.persistent_store.add(record)
            self._pending_sync = await self.persistent_store.count_pending()
        await self._cache_record(record)
        if self._mem0_available:
            try:
                await self.store.add(record)
                record = record.model_copy(update={"pending_sync": False})
                if self._persistent_available and self.persistent_store is not None:
                    await self.persistent_store.mark_synced(record.memory_id, record.user_id)
                    self._pending_sync = await self.persistent_store.count_pending()
                await self._cache_record(record)
            except Exception as exc:
                self._mem0_available = False
                self.system_log.failure("mem0_add_failed", exc, metadata={"memory_id": record.memory_id})
        if self._neo4j_available:
            try:
                await self.graph.upsert_memory(record, request.entities)
            except Exception as exc:
                self._neo4j_available = False
                self.system_log.failure("neo4j_upsert_failed", exc, metadata={"memory_id": record.memory_id})
        self.system_log.event(
            "memory_added",
            metadata={
                "memory_id": record.memory_id,
                "memory_type": record.memory_type.value,
                "pending_sync": record.pending_sync,
            },
        )
        return record

    async def search_memory(self, request: MemorySearch) -> list[MemoryRecord]:
        records: list[MemoryRecord] = []
        if self._rag_available:
            try:
                vectors = await self.rag.embed(f"memory-search:{request.user_id}", [request.query])
                if not vectors:
                    self._rag_available = False
            except Exception as exc:
                self._rag_available = False
                self.system_log.failure("memory_embedding_failed", exc, metadata={"user_id": request.user_id})
        if self._mem0_available:
            try:
                records = await self.store.search(request)
            except Exception as exc:
                self._mem0_available = False
                self.system_log.failure("mem0_search_failed", exc, metadata={"user_id": request.user_id})
        cached = self._search_cache(request)
        persistent = (
            await self.persistent_store.search(request)
            if self._persistent_available and self.persistent_store is not None
            else []
        )
        by_id = {
            record.memory_id: record for record in [*records, *persistent, *cached] if record.user_id == request.user_id
        }
        return list(by_id.values())[: request.limit]

    async def update_memory(self, memory_id: str, request: MemoryUpdate) -> MemoryRecord:
        existing = await self._owned_record(memory_id, request.user_id)
        updated = existing.model_copy(
            update={"content": request.content, "metadata": request.metadata, "updated_at": datetime.now(UTC)}
        )
        if self._mem0_available:
            try:
                await self.store.update(updated)
            except Exception as exc:
                self._mem0_available = False
                updated = updated.model_copy(update={"pending_sync": True})
                self.system_log.failure("mem0_update_failed", exc, metadata={"memory_id": memory_id})
        else:
            updated = updated.model_copy(update={"pending_sync": True})
        await self._cache_record(updated)
        if self._persistent_available and self.persistent_store is not None:
            await self.persistent_store.update(updated)
            self._pending_sync = await self.persistent_store.count_pending()
        return updated

    async def delete_memory(self, memory_id: str, user_id: str) -> bool:
        await self._owned_record(memory_id, user_id)
        if self._mem0_available:
            try:
                await self.store.delete(memory_id, user_id)
            except Exception as exc:
                self._mem0_available = False
                self.system_log.failure("mem0_delete_failed", exc, metadata={"memory_id": memory_id})
        if self._neo4j_available:
            try:
                await self.graph.delete_memory(memory_id, user_id)
            except Exception as exc:
                self._neo4j_available = False
                self.system_log.failure("neo4j_delete_failed", exc, metadata={"memory_id": memory_id})
        async with self._lock:
            self._cache.pop(memory_id, None)
        if self._persistent_available and self.persistent_store is not None:
            await self.persistent_store.delete(memory_id, user_id)
            self._pending_sync = await self.persistent_store.count_pending()
        return True

    async def get_session_memory(self, user_id: str, session_id: str, *, limit: int = 100) -> list[MemoryRecord]:
        cached = [
            record for record in self._cache.values() if record.user_id == user_id and record.session_id == session_id
        ]
        stored = await self._list_store(user_id, session_id, limit)
        persistent = (
            await self.persistent_store.list_records(user_id, session_id, limit)
            if self._persistent_available and self.persistent_store is not None
            else []
        )
        return list({record.memory_id: record for record in [*stored, *persistent, *cached]}.values())[:limit]

    async def get_user_memory(self, user_id: str, *, limit: int = 100) -> list[MemoryRecord]:
        cached = [record for record in self._cache.values() if record.user_id == user_id]
        stored = await self._list_store(user_id, None, limit)
        persistent = (
            await self.persistent_store.list_records(user_id, None, limit)
            if self._persistent_available and self.persistent_store is not None
            else []
        )
        return list({record.memory_id: record for record in [*stored, *persistent, *cached]}.values())[:limit]

    async def relate_entities(self, user_id: str, relationship: GraphRelationship) -> bool:
        if not self._neo4j_available:
            return False
        try:
            await self.graph.relate(user_id, relationship)
        except Exception as exc:
            self._neo4j_available = False
            self.system_log.failure("neo4j_relationship_failed", exc, metadata={"user_id": user_id})
            return False
        return True

    async def graph_search(self, user_id: str, query: str, *, limit: int = 20) -> list[dict[str, object]]:
        if not self._neo4j_available:
            return []
        try:
            return await self.graph.search(user_id, query, limit)
        except Exception as exc:
            self._neo4j_available = False
            self.system_log.failure("neo4j_search_failed", exc, metadata={"user_id": user_id})
            return []

    def health(self) -> MemoryHealth:
        durable = self._mem0_available or self._persistent_available
        status = MemoryStatus.READY if durable else MemoryStatus.DEGRADED
        mem0_state = getattr(self.store, "state", MemoryStatus.READY if self._mem0_available else MemoryStatus.DEGRADED)
        return MemoryHealth(
            status=status,
            memory_service=status,
            mem0=mem0_state,
            neo4j=MemoryStatus.READY if self._neo4j_available else MemoryStatus.DEGRADED,
            embeddings=MemoryStatus.READY if self._rag_available else MemoryStatus.DEGRADED,
            persistent_fallback=MemoryStatus.READY if self._persistent_available else MemoryStatus.UNAVAILABLE,
            mem0_available=self._mem0_available,
            neo4j_available=self._neo4j_available,
            rag_available=self._rag_available,
            cached_records=len(self._cache),
            pending_sync=self._pending_sync,
        )

    async def refresh_health(self) -> MemoryHealth:
        """Refresh remote checks without changing durable local readiness."""
        self._rag_available, self._neo4j_available = await asyncio.gather(self.rag.health(), self.graph.health())
        self._mem0_available = getattr(self.store, "state", MemoryStatus.DEGRADED) is MemoryStatus.READY
        if self._mem0_available and self._pending_sync:
            await self.reconcile_pending()
        return self.health()

    async def shutdown(self) -> None:
        if self._initialization_task is not None and not self._initialization_task.done():
            self._initialization_task.cancel()
        tasks = [self.store.close(), self.graph.close()]
        if self.persistent_store is not None:
            tasks.append(self.persistent_store.close())
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _cache_record(self, record: MemoryRecord) -> None:
        async with self._lock:
            self._cache[record.memory_id] = record
            self._cache.move_to_end(record.memory_id)
            while len(self._cache) > self.cache_limit:
                self._cache.popitem(last=False)

    async def _owned_record(self, memory_id: str, user_id: str) -> MemoryRecord:
        record = self._cache.get(memory_id)
        if record is None and self._persistent_available and self.persistent_store is not None:
            candidates = await self.persistent_store.list_records(user_id, None, self.cache_limit)
            record = next((item for item in candidates if item.memory_id == memory_id), None)
        if record is None or record.user_id != user_id:
            raise MemoryAccessError("Memory does not exist")
        return record

    def _search_cache(self, request: MemorySearch) -> list[MemoryRecord]:
        query = request.query.casefold()
        allowed = set(request.memory_types)
        return [
            record
            for record in reversed(self._cache.values())
            if record.user_id == request.user_id
            and (request.session_id is None or record.session_id == request.session_id)
            and (not allowed or record.memory_type in allowed)
            and query in record.content.casefold()
        ]

    async def _list_store(self, user_id: str, session_id: str | None, limit: int) -> list[MemoryRecord]:
        if not self._mem0_available:
            return []
        try:
            return await self.store.list(user_id, session_id, limit)
        except Exception as exc:
            self._mem0_available = False
            self.system_log.failure("mem0_list_failed", exc, metadata={"user_id": user_id})
            return []

    async def reconcile_pending(self, *, limit: int = 100) -> int:
        if not self._mem0_available or not self._persistent_available or self.persistent_store is None:
            return 0
        reconciled = 0
        for record in await self.persistent_store.pending(limit):
            try:
                await self.store.add(record)
                verified = await self.store.search(
                    MemorySearch(
                        user_id=record.user_id,
                        session_id=record.session_id,
                        query=record.content,
                        limit=100,
                    )
                )
                if not any(item.memory_id == record.memory_id for item in verified):
                    raise RuntimeError("Mem0 reconciliation verification failed")
                await self.persistent_store.mark_synced(record.memory_id, record.user_id)
                reconciled += 1
            except Exception as exc:
                await self.persistent_store.record_sync_failure(
                    record.memory_id, record.user_id, str(exc), self.max_sync_attempts
                )
                self.system_log.failure("memory_reconciliation_failed", exc, metadata={"memory_id": record.memory_id})
                continue
        self._pending_sync = await self.persistent_store.count_pending()
        return reconciled
