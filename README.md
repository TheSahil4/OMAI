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
