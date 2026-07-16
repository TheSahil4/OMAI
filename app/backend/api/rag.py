"""Minimal secure Stage 12 ingestion and retrieval API."""

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field

from app.backend.rag.bootstrap import get_rag_service
from app.backend.rag.contracts import DocumentRecord, RAGHealth, RAGResult, RAGSearchRequest
from app.backend.rag.ingestion import DocumentSecurityError

router = APIRouter(prefix="/api/v1/rag", tags=["rag"])


class APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TextIngestionRequest(APIModel):
    text: str = Field(min_length=1, max_length=2_000_000)
    source: str = Field(min_length=1, max_length=1_024)
    filename: str = Field(default="document.txt", min_length=1, max_length=256)
    user_id: str = Field(min_length=1, max_length=128)
    session_id: str | None = Field(default=None, max_length=128)
    workspace_id: str = Field(default="default", min_length=1, max_length=128)


class PathIngestionRequest(APIModel):
    path: str = Field(min_length=1, max_length=4_096)
    user_id: str = Field(min_length=1, max_length=128)
    session_id: str | None = Field(default=None, max_length=128)
    workspace_id: str = Field(default="default", min_length=1, max_length=128)


@router.post("/documents/text", response_model=DocumentRecord, status_code=status.HTTP_202_ACCEPTED)
async def ingest_text(request: TextIngestionRequest) -> DocumentRecord:
    return await get_rag_service().ingestion.ingest_text(
        request.text, request.source, request.user_id, request.session_id, request.workspace_id, request.filename
    )


@router.post("/documents/upload", response_model=DocumentRecord, status_code=status.HTTP_202_ACCEPTED)
async def ingest_upload(
    user_id: str,
    file: Annotated[UploadFile, File()],
    session_id: str | None = None,
    workspace_id: str = "default",
) -> DocumentRecord:
    filename = Path(file.filename or "upload").name
    data = await file.read()
    try:
        return await get_rag_service().ingestion.ingest_text_bytes(
            data, filename, f"upload:{filename}", user_id, session_id, workspace_id
        )
    except (ValueError, DocumentSecurityError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/documents/path", response_model=list[DocumentRecord], status_code=status.HTTP_202_ACCEPTED)
async def ingest_path(request: PathIngestionRequest) -> list[DocumentRecord]:
    try:
        path = Path(request.path)
        if path.is_dir():
            return await get_rag_service().ingestion.ingest_directory(
                path, request.user_id, request.session_id, request.workspace_id
            )
        return [
            await get_rag_service().ingestion.ingest_file(
                path, request.user_id, request.session_id, request.workspace_id
            )
        ]
    except (ValueError, OSError, DocumentSecurityError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/documents/{document_id}", response_model=DocumentRecord)
async def ingestion_status(document_id: str, user_id: str = Query(min_length=1, max_length=128)) -> DocumentRecord:
    record = await get_rag_service().ingestion.get_ingestion_status(document_id, user_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return record


@router.get("/documents", response_model=list[DocumentRecord])
async def list_documents(user_id: str = Query(min_length=1, max_length=128)) -> list[DocumentRecord]:
    return await get_rag_service().state.list_records(user_id)


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(document_id: str, user_id: str = Query(min_length=1, max_length=128)) -> None:
    await get_rag_service().ingestion.delete_document(document_id, user_id)


@router.post("/documents/{document_id}/cancel")
async def cancel_ingestion(document_id: str, user_id: str = Query(min_length=1, max_length=128)) -> dict[str, bool]:
    return {"cancelled": await get_rag_service().ingestion.cancel_ingestion(document_id, user_id)}


@router.post("/search", response_model=list[RAGResult])
async def rag_search(request: RAGSearchRequest) -> list[RAGResult]:
    return await get_rag_service().retrieve(request)


@router.get("/health", response_model=RAGHealth)
async def rag_health() -> RAGHealth:
    return await get_rag_service().health()


@router.get("/statistics")
async def collection_statistics() -> dict[str, int]:
    health = await get_rag_service().health()
    return {"indexed_documents": health.indexed_documents, "indexed_chunks": health.indexed_chunks}
