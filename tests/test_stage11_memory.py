"""Stage 11 memory tests with isolated optional-service fakes."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any, cast

import pytest

from app.backend.memory.adapters import (
    ExistingRAGAdapter,
    Mem0Adapter,
    Neo4jGraphAdapter,
    OMAIHttpEmbedding,
)
from app.backend.memory.contracts import (
    MemoryCreate,
    MemoryRecord,
    MemorySearch,
    MemoryStatus,
    MemoryType,
    MemoryUpdate,
)
from app.backend.memory.service import MemoryAccessError, MemoryService
from app.backend.memory.sqlite_store import SQLiteMemoryStore


class FakeStore:
    def __init__(self, available: bool = True) -> None:
        self.available = available
        self.records: dict[str, MemoryRecord] = {}

    async def initialize(self) -> bool:
        return self.available

    async def add(self, record: MemoryRecord) -> None:
        self.records[record.memory_id] = record

    async def search(self, request: MemorySearch) -> list[MemoryRecord]:
        return [
            record
            for record in self.records.values()
            if record.user_id == request.user_id and request.query.casefold() in record.content.casefold()
        ]

    async def list(self, user_id: str, session_id: str | None, limit: int) -> list[MemoryRecord]:
        return [
            record
            for record in self.records.values()
            if record.user_id == user_id and (session_id is None or record.session_id == session_id)
        ][:limit]

    async def update(self, record: MemoryRecord) -> None:
        self.records[record.memory_id] = record

    async def delete(self, memory_id: str, user_id: str) -> bool:
        record = self.records.get(memory_id)
        if record is not None and record.user_id == user_id:
            self.records.pop(memory_id)
        return True

    async def close(self) -> None:
        return None


class FakeGraph:
    def __init__(self, available: bool = True) -> None:
        self.available = available
        self.upserts: list[tuple[MemoryRecord, tuple[str, ...]]] = []

    async def initialize(self) -> bool:
        return self.available

    async def upsert_memory(self, record: MemoryRecord, entities: tuple[str, ...]) -> None:
        self.upserts.append((record, entities))

    async def relate(self, user_id: str, relationship: object) -> None:
        return None

    async def search(self, user_id: str, query_text: str, limit: int) -> list[dict[str, object]]:
        return []

    async def delete_memory(self, memory_id: str, user_id: str) -> None:
        return None

    async def close(self) -> None:
        return None


class FakeRAG:
    def __init__(self, available: bool = True) -> None:
        self.available = available

    async def health(self) -> bool:
        return self.available

    async def embed(self, request_id: str, texts: list[str]) -> list[list[float]] | None:
        return [[1.0]] if self.available and request_id and texts else None


def service(*, available: bool = True, cache_limit: int = 10) -> tuple[MemoryService, FakeStore, FakeGraph]:
    store = FakeStore(available)
    graph = FakeGraph(available)
    memory = MemoryService(
        cast(Any, store),
        cast(Neo4jGraphAdapter, graph),
        cast(ExistingRAGAdapter, FakeRAG(available)),
        cache_limit=cache_limit,
    )
    return memory, store, graph


def create(user_id: str = "user-1", session_id: str = "session-1", content: str = "Remember blue") -> MemoryCreate:
    return MemoryCreate(
        user_id=user_id,
        session_id=session_id,
        memory_type=MemoryType.PREFERENCE,
        content=content,
        entities=("blue",),
    )


def test_mem0_and_graph_receive_added_memory() -> None:
    async def scenario() -> None:
        memory, store, graph = service()
        health = await memory.initialize()
        record = await memory.add_memory(create())
        assert health.status is MemoryStatus.READY
        assert record.pending_sync is False
        assert store.records[record.memory_id].user_id == "user-1"
        assert graph.upserts[0][1] == ("blue",)

    asyncio.run(scenario())


def test_unavailable_services_use_bounded_degraded_cache() -> None:
    async def scenario() -> None:
        memory, _, _ = service(available=False, cache_limit=2)
        health = await memory.initialize()
        assert health.status is MemoryStatus.DEGRADED
        for index in range(3):
            await memory.add_memory(create(content=f"item {index}"))
        assert memory.health().cached_records == 2
        assert all(record.pending_sync for record in await memory.get_user_memory("user-1"))

    asyncio.run(scenario())


def test_user_and_session_isolation_for_search_and_reads() -> None:
    async def scenario() -> None:
        memory, _, _ = service()
        await memory.initialize()
        own = await memory.add_memory(create(content="private alpha"))
        await memory.add_memory(create(user_id="user-2", session_id="session-2", content="private alpha"))
        results = await memory.search_memory(MemorySearch(user_id="user-1", query="alpha"))
        assert [record.memory_id for record in results] == [own.memory_id]
        assert await memory.get_session_memory("user-1", "session-2") == []
        assert len(await memory.get_session_memory("user-1", "session-1")) == 1

    asyncio.run(scenario())


def test_update_delete_and_cross_user_access_guard() -> None:
    async def scenario() -> None:
        memory, _, _ = service()
        await memory.initialize()
        record = await memory.add_memory(create())
        updated = await memory.update_memory(
            record.memory_id,
            MemoryUpdate(user_id="user-1", content="Remember green"),
        )
        assert updated.content == "Remember green"
        try:
            await memory.update_memory(
                record.memory_id,
                MemoryUpdate(user_id="user-2", content="unauthorized"),
            )
        except MemoryAccessError:
            pass
        else:
            raise AssertionError("Cross-user update was permitted")
        assert await memory.delete_memory(record.memory_id, "user-1") is True

    asyncio.run(scenario())


class FakeResult:
    async def single(self) -> dict[str, int]:
        return {"healthy": 1}

    def __aiter__(self) -> AsyncIterator[dict[str, object]]:
        async def records() -> AsyncIterator[dict[str, object]]:
            if False:
                yield {}

        return records()


class FakeSession:
    def __init__(self, calls: list[tuple[str, dict[str, object]]]) -> None:
        self.calls = calls

    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def run(self, query: str, **parameters: object) -> FakeResult:
        self.calls.append((query, parameters))
        return FakeResult()


class FakeDriver:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    def session(self, *, database: str) -> FakeSession:
        assert database == "neo4j"
        return FakeSession(self.calls)

    async def verify_connectivity(self) -> None:
        return None

    async def close(self) -> None:
        return None


def test_neo4j_uses_parameterized_cypher_values() -> None:
    async def scenario() -> None:
        adapter = Neo4jGraphAdapter("bolt://localhost:7687", "neo4j", "secret", "neo4j")
        driver = FakeDriver()
        adapter._driver = driver
        record = MemoryRecord(
            memory_id="memory-1",
            user_id="user-1",
            session_id="session-1",
            memory_type=MemoryType.SEMANTIC,
            content="unsafe ' value",
        )
        await adapter.upsert_memory(record, ("entity",))
        query, parameters = driver.calls[0]
        assert "unsafe ' value" not in query
        assert parameters["content"] == "unsafe ' value"
        assert "$user_id" in query

    asyncio.run(scenario())


def test_neo4j_health_and_schema_initialization_are_idempotent(monkeypatch: Any) -> None:
    async def scenario() -> None:
        driver = FakeDriver()
        monkeypatch.setattr("app.backend.memory.adapters.AsyncGraphDatabase.driver", lambda *args, **kwargs: driver)
        adapter = Neo4jGraphAdapter("bolt://localhost:7687", "neo4j", "secret", "neo4j")
        assert await adapter.initialize() is True
        assert await adapter.initialize() is True
        assert await adapter.health() is True
        schema_calls = [query for query, _ in driver.calls if query.startswith("CREATE CONSTRAINT")]
        assert len(schema_calls) == 6
        assert all("IF NOT EXISTS" in query for query in schema_calls)

    asyncio.run(scenario())


class FakeMem0Client:
    def __init__(self) -> None:
        self.added: list[tuple[str, dict[str, object]]] = []
        self.updated: list[tuple[str, str]] = []
        self.deleted: list[str] = []

    def add(self, content: str, **options: object) -> None:
        self.added.append((content, options))

    def search(self, query: str, **options: object) -> dict[str, list[dict[str, object]]]:
        return {
            "results": [
                {
                    "id": "memory-1",
                    "memory": f"result for {query}",
                    "metadata": {"memory_id": "memory-1", "memory_type": "semantic"},
                }
            ]
        }

    def get_all(self, **options: object) -> dict[str, list[dict[str, object]]]:
        return self.search("all", **options) if self.added else {"results": []}

    def update(self, memory_id: str, text: str, **options: object) -> None:
        del options
        self.updated.append((memory_id, text))

    def delete(self, memory_id: str) -> None:
        self.deleted.append(memory_id)


def test_mem0_adapter_preserves_identity_and_disables_inference(tmp_path: Any) -> None:
    async def scenario() -> None:
        client = FakeMem0Client()
        adapter = Mem0Adapter(tmp_path, client=client)
        adapter._available = True
        record = MemoryRecord(
            memory_id="memory-1",
            user_id="user-1",
            session_id="session-1",
            memory_type=MemoryType.SEMANTIC,
            content="stored content",
        )
        await adapter.add(record)
        assert client.added[0][1]["user_id"] == "user-1"
        assert client.added[0][1]["run_id"] == "session-1"
        assert client.added[0][1]["infer"] is False
        results = await adapter.search(MemorySearch(user_id="user-1", session_id="session-1", query="stored"))
        assert results[0].memory_id == "memory-1"
        assert (await adapter.list("user-1", "session-1", 10))[0].user_id == "user-1"
        await adapter.update(record)
        await adapter.delete("memory-1", "user-1")
        assert client.updated == [("memory-1", "stored content")]
        assert client.deleted == ["memory-1"]

    asyncio.run(scenario())


def test_persistent_fallback_survives_recreation_and_isolates_owners(tmp_path: Any) -> None:
    async def scenario() -> None:
        path = tmp_path / "memory.sqlite3"
        first = SQLiteMemoryStore(path)
        await first.initialize()
        memory, _, _ = service(available=False)
        memory.persistent_store = first
        memory._persistent_available = True
        record = await memory.add_memory(create(content="durable private value"))
        await first.close()

        second = SQLiteMemoryStore(path)
        await second.initialize()
        own = await second.list_records("user-1", "session-1", 10)
        other_user = await second.list_records("user-2", "session-1", 10)
        other_session = await second.list_records("user-1", "session-2", 10)
        assert [item.memory_id for item in own] == [record.memory_id]
        assert other_user == []
        assert other_session == []
        assert await second.delete(record.memory_id, "user-2") is False
        assert await second.delete(record.memory_id, "user-1") is True

    asyncio.run(scenario())


def test_pending_records_reconcile_exactly_once(tmp_path: Any) -> None:
    async def scenario() -> None:
        persistent = SQLiteMemoryStore(tmp_path / "memory.sqlite3")
        memory, store, _ = service(available=False)
        memory.persistent_store = persistent
        await memory.initialize()
        record = await memory.add_memory(create(content="reconcile me"))
        assert record.pending_sync is True
        memory._mem0_available = True
        assert await memory.reconcile_pending() == 1
        assert await memory.reconcile_pending() == 0
        assert list(store.records) == [record.memory_id]

    asyncio.run(scenario())


def test_mem0_initialization_task_is_shared(tmp_path: Any) -> None:
    class CountingAdapter(Mem0Adapter):
        def __init__(self) -> None:
            super().__init__(tmp_path)
            self.calls = 0

        async def _initialize_once(self) -> bool:
            self.calls += 1
            await asyncio.sleep(0.01)
            self._available = True
            return True

    async def scenario() -> None:
        adapter = CountingAdapter()
        assert await asyncio.gather(adapter.initialize(), adapter.initialize()) == [True, True]
        assert adapter.calls == 1
        assert adapter.state is MemoryStatus.READY

    asyncio.run(scenario())


class FakeEmbeddingResponse:
    def __init__(self, vector: list[float]) -> None:
        self.vector = vector

    def __enter__(self) -> "FakeEmbeddingResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        import json

        return json.dumps({"vectors": [self.vector]}).encode()


def test_local_embedding_adapter_requires_384_finite_values(monkeypatch: Any) -> None:
    config = type(
        "Config",
        (),
        {
            "model": "BAAI/bge-small-en-v1.5",
            "embedding_dims": 384,
            "model_kwargs": {"base_url": "http://127.0.0.1:8003", "timeout": 5},
        },
    )()
    adapter = OMAIHttpEmbedding(config)
    monkeypatch.setattr(
        "app.backend.memory.adapters.urlopen", lambda *args, **kwargs: FakeEmbeddingResponse([0.25] * 384)
    )
    assert adapter.embed("local", "search") == [0.25] * 384
    monkeypatch.setattr(
        "app.backend.memory.adapters.urlopen", lambda *args, **kwargs: FakeEmbeddingResponse([0.25] * 383)
    )
    with pytest.raises(ValueError, match="exactly 384 finite values"):
        adapter.embed("invalid", "search")


def test_mem0_defaults_are_local_and_keyless(tmp_path: Any) -> None:
    adapter = Mem0Adapter(tmp_path)
    assert adapter.ollama_model == "qwen2.5-coder:7b-instruct"
    assert adapter.ollama_base_url == "http://127.0.0.1:11434"
    assert adapter.embedding_url == "http://127.0.0.1:8003"
    assert adapter.embedding_dimension == 384
    assert not hasattr(adapter, "api_key")
