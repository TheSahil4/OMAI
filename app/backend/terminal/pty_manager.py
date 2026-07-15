"""POSIX pseudoterminal lifecycle management."""

import os
import selectors
import shutil
import signal
import time
from contextlib import suppress
from types import TracebackType

if os.name == "posix":
    import fcntl
    import pty
    import struct
    import termios


class PTYManager:
    """Create and manage a single native POSIX pseudoterminal."""

    def __init__(self) -> None:
        self.selector = selectors.DefaultSelector()
        self.master_fd: int | None = None
        self.pid: int | None = None

    def create_terminal(self, command: str | None = None) -> tuple[int, int]:
        """Start *command* attached to a new PTY and return its fd and PID."""
        if os.name != "posix":
            raise OSError("Native PTYs require a POSIX host; use ConPTY on Windows")
        if self.master_fd is not None:
            raise RuntimeError("A terminal is already active")

        executable = command or os.environ.get("SHELL") or "/bin/sh"
        resolved_command = shutil.which(executable)
        if resolved_command is None:
            raise FileNotFoundError(f"Terminal command not found: {executable}")

        pid, master_fd = pty.fork()  # type: ignore[attr-defined]
        if pid == 0:
            os.execl(resolved_command, resolved_command)

        os.set_blocking(master_fd, False)
        self.master_fd = master_fd
        self.pid = pid
        self.selector.register(master_fd, selectors.EVENT_READ)
        return master_fd, pid

    def read(self, size: int = 4096) -> bytes:
        """Read currently available output from the terminal."""
        master_fd = self._require_terminal()
        if size <= 0:
            raise ValueError("size must be positive")
        try:
            return os.read(master_fd, size)
        except BlockingIOError:
            return b""

    def write(self, data: bytes) -> int:
        """Write raw input to the terminal."""
        return os.write(self._require_terminal(), data)

    def resize(self, rows: int, columns: int) -> None:
        """Update the terminal window dimensions."""
        if rows <= 0 or columns <= 0:
            raise ValueError("rows and columns must be positive")
        dimensions = struct.pack("HHHH", rows, columns, 0, 0)
        fcntl.ioctl(  # type: ignore[attr-defined]
            self._require_terminal(),
            termios.TIOCSWINSZ,  # type: ignore[attr-defined]
            dimensions,
        )

    def close(self, timeout_seconds: float = 2.0) -> None:
        """Close the PTY, terminate its process group, and reap the child."""
        if timeout_seconds < 0:
            raise ValueError("timeout_seconds cannot be negative")

        master_fd, pid = self.master_fd, self.pid
        self.master_fd = None
        self.pid = None

        if master_fd is not None:
            with suppress(KeyError):
                self.selector.unregister(master_fd)
            with suppress(OSError):
                os.close(master_fd)

        if pid is None or os.name != "posix":
            return

        with suppress(ProcessLookupError):
            os.killpg(pid, signal.SIGHUP)  # type: ignore[attr-defined]

        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            try:
                completed_pid, _ = os.waitpid(pid, os.WNOHANG)  # type: ignore[attr-defined]
            except ChildProcessError:
                return
            if completed_pid == pid:
                return
            time.sleep(0.05)

        with suppress(ProcessLookupError):
            os.killpg(pid, signal.SIGKILL)  # type: ignore[attr-defined]
        with suppress(ChildProcessError):
            os.waitpid(pid, 0)

    def _require_terminal(self) -> int:
        if self.master_fd is None:
            raise RuntimeError("No terminal is active")
        return self.master_fd

    def __enter__(self) -> "PTYManager":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
