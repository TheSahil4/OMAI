"""Minimal Stage 13 prompt administration and health API."""

from fastapi import APIRouter, HTTPException

from app.backend.prompting.bootstrap import get_prompt_service
from app.backend.prompting.contracts import PromptDefinition, PromptHealth, VersionComparison
from app.backend.prompting.service import PromptValidationError

router = APIRouter(prefix="/api/v1/prompts", tags=["prompts"])


@router.post("", response_model=PromptDefinition)
async def register(definition: PromptDefinition) -> PromptDefinition:
    try:
        return get_prompt_service().registry.register_prompt(definition)
    except (PromptValidationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/health", response_model=PromptHealth)
async def health() -> PromptHealth:
    return get_prompt_service().health()


@router.get("/{prompt_id}", response_model=list[PromptDefinition])
async def versions(prompt_id: str) -> list[PromptDefinition]:
    return get_prompt_service().registry.list_versions(prompt_id)


@router.post("/{prompt_id}/activate/{version}", response_model=PromptDefinition)
async def activate(prompt_id: str, version: int) -> PromptDefinition:
    try:
        return get_prompt_service().registry.activate_version(prompt_id, version)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="prompt version not found") from exc


@router.post("/{prompt_id}/rollback", response_model=PromptDefinition)
async def rollback(prompt_id: str) -> PromptDefinition:
    try:
        return get_prompt_service().registry.rollback_version(prompt_id)
    except (KeyError, PromptValidationError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/{prompt_id}/compare/{left}/{right}", response_model=VersionComparison)
async def compare(prompt_id: str, left: int, right: int) -> VersionComparison:
    try:
        return get_prompt_service().registry.compare_versions(prompt_id, left, right)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="prompt version not found") from exc
