"""User-scoped Windows supervisor for OMAI's local services.

The supervisor intentionally uses only the Python standard library so it can
run in the isolated Python 3.12 voice environment.  It owns only processes it
starts, adopts healthy external endpoints without taking process ownership,
and exposes authenticated loopback controls for the PowerShell lifecycle
scripts.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import asdict, dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import TracebackType
from typing import Any, Final
from urllib.parse import urlparse

ROOT: Final = Path(__file__).resolve().parents[1]
RUNTIME_DIR: Final = ROOT / ".data" / "lifecycle"
LOG_DIR: Final = ROOT / ".data" / "logs"
STATUS_PATH: Final = RUNTIME_DIR / "supervisor-status.json"
PID_PATH: Final = RUNTIME_DIR / "supervisor.pid"
TOKEN_PATH: Final = RUNTIME_DIR / "supervisor.token"
LOCK_PATH: Final = RUNTIME_DIR / "supervisor.lock"

SUPERVISOR_HOST: Final = "127.0.0.1"
SUPERVISOR_PORT: Final = int(os.getenv("OMAI_SUPERVISOR_PORT", "8016"))
MONITOR_INTERVAL: Final = float(os.getenv("OMAI_SUPERVISOR_INTERVAL_SECONDS", "2"))
MAX_RESTARTS: Final = int(os.getenv("OMAI_SUPERVISOR_MAX_RESTARTS", "5"))
RESTART_WINDOW_SECONDS: Final = float(os.getenv("OMAI_SUPERVISOR_RESTART_WINDOW_SECONDS", "300"))
CIRCUIT_SECONDS: Final = float(os.getenv("OMAI_SUPERVISOR_CIRCUIT_SECONDS", "300"))


def _is_loopback_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}


def _find_executable(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    suffix = ".exe" if os.name == "nt" else ""
    candidates = (
        Path.home() / ".local" / "bin" / f"{name}{suffix}",
        Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / name.capitalize() / f"{name}{suffix}",
    )
    return next((str(path) for path in candidates if path.is_file()), None)


def _backend_command() -> list[str] | None:
    configured = os.getenv("OMAI_BACKEND_COMMAND_JSON")
    if configured:
        value = json.loads(configured)
        if not isinstance(value, list) or not value or not all(isinstance(part, str) for part in value):
            raise ValueError("OMAI_BACKEND_COMMAND_JSON must be a non-empty JSON string array")
        return value
    backend_python = os.getenv("OMAI_BACKEND_PYTHON")
    if not backend_python:
        cached = RUNTIME_DIR / "backend-python.txt"
        if cached.is_file():
            backend_python = cached.read_text(encoding="utf-8").strip()
    if backend_python and Path(backend_python).is_file():
        return [backend_python, "-m", "uvicorn", "app.backend.main:app", "--host", "127.0.0.1", "--port", "8000"]
    arguments = ["run", "uvicorn", "app.backend.main:app", "--host", "127.0.0.1", "--port", "8000"]
    poetry = _find_executable("poetry")
    if poetry:
        return [poetry, *arguments]
    uv = _find_executable("uv")
    if uv:
        return [uv, "tool", "run", "poetry", *arguments]
    return None


def _voice_python() -> str:
    configured = os.getenv("OMAI_VOICE_PYTHON")
    if configured:
        return str(Path(configured).expanduser().resolve())
    return str((ROOT / ".venv-voice" / "Scripts" / "python.exe").resolve())


def _voice_environment() -> dict[str, str]:
    models = ROOT / ".models" / "voice"
    result = os.environ.copy()
    result.update(
        {
            "VOICE_MODELS_DIR": str(models),
            "VOICE_STT_MODEL": str(models / "faster-whisper" / "small"),
            "VOICE_STT_CACHE_DIR": str(models / "faster-whisper"),
            "VOICE_TTS_CACHE_DIR": str(models / "kokoro"),
            "VOICE_WAKEWORD_MODEL": str(models / "wakeword" / "hey_livekit.onnx"),
            "HF_HOME": str(models / "kokoro"),
            "HF_HUB_OFFLINE": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "PYTHONUNBUFFERED": "1",
        }
    )
    return result


@dataclass(frozen=True, slots=True)
class ServiceSpec:
    """One supervised loopback service."""

    name: str
    health_url: str
    command: list[str] | None
    required: bool = True
    environment: dict[str, str] | None = None
    startup_grace_seconds: float = 8.0
    process_marker: str = ""

    def __post_init__(self) -> None:
        if not _is_loopback_url(self.health_url):
            raise ValueError(f"{self.name} health URL must use loopback HTTP")


@dataclass(slots=True)
class ServiceState:
    """Mutable process and recovery state."""

    status: str = "STARTING"
    pid: int | None = None
    owned: bool = False
    failures: int = 0
    consecutive_health_failures: int = 0
    restart_count: int = 0
    next_attempt_monotonic: float = 0.0
    circuit_open_until: float = 0.0
    last_error: str | None = None
    last_ready_at: float | None = None
    started_at: float | None = None
    restart_times: deque[float] = field(default_factory=lambda: deque(maxlen=32), repr=False)

    def public(self) -> dict[str, Any]:
        result = asdict(self)
        result.pop("restart_times", None)
        return result


class BoundedBackoff:
    """Deterministic bounded exponential restart delay."""

    def __init__(self, initial: float = 1.0, maximum: float = 60.0) -> None:
        self.initial = initial
        self.maximum = maximum
        self.failures = 0

    def fail(self) -> float:
        delay = min(self.maximum, self.initial * (2**self.failures))
        self.failures += 1
        return delay

    def reset(self) -> None:
        self.failures = 0


class FileMutex:
    """Cross-process single-instance lock held for the object lifetime."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.handle: Any = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+b")
        self.handle.seek(0)
        if self.handle.read(1) == b"":
            self.handle.write(b"0")
            self.handle.flush()
        self.handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.handle.close()
            self.handle = None
            return False
        return True

    def release(self) -> None:
        if self.handle is None:
            return
        self.handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        finally:
            self.handle.close()
            self.handle = None

    def __enter__(self) -> FileMutex:
        if not self.acquire():
            raise RuntimeError("OMAI supervisor is already running")
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.release()


