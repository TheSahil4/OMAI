"""Lazy adapters for Mem0, Neo4j, and existing Stage 8 AI services."""

import asyncio
import importlib
import json
import math
import os
from pathlib import Path
from typing import Any, Protocol
from urllib.request import Request, urlopen

from neo4j import AsyncGraphDatabase

from app.backend.ai.adapters import InferenceAdapter
from app.backend.core.system_log import SystemLog
from app.backend.memory.contracts import GraphRelationship, MemoryRecord, MemorySearch, MemoryStatus, MemoryType


class MemoryStoreAdapter(Protocol):
    async def initialize(self) -> bool: ...

    async def add(self, record: MemoryRecord) -> None: ...

    async def search(self, request: MemorySearch) -> list[MemoryRecord]: ...

    async def list(self, user_id: str, session_id: str | None, limit: int) -> list[MemoryRecord]: ...

    async def update(self, record: MemoryRecord) -> None: ...

    async def delete(self, memory_id: str, user_id: str) -> bool: ...

    async def close(self) -> None: ...


class OMAIHttpEmbedding:
    """Mem0-compatible synchronous client for OMAI's existing embedding service."""

    def __init__(self, config: Any) -> None:
        options = config.model_kwargs or {}
        self.base_url = str(options["base_url"]).rstrip("/")
        self.model = str(config.model)
        self.dimension = int(config.embedding_dims)
        self.timeout = float(options.get("timeout", 60.0))

    def embed(self, text: str, memory_action: str | None = None) -> list[float]:
        del memory_action
        body = json.dumps({"request_id": "mem0-local", "texts": [text], "model": self.model}).encode("utf-8")
        request = Request(
            f"{self.base_url}/v1/embeddings",
            data=body,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=self.timeout) as response:  # noqa: S310 - loopback URL is configured
            payload = json.loads(response.read().decode("utf-8"))
        vectors = payload.get("vectors")
        if not isinstance(vectors, list) or len(vectors) != 1 or not isinstance(vectors[0], list):
            raise ValueError("OMAI embedding service returned an invalid vector payload")
        vector = [float(value) for value in vectors[0]]
        if len(vector) != self.dimension or not all(math.isfinite(value) for value in vector):
            raise ValueError(f"OMAI embedding must contain exactly {self.dimension} finite values")
        return vector


