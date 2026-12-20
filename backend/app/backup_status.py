"""Read the latest backup result written by the management CLI."""

import json
from pathlib import Path

from fastapi import APIRouter, Depends

from .auth import get_current_session

router = APIRouter(tags=["Сервис"])
STATUS_FILE = Path("/data/backup-status.json")


@router.get("/backup/status")
def backup_status(_session: dict = Depends(get_current_session)):
    if not STATUS_FILE.exists():
        return {"last_success": None, "last_attempt": None}
    try:
        status = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        if not isinstance(status, dict):
            raise ValueError("Invalid backup status")
        attempt = status.get("last_attempt")
        if attempt is not None and not isinstance(attempt, dict):
            raise ValueError("Invalid backup attempt")
        public = {key: attempt.get(key) for key in ("time", "kind", "result", "error")} if attempt else None
        return {"last_success": status.get("last_success"), "last_attempt": public}
    except (OSError, ValueError, TypeError):
        return {"last_success": None, "last_attempt": None}
