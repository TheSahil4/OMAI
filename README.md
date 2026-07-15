# OMAI

OMAI is a modular AI operating-system foundation for coordinating typed agent
workloads. The repository combines a FastAPI control plane, Celery workers,
Redis-backed readiness and task transport, protobuf service contracts, strict
Pydantic schemas, native terminal lifecycle management, and a React frontend.

## Architecture

- `app/backend`: FastAPI, runtime configuration, Celery, and terminal services.
- `src/schemas`: validated domain contracts used by orchestration components.
- `proto`: versioned protobuf and gRPC service definitions.
- `frontend`: Vite, React, and TypeScript application shell.
- `docs/architecture`: system boundaries and cross-agent message flow.

The architecture overview is documented in
[`docs/architecture/multi_agent_orchestration.md`](docs/architecture/multi_agent_orchestration.md).

## Requirements

- Python 3.11 or newer (below Python 3.15)
- Poetry
- Node.js 20 or newer with npm
- Redis 7 or newer
- A POSIX host for native pseudoterminal sessions

Native Python PTYs are not available on Windows. The terminal manager fails
before spawning a process on unsupported hosts; deploy terminal workloads to a
Linux worker or provide a separately reviewed ConPTY adapter.

## Backend setup

```bash
cp .env.example .env
poetry install
poetry run python -m app.backend.server
```

Start Redis separately, then start the worker:

```bash
poetry run celery -A app.backend.worker.celery_app:celery_app worker --loglevel=INFO
```

Start the micro-agent gRPC service in another process:

```bash
poetry run python -m app.backend.grpc.server
```

Hypercorn negotiates HTTP/2 and HTTP/1.1 during local development. Production
configuration requires a TLS certificate, private key, and network API key and
advertises only `h2` through ALPN. WebSocket task events are available at
`/api/v1/events/tasks/{task_id}` and are distributed across processes by Redis.

Health endpoints:

- `GET /health/live` verifies that the API process is running.
- `GET /health/ready` verifies that the API can reach Redis.

## Frontend setup

```bash
cd frontend
npm install
npm run dev
```

Set `VITE_API_BASE_URL` when the backend is not available at
`http://127.0.0.1:8000`.

### Stage 6 browser security

Copy `frontend/.env.example` to `frontend/.env.local` and provide the Firebase
web application values to enable Google sign-in. If configuration, popup
permission, Web Crypto, or Worker access is unavailable, the frontend remains
in public/read-only mode instead of blocking startup.

- `StorageManager.js` uses AES-256-GCM authenticated encryption. Callers must
  supply a protected 32-byte key or a compatible non-extractable `CryptoKey`.
- `SecurityGuard.js` validates decoded Firebase claim structure for UI gating;
  protected backend endpoints must still verify Firebase ID-token signatures.
- `IsolationGate.js` only permits allowlisted pure simulations. Browser workers
  cannot execute terminal commands and are not a Docker security boundary.

### Stage 7 local-first data

The browser data boundary is `frontend/src/data`. `DatabaseManager` initializes
a versioned SQLite schema through `sql.js`, queues work until `dbReady`, and
persists snapshots to browser storage. Restricted storage degrades safely to a
temporary in-memory cache and emits `storage_restricted`.

`DataMiddleware` commits local-first writes with `pending_sync`.
`CloudSyncService` sends them to per-user Firestore collections only when the
browser is online and Firebase authentication is available. `LoggingService`
buffers non-blocking logs in session storage until SQLite is ready. Firestore
rules must restrict `/users/{userId}/**` to the matching authenticated user.

### Stage 8 AI model infrastructure

Stage 8 keeps heavy inference outside the browser. The FastAPI gateway at
`/api/v1/ai` validates and size-limits requests, normalizes runtime health, and
proxies to separately managed local STT, TTS, embedding, reranking, and LLM
services. The optional cloud gateway and its bearer token are backend-only.

The frontend `src/ai` clients remain usable when every runtime is offline:

- `VoiceService` requests microphone permission only after explicit user action
  and never stores recordings.
- `MemoryEngine` queues failed BGE-M3 work without manufacturing vectors.
- `HybridRouter` uses backend health, queue depth, pressure estimates supplied by
  a trusted runtime, latency, context, privacy, cost, and user policy.
- `RAGPipeline` preserves retrieval order and scores when reranking is pending.
- `SystemLog` removes prompt, audio, credential, and token fields.

