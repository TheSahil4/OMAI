"""Runtime configuration for the OMAI backend."""

from pathlib import Path
from typing import Literal, Self

from pydantic import Field, RedisDsn, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-backed settings shared by API and worker processes."""

    redis_url: RedisDsn = RedisDsn("redis://localhost:6379/0")
    celery_broker_url: RedisDsn = RedisDsn("redis://localhost:6379/0")
    celery_result_backend: RedisDsn = RedisDsn("redis://localhost:6379/1")
    environment: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    network_api_key: SecretStr | None = None
    grpc_host: str = "127.0.0.1"
    grpc_port: int = 50051
    grpc_target: str = "127.0.0.1:50051"
    grpc_certificate: Path | None = None
    grpc_private_key: Path | None = None
    http_host: str = "127.0.0.1"
    http_port: int = 8000
    http2_certificate: Path | None = None
    http2_private_key: Path | None = None
    websocket_heartbeat_seconds: float = 20.0
    network_max_message_bytes: int = 4_194_304
    ai_local_inference_url: str | None = "http://127.0.0.1:11434"
    ai_stt_service_url: str | None = "http://127.0.0.1:8001"
    ai_tts_service_url: str | None = "http://127.0.0.1:8002"
    ai_embedding_service_url: str | None = "http://127.0.0.1:8003"
    ai_reranker_service_url: str | None = "http://127.0.0.1:8004"
    ai_cloud_gateway_url: str | None = None
    ai_cloud_gateway_token: SecretStr | None = None
    ai_request_timeout_seconds: float = 45.0
    ai_health_timeout_seconds: float = 2.0
    ai_max_request_bytes: int = 1_048_576
    ai_max_queue_depth: int = 8
    ai_vram_pressure_threshold: float = 0.85
    ai_local_model: str = "qwen2.5-coder:7b-instruct"
    ai_cloud_model: str | None = None
    ai_embedding_model: str = "bge-m3"
    ai_reranker_model: str = "bge-reranker-base"
    ai_stt_model: str = "distil-large-v3"
    ai_tts_provider: Literal["kokoro", "piper"] = "kokoro"
    runtime_default_provider: Literal["ollama", "vllm"] = "ollama"
    runtime_ollama_enabled: bool = True
    runtime_ollama_base_url: str = "http://127.0.0.1:11434"
    runtime_ollama_request_timeout_ms: int = 45_000
    runtime_ollama_activation_timeout_ms: int = 120_000
    runtime_ollama_health_interval_ms: int = 15_000
    runtime_ollama_max_concurrency: int = 1
    runtime_ollama_max_queue_size: int = 8
    runtime_ollama_queue_timeout_ms: int = 30_000
    runtime_ollama_idle_unload_ms: int = 300_000
    runtime_vllm_enabled: bool = False
    runtime_vllm_base_url: str | None = None
    runtime_vllm_model: str | None = None
    runtime_vllm_api_key: SecretStr | None = None
    runtime_vllm_request_timeout_ms: int = 60_000
    runtime_transformers_enabled: bool = True
    runtime_transformers_offline_mode: bool = False
    runtime_transformers_cache_directory: Path = Path(".cache/huggingface")
    runtime_transformers_allow_remote_code: bool = False
    runtime_transformers_allowed_models: str = ""
    runtime_transformers_revisions: str = ""
    orchestration_enabled: bool = True
    orchestration_default_timeout_ms: int = Field(default=120_000, ge=1_000, le=600_000)
    orchestration_max_steps: int = Field(default=8, ge=1, le=32)
    orchestration_max_retries: int = Field(default=2, ge=0, le=5)
    memory_mem0_enabled: bool = True
    memory_mem0_cache_directory: Path = Path(".cache/mem0")
    memory_mem0_llm_provider: Literal["ollama"] = "ollama"
    memory_mem0_llm_model: str = "qwen2.5-coder:7b-instruct"
    memory_mem0_ollama_base_url: str = "http://127.0.0.1:11434"
    memory_mem0_embedding_url: str = "http://127.0.0.1:8003"
    memory_mem0_embedding_model: str = "BAAI/bge-small-en-v1.5"
    memory_mem0_embedding_dimension: int = Field(default=384, ge=1, le=65_536)
    memory_mem0_request_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    memory_mem0_max_sync_attempts: int = Field(default=3, ge=1, le=20)
    memory_neo4j_uri: str | None = None
    memory_neo4j_username: str | None = None
    memory_neo4j_password: SecretStr | None = None
    memory_neo4j_database: str = "neo4j"
    memory_initialization_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    memory_cache_limit: int = Field(default=1_000, ge=1, le=100_000)
    memory_sqlite_path: Path = Path(".data/memory.sqlite3")
    memory_sqlite_max_records: int = Field(default=10_000, ge=100, le=1_000_000)
    embedding_host: str = "127.0.0.1"
    embedding_port: int = Field(default=8003, ge=1, le=65_535)
    embedding_model_id: str = "BAAI/bge-small-en-v1.5"
    embedding_device: Literal["cpu", "cuda"] = "cpu"
    embedding_cache_directory: Path = Path(".cache/huggingface")
    embedding_local_files_only: bool = True
    embedding_max_batch_size: int = Field(default=8, ge=1, le=64)
    embedding_load_timeout_seconds: float = Field(default=120.0, gt=0, le=600)
    embedding_request_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    rag_enabled: bool = True
    rag_qdrant_url: str = "http://127.0.0.1:6333"
    rag_collection_name: str = "omai_documents"
    rag_vector_dimension: int = Field(default=384, ge=1, le=65_536)
    rag_chunk_size: int = Field(default=1_200, ge=100, le=20_000)
    rag_chunk_overlap: int = Field(default=150, ge=0, le=5_000)
    rag_min_chunk_size: int = Field(default=40, ge=1, le=2_000)
    rag_max_file_bytes: int = Field(default=20_971_520, ge=1_024, le=536_870_912)
    rag_embedding_batch_size: int = Field(default=8, ge=1, le=64)
    rag_embedding_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    rag_embedding_max_retries: int = Field(default=3, ge=0, le=10)
    rag_ingestion_queue_size: int = Field(default=32, ge=1, le=1_000)
    rag_ingestion_workers: int = Field(default=2, ge=1, le=8)
    rag_state_path: Path = Path(".data/rag.sqlite3")
    rag_approved_roots: str = "."
    rag_max_context_characters: int = Field(default=20_000, ge=1_000, le=200_000)
    prompt_registry_path: Path = Path(".data/prompts.sqlite3")
    prompt_trace_path: Path = Path(".data/prompt_traces.sqlite3")
    prompt_max_characters: int = Field(default=50_000, ge=1_000, le=200_000)
    prompt_max_context_characters: int = Field(default=25_000, ge=1_000, le=100_000)
    prompt_trace_retention: int = Field(default=10_000, ge=100, le=1_000_000)
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = "omai-local"
    langsmith_enabled: bool = False
    voice_enabled: bool = True
    voice_daemon_enabled: bool = True
    voice_daemon_url: str = "http://127.0.0.1:8015"
    voice_daemon_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    voice_worker_enabled: bool = True
    voice_worker_url: str = "http://127.0.0.1:8014"
    voice_worker_timeout_seconds: float = Field(default=180.0, gt=0, le=600)
    voice_worker_api_token: SecretStr | None = None
    voice_max_audio_bytes: int = Field(default=10_485_760, ge=1_024, le=104_857_600)
    voice_sample_rate: int = Field(default=16_000, ge=8_000, le=48_000)
    voice_queue_size: int = Field(default=2, ge=1, le=8)
    voice_wakeword_model: Path | None = None
    voice_wakeword_threshold: float = Field(default=0.6, ge=0, le=1)
    voice_wakeword_cooldown_seconds: float = Field(default=2.0, ge=0, le=60)
    voice_vad_threshold: float = Field(default=0.5, ge=0, le=1)
    voice_min_speech_ms: int = Field(default=250, ge=50, le=5_000)
    voice_silence_ms: int = Field(default=700, ge=100, le=10_000)
    voice_max_utterance_seconds: int = Field(default=30, ge=1, le=300)
    voice_whisper_model: str = "small"
    voice_stt_cache_dir: Path = Path(".models/voice/faster-whisper")
    voice_whisper_device: Literal["cpu", "cuda", "auto"] = "cpu"
    voice_whisper_compute_type: str = "int8"
    voice_model_local_files_only: bool = True
    voice_kokoro_model: Path | None = None
    voice_kokoro_voices: Path | None = None
    voice_tts_cache_dir: Path = Path(".models/voice/kokoro")
    voice_kokoro_voice: str = "af_heart"
    voice_wakeword_enabled: bool = True
    voice_wakeword_phrase: str = "Hey LiveKit"
    voice_max_tts_characters: int = Field(default=4_000, ge=1, le=20_000)
    voice_fast_model: str = "qwen2.5:3b-instruct"
    voice_conversation_timeout_seconds: int = Field(default=30, ge=15, le=120)
    voice_personality: Literal["JARVIS", "PROFESSIONAL", "TEACHER", "DEVELOPER", "FRIENDLY"] = "JARVIS"
    vision_enabled: bool = True
    vision_capture_fps_limit: float = Field(default=2.0, gt=0, le=2)
    vision_max_image_width: int = Field(default=3840, ge=320, le=16_384)
    vision_max_image_height: int = Field(default=2160, ge=240, le=16_384)
    vision_max_upload_bytes: int = Field(default=15_000_000, ge=1_024, le=100_000_000)
    vision_store_debug_images: bool = False
    vision_debug_directory: Path = Path(".data/vision-debug")
    vision_redact_sensitive_text: bool = True
    vision_tesseract_cmd: str | None = None
    vision_ocr_languages: str = "eng"
    vision_ocr_timeout_seconds: float = Field(default=20, gt=0, le=120)
    vision_ocr_provider: Literal["tesseract", "easyocr"] = "tesseract"
    vision_easyocr_enabled: bool = False
    vision_easyocr_languages: str = "en"
    vision_easyocr_gpu: bool = False
    vision_request_timeout_seconds: float = Field(default=30, gt=0, le=120)
    automation_enabled: bool = True
    automation_require_confirmation: bool = True
    automation_allowed_roots: str = ".automation-sandbox"
    automation_browser_headless: bool = False
    automation_browser_profile: Path = Path(".data/automation/browser-profile")
    automation_download_directory: Path = Path(".automation-sandbox/downloads")
    automation_action_timeout_seconds: float = Field(default=30, gt=0, le=120)
    automation_max_retries: int = Field(default=2, ge=0, le=2)
    automation_target_max_age_ms: int = Field(default=1_500, ge=100, le=30_000)
    automation_target_confidence_threshold: float = Field(default=0.65, ge=0, le=1)
    automation_screenshot_before_action: bool = True
    automation_screenshot_after_action: bool = True
    automation_mouse_move_duration_seconds: float = Field(default=0.2, ge=0.05, le=2)
    automation_confirmation_ttl_seconds: int = Field(default=60, ge=10, le=300)

    @property
    def parsed_rag_approved_roots(self) -> list[Path]:
        return [Path(value.strip()).resolve() for value in self.rag_approved_roots.split(",") if value.strip()]

    @property
    def parsed_automation_allowed_roots(self) -> list[Path]:
        roots = [Path(value.strip()).resolve() for value in self.automation_allowed_roots.split(",") if value.strip()]
        return roots or [Path(".automation-sandbox").resolve()]

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        validate_default=True,
    )

    @property
    def parsed_cors_origins(self) -> list[str]:
        """Return normalized, non-empty frontend origins."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @model_validator(mode="after")
    def validate_network_security(self) -> Self:
        """Require credentials and TLS material in production."""
        if self.environment != "production":
            return self
        if self.network_api_key is None:
            raise ValueError("NETWORK_API_KEY is required in production")
        if self.http2_certificate is None or self.http2_private_key is None:
            raise ValueError("HTTP/2 TLS certificate and private key are required in production")
        if self.grpc_certificate is None or self.grpc_private_key is None:
            raise ValueError("gRPC TLS certificate and private key are required in production")
        return self


settings = Settings()
