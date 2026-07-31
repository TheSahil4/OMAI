from app.backend.api.ai import _voice_orchestration_role
from app.backend.orchestration.contracts import AgentRole
from app.backend.voice.conversation import (
    ConversationAnalytics,
    ConversationIntent,
    ConversationLanguage,
    ConversationManager,
    ConversationMetric,
    ConversationWindowManager,
    IntentRouter,
    LanguageManager,
    ResponseModeEngine,
    ResponseVerifier,
    SpeechCleanup,
)


def test_fast_intent_and_language_detection() -> None:
    router = IntentRouter()
    assert router.classify("write a Python function") is ConversationIntent.CODING
    assert router.classify("research papers with citations") is ConversationIntent.RESEARCH
    assert router.classify("continue") is ConversationIntent.CONTINUE
    assert LanguageManager().detect("HTML kya hai") is ConversationLanguage.HINGLISH
    assert LanguageManager().detect("इसे समझाओ") is ConversationLanguage.HINDI


def test_voice_execution_routes_map_to_existing_agents() -> None:
    from app.backend.voice.conversation import ExecutionRoute

    assert _voice_orchestration_role(ExecutionRoute.CODING) is AgentRole.CODING
    assert _voice_orchestration_role(ExecutionRoute.RESEARCH) is AgentRole.RESEARCH
    assert _voice_orchestration_role(ExecutionRoute.MEMORY) is AgentRole.MEMORY
    assert _voice_orchestration_role(ExecutionRoute.FAST_VOICE) is None


def test_response_modes_are_progressive_and_adaptive() -> None:
    engine = ResponseModeEngine()
    brief = engine.plan(ConversationIntent.CHAT, ConversationLanguage.ENGLISH, follow_up=False, clarification=None)
    tutorial = engine.plan(
        ConversationIntent.TUTORIAL,
        ConversationLanguage.ENGLISH,
        follow_up=True,
        clarification=None,
    )
    assert brief.token_budget < tutorial.token_budget
    assert brief.speaking_speed > tutorial.speaking_speed
    assert "concise" in engine.instruction(brief)
    assert tutorial.multipart is True


def test_dangerous_ambiguous_action_requires_confirmation() -> None:
    verifier = ResponseVerifier()
    assert verifier.clarification("delete all of it", ConversationIntent.AUTOMATION)
    assert verifier.clarification("explain it", ConversationIntent.TUTORIAL) is None


def test_conversation_compression_is_bounded_and_redacts_secrets() -> None:
    class Message:
        def __init__(self, role: str, content: str) -> None:
            self.role = role
            self.content = content

    messages = tuple(Message("user", f"turn {index} token=private") for index in range(10))
    compressed = ConversationWindowManager(recent_messages=4).compress(messages)
    assert len(compressed) == 5
    assert "private" not in compressed[0]["content"]
    assert compressed[-1]["content"].startswith("turn 9")


def test_cleanup_follow_up_and_analytics_are_bounded() -> None:
    assert SpeechCleanup().clean("um um HTML HTML HTML details") == "HTML details"
    manager = ConversationManager()
    _, first = manager.prepare("session", "Explain HTML")
    _, follow_up = manager.prepare("session", "CSS")
    assert first.follow_up is False
    assert follow_up.follow_up is True

    analytics = ConversationAnalytics(retention=2)
    for index in range(3):
        analytics.record(ConversationMetric("s", "CHAT", 10 + index, 2, 5, index > 0, False))
    assert analytics.snapshot()["executions"] == 2
