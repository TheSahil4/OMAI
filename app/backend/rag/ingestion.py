"""Safe document parsing, chunking, durable job state, and bounded ingestion."""

import asyncio
import csv
import hashlib
import io
import json
import math
import mimetypes
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter
from pypdf import PdfReader

from app.backend.core.system_log import SystemLog
from app.backend.memory.adapters import ExistingRAGAdapter
from app.backend.rag.contracts import DocumentChunk, DocumentRecord, IngestionStatus
from app.backend.rag.vector_store import VectorStore

TEXT_EXTENSIONS = {".txt", ".py", ".js", ".ts", ".tsx", ".java", ".html", ".css", ".sql"}
SUPPORTED_EXTENSIONS = TEXT_EXTENSIONS | {".md", ".pdf", ".json", ".csv"}
BLOCKED_NAMES = {".env", ".env.local", "credentials", "credentials.json"}
BLOCKED_SUFFIXES = {".key", ".pem", ".p12", ".pfx", ".crt"}
BLOCKED_PARTS = {".git", ".venv", "venv", "node_modules", "dist", "build", ".cache", "__pycache__"}


class DocumentSecurityError(ValueError):
    pass


class ParserRegistry:
    def __init__(self) -> None:
        self.parsers: dict[str, tuple[str, Callable[[bytes], str]]] = {
            **{extension: ("utf8-text", self._text) for extension in TEXT_EXTENSIONS},
            ".md": ("markdown", self._text),
            ".json": ("json", self._json),
            ".csv": ("csv", self._csv),
            ".pdf": ("pypdf", self._pdf),
        }

    def parse(self, filename: str, data: bytes) -> tuple[str, str]:
        extension = Path(filename).suffix.casefold()
        if extension not in self.parsers:
            raise ValueError("Unsupported document format")
        parser_name, parser = self.parsers[extension]
        text = parser(data).replace("\x00", "").replace("\r\n", "\n").strip()
        if not text:
            raise ValueError("Document contains no extractable text")
        return parser_name, text

    @staticmethod
    def _text(data: bytes) -> str:
        return data.decode("utf-8-sig")

    @staticmethod
    def _json(data: bytes) -> str:
        return json.dumps(json.loads(data.decode("utf-8-sig")), ensure_ascii=False, indent=2)

    @staticmethod
    def _csv(data: bytes) -> str:
        rows = csv.reader(io.StringIO(data.decode("utf-8-sig")))
        return "\n".join(" | ".join(cell.strip() for cell in row) for row in rows)

    @staticmethod
    def _pdf(data: bytes) -> str:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("Encrypted PDFs are not supported")
        return "\n\n".join(page.extract_text() or "" for page in reader.pages)


class DocumentChunker:
    def __init__(self, chunk_size: int, overlap: int, minimum: int) -> None:
        if overlap >= chunk_size:
            raise ValueError("Chunk overlap must be smaller than chunk size")
        self.chunk_size = chunk_size
        self.overlap = overlap
        self.minimum = minimum

    def split(self, document_id: str, filename: str, text: str, metadata: dict[str, Any]) -> list[DocumentChunk]:
        sections: list[tuple[str | None, str]] = []
        if Path(filename).suffix.casefold() == ".md":
            markdown = MarkdownHeaderTextSplitter(
                [("#", "heading_1"), ("##", "heading_2"), ("###", "heading_3")], strip_headers=False
            ).split_text(text)
            sections = [
                (
                    str(
                        item.metadata.get("heading_3")
                        or item.metadata.get("heading_2")
                        or item.metadata.get("heading_1")
                        or ""
                    )
                    or None,
                    item.page_content,
                )
                for item in markdown
            ]
        else:
            sections = [(None, text)]
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=self.chunk_size,
            chunk_overlap=self.overlap,
            separators=["\n\n", "\nclass ", "\ndef ", "\n", ". ", " ", ""],
        )
        chunks: list[DocumentChunk] = []
        for section, content in sections:
            for part in splitter.split_text(content):
                normalized = part.strip()
                if len(normalized) < self.minimum and chunks:
                    previous = chunks[-1]
                    merged = f"{previous.content}\n{normalized}"
                    chunks[-1] = previous.model_copy(
                        update={
                            "content": merged,
                            "character_count": len(merged),
                            "estimated_token_count": max(1, math.ceil(len(merged) / 4)),
                            "checksum": hashlib.sha256(merged.encode()).hexdigest(),
                        }
                    )
                    continue
                index = len(chunks)
                checksum = hashlib.sha256(normalized.encode()).hexdigest()
                chunk_id = str(uuid5(NAMESPACE_URL, f"{document_id}:{index}:{checksum}"))
                chunks.append(
                    DocumentChunk(
                        chunk_id=chunk_id,
                        document_id=document_id,
                        index=index,
                        content=normalized,
                        character_count=len(normalized),
                        estimated_token_count=max(1, math.ceil(len(normalized) / 4)),
                        section=section,
                        checksum=checksum,
                        metadata=metadata,
                    )
                )
        return chunks


