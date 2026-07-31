from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from .contracts import AutomationError, AutomationErrorCode


class WindowsController:
    ALIASES = {
        "notepad": "notepad.exe",
        "calculator": "calc.exe",
        "explorer": "explorer.exe",
    }

    def __init__(self, module: Any | None = None) -> None:
        self._module = module

    def _windows(self) -> Any:
        if self._module is None:
            import pygetwindow  # type: ignore[import-untyped]

            self._module = pygetwindow
        return self._module

    def enumerate(self) -> list[dict[str, object]]:
        return [
            {
                "title": window.title,
                "left": window.left,
                "top": window.top,
                "width": window.width,
                "height": window.height,
                "active": bool(getattr(window, "isActive", False)),
                "minimized": bool(getattr(window, "isMinimized", False)),
                "maximized": bool(getattr(window, "isMaximized", False)),
            }
            for window in self._windows().getAllWindows()
            if window.title and getattr(window, "visible", True)
        ]

    def open_app(self, alias: str, path: str | None = None) -> int:
        executable = self.ALIASES.get(alias.casefold())
        if executable is None:
            raise AutomationError(AutomationErrorCode.ACTION_NOT_ALLOWED, "Application alias is not allowlisted.")
        arguments = [executable]
        if path:
            arguments.append(str(Path(path)))
        process = subprocess.Popen(arguments, shell=False)
        return process.pid

    def focus(self, title: str) -> None:
        window = self._find(title)
        if getattr(window, "isMinimized", False):
            window.restore()
        window.activate()

    def state(self, title: str, operation: str) -> None:
        window = self._find(title)
        method = {
            "minimize": window.minimize,
            "maximize": window.maximize,
            "restore": window.restore,
            "close": window.close,
        }.get(operation)
        if method is None:
            raise AutomationError(AutomationErrorCode.ACTION_NOT_ALLOWED, "Unsupported window operation.")
        method()

    def active_title(self) -> str | None:
        active = self._windows().getActiveWindow()
        return str(active.title) if active is not None else None

    def _find(self, title: str) -> Any:
        matches = [window for window in self._windows().getWindowsWithTitle(title) if window.title]
        if len(matches) != 1:
            raise AutomationError(
                AutomationErrorCode.WINDOW_NOT_FOUND,
                "Window was not found or the title was ambiguous.",
            )
        return matches[0]