def default_specs() -> list[ServiceSpec]:
    """Return services in dependency start order."""

    voice_python = _voice_python()
    voice_env = _voice_environment()
    ollama = _find_executable("ollama")
    return [
        ServiceSpec(
            "ollama",
            "http://127.0.0.1:11434/api/tags",
            [ollama, "serve"] if ollama else None,
            process_marker="ollama serve",
            startup_grace_seconds=4,
        ),
        ServiceSpec(
            "voice_worker",
            "http://127.0.0.1:8014/health",
            [
                voice_python,
                "-m",
                "uvicorn",
                "voice_worker.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8014",
            ],
            environment=voice_env,
            process_marker="voice_worker.app:app",
            startup_grace_seconds=15,
        ),
        ServiceSpec(
            "backend",
            "http://127.0.0.1:8000/health/live",
            _backend_command(),
            process_marker="app.backend.main:app",
            startup_grace_seconds=90,
        ),
        ServiceSpec(
            "voice_daemon",
            "http://127.0.0.1:8015/health/status",
            [
                voice_python,
                "-m",
                "uvicorn",
                "voice_worker.daemon:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8015",
            ],
            environment=voice_env,
            process_marker="voice_worker.daemon:app",
            startup_grace_seconds=20,
        ),
    ]


class Supervisor:
    """Monitor, recover, and report the local OMAI process group."""

    def __init__(self, specs: list[ServiceSpec] | None = None) -> None:
        self.specs = specs or default_specs()
        self.states = {spec.name: ServiceState() for spec in self.specs}
        self.backoffs = {spec.name: BoundedBackoff() for spec in self.specs}
        self.processes: dict[str, subprocess.Popen[bytes]] = {}
        self.stop_event = threading.Event()
        self.started_at = time.time()
        self.last_monitor_monotonic = time.monotonic()
        self.resume_count = 0
        self.lock = threading.RLock()
        self.token = self._ensure_token()

    @staticmethod
    def _ensure_token() -> str:
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        if TOKEN_PATH.is_file():
            try:
                existing = TOKEN_PATH.read_text(encoding="utf-8").strip()
            except PermissionError as exc:
                raise PermissionError(
                    "supervisor token is not accessible to the current Windows user; "
                    "run scripts/omai-repair.ps1 -RepairTokenAccess from that user's terminal"
                ) from exc
            if len(existing) >= 32:
                return existing
        token = secrets.token_urlsafe(32)
        TOKEN_PATH.write_text(token, encoding="utf-8")
        if os.name == "nt":
            subprocess.run(
                ["icacls", str(TOKEN_PATH), "/inheritance:r", "/grant:r", f"{os.getlogin()}:(R,W)"],
                capture_output=True,
                check=False,
            )
        else:
            TOKEN_PATH.chmod(0o600)
        return token

    @staticmethod
    def _healthy(url: str, timeout: float = 2.0) -> tuple[bool, str | None]:
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 -- URL is validated loopback
                if HTTPStatus.OK <= response.status < HTTPStatus.MULTIPLE_CHOICES:
                    return True, None
                return False, f"HTTP {response.status}"
        except (OSError, urllib.error.URLError) as exc:
            return False, str(exc)

    def _start(self, spec: ServiceSpec, now: float) -> None:
        state = self.states[spec.name]
        if spec.command is None:
            state.status = "DEGRADED"
            state.last_error = "required executable is unavailable"
            state.next_attempt_monotonic = now + 60
            return
        executable = Path(spec.command[0])
        if executable.is_absolute() and not executable.is_file():
            state.status = "DEGRADED"
            state.last_error = f"executable is unavailable: {executable.name}"
            state.next_attempt_monotonic = now + 60
            return
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        stdout_path = LOG_DIR / f"{spec.name}.stdout.log"
        stderr_path = LOG_DIR / f"{spec.name}.stderr.log"
        try:
            with stdout_path.open("ab") as stdout, stderr_path.open("ab") as stderr:
                process = subprocess.Popen(
                    spec.command,
                    cwd=ROOT,
                    env=spec.environment,
                    stdin=subprocess.DEVNULL,
                    stdout=stdout,
                    stderr=stderr,
                    creationflags=flags,
                    shell=False,
                )
        except OSError as exc:
            self._record_failure(spec.name, now, f"start failed: {exc}")
            return
        self.processes[spec.name] = process
        state.status = "STARTING"
        state.pid = process.pid
        state.owned = True
        state.started_at = time.time()
        state.last_error = None
        state.next_attempt_monotonic = now + spec.startup_grace_seconds

    def _record_failure(self, name: str, now: float, error: str) -> None:
        state = self.states[name]
        state.failures += 1
        state.restart_count += 1
        state.last_error = error[:500]
        state.status = "RECOVERING"
        state.restart_times.append(now)
        while state.restart_times and now - state.restart_times[0] > RESTART_WINDOW_SECONDS:
            state.restart_times.popleft()
        if len(state.restart_times) >= MAX_RESTARTS:
            state.status = "DEGRADED"
            state.circuit_open_until = now + CIRCUIT_SECONDS
            state.next_attempt_monotonic = state.circuit_open_until
            state.last_error = "restart circuit open after repeated failures"
        else:
            state.next_attempt_monotonic = now + self.backoffs[name].fail()

    def _terminate_owned(self, name: str, timeout: float = 10.0) -> None:
        process = self.processes.pop(name, None)
        state = self.states[name]
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        state.pid = None
        state.owned = False

    def check_once(self) -> None:
        """Perform one health/recovery pass; exposed for deterministic tests."""

        now = time.monotonic()
        gap = now - self.last_monitor_monotonic
        if gap > max(15.0, MONITOR_INTERVAL * 5):
            self.resume_count += 1
        self.last_monitor_monotonic = now
        with self.lock:
            for spec in self.specs:
                state = self.states[spec.name]
                healthy, error = self._healthy(spec.health_url)
                if healthy:
                    state.status = "READY"
                    state.consecutive_health_failures = 0
                    state.last_error = None
                    state.last_ready_at = time.time()
                    state.circuit_open_until = 0
                    self.backoffs[spec.name].reset()
                    process = self.processes.get(spec.name)
                    if process is None:
                        state.pid = None
                        state.owned = False
                    elif process.poll() is not None:
                        self.processes.pop(spec.name, None)
                        state.pid = None
                        state.owned = False
                    continue
                process = self.processes.get(spec.name)
                if process is not None and process.poll() is not None:
                    self.processes.pop(spec.name, None)
                    state.pid = None
                    state.owned = False
                    self._record_failure(spec.name, now, f"process exited with {process.returncode}")
                    continue
                if now < state.next_attempt_monotonic:
                    continue
                if state.circuit_open_until and now < state.circuit_open_until:
                    continue
                state.consecutive_health_failures += 1
                state.last_error = (error or "health check failed")[:500]
                if process is not None and process.poll() is None:
                    if state.consecutive_health_failures < 3:
                        state.status = "STARTING" if state.status == "STARTING" else "DEGRADED"
                        state.next_attempt_monotonic = now + MONITOR_INTERVAL
                        continue
                    self._terminate_owned(spec.name)
                    self._record_failure(spec.name, now, state.last_error)
                    continue
                self._start(spec, now)
            self._write_status()

    def restart(self, name: str) -> bool:
        with self.lock:
            if name not in self.states:
                return False
            self._terminate_owned(name)
            state = self.states[name]
            state.circuit_open_until = 0
            state.next_attempt_monotonic = 0
            state.consecutive_health_failures = 0
            self.backoffs[name].reset()
            return True

    def repair(self) -> None:
        with self.lock:
            for name, state in self.states.items():
                state.circuit_open_until = 0
                state.next_attempt_monotonic = 0
                state.consecutive_health_failures = 0
                self.backoffs[name].reset()

    def status(self) -> dict[str, Any]:
        with self.lock:
            services = {name: state.public() for name, state in self.states.items()}
        required_ready = all(
            services[spec.name]["status"] == "READY" for spec in self.specs if spec.required
        )
        return {
            "supervisor": "READY" if required_ready else "DEGRADED",
            "pid": os.getpid(),
            "started_at": self.started_at,
            "root": str(ROOT),
            "resume_recoveries": self.resume_count,
            "services": services,
        }

    def _write_status(self) -> None:
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.status(), indent=2)
        temporary = STATUS_PATH.with_name(f"{STATUS_PATH.name}.{os.getpid()}.tmp")
        try:
            temporary.write_text(payload, encoding="utf-8")
            temporary.replace(STATUS_PATH)
        except PermissionError:
            # OneDrive can briefly hold the destination file open; direct write keeps
            # supervision alive and the next pass will restore atomic replacement.
            STATUS_PATH.write_text(payload, encoding="utf-8")
            temporary.unlink(missing_ok=True)
        PID_PATH.write_text(str(os.getpid()), encoding="utf-8")

    def shutdown(self) -> None:
        self.stop_event.set()

    def close(self) -> None:
        with self.lock:
            for spec in reversed(self.specs):
                self._terminate_owned(spec.name)
            self._write_status()
        PID_PATH.unlink(missing_ok=True)