class EmbeddingBatchClient:
    def __init__(self, adapter: ExistingRAGAdapter, dimension: int, batch_size: int, retries: int) -> None:
        self.adapter = adapter
        self.dimension = dimension
        self.batch_size = batch_size
        self.retries = retries
        self._semaphore = asyncio.Semaphore(1)

    async def health(self) -> bool:
        return await self.adapter.health()

    async def embed(self, request_id: str, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        async with self._semaphore:
            for offset in range(0, len(texts), self.batch_size):
                batch = texts[offset : offset + self.batch_size]
                for attempt in range(self.retries + 1):
                    try:
                        result = await self.adapter.embed(f"{request_id}:{offset}", batch)
                        if result is None or len(result) != len(batch):
                            raise ValueError("Embedding service returned the wrong batch size")
                        if any(
                            len(vector) != self.dimension or not all(math.isfinite(value) for value in vector)
                            for vector in result
                        ):
                            raise ValueError("Embedding service returned an invalid vector")
                        vectors.extend(result)
                        break
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        if attempt >= self.retries:
                            raise
                        await asyncio.sleep(min(0.25 * 2**attempt, 2.0))
        return vectors


class RAGStateStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    async def initialize(self) -> None:
        await asyncio.to_thread(self._initialize)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS rag_documents (document_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, "
                "session_id TEXT, workspace_id TEXT NOT NULL, checksum TEXT NOT NULL, indexing_checksum TEXT NOT NULL, "
                "status TEXT NOT NULL, record_json TEXT NOT NULL, "
                "UNIQUE(user_id, workspace_id, checksum, indexing_checksum))"
            )

    async def save(self, record: DocumentRecord) -> None:
        await asyncio.to_thread(self._save, record)

    def _save(self, record: DocumentRecord) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO rag_documents VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record.document_id,
                    record.user_id,
                    record.session_id,
                    record.workspace_id,
                    record.checksum,
                    record.indexing_checksum,
                    record.status.value,
                    record.model_dump_json(),
                ),
            )

    async def duplicate(
        self, user_id: str, workspace_id: str, checksum: str, indexing_checksum: str
    ) -> DocumentRecord | None:
        return await asyncio.to_thread(self._duplicate, user_id, workspace_id, checksum, indexing_checksum)

    def _duplicate(
        self, user_id: str, workspace_id: str, checksum: str, indexing_checksum: str
    ) -> DocumentRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT record_json FROM rag_documents WHERE user_id=? AND workspace_id=? "
                "AND checksum=? AND indexing_checksum=? AND status='COMPLETE'",
                (user_id, workspace_id, checksum, indexing_checksum),
            ).fetchone()
        return DocumentRecord.model_validate_json(row[0]) if row else None

    async def get(self, document_id: str, user_id: str) -> DocumentRecord | None:
        return await asyncio.to_thread(self._get, document_id, user_id)

    def _get(self, document_id: str, user_id: str) -> DocumentRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT record_json FROM rag_documents WHERE document_id=? AND user_id=?", (document_id, user_id)
            ).fetchone()
        return DocumentRecord.model_validate_json(row[0]) if row else None

    async def list_records(self, user_id: str) -> list[DocumentRecord]:
        return await asyncio.to_thread(self._list_records, user_id)

    def _list_records(self, user_id: str) -> list[DocumentRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT record_json FROM rag_documents WHERE user_id=? ORDER BY rowid DESC", (user_id,)
            ).fetchall()
        return [DocumentRecord.model_validate_json(row[0]) for row in rows]

    async def delete(self, document_id: str, user_id: str) -> None:
        await asyncio.to_thread(self._delete, document_id, user_id)

    def _delete(self, document_id: str, user_id: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM rag_documents WHERE document_id=? AND user_id=?", (document_id, user_id))

    async def statistics(self) -> dict[str, int]:
        return await asyncio.to_thread(self._statistics)

    def _statistics(self) -> dict[str, int]:
        with self._connect() as connection:
            rows = connection.execute("SELECT status, COUNT(*) count FROM rag_documents GROUP BY status").fetchall()
        counts = {str(row[0]): int(row[1]) for row in rows}
        return {
            "documents": sum(counts.values()),
            "failed": counts.get("FAILED", 0),
            "pending": sum(
                counts.get(state, 0) for state in ("PENDING", "PARSING", "CHUNKING", "EMBEDDING", "INDEXING")
            ),
        }


class DocumentIngestionService:
    def __init__(
        self,
        vector_store: VectorStore,
        embeddings: EmbeddingBatchClient,
        state: RAGStateStore,
        chunker: DocumentChunker,
        approved_roots: list[Path],
        max_file_bytes: int,
        queue_size: int,
        workers: int,
    ) -> None:
        self.vector_store = vector_store
        self.embeddings = embeddings
        self.state = state
        self.chunker = chunker
        self.approved_roots = approved_roots
        self.max_file_bytes = max_file_bytes
        self.parsers = ParserRegistry()
        self.queue: asyncio.Queue[tuple[DocumentRecord, bytes]] = asyncio.Queue(maxsize=queue_size)
        self.worker_count = workers
        self._workers: list[asyncio.Task[None]] = []
        self._cancelled: set[str] = set()
        self.log = SystemLog("omai.rag.ingestion")

    async def initialize(self) -> None:
        await self.state.initialize()
        self._workers = [asyncio.create_task(self._worker(), name=f"rag-worker-{i}") for i in range(self.worker_count)]

    def _validate_name(self, filename: str) -> None:
        path = Path(filename)
        if path.name.casefold() in BLOCKED_NAMES or path.suffix.casefold() in BLOCKED_SUFFIXES:
            raise DocumentSecurityError("Sensitive file type is blocked")
        if any(part.casefold() in BLOCKED_PARTS for part in path.parts):
            raise DocumentSecurityError("Excluded path is blocked")
        if path.suffix.casefold() not in SUPPORTED_EXTENSIONS:
            raise ValueError("Unsupported document format")

    def validate_path(self, path: Path) -> Path:
        resolved = path.resolve()
        if not any(resolved == root or root in resolved.parents for root in self.approved_roots):
            raise DocumentSecurityError("Path is outside approved roots")
        self._validate_name(str(resolved))
        return resolved

    async def ingest_file(
        self, path: Path, user_id: str, session_id: str | None = None, workspace_id: str = "default"
    ) -> DocumentRecord:
        resolved = self.validate_path(path)
        return await self.ingest_text_bytes(
            resolved.read_bytes(), resolved.name, str(resolved), user_id, session_id, workspace_id
        )

    async def ingest_directory(
        self, path: Path, user_id: str, session_id: str | None = None, workspace_id: str = "default"
    ) -> list[DocumentRecord]:
        root = self.validate_path(path / "placeholder.txt").parent
        results: list[DocumentRecord] = []
        for candidate in root.rglob("*"):
            if candidate.is_file() and candidate.suffix.casefold() in SUPPORTED_EXTENSIONS:
                try:
                    results.append(await self.ingest_file(candidate, user_id, session_id, workspace_id))
                except (ValueError, OSError):
                    continue
        return results

    async def ingest_text(
        self,
        text: str,
        source: str,
        user_id: str,
        session_id: str | None = None,
        workspace_id: str = "default",
        filename: str = "document.txt",
    ) -> DocumentRecord:
        return await self.ingest_text_bytes(text.encode(), filename, source, user_id, session_id, workspace_id)

    async def ingest_text_bytes(
        self, data: bytes, filename: str, source: str, user_id: str, session_id: str | None, workspace_id: str
    ) -> DocumentRecord:
        self._validate_name(filename)
        if len(data) > self.max_file_bytes:
            raise ValueError("Document exceeds configured size limit")
        checksum = hashlib.sha256(data).hexdigest()
        indexing_checksum = hashlib.sha256(
            f"{self.chunker.chunk_size}:{self.chunker.overlap}:{self.embeddings.dimension}".encode()
        ).hexdigest()
        duplicate = await self.state.duplicate(user_id, workspace_id, checksum, indexing_checksum)
        if duplicate is not None:
            return duplicate.model_copy(update={"status": IngestionStatus.SKIPPED_DUPLICATE})
        document_id = str(uuid5(NAMESPACE_URL, f"{user_id}:{workspace_id}:{source}:{checksum}"))
        record = DocumentRecord(
            document_id=document_id,
            source=source,
            user_id=user_id,
            session_id=session_id,
            workspace_id=workspace_id,
            filename=filename,
            mime_type=mimetypes.guess_type(filename)[0] or "text/plain",
            checksum=checksum,
            indexing_checksum=indexing_checksum,
            size=len(data),
        )
        await self.state.save(record)
        await self.queue.put((record, data))
        return record

    async def _worker(self) -> None:
        while True:
            record, data = await self.queue.get()
            try:
                await self._process(record, data)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self.state.save(
                    record.model_copy(update={"status": IngestionStatus.FAILED, "error": str(exc)[:1_000]})
                )
                self.log.failure("document_ingestion_failed", exc, metadata={"document_id": record.document_id})
            finally:
                self.queue.task_done()

    async def _process(self, record: DocumentRecord, data: bytes) -> None:
        if record.document_id in self._cancelled:
            await self.state.save(record.model_copy(update={"status": IngestionStatus.CANCELLED}))
            return
        record = record.model_copy(update={"status": IngestionStatus.PARSING})
        await self.state.save(record)
        parser, text = await asyncio.wait_for(asyncio.to_thread(self.parsers.parse, record.filename, data), 30)
        record = record.model_copy(update={"status": IngestionStatus.CHUNKING, "parser": parser})
        await self.state.save(record)
        safe_metadata: dict[str, Any] = {
            "user_id": record.user_id,
            "session_id": record.session_id or "",
            "workspace_id": record.workspace_id,
            "document_id": record.document_id,
            "filename": record.filename,
            "source": record.source,
            "source_type": Path(record.filename).suffix.casefold(),
            "version": record.version,
            "access_scope": "private",
        }
        chunks = self.chunker.split(record.document_id, record.filename, text, safe_metadata)
        if record.document_id in self._cancelled:
            await self.state.save(record.model_copy(update={"status": IngestionStatus.CANCELLED}))
            return
        record = record.model_copy(update={"status": IngestionStatus.EMBEDDING, "chunk_count": len(chunks)})
        await self.state.save(record)
        vectors = await self.embeddings.embed(record.document_id, [chunk.content for chunk in chunks])
        record = record.model_copy(update={"status": IngestionStatus.INDEXING})
        await self.state.save(record)
        await self.vector_store.delete_document(record.document_id, record.user_id)
        indexed_at = datetime.now(UTC)
        await self.vector_store.upsert_vectors(
            [
                (
                    chunk.chunk_id,
                    vector,
                    {
                        **chunk.metadata,
                        "chunk_id": chunk.chunk_id,
                        "chunk_index": chunk.index,
                        "content": chunk.content,
                        "section": chunk.section or "",
                        "checksum": chunk.checksum,
                        "indexed_at": indexed_at.isoformat(),
                    },
                )
                for chunk, vector in zip(chunks, vectors, strict=True)
            ]
        )
        await self.state.save(record.model_copy(update={"status": IngestionStatus.COMPLETE, "indexed_at": indexed_at}))

    async def reindex_document(self, document_id: str, user_id: str) -> DocumentRecord:
        record = await self.state.get(document_id, user_id)
        if record is None or not Path(record.source).is_file():
            raise KeyError("Document cannot be reindexed")
        await self.delete_document(document_id, user_id)
        return await self.ingest_file(Path(record.source), user_id, record.session_id, record.workspace_id)

    async def delete_document(self, document_id: str, user_id: str) -> None:
        await self.vector_store.delete_document(document_id, user_id)
        await self.state.delete(document_id, user_id)

    async def get_ingestion_status(self, document_id: str, user_id: str) -> DocumentRecord | None:
        return await self.state.get(document_id, user_id)

    async def cancel_ingestion(self, document_id: str, user_id: str) -> bool:
        if await self.state.get(document_id, user_id) is None:
            return False
        self._cancelled.add(document_id)
        return True

    async def shutdown(self) -> None:
        for worker in self._workers:
            worker.cancel()
        await asyncio.gather(*self._workers, return_exceptions=True)
