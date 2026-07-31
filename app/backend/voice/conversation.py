"""Deterministic local conversation intelligence for Stage 14 voice requests."""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass
from enum import StrEnum
from time import monotonic
from typing import Any


class ConversationIntent(StrEnum):
    CONTROL = "CONTROL"
    GREETING = "GREETING"
    CHAT = "CHAT"
    DEFINITION = "DEFINITION"
    CODING = "CODING"
    DOCUMENT = "DOCUMENT"
    RESEARCH = "RESEARCH"
    MATH = "MATH"
    AUTOMATION = "AUTOMATION"
    TUTORIAL = "TUTORIAL"
    PLANNING = "PLANNING"
    TOOL = "TOOL"
    MEMORY = "MEMORY"
    CLARIFICATION = "CLARIFICATION"
    CONTINUE = "CONTINUE"
    STOP = "STOP"


class ExecutionRoute(StrEnum):
    DETERMINISTIC = "DETERMINISTIC"
    FAST_VOICE = "FAST_VOICE"
    CODING = "CODING"
    RAG = "RAG"
    RESEARCH = "RESEARCH"
    ORCHESTRATION = "ORCHESTRATION"
    TOOL = "TOOL"
    MEMORY = "MEMORY"


class ConversationLanguage(StrEnum):
    ENGLISH = "en"
    HINDI = "hi"
    HINGLISH = "hi-en"


class VoicePersonality(StrEnum):
    JARVIS = "JARVIS"
    PROFESSIONAL = "PROFESSIONAL"
    TEACHER = "TEACHER"
    DEVELOPER = "DEVELOPER"


@dataclass(frozen=True, slots=True)
class ConversationPlan:
    intent: ConversationIntent
    language: ConversationLanguage
    personality: VoicePersonality
    token_budget: int
    speaking_speed: float
    follow_up: bool
    continue_previous: bool
    summarize_code: bool
    multipart: bool
    clarification: str | None
    route: ExecutionRoute
    detail_level: str


@dataclass(frozen=True, slots=True)
class ConversationMetric:
    session_id: str
    intent: str
    latency_ms: float
    first_token_ms: float | None
    output_characters: int
    follow_up: bool
    interrupted: bool


class IntentRouter:
    _coding = re.compile(
        r"\b(write|create|generate|edit|fix|debug|refactor|implement)\b.*"
        r"\b(code|python|javascript|typescript|html|css|sql|function|class|api|program)\b|"
        r"\b(debug|stack trace|compiler error|syntax error)\b",
        re.I,
    )
    _definition = re.compile(r"^\s*(?:what is|what are|define|meaning of|kya hai)\b", re.I)
    _greeting = re.compile(r"^\s*(?:hi|hello|hey|good (?:morning|afternoon|evening)|namaste)[.!?\s]*$", re.I)
    _document = re.compile(r"(?:^\s*@docs\b|\b(my|this|indexed)\s+(?:file|document|pdf|book)\b)", re.I)
    _research = re.compile(r"\b(research|sources?|citations?|documents?|papers?|rag)\b", re.I)
    _math = re.compile(r"(?:\b(calculate|equation|algebra|percentage|math)\b|\d+\s*[-+*/^]\s*\d+)", re.I)
    _automation = re.compile(
        r"\b(run|execute|delete|remove|install|start|stop service|send|schedule|automate|"
        r"open|search for|scroll|click|type|focus|move|rename|copy)\b",
        re.I,
    )
    _tutorial = re.compile(r"\b(explain|teach|tutorial|step by step|how does|how to)\b", re.I)
    _memory = re.compile(r"\b(yesterday|previous work|last time|resume|remember)\b", re.I)
    _planning = re.compile(r"\b(plan|roadmap|architecture|milestones?|project strategy)\b", re.I)
    _detail = re.compile(r"\b(complete steps|in detail|detail mein|step by step|tutorial)\b", re.I)
    _short = re.compile(r"\b(short|brief|one[- ]line|short mein)\b", re.I)

    def classify(self, text: str) -> ConversationIntent:
        normalized = text.strip().casefold()
        if normalized in {"stop", "stop speaking", "quiet", "cancel"}:
            return ConversationIntent.STOP
        if normalized in {"continue", "go on", "next", "continue please"}:
            return ConversationIntent.CONTINUE
        for pattern, intent in (
            (self._greeting, ConversationIntent.GREETING),
            (self._document, ConversationIntent.DOCUMENT),
            (self._memory, ConversationIntent.MEMORY),
            (self._research, ConversationIntent.RESEARCH),
            (self._coding, ConversationIntent.CODING),
            (self._math, ConversationIntent.MATH),
            (self._automation, ConversationIntent.AUTOMATION),
            (self._planning, ConversationIntent.PLANNING),
            (self._definition, ConversationIntent.DEFINITION),
            (self._tutorial, ConversationIntent.TUTORIAL),
        ):
            if pattern.search(text):
                return intent
        return ConversationIntent.CHAT

    def detail_level(self, text: str) -> str:
        if self._detail.search(text):
            return "DETAILED"
        if self._short.search(text):
            return "SHORT"
        return "NORMAL"


