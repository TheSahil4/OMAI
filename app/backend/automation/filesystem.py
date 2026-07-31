from __future__ import annotations

import shutil
from pathlib import Path
from threading import Event

from send2trash import send2trash  # type: ignore[import-untyped]

from .contracts import AutomationError, AutomationErrorCode


class SafeFilesystem:
    def __init__(self, roots: list[Path], max_files: int = 1_000, max_bytes: int = 536_870_912) -> None:
        self.roots = [root.resolve() for root in roots]
        self.max_files = max_files
        self.max_bytes = max_bytes
        for root in self.roots:
            root.mkdir(parents=True, exist_ok=True)

    def resolve(self, value: str | Path, *, must_exist: bool = False) -> Path:
        try:
            path = Path(value).expanduser().resolve(strict=must_exist)
        except OSError as exc:
            raise AutomationError(
                AutomationErrorCode.PATH_NOT_ALLOWED,
                "Path does not exist or cannot be accessed.",
            ) from exc
        if path.is_symlink() or not any(path == root or root in path.parents for root in self.roots):
            raise AutomationError(AutomationErrorCode.PATH_NOT_ALLOWED, "Path is outside approved automation roots.")
        return path

    def list(self, path: str, search: str | None = None) -> list[dict[str, object]]:
        root = self.resolve(path, must_exist=True)
        items = list(root.glob(search or "*"))[: self.max_files]
        return [
            {
                "name": item.name,
                "path": str(item),
                "is_directory": item.is_dir(),
                "size": item.stat().st_size if item.is_file() else 0,
                "modified_at": item.stat().st_mtime,
            }
            for item in items
            if not item.is_symlink()
        ]

    def create_folder(self, path: str) -> Path:
        target = self.resolve(path)
        target.mkdir(parents=True, exist_ok=False)
        return target

    def copy(self, source: str, destination: str, cancel: Event | None = None) -> Path:
        src = self.resolve(source, must_exist=True)
        dst = self.resolve(destination)
        self._check_destination(dst)
        self._check_size(src)
        if cancel and cancel.is_set():
            raise AutomationError(AutomationErrorCode.ACTION_CANCELLED, "File operation cancelled.")
        shutil.copytree(src, dst) if src.is_dir() else shutil.copy2(src, dst)
        return dst

    def move(self, source: str, destination: str) -> Path:
        src = self.resolve(source, must_exist=True)
        dst = self.resolve(destination)
        self._check_destination(dst)
        self._check_size(src)
        return Path(shutil.move(str(src), str(dst)))

    def rename(self, source: str, name: str) -> Path:
        if Path(name).name != name or name in {".", ".."}:
            raise AutomationError(AutomationErrorCode.PATH_NOT_ALLOWED, "Rename must be a simple filename.")
        src = self.resolve(source, must_exist=True)
        dst = self.resolve(src.with_name(name))
        self._check_destination(dst)
        return src.rename(dst)

    def recycle(self, path: str) -> None:
        target = self.resolve(path, must_exist=True)
        if target in self.roots:
            raise AutomationError(AutomationErrorCode.PATH_NOT_ALLOWED, "Approved roots cannot be deleted.")
        send2trash(str(target))

    @staticmethod
    def metadata(path: Path) -> dict[str, object]:
        return {"path": str(path), "exists": path.exists(), "is_directory": path.is_dir() if path.exists() else False}

    @staticmethod
    def _check_destination(path: Path) -> None:
        if path.exists():
            raise AutomationError(AutomationErrorCode.FILE_CONFLICT, "Destination already exists.")

    def _check_size(self, path: Path) -> None:
        if path.is_file():
            if path.stat().st_size > self.max_bytes:
                raise AutomationError(AutomationErrorCode.ACTION_NOT_ALLOWED, "File exceeds automation size limit.")
            return
        files = [item for item in path.rglob("*") if item.is_file() and not item.is_symlink()]
        if len(files) > self.max_files or sum(item.stat().st_size for item in files) > self.max_bytes:
            raise AutomationError(AutomationErrorCode.ACTION_NOT_ALLOWED, "Folder exceeds automation limits.")