class Mem0Adapter:
    """Lazy Mem0 integration; no import or model initialization occurs at startup."""

    def __init__(
        self,
        cache_directory: Path,
        *,
        enabled: bool = True,
        ollama_model: str = "qwen2.5-coder:7b-instruct",
        ollama_base_url: str = "http://127.0.0.1:11434",
        embedding_url: str = "http://127.0.0.1:8003",
        embedding_model: str = "BAAI/bge-small-en-v1.5",
        embedding_dimension: int = 384,
        request_timeout: float = 60.0,
        client: Any | None = None,
    ) -> None:
        self.cache_directory = cache_directory
        self.enabled = enabled
        self.ollama_model = ollama_model
        self.ollama_base_url = ollama_base_url
        self.embedding_url = embedding_url
        self.embedding_model = embedding_model
        self.embedding_dimension = embedding_dimension
        self.request_timeout = request_timeout
        self._client = client
        self._available = False
        self._state = MemoryStatus.UNAVAILABLE
        self._initialization_task: asyncio.Task[bool] | None = None
        self._initialization_lock = asyncio.Lock()
        self._last_initialization_error: Exception | None = None
        self._log = SystemLog("omai.memory.mem0")

    async def initialize(self) -> bool:
        if not self.enabled:
            self._state = MemoryStatus.UNAVAILABLE
            return False
        async with self._initialization_lock:
            if self._initialization_task is None:
                self._initialization_task = asyncio.create_task(self._initialize_with_retry())
            task = self._initialization_task
        return await task

    def start_background(self) -> asyncio.Task[bool]:
        if self._initialization_task is None:
            self._state = MemoryStatus.INITIALIZING
            self._initialization_task = asyncio.create_task(self._initialize_with_retry())
        return self._initialization_task

    @property
    def state(self) -> MemoryStatus:
        return self._state

    async def _initialize_with_retry(self) -> bool:
        self._state = MemoryStatus.INITIALIZING
        for attempt in range(3):
            if await self._initialize_once():
                self._state = MemoryStatus.READY
                return True
            if attempt < 2:
                await asyncio.sleep(0.5 * 2**attempt)
        self._state = MemoryStatus.DEGRADED
        if self._last_initialization_error is not None:
            self._log.failure("mem0_initialization_failed", self._last_initialization_error)
        return False

    async def _initialize_once(self) -> bool:
        try:
            self.cache_directory.mkdir(parents=True, exist_ok=True)
            os.environ.setdefault("MEM0_DIR", str(self.cache_directory.resolve()))
            os.environ.setdefault("MEM0_TELEMETRY", "false")
            module = await asyncio.to_thread(importlib.import_module, "mem0")
            if self._client is None:
                factory = await asyncio.to_thread(importlib.import_module, "mem0.utils.factory")
                factory.EmbedderFactory.provider_to_class["langchain"] = "app.backend.memory.adapters.OMAIHttpEmbedding"
                config = {
                    "llm": {
                        "provider": "ollama",
                        "config": {"model": self.ollama_model, "ollama_base_url": self.ollama_base_url},
                    },
                    "embedder": {
                        "provider": "langchain",
                        "config": {
                            "model": self.embedding_model,
                            "embedding_dims": self.embedding_dimension,
                            "model_kwargs": {"base_url": self.embedding_url, "timeout": self.request_timeout},
                        },
                    },
                    "vector_store": {
                        "provider": "qdrant",
                        "config": {
                            "collection_name": "omai_mem0",
                            "embedding_model_dims": self.embedding_dimension,
                            "path": str((self.cache_directory / "qdrant").resolve()),
                            "on_disk": True,
                        },
                    },
                    "history_db_path": str((self.cache_directory / "history.db").resolve()),
                }
                self._client = await asyncio.to_thread(module.Memory.from_config, config)
                await self._verify_client()
            self._available = True
        except Exception as exc:
            self._last_initialization_error = exc
            self._available = False
        return self._available

    async def _verify_client(self) -> None:
        client = self._client
        if client is None:
            raise RuntimeError("Mem0 client was not created")
        probe = "omai-stage11-local-health-probe"
        await asyncio.to_thread(
            client.add, probe, user_id="omai-health", run_id="startup", metadata={"health_probe": True}, infer=False
        )
        raw = await asyncio.to_thread(
            client.search, probe, filters={"user_id": "omai-health", "run_id": "startup"}, top_k=5
        )
        items = raw.get("results", raw) if isinstance(raw, dict) else raw
        found = isinstance(items, list) and any(item.get("memory") == probe for item in items if isinstance(item, dict))
        if not found:
            raise RuntimeError("Mem0 add/search health probe failed")
        ids = [item.get("id") for item in items if isinstance(item, dict) and item.get("memory") == probe]
        for memory_id in ids:
            if isinstance(memory_id, str):
                await asyncio.to_thread(client.delete, memory_id)

    async def add(self, record: MemoryRecord) -> None:
        client = await self._get_client()
        if await self._find_item(record.memory_id, record.user_id, record.session_id) is not None:
            return
        await asyncio.to_thread(
            client.add,
            record.content,
            user_id=record.user_id,
            run_id=record.session_id,
            metadata={
                **record.metadata,
                "memory_id": record.memory_id,
                "memory_type": record.memory_type.value,
            },
            infer=False,
        )

    async def search(self, request: MemorySearch) -> list[MemoryRecord]:
        client = await self._get_client()
        raw = await asyncio.to_thread(
            client.search,
            request.query,
            filters=self._filters(request.user_id, request.session_id),
            top_k=request.limit,
        )
        items = raw.get("results", raw) if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            return []
        records: list[MemoryRecord] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_metadata = item.get("metadata")
            metadata: dict[str, str | int | float | bool | None] = {}
            if isinstance(raw_metadata, dict):
                metadata = {
                    str(key): value
                    for key, value in raw_metadata.items()
                    if isinstance(value, str | int | float | bool | type(None))
                }
            content = item.get("memory") or item.get("text")
            memory_id = metadata.get("memory_id") or item.get("id")
            try:
                memory_type = MemoryType(str(metadata.get("memory_type", "semantic")))
            except ValueError:
                memory_type = MemoryType.SEMANTIC
            if isinstance(content, str) and isinstance(memory_id, str):
                records.append(
                    MemoryRecord(
                        memory_id=memory_id,
                        user_id=request.user_id,
                        session_id=request.session_id,
                        memory_type=memory_type,
                        content=content,
                        metadata=metadata,
                    )
                )
        return records

    async def list(self, user_id: str, session_id: str | None, limit: int) -> list[MemoryRecord]:
        client = await self._get_client()
        raw = await asyncio.to_thread(client.get_all, filters=self._filters(user_id, session_id), top_k=limit)
        items = raw.get("results", raw) if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            return []
        records: list[MemoryRecord] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_metadata = item.get("metadata")
            metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
            memory_id = metadata.get("memory_id") or item.get("id")
            content = item.get("memory") or item.get("text")
            try:
                memory_type = MemoryType(str(metadata.get("memory_type", "semantic")))
            except ValueError:
                memory_type = MemoryType.SEMANTIC
            if isinstance(memory_id, str) and isinstance(content, str):
                records.append(
                    MemoryRecord(
                        memory_id=memory_id,
                        user_id=user_id,
                        session_id=session_id,
                        memory_type=memory_type,
                        content=content,
                    )
                )
        return records[:limit]

    async def update(self, record: MemoryRecord) -> None:
        client = await self._get_client()
        item = await self._find_item(record.memory_id, record.user_id, record.session_id)
        if item is None:
            await self.add(record)
            return
        await asyncio.to_thread(client.update, item["id"], text=record.content, metadata=dict(record.metadata))

    async def delete(self, memory_id: str, user_id: str) -> bool:
        client = await self._get_client()
        item = await self._find_item(memory_id, user_id, None)
        if item is None:
            return False
        await asyncio.to_thread(client.delete, item["id"])
        return True

    @staticmethod
    def _filters(user_id: str, session_id: str | None) -> dict[str, str]:
        filters = {"user_id": user_id}
        if session_id is not None:
            filters["run_id"] = session_id
        return filters

    async def _find_item(self, memory_id: str, user_id: str, session_id: str | None) -> dict[str, Any] | None:
        client = await self._get_client()
        raw = await asyncio.to_thread(client.get_all, filters=self._filters(user_id, session_id), top_k=100)
        items = raw.get("results", raw) if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            return None
        return next(
            (
                item
                for item in items
                if isinstance(item, dict)
                and isinstance(item.get("metadata"), dict)
                and item["metadata"].get("memory_id") == memory_id
            ),
            None,
        )

    async def close(self) -> None:
        if self._initialization_task is not None and not self._initialization_task.done():
            self._initialization_task.cancel()
            await asyncio.gather(self._initialization_task, return_exceptions=True)
        self._initialization_task = None
        self._client = None
        self._available = False
        self._state = MemoryStatus.UNAVAILABLE

    async def _get_client(self) -> Any:
        if not self._available:
            raise RuntimeError("Mem0 is unavailable")
        if self._client is None:
            module = await asyncio.to_thread(importlib.import_module, "mem0")
            self._client = await asyncio.to_thread(module.Memory)
        return self._client