OMAI does not install or download model weights. Configure compatible services
in `.env`. For the 6 GB RTX 3050 target, use a quantized Qwen2.5-Coder 7B and a
hardware-appropriate faster-whisper model such as `distil-large-v3` or `medium`.
Run only one heavy GPU model at a time; use CPU execution or dynamic unloading
for embeddings, TTS, and reranking where the chosen runtimes support it.

### Stage 9 runtime isolation

Application code never calls Ollama, vLLM, or Transformers directly. Stage 8's
`HybridRouter` still selects local versus cloud execution; the backend
`RuntimeManager` executes a selected local runtime through a normalized provider
contract. The shared Stage 8 `ModelManager` remains responsible for heavy-model
lifecycle conflicts.

Ollama is the primary local provider and is restricted to a loopback URL. It
uses concurrency `1`, a bounded queue, cancellation, streaming NDJSON, health
backoff, and idle unloading. Missing services or models return a fallback signal
without blocking FastAPI startup or running `ollama pull`.

Windows setup is manual:

```powershell
ollama serve
ollama pull qwen2.5-coder:7b-instruct
Invoke-RestMethod http://127.0.0.1:11434/api/version
Invoke-RestMethod http://127.0.0.1:11434/api/tags
```

Use the exact value of `AI_LOCAL_MODEL` in the pull command if it differs. Keep
Ollama bound to `127.0.0.1`; do not expose port 11434 publicly. On the 6 GB RTX
3050, keep one quantized 7B model active and retain the conservative concurrency
default.

vLLM remains disabled and requires no local package. A future remote Linux GPU
server can be enabled with `RUNTIME_VLLM_ENABLED`, an HTTP(S) base URL, model,
and backend-only API key.

Transformers is lazily imported and allowlist-restricted. To enable tokenizer
utilities, install it explicitly, add approved model IDs and pinned revisions to
`.env`, and optionally enable offline cache-only access:

```powershell
poetry add transformers
$env:RUNTIME_TRANSFORMERS_OFFLINE_MODE="true"
```

Remote model code is always passed as disabled. Tests use fake transports and
fake tokenizer modules and never download weights.

### Control-plane chat drawer

The dashboard chat is a fixed, right-side overlay that preserves the control-plane
layout underneath. Browser requests use the existing frontend API base URL, ask
the Stage 8 `HybridRouter` for a local-or-cloud decision, and then call the FastAPI
AI gateway. Local responses stream as NDJSON through
`/api/v1/ai/inference/local/stream`; the gateway delegates execution to the Stage 9
`RuntimeManager`. The browser never connects directly to Ollama or a cloud model.

Chat history and drafts are session-memory only and are not written to browser
persistent storage. When runtimes are degraded or disconnected, the drawer keeps
the conversation visible, preserves at most one unsent draft, and enters Sandbox
Mode without fabricating a response. Configure `VITE_API_BASE_URL` with the same
backend origin used by the rest of the dashboard.

The local model remains lazily loaded. A service-ready unloaded runtime accepts
the first chat request, activates the configured model through the shared
`RuntimeManager`, and continues that same request. Administrators can perform the
same idempotent activation explicitly with PowerShell-safe JSON:

```powershell
$body = @{ model_id = "qwen2.5-coder:7b-instruct" } | ConvertTo-Json -Depth 10
Invoke-RestMethod -Method Post `
  -Uri "http://127.0.0.1:8000/api/v1/ai/runtime/ollama/ensure-ready" `
  -ContentType "application/json" -Body $body
```

Cold activation uses `RUNTIME_OLLAMA_ACTIVATION_TIMEOUT_MS` independently from
the normal inference timeout and never downloads a model.

## Quality checks

```bash
poetry run ruff check .
poetry run mypy app src
poetry run pytest
cd frontend && npm run lint && npm run typecheck && npm run build
```

Generated protobuf modules are excluded from handwritten-source lint and type
checks. Regenerate them whenever `proto/agent_messaging.proto` changes.

## Security model

- Environment files and secrets are excluded from version control.
- Pydantic rejects unexpected fields and validates JSON-compatible task data.
- Redis readiness is distinct from process liveness.
- PTY commands must be selected by trusted orchestration code; user-provided
  shell strings must never be passed directly to the terminal manager.
- Authentication, authorization, rate limiting, and sandbox isolation are
  required before exposing orchestration or terminal endpoints publicly.

## Project status

Stages 1–4 establish the repository, contracts, frontend shell, and backend
infrastructure. Agent orchestration features beyond this foundation belong to
later stages.
