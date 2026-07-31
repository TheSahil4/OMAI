"""Application-scoped voice pipeline."""

from functools import lru_cache

from app.backend.core.config import settings
from app.backend.voice.pipeline import VoicePipelineManager


@lru_cache(maxsize=1)
def get_voice_pipeline() -> VoicePipelineManager:
    return VoicePipelineManager(settings)
