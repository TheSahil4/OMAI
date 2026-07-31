from __future__ import annotations

from pathlib import Path
from typing import Any

from .contracts import ActionType, AutomationAction, AutomationError, AutomationErrorCode


class ActionVerifier:
    def verify(self, action: AutomationAction, output: dict[str, Any]) -> dict[str, Any]:
        kind = action.action_type
        if kind is ActionType.FILESYSTEM_CREATE_FOLDER:
            verified = Path(str(output.get("path", ""))).is_dir()
            result = {"folder_exists": verified}
        elif kind in {ActionType.FILESYSTEM_COPY, ActionType.FILESYSTEM_MOVE, ActionType.FILESYSTEM_RENAME}:
            verified = Path(str(output.get("destination", ""))).exists()
            result = {"destination_exists": verified}
        elif kind is ActionType.FILESYSTEM_DELETE:
            verified = not Path(str(output.get("path", ""))).exists()
            result = {"source_removed": verified, "recycled": True}
        elif kind is ActionType.DESKTOP_OPEN_APP:
            verified = int(output.get("pid", 0)) > 0
            result = {"process_started": verified}
        elif kind in {
            ActionType.DESKTOP_CLICK,
            ActionType.DESKTOP_DOUBLE_CLICK,
            ActionType.DESKTOP_RIGHT_CLICK,
            ActionType.DESKTOP_TYPE,
            ActionType.DESKTOP_HOTKEY,
        }:
            verified = bool(output.get("after_frame_id"))
            result = {"fresh_frame_captured": verified}
        else:
            return {"verified": True}
        if not verified:
            raise AutomationError(AutomationErrorCode.VERIFICATION_FAILED, "Post-action verification failed.")
        return result