class LanguageManager:
    _hinglish = re.compile(r"\b(kya|kaise|kyun|hai|hain|mujhe|batao|samjhao|karna|chahiye|acha|theek)\b", re.I)

    def detect(self, text: str, previous: ConversationLanguage | None = None) -> ConversationLanguage:
        devanagari = len(re.findall(r"[\u0900-\u097f]", text))
        latin = len(re.findall(r"[A-Za-z]", text))
        if devanagari and latin:
            return ConversationLanguage.HINGLISH
        if devanagari:
            return ConversationLanguage.HINDI
        if self._hinglish.search(text):
            return ConversationLanguage.HINGLISH
        return previous or ConversationLanguage.ENGLISH


class ConversationWindowManager:
    def __init__(self, recent_messages: int = 6, summary_characters: int = 600) -> None:
        self.recent_messages = recent_messages
        self.summary_characters = summary_characters

    def compress(self, messages: tuple[Any, ...]) -> tuple[dict[str, str], ...]:
        normalized = tuple({"role": str(item.role), "content": str(item.content)} for item in messages)
        if len(normalized) <= self.recent_messages:
            return normalized
        older = normalized[: -self.recent_messages]
        summary = " | ".join(f"{item['role']}: {self._safe(item['content'])}" for item in older)
        return (
            {"role": "system", "content": f"Earlier conversation summary: {summary[: self.summary_characters]}"},
            *normalized[-self.recent_messages :],
        )

    @staticmethod
    def _safe(text: str) -> str:
        redacted = re.sub(r"(?i)(password|api[_-]?key|token|secret)\s*[:=]\s*\S+", r"\1=[REDACTED]", text)
        return " ".join(redacted.split())[:180]


class ResponseModeEngine:
    def plan(
        self,
        intent: ConversationIntent,
        language: ConversationLanguage,
        *,
        follow_up: bool,
        clarification: str | None,
        detail_level: str = "NORMAL",
    ) -> ConversationPlan:
        route = self.route(intent)
        if detail_level == "SHORT" or intent is ConversationIntent.GREETING:
            values = (VoicePersonality.JARVIS, 64, 1.08, False, False)
        elif intent is ConversationIntent.CODING:
            values = (VoicePersonality.DEVELOPER, 1_024, 1.0, True, True)
        elif detail_level == "DETAILED" or intent in {
            ConversationIntent.TUTORIAL,
            ConversationIntent.RESEARCH,
            ConversationIntent.MATH,
            ConversationIntent.PLANNING,
        }:
            values = (VoicePersonality.TEACHER, 768, 0.94, False, True)
        elif intent is ConversationIntent.AUTOMATION:
            values = (VoicePersonality.PROFESSIONAL, 256, 1.0, False, False)
        elif intent is ConversationIntent.CONTINUE:
            values = (VoicePersonality.JARVIS, 768, 1.0, False, True)
        else:
            values = (VoicePersonality.JARVIS, 192, 1.05, False, False)
        personality, budget, speed, summarize_code, multipart = values
        return ConversationPlan(
            intent=intent,
            language=language,
            personality=personality,
            token_budget=budget,
            speaking_speed=speed,
            follow_up=follow_up,
            continue_previous=intent is ConversationIntent.CONTINUE,
            summarize_code=summarize_code,
            multipart=multipart,
            clarification=clarification,
            route=route,
            detail_level=detail_level,
        )

    @staticmethod
    def route(intent: ConversationIntent) -> ExecutionRoute:
        return {
            ConversationIntent.CONTROL: ExecutionRoute.DETERMINISTIC,
            ConversationIntent.STOP: ExecutionRoute.DETERMINISTIC,
            ConversationIntent.CODING: ExecutionRoute.CODING,
            ConversationIntent.DOCUMENT: ExecutionRoute.RAG,
            ConversationIntent.RESEARCH: ExecutionRoute.RESEARCH,
            ConversationIntent.PLANNING: ExecutionRoute.ORCHESTRATION,
            ConversationIntent.TOOL: ExecutionRoute.TOOL,
            ConversationIntent.AUTOMATION: ExecutionRoute.TOOL,
            ConversationIntent.MEMORY: ExecutionRoute.MEMORY,
        }.get(intent, ExecutionRoute.FAST_VOICE)

    @staticmethod
    def instruction(plan: ConversationPlan) -> str:
        language = {
            ConversationLanguage.ENGLISH: "Answer in natural English.",
            ConversationLanguage.HINDI: "Answer in natural Hindi using Devanagari.",
            ConversationLanguage.HINGLISH: (
                "Answer in natural conversational Hinglish, mixing Hindi and English appropriately."
            ),
        }[plan.language]
        style = {
            VoicePersonality.JARVIS: "Be direct, calm, and concise. Give the useful answer first.",
            VoicePersonality.PROFESSIONAL: (
                "Be precise and confirm ambiguous or consequential actions before proceeding."
            ),
            VoicePersonality.TEACHER: (
                "Teach progressively with a concise answer first, then only the necessary explanation."
            ),
            VoicePersonality.DEVELOPER: (
                "Be technically precise. Display code, but provide a short spoken summary instead of reading it."
            ),
        }[plan.personality]
        continuation = (
            "Continue exactly from the previous unfinished part without restarting or skipping steps."
            if plan.continue_previous
            else ""
        )
        multipart = "For a long answer, provide one coherent part and offer to continue." if plan.multipart else ""
        clarification = f"Ask this clarification before acting: {plan.clarification}" if plan.clarification else ""
        return " ".join(item for item in (language, style, continuation, multipart, clarification) if item)


