"""HTTP/2-capable ASGI process entry point."""

import asyncio
import logging
from typing import Any, cast

from hypercorn.asyncio import serve
from hypercorn.config import Config

from app.backend.core.config import Settings, settings
from app.backend.main import app


def build_hypercorn_config(runtime_settings: Settings = settings) -> Config:
    """Build an HTTP/2-first Hypercorn configuration."""
    config = Config()
    config.bind = [f"{runtime_settings.http_host}:{runtime_settings.http_port}"]
    config.alpn_protocols = ["h2"] if runtime_settings.environment == "production" else ["h2", "http/1.1"]
    config.certfile = str(runtime_settings.http2_certificate) if runtime_settings.http2_certificate else None
    config.keyfile = str(runtime_settings.http2_private_key) if runtime_settings.http2_private_key else None
    config.websocket_max_message_size = runtime_settings.network_max_message_bytes
    config.keep_alive_timeout = 75
    config.graceful_timeout = 10
    return config


def main() -> None:
    """Run the ASGI server with HTTP/2 negotiation enabled."""
    logging.basicConfig(level=settings.log_level)
    asyncio.run(serve(cast(Any, app), build_hypercorn_config()))


if __name__ == "__main__":
    main()