class Neo4jGraphAdapter:
    """User-isolated graph storage using parameterized Cypher values only."""

    def __init__(self, uri: str | None, username: str | None, password: str | None, database: str) -> None:
        self.uri = uri
        self.username = username
        self.password = password
        self.database = database
        self._driver: Any | None = None
        self._log = SystemLog("omai.memory.neo4j")

    async def initialize(self) -> bool:
        if not self.uri or not self.username or not self.password:
            return False
        try:
            self._driver = AsyncGraphDatabase.driver(self.uri, auth=(self.username, self.password))
            await self._driver.verify_connectivity()
            async with self._driver.session(database=self.database) as session:
                await session.run("RETURN 1 AS healthy")
                await session.run(
                    "CREATE CONSTRAINT memory_owner IF NOT EXISTS FOR (m:Memory) REQUIRE (m.id, m.user_id) IS UNIQUE"
                )
                await session.run(
                    "CREATE CONSTRAINT entity_owner IF NOT EXISTS FOR (e:Entity) REQUIRE (e.name, e.user_id) IS UNIQUE"
                )
                await session.run("CREATE CONSTRAINT user_id IF NOT EXISTS FOR (u:User) REQUIRE u.id IS UNIQUE")
        except Exception as exc:
            self._log.failure("neo4j_initialization_failed", exc)
            await self.close()
            return False
        return True

    async def upsert_memory(self, record: MemoryRecord, entities: tuple[str, ...]) -> None:
        driver = self._require_driver()
        query = """
        MERGE (u:User {id: $user_id})
        MERGE (m:Memory {id: $memory_id, user_id: $user_id})
        SET m.content = $content, m.type = $memory_type, m.session_id = $session_id,
            m.updated_at = $updated_at
        MERGE (u)-[:OWNS]->(m)
        WITH m
        UNWIND $entities AS entity_name
        MERGE (e:Entity {name: entity_name, user_id: $user_id})
        MERGE (m)-[:MENTIONS]->(e)
        """
        async with driver.session(database=self.database) as session:
            await session.run(
                query,
                user_id=record.user_id,
                memory_id=record.memory_id,
                content=record.content,
                memory_type=record.memory_type.value,
                session_id=record.session_id,
                updated_at=record.updated_at.isoformat(),
                entities=list(entities),
            )

    async def health(self) -> bool:
        if self._driver is None:
            return False
        try:
            async with self._driver.session(database=self.database) as session:
                result = await session.run("RETURN 1 AS healthy")
                record = await result.single()
            return record is not None and record.get("healthy") == 1
        except Exception:
            return False

    async def relate(self, user_id: str, relationship: GraphRelationship) -> None:
        driver = self._require_driver()
        query = """
        MERGE (source:Entity {name: $source, user_id: $user_id})
        MERGE (target:Entity {name: $target, user_id: $user_id})
        MERGE (source)-[link:RELATED_TO {kind: $kind}]->(target)
        SET link.metadata = $metadata
        """
        async with driver.session(database=self.database) as session:
            await session.run(
                query,
                user_id=user_id,
                source=relationship.source,
                target=relationship.target,
                kind=relationship.relationship,
                metadata=dict(relationship.metadata),
            )

    async def search(self, user_id: str, query_text: str, limit: int) -> list[dict[str, object]]:
        driver = self._require_driver()
        query = """
        MATCH (m:Memory {user_id: $user_id})-[:MENTIONS]->(e:Entity {user_id: $user_id})
        WHERE toLower(e.name) CONTAINS toLower($query_text)
           OR toLower(m.content) CONTAINS toLower($query_text)
        RETURN m.id AS memory_id, collect(DISTINCT e.name) AS entities
        LIMIT $limit
        """
        async with driver.session(database=self.database) as session:
            result = await session.run(query, user_id=user_id, query_text=query_text, limit=limit)
            return [dict(record) async for record in result]

    async def delete_memory(self, memory_id: str, user_id: str) -> None:
        driver = self._require_driver()
        query = "MATCH (m:Memory {id: $memory_id, user_id: $user_id}) DETACH DELETE m"
        async with driver.session(database=self.database) as session:
            await session.run(query, memory_id=memory_id, user_id=user_id)

    async def close(self) -> None:
        if self._driver is not None:
            await self._driver.close()
            self._driver = None

    def _require_driver(self) -> Any:
        if self._driver is None:
            raise RuntimeError("Neo4j is unavailable")
        return self._driver


class ExistingRAGAdapter:
    """Delegates semantic operations to the existing Stage 8 service endpoint."""

    def __init__(self, adapter: InferenceAdapter | None, embedding_model: str) -> None:
        self.adapter = adapter
        self.embedding_model = embedding_model

    async def health(self) -> bool:
        if self.adapter is None:
            return False
        try:
            payload = await self.adapter.health()
        except Exception:
            return False
        return payload.get("can_accept") is True

    async def embed(self, request_id: str, texts: list[str]) -> list[list[float]] | None:
        if self.adapter is None:
            return None
        payload = await self.adapter.invoke(
            "/v1/embeddings", {"request_id": request_id, "texts": texts, "model": self.embedding_model}
        )
        vectors = payload.get("vectors")
        if not isinstance(vectors, list):
            return None
        return [list(map(float, vector)) for vector in vectors if isinstance(vector, list)]
