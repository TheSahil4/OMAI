# OMAI System Architecture & Multi-Agent Flow

This document defines the high-level boundaries and multi-agent orchestration layers for the AI Operating System.

## High-Level System Architecture

```mermaid
graph TD
    %% Define System Boundaries
    subgraph Client Layer
        UI[User Interface]
        CLI[Command Line Interface]
    end

    subgraph API Gateway Layer
        AG[API Gateway & Rate Limiter]
        Auth[Authentication & AuthZ]
    end

    subgraph Orchestration Layer
        Router[Main Router Agent]
        ContextManager[Context & Memory Manager]
        StateTracker[State Tracking Engine]
    end

    subgraph AI Core & Skills System
        Agent1[Execution Agent - Code]
        Agent2[Execution Agent - Data]
        Agent3[Execution Agent - Web]
        SkillRegistry[Skill & Tool Registry]
    end

    subgraph Data & Persistence Layer
        VectorDB[(Vector Database)]
        RelationalDB[(Relational Database)]
        Cache[(Redis Cache)]
    end

    %% Data Flow
    UI -->|HTTPS/WSS| AG
    CLI -->|HTTPS/gRPC| AG
    AG --> Auth
    Auth --> Router

    Router --> ContextManager
    Router --> StateTracker
    Router --> Agent1
    Router --> Agent2
    Router --> Agent3

    Agent1 --> SkillRegistry
    Agent2 --> SkillRegistry
    Agent3 --> SkillRegistry

    ContextManager --> VectorDB
    StateTracker --> RelationalDB
    StateTracker --> Cache
```

## Cross-Agent Message Passing (Sequence Diagram)

```mermaid
sequenceDiagram
    participant R as Router Agent
    participant ST as State Tracker
    participant E as Execution Agent
    participant M as Memory Manager

    R->>ST: Initialize Task (TaskID)
    ST-->>R: State Updated (PENDING)
    R->>M: Retrieve Context (TaskID)
    M-->>R: Vector Context Payload
    R->>E: Dispatch Task (Protobuf Payload)

    loop Agent Execution
        E->>E: Validate Input (Pydantic Schema)
        E->>E: Execute Skill (Sandbox)
        E->>ST: Heartbeat & Progress Update
    end

    E->>R: Return Result (Protobuf Payload)
    R->>M: Store Result Context
    R->>ST: Update Task State (COMPLETED)
```

## Stage 5 Network Integration

```mermaid
flowchart LR
    Browser[React UI] -->|HTTPS / HTTP/2| API[FastAPI on Hypercorn]
    Browser <-->|WSS task events| WS[WebSocket Router]
    API -->|Celery dispatch| Redis[(Redis)]
    WS <-->|Pub/Sub| Redis
    GRPC[gRPC Orchestration Service] <-->|HTTP/2 RPC| Agents[Micro-agents]
    GRPC -->|Task events| Redis
    Workers[Celery Workers] <-->|Tasks and results| Redis
```

- `app/backend/grpc`: asynchronous gRPC server, concrete service, and reusable client.
- `app/backend/api/websocket.py`: authenticated persistent UI event transport.
- `app/backend/network/events.py`: validated Redis Pub/Sub event envelopes.
- `app/backend/server.py`: HTTP/2-first Hypercorn process boundary.
- `proto/agent_messaging.proto`: versioned unary and server-streaming contracts.

## Stage 6 Client Security Boundary

```mermaid
flowchart LR
    UI[React UI] --> Guard[Firebase Security Guard]
    Guard -->|verified claims| Protected[Protected Components]
    Guard -->|pending| Skeleton[Non-blocking Skeleton]
    UI --> OAuth[Google OAuth Popup]
    OAuth -->|permission unavailable| Public[Public Mode]
    UI --> Crypto[Web Crypto AES-256-GCM]
    UI --> Worker[Allowlisted Web Worker]
    Worker -. denies .-> Shell[OS and Terminal Commands]
```

Client-side claim validation controls rendering only. Cryptographic token
verification and authorization remain trusted-backend responsibilities.

## Stage 7 Local-First Data Boundary

