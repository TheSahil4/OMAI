from __future__ import annotations

import queue
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import uuid4

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from .contracts import AutomationError, AutomationErrorCode
from .filesystem import SafeFilesystem


class _Handler(FileSystemEventHandler):
    def __init__(self, watcher_id: str, events: queue.Queue[dict[str, object]], debounce: float) -> None:
        self.watcher_id = watcher_id
        self.events = events
        self.debounce = debounce
        self._last: dict[tuple[str, str], float] = {}

    def on_any_event(self, event: FileSystemEvent) -> None:
        source = str(event.src_path)
        if Path(source).name.startswith(("~", ".~", ".tmp")):
            return
        key = (event.event_type, source)
        now = time.monotonic()
        if now - self._last.get(key, 0) < self.debounce:
            return
        self._last[key] = now
        payload: dict[str, object] = {
            "watcher_id": self.watcher_id,
            "change_type": event.event_type,
            "path": source,
            "is_directory": event.is_directory,
        }
        if hasattr(event, "dest_path"):
            payload["destination"] = str(event.dest_path)
        with suppress(queue.Full):
            self.events.put_nowait(payload)


@dataclass(slots=True)
class Watcher:
    watcher_id: str
    path: Path
    recursive: bool
    observer: Any


class WatchdogManager:
    def __init__(self, filesystem: SafeFilesystem, queue_size: int = 256) -> None:
        self.filesystem = filesystem
        self.events: queue.Queue[dict[str, object]] = queue.Queue(maxsize=queue_size)
        self._watchers: dict[str, Watcher] = {}
        self._lock = Lock()

    def start(self, path: str, recursive: bool = False) -> Watcher:
        resolved = self.filesystem.resolve(path, must_exist=True)
        if not resolved.is_dir():
            raise AutomationError(AutomationErrorCode.PATH_NOT_ALLOWED, "Watcher target must be a folder.")
        watcher_id = str(uuid4())
        observer = Observer()
        observer.schedule(_Handler(watcher_id, self.events, 0.25), str(resolved), recursive=recursive)
        observer.start()
        watcher = Watcher(watcher_id, resolved, recursive, observer)
        with self._lock:
            self._watchers[watcher_id] = watcher
        return watcher

    def stop(self, watcher_id: str) -> bool:
        with self._lock:
            watcher = self._watchers.pop(watcher_id, None)
        if watcher is None:
            return False
        watcher.observer.stop()
        watcher.observer.join(timeout=3)
        return True

    def list(self) -> list[dict[str, object]]:
        with self._lock:
            return [
                {"watcher_id": item.watcher_id, "path": str(item.path), "recursive": item.recursive}
                for item in self._watchers.values()
            ]

    def poll(self, timeout: float = 0.25) -> dict[str, object] | None:
        try:
            return self.events.get(timeout=timeout)
        except queue.Empty:
            return None

    def shutdown(self) -> None:
        for watcher_id in [item["watcher_id"] for item in self.list()]:
            self.stop(str(watcher_id))
