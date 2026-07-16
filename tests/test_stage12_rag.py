"""Focused Stage 12 tests with no external services or model downloads."""

import asyncio
import math
from pathlib import Path
from typing import Any

import pytest

from app.backend.rag.contracts import IngestionStatus, RAGSearchRequest
from app.backend.rag.ingestion import (
    DocumentChunker,
    DocumentIngestionService,
    DocumentSecurityError,
    EmbeddingBatchClient,
    ParserRegistry,
    RAGStateStore,
)
from app.backend.rag.service import RAGService


class FakeVectorStore:
    def __init__(self) -> None:
        self.points: dict[str, tuple[list[float], dict[str, object]]] = {}

    async def ensure_collection(self) -> None:
        return None

    async def collection_health(self) -> bool:
        return True

    async def upsert_vectors(self, points: Any) -> None:
        for point_id, vector, payload in points:
            self.points[point_id] = (vector, payload)

    async def search_vectors(
        self, vector: list[float], filters: dict[str, object], limit: int
    ) -> list[dict[str, object]]:
        del vector
        return [
            {"id": key, "score": 0.9, "payload": payload}
            for key, (_, payload) in self.points.items()
            if all(payload.get(name) == value for name, value in filters.items())
        ][:limit]

    async def delete_vectors(self, point_ids: Any) -> None:
        for point_id in point_ids:
            self.points.pop(point_id, None)

    async def delete_document(self, document_id: str, user_id: str) -> None:
        self.points = {
            key: value
            for key, value in self.points.items()
            if not (value[1].get("document_id") == document_id and value[1].get("user_id") == user_id)
        }

    async def get_document_chunks(self, document_id: str, user_id: str) -> list[dict[str, object]]:
        return [
            {"id": key, "payload": payload}
            for key, (_, payload) in self.points.items()
            if payload.get("document_id") == document_id and payload.get("user_id") == user_id
        ]

    async def count_vectors(self) -> int:
        return len(self.points)

    async def graceful_shutdown(self) -> None:
        return None


class FakeEmbeddingAdapter:
    def __init__(self, dimension: int = 384, fail: int = 0, invalid: str | None = None) -> None:
        self.dimension = dimension
        self.fail = fail
        self.invalid = invalid
        self.calls = 0

    async def health(self) -> bool:
        return True

    async def embed(self, request_id: str, texts: list[str]) -> list[list[float]] | None:
        del request_id
        self.calls += 1
        if self.calls <= self.fail:
            raise RuntimeError("offline")
        if self.invalid == "dimension":
            return [[0.1] * 383 for _ in texts]
        if self.invalid == "finite":
            return [[math.nan] * self.dimension for _ in texts]
        return [[0.1] * self.dimension for _ in texts]


def build(tmp_path: Path) -> tuple[DocumentIngestionService, FakeVectorStore, RAGStateStore, EmbeddingBatchClient]:
    vector = FakeVectorStore()
    state = RAGStateStore(tmp_path / "rag.sqlite3")
    embeddings = EmbeddingBatchClient(FakeEmbeddingAdapter(), 384, 2, 2)  # type: ignore[arg-type]
    ingestion = DocumentIngestionService(
        vector, embeddings, state, DocumentChunker(120, 20, 10), [tmp_path.resolve()], 10_000, 8, 1
    )
    return ingestion, vector, state, embeddings


def test_parser_registry_text_markdown_json_csv_and_code() -> None:
    registry = ParserRegistry()
    for filename, data in [
        ("a.txt", b"hello"),
        ("a.md", b"# Heading\ntext"),
        ("a.py", b"print('x')"),
        ("a.json", b'{"a":1}'),
        ("a.csv", b"a,b\n1,2"),
    ]:
        parser, text = registry.parse(filename, data)
        assert parser and text


def test_parser_rejects_empty_malformed_and_unsupported() -> None:
    registry = ParserRegistry()
    with pytest.raises(ValueError):
        registry.parse("a.txt", b"")
    with pytest.raises(ValueError):
        registry.parse("a.json", b"{")
    with pytest.raises(ValueError):
        registry.parse("a.exe", b"binary")