```mermaid
flowchart LR
    UI[React UI] --> DM[DataMiddleware]
    DM --> SQLite[(sql.js SQLite)]
    DM --> Logger[LoggingService]
    SQLite --> Snapshot[Browser snapshot storage]
    SQLite --> Sync[CloudSyncService]
    Auth[Firebase Auth] --> Sync
    Online[Online event] --> Sync
    Sync --> Firestore[(Per-user Firestore)]
```

All writes reach SQLite with `pending_sync` before remote delivery. Cloud
synchronization requires connectivity and an authenticated Firebase user.
Version-matched acknowledgements prevent a cloud response from marking a newer
local edit as synchronized. Storage restrictions preserve the main UI flow by
switching to a temporary in-memory cache.

## Stage 8 AI Model Infrastructure

```mermaid
flowchart LR
    UI[React UI] -->|async validated requests| Gateway[FastAPI AI Gateway]
    Gateway --> Manager[ModelManager / resource lock]
    Gateway --> LLM[Local Qwen Adapter]
    Gateway --> Voice[STT and TTS Adapters]
    Gateway --> Memory[BGE-M3 Adapter]
    Gateway --> Reranker[bge-reranker Adapter]
    Gateway -->|backend credential only| Cloud[Cloud Gateway]
    Memory -. failure .-> Pending[Bounded PendingBuffer]
    Reranker -. unavailable .-> Original[Original retrieval order]
```

The gateway reports only resource observations supplied by trusted runtimes; the
browser never estimates VRAM. `ModelManager` emits lifecycle events, tracks queue
depth, unloads idle models, and serializes incompatible heavy-GPU loads. Local
and cloud routing health checks are independent of `navigator.onLine`.

No raw prompt, microphone audio, credential, or token content is written to
structured logs. Audio is transient unless a later, explicit consent-controlled
feature is introduced. Stage 8 does not define AgentStateGraph or Firebase
session-log schemas.

## Stage 9 Runtime and Framework Isolation

```mermaid
flowchart LR
    Router[Stage 8 HybridRouter] -->|selected local route| Gateway[FastAPI AI Gateway]
    Gateway --> RM[RuntimeManager]
    RM --> Registry[RuntimeRegistry]
    RM --> Queue[Bounded RuntimeRequestQueue]
    RM --> MM[Stage 8 ModelManager]
    Registry --> Ollama[Ollama Provider]
    Registry --> VLLM[vLLM Provider disabled by default]
    Registry --> HF[Lazy Transformers Provider]
    Monitor[RuntimeHealthMonitor] --> Registry
    Ollama -->|loopback only| OllamaAPI[Ollama local API]
    VLLM -->|optional backend secret| Remote[vLLM Linux server]
```

### Boundary

- Stage 8 decides local versus cloud. Stage 9 never reclassifies task complexity.
- Stage 9 executes an explicitly selected runtime and may return one normalized
  fallback signal. Attempted-runtime tracking and fallback depth prevent loops.
- Provider-specific payloads stay inside provider modules. Public results use
  normalized status, usage, duration, finish reason, and safe errors.
- Queue metrics feed the existing Stage 8 resource endpoint. The browser does
  not estimate VRAM.

### Provider behavior

- Ollama: primary Windows development runtime, loopback URL validation,
  concurrency one, bounded FIFO queue, streaming, cancellation, health backoff,
  missing-model diagnostics, and shared `ModelManager` lifecycle updates.
- vLLM: disabled by default, OpenAI-compatible remote HTTP(S) adapter, no local
  package or GPU startup, backend-only bearer token.
- Transformers: lazy imports, portable cache directory, local-files-only mode,
  allowlisted model IDs, revision pins, tokenizer caching, and
  `trust_remote_code=False`. General LLM serving is intentionally unsupported.

Add a provider by implementing `RuntimeProvider`, registering it at the runtime
composition root, assigning a bounded queue, and adding normalized contract and
failure tests. Application modules must not import the provider.

Run Stage 9 tests without runtimes or models:

```powershell
$env:PYTHONPATH=(Get-Location).Path
..\.venv\Scripts\pytest.exe tests\test_runtime_*.py tests\test_ollama_runtime.py tests\test_vllm_runtime.py tests\test_transformers_runtime.py
```
