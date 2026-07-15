"""Runtime configuration for the OMAI backend."""

from pathlib import Path
from typing import Literal, Self

from pydantic import RedisDsn, SecretStr, model_validator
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
