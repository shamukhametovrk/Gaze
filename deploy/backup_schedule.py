"""Manage the daily systemd timer for automatic backups."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from . import gaze
from .backup import BackupError
from .backup_state import atomic_json

DEFAULT = {"enabled": False, "time": "03:00", "timezone": "local", "keep": 7}
UNIT_DIR = Path(os.environ.get("GAZE_SYSTEMD_DIR", "/etc/systemd/system"))
TIMER = "gaze-backup.timer"
SERVICE = "gaze-backup.service"


def settings() -> dict:
    import json
    path = gaze.CONFIG / "backup-schedule.json"
    return {**DEFAULT, **json.loads(path.read_text(encoding="utf-8"))} if path.exists() else dict(DEFAULT)


def validate(hour: str, zone: str, keep: int) -> None:
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", hour):
        raise BackupError("Time must be HH:MM")
    if zone != "local":
        if not re.fullmatch(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*", zone):
            raise BackupError("Invalid time zone")
        base = Path("/usr/share/zoneinfo").resolve()
        path = (base / zone).resolve()
        if base not in path.parents or not path.is_file():
            raise BackupError("Unknown time zone")
    if type(keep) is not int or keep < 1:
        raise BackupError("Retention must be a positive integer")


def directory() -> Path:
    value = settings().get("directory")
    return Path(value) if value else gaze.DATA / "backups" / "automatic"


def validate_directory(value: object) -> str:
    if (not isinstance(value, str) or not value or len(value) > 4096
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
            or not Path(value).is_absolute()):
        raise BackupError("Backup directory must be an absolute path")
    return value


def validate_snapshot(value: object) -> dict:
    if not isinstance(value, dict) or type(value.get("enabled")) is not bool:
        raise BackupError("Invalid backup schedule")
    if set(value) - {"enabled", "time", "timezone", "keep", "directory"}:
        raise BackupError("Invalid backup schedule fields")
    if not isinstance(value.get("time"), str) or not isinstance(value.get("timezone"), str):
        raise BackupError("Invalid backup schedule")
    validate(value["time"], value["timezone"], value.get("keep"))
    if "directory" in value:
        validate_directory(value["directory"])
    return value


def restore_settings(value: dict) -> None:
    desired = validate_snapshot(value)
    if desired == settings():
        return
    if desired["enabled"]:
        configure(["enable", desired["time"], desired["timezone"], str(desired["keep"]),
                   desired.get("directory", str(gaze.DATA / "backups" / "automatic"))])
    elif settings()["enabled"]:
        configure(["disable"])
    atomic_json(gaze.CONFIG / "backup-schedule.json", desired)


def _systemctl(*args: str) -> None:
    try:
        result = subprocess.run(["systemctl", *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BackupError(f"Cannot manage systemd timer: {exc}") from exc
    if result.returncode:
        raise BackupError((result.stderr or result.stdout).strip() or "systemctl failed")


def remove_units() -> None:
    """Remove only Gaze's units before uninstalling its command."""
    paths = (UNIT_DIR / SERVICE, UNIT_DIR / TIMER)
    if not any(path.exists() for path in paths):
        if settings()["enabled"]:
            raise BackupError("Automatic backup is enabled but its systemd units are missing")
        return
    _systemctl("disable", "--now", TIMER)
    for path in paths:
        path.unlink(missing_ok=True)
    _systemctl("daemon-reload")
    current = settings()
    current["enabled"] = False
    atomic_json(gaze.CONFIG / "backup-schedule.json", current)


def configure(args: list[str]) -> None:
    if not args:
        raise BackupError("Usage: gaze backup schedule enable [HH:MM] [TIMEZONE] [KEEP] [DIRECTORY] | disable")
    current = settings()
    if args == ["disable"]:
        if current["enabled"] or (UNIT_DIR / TIMER).exists():
            _systemctl("disable", "--now", TIMER)
        current["enabled"] = False
        atomic_json(gaze.CONFIG / "backup-schedule.json", current)
        print("Automatic backup disabled.")
        return
    if args[0] != "enable" or len(args) > 5:
        raise BackupError("Usage: gaze backup schedule enable [HH:MM] [TIMEZONE] [KEEP] [DIRECTORY] | disable")
    hour = args[1] if len(args) > 1 else current["time"]
    zone = args[2] if len(args) > 2 else current["timezone"]
    try:
        keep = int(args[3]) if len(args) > 3 else current["keep"]
    except ValueError as exc:
        raise BackupError("Retention must be a positive integer") from exc
    validate(hour, zone, keep)
    executable = str(gaze.COMMAND)
    if not gaze.COMMAND.is_absolute() or any(c in executable for c in '\n\r"'):
        raise BackupError("Invalid Gaze command path")
    executable = executable.replace("\\", "\\\\").replace("%", "%%").replace("$", "$$")
    calendar = f"*-*-* {hour}:00" + (f" {zone}" if zone != "local" else "")
    UNIT_DIR.mkdir(parents=True, exist_ok=True)
    units = {path: path.read_bytes() if path.exists() else None
             for path in (UNIT_DIR / SERVICE, UNIT_DIR / TIMER)}
    updated = {"enabled": True, "time": hour, "timezone": zone, "keep": keep}
    if len(args) > 4 or "directory" in current:
        updated["directory"] = validate_directory(args[4] if len(args) > 4 else current["directory"])
    try:
        (UNIT_DIR / SERVICE).write_text(
            f'[Unit]\nDescription=Gaze automatic backup\n\n[Service]\nType=oneshot\nExecStart="{executable}" backup run\n',
            encoding="utf-8")
        (UNIT_DIR / TIMER).write_text(
            f"[Unit]\nDescription=Daily Gaze backup\n\n[Timer]\nOnCalendar={calendar}\nPersistent=true\n"
            f"Unit={SERVICE}\n\n[Install]\nWantedBy=timers.target\n", encoding="utf-8")
        _systemctl("daemon-reload")
        atomic_json(gaze.CONFIG / "backup-schedule.json", updated)
        _systemctl("enable", "--now", TIMER)
        _systemctl("restart", TIMER)
    except (BackupError, OSError):
        atomic_json(gaze.CONFIG / "backup-schedule.json", current)
        for path, content in units.items():
            if content is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(content)
        try:
            _systemctl("daemon-reload")
            if current["enabled"]:
                _systemctl("restart", TIMER)
            else:
                _systemctl("disable", "--now", TIMER)
        except BackupError:
            pass
        raise
    print(f"Automatic backup enabled at {hour} ({zone}); retention {keep}.")
