"""Async gRPC server process for micro-agent communication."""

import asyncio
import logging

import grpc  # type: ignore[import-untyped]

from app.backend.core.config import settings
from app.backend.grpc.service import AgentExecutionService
from src import agent_messaging_pb2_grpc as services

logger = logging.getLogger(__name__)


def _server_credentials() -> grpc.ServerCredentials | None:
    if settings.grpc_certificate is None or settings.grpc_private_key is None:
        return None
    certificate = settings.grpc_certificate.read_bytes()
    private_key = settings.grpc_private_key.read_bytes()
    return grpc.ssl_server_credentials(((private_key, certificate),))


async def serve() -> None:
    """Run the gRPC server until shutdown."""
    options = [
        ("grpc.max_receive_message_length", settings.network_max_message_bytes),
        ("grpc.max_send_message_length", settings.network_max_message_bytes),
    ]
    server = grpc.aio.server(options=options)
    services.add_AgentExecutionServiceServicer_to_server(  # type: ignore[no-untyped-call]
        AgentExecutionService(), server
    )
    address = f"{settings.grpc_host}:{settings.grpc_port}"
    credentials = _server_credentials()
    if credentials is None:
        server.add_insecure_port(address)
        logger.warning("Starting development gRPC server without TLS", extra={"address": address})
    else:
        server.add_secure_port(address, credentials)
    await server.start()
    logger.info("gRPC server started", extra={"address": address})
    try:
        await server.wait_for_termination()
    finally:
        await server.stop(grace=5)


def main() -> None:
    """CLI entry point."""
    logging.basicConfig(level=settings.log_level)
    asyncio.run(serve())


if __name__ == "__main__":
    main()
