"""Composition root connecting Stage 8 services to Stage 9 runtimes."""

from functools import lru_cache

from pydantic import HttpUrl, TypeAdapter

from app.backend.ai.model_manager import ModelManager, ModelRegistration
from app.backend.core.config import settings
from app.backend.core.system_log import SystemLog
from app.backend.runtime.contracts import RuntimeConfiguration, RuntimeProvider
from app.backend.runtime.health import RuntimeHealthMonitor
from app.backend.runtime.manager import RuntimeManager
from app.backend.runtime.providers.ollama import OllamaRuntimeProvider
from app.backend.runtime.providers.transformers import TransformersConfiguration, TransformersRuntimeProvider
from app.backend.runtime.providers.unavailable import UnavailableRuntimeProvider
from app.backend.runtime.providers.vllm import VLLMRuntimeProvider
from app.backend.runtime.registry import RuntimeRegistry
from app.backend.runtime.runtime_queue import RuntimeRequestQueue

_url_adapter = TypeAdapter(HttpUrl)


def _url(value: str | None) -> HttpUrl | None:
    return _url_adapter.validate_python(value) if value else None


@lru_cache(maxsize=1)
def get_runtime_manager() -> RuntimeManager:
    registry = RuntimeRegistry()
    model_manager = ModelManager()
    system_log = SystemLog("omai.runtime")

    try:
        ollama_config = RuntimeConfiguration(
            runtime_id="ollama",
            enabled=settings.runtime_ollama_enabled,
            base_url=_url(settings.runtime_ollama_base_url),
            model=settings.ai_local_model,
            request_timeout_ms=settings.runtime_ollama_request_timeout_ms,
            model_load_timeout_ms=settings.runtime_ollama_activation_timeout_ms,
            max_concurrency=settings.runtime_ollama_max_concurrency,
            max_queue_size=settings.runtime_ollama_max_queue_size,
            queue_timeout_ms=settings.runtime_ollama_queue_timeout_ms,
            idle_unload_ms=settings.runtime_ollama_idle_unload_ms,
        )
        ollama_provider: RuntimeProvider = OllamaRuntimeProvider(ollama_config, model_manager, system_log=system_log)
    except Exception as exc:
        system_log.failure("runtime_configuration_invalid", exc, metadata={"runtime_id": "ollama"})
        ollama_provider = UnavailableRuntimeProvider("ollama", "Invalid Ollama configuration")
    model_manager.register(
        ModelRegistration(
            settings.ai_local_model,
            ("TEXT_GENERATION", "STREAMING", "CODE_GENERATION"),
            idle_unload_seconds=settings.runtime_ollama_idle_unload_ms / 1_000,
        )
    )
    registry.register(ollama_provider, priority=10)

    try:
        vllm_config = RuntimeConfiguration(
            runtime_id="vllm",
            enabled=settings.runtime_vllm_enabled,
            base_url=_url(settings.runtime_vllm_base_url),
            model=settings.runtime_vllm_model,
            request_timeout_ms=settings.runtime_vllm_request_timeout_ms,
            max_concurrency=1,
            max_queue_size=settings.ai_max_queue_depth,
        )
        vllm_provider: RuntimeProvider = VLLMRuntimeProvider(vllm_config, api_key=settings.runtime_vllm_api_key)
    except Exception as exc:
        system_log.failure("runtime_configuration_invalid", exc, metadata={"runtime_id": "vllm"})
        vllm_provider = UnavailableRuntimeProvider("vllm", "Invalid vLLM configuration")
    registry.register(
        vllm_provider,
        priority=20,
        enabled=settings.runtime_vllm_enabled,
    )

    allowed_models = tuple(
        item.strip() for item in settings.runtime_transformers_allowed_models.split(",") if item.strip()
    )
    revisions = {}
    for entry in settings.runtime_transformers_revisions.split(","):
        model_id, separator, revision = entry.partition("=")
        if separator and model_id.strip() and revision.strip():
            revisions[model_id.strip()] = revision.strip()
    transformers_config = TransformersConfiguration(
        runtime_id="transformers",
        enabled=settings.runtime_transformers_enabled,
        cache_directory=settings.runtime_transformers_cache_directory,
        offline_mode=settings.runtime_transformers_offline_mode,
        allow_remote_code=settings.runtime_transformers_allow_remote_code,
        allowed_models=allowed_models,
        revisions=revisions,
        worker_enabled=False,
        max_queue_size=settings.ai_max_queue_depth,
    )
    registry.register(
        TransformersRuntimeProvider(transformers_config),
        priority=30,
        enabled=settings.runtime_transformers_enabled,
    )

    monitor = RuntimeHealthMonitor(
        registry,
        interval_seconds=settings.runtime_ollama_health_interval_ms / 1_000,
        system_log=system_log,
    )
    manager = RuntimeManager(registry, monitor, system_log=system_log)
    for registration in registry.configured():
        config = registration.provider.configuration  # type: ignore[attr-defined]
        manager.register_queue(
            registration.provider.runtime_id,
            RuntimeRequestQueue(
                max_concurrency=config.max_concurrency,
                max_queue_size=config.max_queue_size,
                queue_timeout_ms=config.queue_timeout_ms,
            ),
        )
    return manager
