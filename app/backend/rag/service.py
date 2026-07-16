"""Stage 12 retrieval pipeline and health aggregation."""

from app.backend.rag.contracts import RAGHealth, RAGResult, RAGSearchRequest
from app.backend.rag.ingestion import DocumentIngestionService, EmbeddingBatchClient, RAGStateStore
from app.backend.rag.vector_store import VectorStore


class RAGService:
    def __init__(
        self,
        vector_store: VectorStore,
        embeddings: EmbeddingBatchClient,
        ingestion: DocumentIngestionService,
        state: RAGStateStore,
        max_context_characters: int,
    ) -> None:
        self.vector_store = vector_store
        self.embeddings = embeddings
        self.ingestion = ingestion
        self.state = state
        self.max_context_characters = max_context_characters
        self._qdrant_ready = False
        self._embedding_ready = False

    async def initialize(self) -> None:
        await self.vector_store.ensure_collection()
        await self.ingestion.initialize()
        self._qdrant_ready = await self.vector_store.collection_health()
        self._embedding_ready = await self.embeddings.health()

    async def similarity_search(self, request: RAGSearchRequest) -> list[RAGResult]:
        vector = (await self.embeddings.embed(f"rag-query:{request.user_id}", [request.query]))[0]
        filters: dict[str, object] = {"user_id": request.user_id, "workspace_id": request.workspace_id}
        if request.session_id is not None:
            filters["session_id"] = request.session_id
        raw = await self.vector_store.search_vectors(vector, filters, request.limit * 2)
        results: list[RAGResult] = []
        seen: set[str] = set()
        allowed = set(request.document_ids)
        for item in raw:
            payload = item.get("payload")
            if not isinstance(payload, dict):
                continue
            document_id = str(payload.get("document_id", ""))
            chunk_id = str(payload.get("chunk_id", ""))
            if not document_id or not chunk_id or chunk_id in seen or (allowed and document_id not in allowed):
                continue
            seen.add(chunk_id)
            safe_metadata = {
                str(key): value
                for key, value in payload.items()
                if isinstance(value, str | int | float | bool | type(None)) and key != "content"
            }
            raw_score = item.get("score", 0.0)
            score = float(raw_score) if isinstance(raw_score, str | int | float) else 0.0
            results.append(
                RAGResult(
                    document_id=document_id,
                    chunk_id=chunk_id,
                    content=str(payload.get("content", "")),
                    similarity_score=score,
                    filename=str(payload.get("filename", "")),
                    source=str(payload.get("source", "")),
                    section=str(payload.get("section")) or None,
                    metadata=safe_metadata,
                )
            )
            if len(results) >= request.limit:
                break
        return results

    async def retrieve(self, request: RAGSearchRequest) -> list[RAGResult]:
        return await self.similarity_search(request)

    async def filter_by_metadata(self, request: RAGSearchRequest) -> list[RAGResult]:
        return await self.similarity_search(request)

    async def rerank(self, query: str, results: list[RAGResult]) -> list[RAGResult]:
        del query
        return results

    def build_context(self, results: list[RAGResult]) -> str:
        sections: list[str] = []
        length = 0
        for result in results:
            block = f"[Source: {result.filename}; chunk: {result.chunk_id}]\n{result.content}"
            if length + len(block) > self.max_context_characters:
                break
            sections.append(block)
            length += len(block)
        return "\n\n".join(sections)

    @staticmethod
    def cite_sources(results: list[RAGResult]) -> list[dict[str, str]]:
        return [
            {
                "document_id": result.document_id,
                "chunk_id": result.chunk_id,
                "filename": result.filename,
                "source": result.source,
            }
            for result in results
        ]

    async def health(self) -> RAGHealth:
        self._qdrant_ready = await self.vector_store.collection_health()
        self._embedding_ready = await self.embeddings.health()
        statistics = await self.state.statistics()
        chunks = await self.vector_store.count_vectors() if self._qdrant_ready else 0
        ready = self._qdrant_ready and self._embedding_ready
        return RAGHealth(
            rag_service="READY" if ready else "DEGRADED",
            qdrant="READY" if self._qdrant_ready else "DEGRADED",
            embeddings="READY" if self._embedding_ready else "DEGRADED",
            vector_dimension=self.embeddings.dimension,
            ingestion_queue="READY" if not self.ingestion.queue.full() else "BUSY",
            indexed_documents=statistics["documents"],
            indexed_chunks=chunks,
            failed_jobs=statistics["failed"],
            pending_jobs=statistics["pending"],
        )

    async def shutdown(self) -> None:
        await self.ingestion.shutdown()
        await self.vector_store.graceful_shutdown()
