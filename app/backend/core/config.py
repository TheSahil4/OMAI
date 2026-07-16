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

    @property
    def parsed_rag_approved_roots(self) -> list[Path]:
        return [Path(value.strip()).resolve() for value in self.rag_approved_roots.split(",") if value.strip()]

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
