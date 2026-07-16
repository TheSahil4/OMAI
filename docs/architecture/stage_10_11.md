# Stage 10–11 Architecture

Stage 10 uses LangGraph as the only orchestration engine. The frontend HybridRouter continues to select local or cloud execution; `AgentOrchestrator` maps that decision to the existing `ollama` or optional `vllm` provider and every agent invokes the shared application-scoped `RuntimeManager`. Simple requests use the coordinator directly. Complex requests follow the bounded coordinator → planner → research → coding → memory → tool-execution → coordinator graph with checkpointing, retries, cancellation, and timeouts.

CrewAI and AutoGen are not dependencies. `OrchestrationFrameworkAdapter` is only a future compatibility contract.

Stage 11 exposes `MemoryService` as the single memory boundary. It integrates Mem0 lazily, stores entity links in Neo4j with parameterized Cypher values, and delegates semantic service access to the existing Stage 8 embedding endpoint. Records are isolated by `user_id` and optionally `session_id` across session, semantic, episodic, preference, and task memory types.

Mem0, Neo4j, and embedding services are optional and initialize outside the FastAPI startup critical path. A bounded SQLite store at `MEMORY_SQLITE_PATH` is the durable local fallback, so degraded writes survive restarts and remain isolated by user and session. Pending records reconcile once Mem0 becomes ready. Neo4j credentials are backend environment variables and are never returned by APIs.

## Configuration

Use `.env.example` as the safe template. Set `MEMORY_NEO4J_URI`, `MEMORY_NEO4J_USERNAME`, and `MEMORY_NEO4J_PASSWORD` only in the backend environment. `compose.stage11.yaml` binds Neo4j only to loopback and persists data in a named volume. Mem0 state defaults to `.cache/mem0`, with its import and client construction shared by one background task.

The embedding worker is isolated at `app.backend.embedding.main:app`, lazy-loads the configured model, validates a finite probe vector before reporting `READY`, and defaults to CPU to avoid competing with the 7B Ollama model for 6GB VRAM. `EMBEDDING_LOCAL_FILES_ONLY=true` prevents an implicit model download; place the configured model in the Hugging Face cache before starting the worker.

Windows operations are scripted: `scripts/stage11-start.ps1`, `scripts/stage11-health.ps1`, `scripts/stage11-persistence.ps1`, `scripts/stage10-live-smoke.ps1`, and `scripts/stage11-stop.ps1`. The controlled live profile executes planner, coding specialist, and final synthesis through LangGraph for exactly three model calls.

## Validation

Run `poetry run pytest`, `poetry run ruff check app tests`, `poetry run mypy app/backend`, and the existing frontend validation commands. Automated tests use fakes and do not require Neo4j, Mem0 services, or model downloads.
