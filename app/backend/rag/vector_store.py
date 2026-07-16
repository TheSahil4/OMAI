"""Application-scoped vector-store contract and Qdrant implementation."""

from collections.abc import Sequence
from typing import Protocol
from uuid import UUID, uuid5

from qdrant_client import AsyncQdrantClient, models

POINT_NAMESPACE = UUID("967d21e5-6e5e-4eb3-9f35-b50c937a6433")


class VectorStore(Protocol):
    async def ensure_collection(self) -> None: ...
    async def collection_health(self) -> bool: ...
    async def upsert_vectors(self, points: Sequence[tuple[str, list[float], dict[str, object]]]) -> None: ...
    async def search_vectors(
        self, vector: list[float], filters: dict[str, object], limit: int
    ) -> list[dict[str, object]]: ...
    async def delete_vectors(self, point_ids: Sequence[str]) -> None: ...
    async def delete_document(self, document_id: str, user_id: str) -> None: ...
    async def get_document_chunks(self, document_id: str, user_id: str) -> list[dict[str, object]]: ...
    async def count_vectors(self) -> int: ...
    async def graceful_shutdown(self) -> None: ...


class QdrantVectorStore:
    def __init__(self, url: str, collection_name: str, dimension: int, client: AsyncQdrantClient | None = None) -> None:
        self.url = url
        self.collection_name = collection_name
        self.dimension = dimension
        self.client = client or AsyncQdrantClient(url=url, timeout=10, check_compatibility=False)

    async def create_collection(self) -> None:
        await self.client.create_collection(
            self.collection_name,
            vectors_config=models.VectorParams(size=self.dimension, distance=models.Distance.COSINE),
        )
        for field in ("user_id", "session_id", "workspace_id", "document_id", "chunk_id"):
            await self.client.create_payload_index(
                self.collection_name, field, field_schema=models.PayloadSchemaType.KEYWORD, wait=True
            )

    async def ensure_collection(self) -> None:
        if not await self.client.collection_exists(self.collection_name):
            await self.create_collection()
            return
        info = await self.client.get_collection(self.collection_name)
        vectors = info.config.params.vectors
        if not isinstance(vectors, models.VectorParams):
            raise RuntimeError("Qdrant collection must use a single dense vector")
        if vectors.size != self.dimension or vectors.distance != models.Distance.COSINE:
            raise RuntimeError("Qdrant collection vector configuration is incompatible")

    async def collection_health(self) -> bool:
        try:
            await self.ensure_collection()
            probe_id = str(uuid5(POINT_NAMESPACE, "health-probe"))
            await self.upsert_vectors(
                [(probe_id, [1.0] + [0.0] * (self.dimension - 1), {"health_probe": True, "user_id": "health"})]
            )
            found = await self.search_vectors(
                [1.0] + [0.0] * (self.dimension - 1), {"user_id": "health", "health_probe": True}, 1
            )
            await self.delete_vectors([probe_id])
            return bool(found)
        except Exception:
            return False

    async def upsert_vectors(self, points: Sequence[tuple[str, list[float], dict[str, object]]]) -> None:
        if not points:
            return
        for _, vector, _ in points:
            if len(vector) != self.dimension:
                raise ValueError(f"Expected {self.dimension}-dimensional vector")
        await self.client.upsert(
            self.collection_name,
            points=[
                models.PointStruct(id=str(uuid5(POINT_NAMESPACE, point_id)), vector=vector, payload=payload)
                for point_id, vector, payload in points
            ],
            wait=True,
        )

    @staticmethod
    def _filter(filters: dict[str, object]) -> models.Filter:
        conditions: list[models.Condition] = []
        for key, value in filters.items():
            if not isinstance(value, str | int | bool):
                raise TypeError("Qdrant filter values must be scalar")
            conditions.append(models.FieldCondition(key=key, match=models.MatchValue(value=value)))
        return models.Filter(must=conditions)

    async def search_vectors(
        self, vector: list[float], filters: dict[str, object], limit: int
    ) -> list[dict[str, object]]:
        if len(vector) != self.dimension:
            raise ValueError(f"Expected {self.dimension}-dimensional vector")
        response = await self.client.query_points(
            self.collection_name,
            query=vector,
            query_filter=self._filter(filters),
            limit=limit,
            with_payload=True,
        )
        return [
            {"id": str(point.id), "score": float(point.score), "payload": dict(point.payload or {})}
            for point in response.points
        ]

    async def delete_vectors(self, point_ids: Sequence[str]) -> None:
        ids: list[models.ExtendedPointId] = [str(uuid5(POINT_NAMESPACE, point_id)) for point_id in point_ids]
        if ids:
            await self.client.delete(self.collection_name, models.PointIdsList(points=ids), wait=True)

    async def delete_document(self, document_id: str, user_id: str) -> None:
        await self.client.delete(
            self.collection_name,
            models.FilterSelector(filter=self._filter({"document_id": document_id, "user_id": user_id})),
            wait=True,
        )

    async def get_document_chunks(self, document_id: str, user_id: str) -> list[dict[str, object]]:
        points, _ = await self.client.scroll(
            self.collection_name,
            scroll_filter=self._filter({"document_id": document_id, "user_id": user_id}),
            limit=10_000,
            with_payload=True,
        )
        return [{"id": str(point.id), "payload": dict(point.payload or {})} for point in points]

    async def count_vectors(self) -> int:
        result = await self.client.count(self.collection_name, exact=True)
        return result.count

    async def recreate_index_only(self, confirmed: bool = False) -> None:
        if not confirmed:
            raise ValueError("Explicit confirmation is required")
        await self.client.delete_collection(self.collection_name)
        await self.create_collection()

    async def graceful_shutdown(self) -> None:
        await self.client.close()
