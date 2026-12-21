"""Durable, size-bounded SQLite event queue."""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from functools import wraps

MAX_BYTES = 10_000_000
PAGE_SIZE = 4096
REJECTION_LOG_LIMIT = 1000


def synchronized(method):
    @wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapper


class QueueStore:
    def __init__(self, path: str | Path, collector_id: str | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=0.25)
        self.db.execute("PRAGMA journal_mode=DELETE")
        # A separate bounded journal keeps rejection metadata from evicting
        # unrelated queued activity when the queue is full. ATTACH allows the
        # deletion, loss counter and journal entry to commit atomically.
        journal_path = self.path.with_name(self.path.name + ".rejections")
        self.db.execute("ATTACH DATABASE ? AS rejection_log", (str(journal_path),))
        self.db.execute("PRAGMA rejection_log.journal_mode=DELETE")
        self.db.execute("""CREATE TABLE IF NOT EXISTS rejection_log.entries(
            seq INTEGER PRIMARY KEY AUTOINCREMENT, interval_id TEXT NOT NULL,
            rejected_at TEXT NOT NULL, reason TEXT NOT NULL)""")
        self.page_size = self.db.execute("PRAGMA page_size").fetchone()[0]
        self.db.execute(f"PRAGMA max_page_count={MAX_BYTES // self.page_size}")
        self.db.execute("""CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS events(
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            interval_id TEXT UNIQUE NOT NULL,
            payload TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'pending',
            reason TEXT NOT NULL DEFAULT '')""")
        if "revision" not in {row[1] for row in self.db.execute("PRAGMA table_info(events)")}:
            self.db.execute("ALTER TABLE events ADD COLUMN revision TEXT NOT NULL DEFAULT '0'")
        row = self.db.execute("SELECT value FROM meta WHERE key='collector_id'").fetchone()
        self.collector_id = row[0] if row else (collector_id or str(uuid.uuid4()))
        self.db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('collector_id',?)", (self.collector_id,))
        self.db.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('paused','0')")
        self.db.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('dropped_count','0')")
        self.db.commit()
        self._cleanup_marker = self.path.with_name(self.path.name + ".clear-session")
        self._cleanup_pending = False
        self.finish_session_cleanup()
        # Earlier agents retained rejected payloads in the queue. Migrate
        # them once, counting each as a loss and retaining only metadata.
        legacy = dict(self.db.execute("SELECT interval_id,reason FROM events WHERE state='rejected'"))
        if legacy:
            self.reject(legacy)
        # A legacy database can already exceed the requested page limit.
        # Compact it on open, then apply the limit again after shrinking.
        self._trim()
        self.db.execute(f"PRAGMA max_page_count={MAX_BYTES // self.page_size}")

    @property
    @synchronized
    def paused(self) -> bool:
        row = self.db.execute("SELECT value FROM meta WHERE key='paused'").fetchone()
        return bool(row and row[0] == "1")

    @synchronized
    def set_paused(self, paused: bool) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('paused',?)", ("1" if paused else "0",))
        self.db.commit()

    @property
    @synchronized
    def server_url(self) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key='server_url'").fetchone()
        return row[0] if row else None

    @synchronized
    def set_server_url(self, url: str | None) -> None:
        if url is None:
            self.db.execute("DELETE FROM meta WHERE key='server_url'")
        else:
            self.db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('server_url',?)", (url,))
        self.db.commit()

    @property
    @synchronized
    def dropped_count(self) -> int:
        """Total intervals lost to overflow or confirmed data rejection."""
        row = self.db.execute("SELECT value FROM meta WHERE key='dropped_count'").fetchone()
        return int(row[0]) if row else 0

    @property
    @synchronized
    def pending_count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM events WHERE state='pending'").fetchone()[0]

    @synchronized
    def rejection_log(self) -> list[dict[str, str]]:
        """Recent rejection metadata, newest first. Activity payloads are never stored."""
        rows = self.db.execute(
            "SELECT interval_id,rejected_at,reason FROM rejection_log.entries ORDER BY seq DESC"
        ).fetchall()
        return [dict(zip(("interval_id", "rejected_at", "reason"), row)) for row in rows]

    def _drop_oldest(self) -> bool:
        """Remove one oldest row and durably count the data loss."""
        row = self.db.execute("SELECT seq FROM events ORDER BY seq LIMIT 1").fetchone()
        if not row:
            return False
        self.db.execute("DELETE FROM events WHERE seq=?", row)
        self.db.execute("UPDATE meta SET value=CAST(value AS INTEGER)+1 WHERE key='dropped_count'")
        self.db.commit()
        return True

    def _trim(self) -> None:
        # Free pages remain in the file and SQLite reuses them on later writes.
        # The page limit and the write retry loop enforce the cap without
        # deleting rows merely because the file has reached that limit.
        if self.bytes_on_disk <= MAX_BYTES:
            return
        # An older database may already exceed the limit. Reclaim its free
        # pages first, then evict only if the compacted database is still big.
        while True:
            pages = self.db.execute("PRAGMA page_count").fetchone()[0]
            free = self.db.execute("PRAGMA freelist_count").fetchone()[0]
            if (pages - free) * self.page_size <= MAX_BYTES:
                self.db.execute("VACUUM")
                return
            if not self._drop_oldest():
                return

    @synchronized
    def capability(self, url: str) -> bool:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", ("revisions:" + url,)).fetchone()
        return bool(row and row[0] == "1")

    @synchronized
    def set_capability(self, url: str, enabled: bool) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)",
                        ("revisions:" + url, "1" if enabled else "0"))
        self.db.commit()

    @synchronized
    def active_event(self):
        row = self.db.execute("SELECT value FROM meta WHERE key='active_event'").fetchone()
        return json.loads(row[0]) if row else None

    @synchronized
    def add(self, event: dict[str, Any], active: bool | None = None) -> None:
        revision = event.get("revision", 0)
        if type(revision) is not int or not 0 <= revision < 2**64:
            raise ValueError("Invalid interval revision")
        data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        while True:
            try:
                with self.db:
                    row = self.db.execute("SELECT revision FROM events WHERE interval_id=?",
                                          (event["interval_id"],)).fetchone()
                    if row is None:
                        self.db.execute("INSERT INTO events(interval_id,payload,revision) VALUES(?,?,?)",
                                        (event["interval_id"], data, str(revision)))
                    elif revision > int(row[0]):
                        self.db.execute("UPDATE events SET payload=?,revision=? WHERE interval_id=?",
                                        (data, str(revision), event["interval_id"]))
                    else:
                        raise ValueError("Interval revision must increase")
                    if active is True:
                        self.db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('active_event',?)", (data,))
                    elif active is False:
                        self.db.execute("DELETE FROM meta WHERE key='active_event'")
                self._trim()
                return
            except sqlite3.OperationalError as exc:
                self.db.rollback()
                if "full" not in str(exc).lower():
                    raise
                if not self._drop_oldest():
                    raise

    @synchronized
    def pending(self, limit: int = 500) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT payload FROM events WHERE state='pending' ORDER BY seq LIMIT ?", (limit,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    @synchronized
    def pending_ids(self, ids: list[str]) -> set[str]:
        """Return still queued IDs from a send snapshot (at most 500)."""
        if not ids:
            return set()
        placeholders = ",".join("?" for _ in ids)
        return {row[0] for row in self.db.execute(
            f"SELECT interval_id FROM events WHERE state='pending' AND interval_id IN ({placeholders})", ids
        )}

    @synchronized
    def all(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT seq,interval_id,payload,state,reason FROM events ORDER BY seq").fetchall()
        return [{"seq": r[0], "interval_id": r[1], "event": json.loads(r[2]), "state": r[3], "reason": r[4]} for r in rows]

    @synchronized
    def matching(self, events: list[dict]) -> list[dict]:
        return [event for event in events if self.db.execute(
            "SELECT 1 FROM events WHERE interval_id=? AND revision=? AND state='pending'",
            (event["interval_id"], str(event.get("revision", 0)))).fetchone()]

    @synchronized
    def acknowledge_events(self, events: list[dict]) -> None:
        self.db.executemany("DELETE FROM events WHERE interval_id=? AND revision=?",
                            [(e["interval_id"], str(e.get("revision", 0))) for e in events])
        self.db.commit()

    @synchronized
    def acknowledge(self, ids: list[str]) -> None:
        self.db.executemany("DELETE FROM events WHERE interval_id=?", [(item,) for item in ids])
        self.db.commit()

    @synchronized
    def reject(self, ids_and_reasons: dict[str, str]) -> None:
        timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        try:
            with self.db:
                for interval_id, reason in ids_and_reasons.items():
                    deleted = self.db.execute("DELETE FROM events WHERE interval_id=?", (interval_id,)).rowcount
                    if not deleted:
                        continue
                    self.db.execute(
                        "INSERT INTO rejection_log.entries(interval_id,rejected_at,reason) VALUES(?,?,?)",
                        (interval_id, timestamp, str(reason)[:1024]),
                    )
                    self.db.execute("UPDATE meta SET value=CAST(value AS INTEGER)+1 WHERE key='dropped_count'")
                self.db.execute("""DELETE FROM rejection_log.entries WHERE seq NOT IN
                    (SELECT seq FROM rejection_log.entries ORDER BY seq DESC LIMIT ?)""", (REJECTION_LOG_LIMIT,))
        except Exception:
            self.db.rollback()
            raise

    @synchronized
    def clear(self) -> None:
        self.db.execute("DELETE FROM events")
        self.db.commit()

    @synchronized
    def clear_session(self) -> bool:
        # Persist intent before touching SQLite so a crash cannot restore the
        # previous queue. Never wait for another SQLite writer during sign out.
        self._cleanup_pending = True
        try:
            self._cleanup_marker.touch()
        except OSError:
            # A full or read-only directory must not prevent local sign-out.
            # Still try the database and keep the in-process login gate closed.
            pass
        busy_timeout = self.db.execute("PRAGMA busy_timeout").fetchone()[0]
        self.db.execute("PRAGMA busy_timeout=0")
        try:
            with self.db:
                self.db.execute("DELETE FROM events")
                self.db.execute("DELETE FROM meta WHERE key IN ('server_url','active_event')")
        except sqlite3.OperationalError as exc:
            if (getattr(exc, "sqlite_errorcode", 0) & 0xff) not in (
                sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_FULL,
                sqlite3.SQLITE_READONLY, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_CANTOPEN,
            ):
                raise
            return False
        finally:
            self.db.execute(f"PRAGMA busy_timeout={busy_timeout}")
        try:
            self._cleanup_marker.unlink(missing_ok=True)
        except OSError:
            return False
        self._cleanup_pending = False
        return True

    @synchronized
    def retry_session_cleanup(self) -> bool:
        return (not self._cleanup_pending and not self._cleanup_marker.exists()) or self.clear_session()

    @synchronized
    def finish_session_cleanup(self) -> None:
        if not self.retry_session_cleanup():
            raise RuntimeError("The previous session queue is still locked.")

    @property
    @synchronized
    def bytes_on_disk(self) -> int:
        return self.path.stat().st_size if self.path.exists() else 0

    @synchronized
    def close(self) -> None:
        self.db.close()
