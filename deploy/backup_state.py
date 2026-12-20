"""Backup journal, exclusive execution, and automatic retention."""

from __future__ import annotations

import json
import os
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import gaze
from .backup import BackupError

AUTO_NAME = re.compile(r"auto-\d{8}T\d{12}Z-[0-9a-f]{32}\.gazebak")


@contextmanager
def file_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise BackupError("Another backup operation is running") from exc
        yield


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def state_dir() -> Path:
    return gaze.DATA / "auth"


def status() -> dict:
    path = state_dir() / "backup-status.json"
    if not path.exists():
        return {"last_success": None, "last_attempt": None}
    return json.loads(path.read_text(encoding="utf-8"))


def record(kind: str, *, path: Path | None = None, error: str | None = None) -> None:
    directory = state_dir()
    directory.mkdir(parents=True, exist_ok=True)
    entry = {"time": datetime.now(timezone.utc).isoformat(), "kind": kind,
             "result": "failed" if error is not None else "success",
             "error": error[:1024] if error is not None else None,
             "path": str(path) if path else None}
    # Journal updates must also work when a scheduled run cannot acquire the operation lock.
    import time
    for _ in range(100):
        try:
            with file_lock(directory / ".backup-journal.lock"):
                current = status()
                if error is None:
                    current["last_success"] = entry["time"]
                current["last_attempt"] = entry
                journal = directory / "backup-journal.jsonl"
                fd = os.open(journal, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as stream:
                    stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                atomic_json(directory / "backup-status.json", current)
                return
        except BackupError:
            time.sleep(0.05)
    raise BackupError("Cannot acquire backup journal lock")


def automatic_path() -> Path:
    from .backup_schedule import directory
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return directory() / f"auto-{stamp}-{uuid.uuid4().hex}.gazebak"


def rotate(keep: int) -> None:
    if keep < 1:
        raise BackupError("Retention must be at least one")
    from .backup_schedule import directory as automatic_directory
    directory = automatic_directory()
    if not directory.exists():
        return
    # Only files recorded as successful automatic backups are eligible.
    journal = state_dir() / "backup-journal.jsonl"
    if not journal.exists():
        return
    entries = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    paths = {Path(e["path"]).resolve() for e in entries
             if e["kind"] == "automatic" and e["result"] == "success" and e.get("path")}
    eligible = sorted(p for p in paths if p.parent == directory.resolve()
                      and AUTO_NAME.fullmatch(p.name) and p.is_file() and not p.is_symlink())
    for path in eligible[:-keep]:
        path.unlink()
