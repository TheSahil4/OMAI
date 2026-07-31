"""Application-scoped prompt service."""

from functools import lru_cache

from app.backend.core.config import settings
from app.backend.prompting.service import PromptService


@lru_cache(maxsize=1)
def get_prompt_service() -> PromptService:
    return PromptService(settings)
