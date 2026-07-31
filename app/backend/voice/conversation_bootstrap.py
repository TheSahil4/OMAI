"""Application-scoped Stage 14 conversation intelligence."""

from functools import lru_cache

from app.backend.voice.conversation import ConversationManager


@lru_cache(maxsize=1)
def get_conversation_manager() -> ConversationManager:
    return ConversationManager()