def _handler_for(supervisor: Supervisor) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "OMAI-Supervisor/1"

        def log_message(self, message_format: str, *args: object) -> None:
            return

        def _json(self, status: int, value: dict[str, Any]) -> None:
            payload = json.dumps(value).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def _authorized(self) -> bool:
            supplied = self.headers.get("X-OMAI-Supervisor-Token", "")
            return secrets.compare_digest(supplied, supervisor.token)

        def do_GET(self) -> None:  # noqa: N802 -- BaseHTTPRequestHandler API
            if self.path == "/health/status":
                self._json(HTTPStatus.OK, supervisor.status())
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802 -- BaseHTTPRequestHandler API
            if not self._authorized():
                self._json(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
                return
            if self.path == "/control/shutdown":
                supervisor.shutdown()
                self._json(HTTPStatus.ACCEPTED, {"status": "SHUTTING_DOWN"})
                return
            if self.path == "/control/repair":
                supervisor.repair()
                self._json(HTTPStatus.OK, {"status": "RECOVERING"})
                return
            if self.path.startswith("/control/restart/"):
                name = self.path.rsplit("/", 1)[-1]
                if supervisor.restart(name):
                    self._json(HTTPStatus.OK, {"status": "RECOVERING", "service": name})
                else:
                    self._json(HTTPStatus.NOT_FOUND, {"error": "unknown service"})
                return
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    return Handler


def validate_installation() -> list[str]:
    """Return reproducible configuration errors without starting services."""

    errors: list[str] = []
    voice_python = Path(_voice_python())
    if not voice_python.is_file():
        errors.append("Python 3.12 voice environment is missing")
    models = ROOT / ".models" / "voice"
    required = {
        "wake-word model": models / "wakeword" / "hey_livekit.onnx",
        "Faster-Whisper model": models / "faster-whisper" / "small" / "model.bin",
    }
    for label, path in required.items():
        if not path.is_file():
            errors.append(f"{label} is missing")
    kokoro = models / "kokoro"
    if not kokoro.is_dir() or not any(kokoro.rglob("*.pth")):
        errors.append("Kokoro model is missing")
    if _backend_command() is None:
        errors.append("backend Python, Poetry, or uv is unavailable for backend startup")
    if _find_executable("ollama") is None:
        errors.append("Ollama executable is unavailable")
    return errors


def run() -> int:
    parser = argparse.ArgumentParser(description="Supervise loopback OMAI services")
    parser.add_argument("--check", action="store_true", help="validate installation without starting")
    args = parser.parse_args()
    if args.check:
        errors = validate_installation()
        print(json.dumps({"status": "PASS" if not errors else "FAIL", "errors": errors}))
        return int(bool(errors))

    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    mutex = FileMutex(LOCK_PATH)
    if not mutex.acquire():
        print("OMAI supervisor is already running", file=sys.stderr)
        return 17
    supervisor = Supervisor()
    server = ThreadingHTTPServer((SUPERVISOR_HOST, SUPERVISOR_PORT), _handler_for(supervisor))
    server_thread = threading.Thread(target=server.serve_forever, name="omai-supervisor-control", daemon=True)
    server_thread.start()
    try:
        while not supervisor.stop_event.is_set():
            supervisor.check_once()
            supervisor.stop_event.wait(MONITOR_INTERVAL)
    except KeyboardInterrupt:
        supervisor.shutdown()
    finally:
        server.shutdown()
        server.server_close()
        supervisor.close()
        mutex.release()
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