class ResponseVerifier:
    _vague_target = re.compile(r"\b(it|that|everything|all of it)\b", re.I)
    _consequential = re.compile(r"\b(delete|remove|send|install|execute|run|shutdown|restart)\b", re.I)

    def clarification(self, text: str, intent: ConversationIntent) -> str | None:
        if (
            intent is ConversationIntent.AUTOMATION
            and self._consequential.search(text)
            and self._vague_target.search(text)
        ):
            return "Which exact target should I use, and do you want me to proceed?"
        return None


class SpeechCleanup:
    _leading_fillers = re.compile(r"^(?:\s*(?:um+|uh+|hmm+|like|you know|matlab)\b[, ]*)+", re.I)

    def clean(self, text: str) -> str:
        cleaned = self._leading_fillers.sub("", " ".join(text.split())).strip()
        return re.sub(r"\b(\w+)(?:\s+\1){2,}\b", r"\1", cleaned, flags=re.I)


class ConversationAnalytics:
    def __init__(self, retention: int = 1_000) -> None:
        self._items: deque[ConversationMetric] = deque(maxlen=retention)

    def record(self, metric: ConversationMetric) -> None:
        self._items.append(metric)

    def snapshot(self) -> dict[str, float | int]:
        if not self._items:
            return {"executions": 0, "interruptions": 0, "follow_ups": 0, "average_latency_ms": 0.0}
        return {
            "executions": len(self._items),
            "interruptions": sum(item.interrupted for item in self._items),
            "follow_ups": sum(item.follow_up for item in self._items),
            "average_latency_ms": round(sum(item.latency_ms for item in self._items) / len(self._items), 2),
        }


class ConversationManager:
    def __init__(self) -> None:
        self.intent_router = IntentRouter()
        self.language_manager = LanguageManager()
        self.window = ConversationWindowManager()
        self.response_modes = ResponseModeEngine()
        self.verifier = ResponseVerifier()
        self.cleanup = SpeechCleanup()
        self.analytics = ConversationAnalytics()
        self._languages: dict[str, ConversationLanguage] = {}
        self._turns: dict[str, int] = {}

    def prepare(self, session_id: str, text: str) -> tuple[str, ConversationPlan]:
        cleaned = self.cleanup.clean(text)
        intent = self.intent_router.classify(cleaned)
        language = self.language_manager.detect(cleaned, self._languages.get(session_id))
        self._languages[session_id] = language
        turns = self._turns.get(session_id, 0)
        self._turns[session_id] = min(turns + 1, 10_000)
        clarification = self.verifier.clarification(cleaned, intent)
        return cleaned, self.response_modes.plan(
            intent,
            language,
            follow_up=turns > 0,
            clarification=clarification,
            detail_level=self.intent_router.detail_level(cleaned),
        )

    def start_metric(self) -> float:
        return monotonic()