def test_markdown_chunking_is_deterministic_and_preserves_sections() -> None:
    chunker = DocumentChunker(80, 10, 5)
    one = chunker.split("doc", "a.md", "# One\n" + "alpha " * 30, {"user_id": "u"})
    two = chunker.split("doc", "a.md", "# One\n" + "alpha " * 30, {"user_id": "u"})
    assert [item.chunk_id for item in one] == [item.chunk_id for item in two]
    assert one[0].section == "One"


@pytest.mark.parametrize("invalid", ["dimension", "finite"])
def test_embedding_validation(invalid: str) -> None:
    async def scenario() -> None:
        client = EmbeddingBatchClient(FakeEmbeddingAdapter(invalid=invalid), 384, 2, 0)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            await client.embed("id", ["text"])

    asyncio.run(scenario())


def test_embedding_batches_and_retries() -> None:
    async def scenario() -> None:
        adapter = FakeEmbeddingAdapter(fail=1)
        client = EmbeddingBatchClient(adapter, 384, 2, 2)  # type: ignore[arg-type]
        assert len(await client.embed("id", ["a", "b", "c"])) == 3
        assert adapter.calls == 3

    asyncio.run(scenario())


def test_security_blocks_secrets_and_path_traversal(tmp_path: Path) -> None:
    ingestion, _, _, _ = build(tmp_path)
    with pytest.raises(DocumentSecurityError):
        ingestion._validate_name(".env")
    with pytest.raises(DocumentSecurityError):
        ingestion._validate_name("private.key")
    with pytest.raises(DocumentSecurityError):
        ingestion.validate_path(tmp_path.parent / "outside.txt")


def test_ingest_search_duplicate_isolation_and_delete(tmp_path: Path) -> None:
    async def scenario() -> None:
        ingestion, vector, state, embeddings = build(tmp_path)
        await state.initialize()
        await ingestion.initialize()
        record = await ingestion.ingest_text("The launch code is BLUE-384.", "unit", "u1", "s1")
        await ingestion.queue.join()
        complete = await ingestion.get_ingestion_status(record.document_id, "u1")
        assert complete and complete.status is IngestionStatus.COMPLETE
        duplicate = await ingestion.ingest_text("The launch code is BLUE-384.", "unit", "u1", "s1")
        assert duplicate.status is IngestionStatus.SKIPPED_DUPLICATE
        service = RAGService(vector, embeddings, ingestion, state, 500)
        results = await service.retrieve(RAGSearchRequest(query="launch code", user_id="u1", session_id="s1"))
        assert results[0].similarity_score == 0.9 and "BLUE-384" in results[0].content
        assert not await service.retrieve(RAGSearchRequest(query="launch code", user_id="u2", session_id="s1"))
        assert not await service.retrieve(RAGSearchRequest(query="launch code", user_id="u1", session_id="other"))
        assert service.cite_sources(results)[0]["document_id"] == record.document_id
        await ingestion.delete_document(record.document_id, "u1")
        assert not vector.points
        await ingestion.shutdown()

    asyncio.run(scenario())


def test_partial_directory_failure_and_cancellation(tmp_path: Path) -> None:
    async def scenario() -> None:
        ingestion, _, state, _ = build(tmp_path)
        await state.initialize()
        await ingestion.initialize()
        (tmp_path / "good.txt").write_text("useful content")
        (tmp_path / "bad.json").write_text("{")
        records = await ingestion.ingest_directory(tmp_path, "u1")
        assert len(records) == 2
        assert await ingestion.cancel_ingestion(records[0].document_id, "u1")
        await ingestion.queue.join()
        statuses = [await ingestion.get_ingestion_status(item.document_id, "u1") for item in records]
        assert any(item and item.status in {IngestionStatus.COMPLETE, IngestionStatus.CANCELLED} for item in statuses)
        assert any(item and item.status is IngestionStatus.FAILED for item in statuses)
        await ingestion.shutdown()

    asyncio.run(scenario())
