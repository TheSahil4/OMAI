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
