"""Authentication domain helpers and SQLite persistence primitives."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import threading
import uuid
from concurrent.futures import Future
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

SESSION_DAYS = 90
PASSWORD_MIN = 15
PASSWORD_MAX = 128


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(value: datetime | None = None) -> str:
    return (value or utc_now()).isoformat(timespec="seconds").replace("+00:00", "Z")


def password_is_valid(password: str) -> bool:
    return PASSWORD_MIN <= len(password) <= PASSWORD_MAX


def hash_password(password: str, *, salt: bytes | None = None, rounds: int = 310_000) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)
    return f"pbkdf2_sha256${rounds}${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, rounds, salt, digest = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(rounds)).hex()
        return hmac.compare_digest(candidate, digest)
    except (ValueError, TypeError):
        return False


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def sqlite_path(database_url: str | None) -> str:
    if not database_url or database_url == ":memory:":
        return ":memory:"
    if database_url.startswith("sqlite:///"):
        parsed = urlparse(database_url)
        path = unquote(parsed.path)
        if os.name == "nt" and len(path) > 2 and path[0] == "/" and path[2] == ":":
            path = path[1:]
        return path
    if database_url.startswith("sqlite:"):
        return database_url.removeprefix("sqlite:").lstrip("/") or ":memory:"
    # Convenient for tests and local deployments that supply a plain filename.
    return database_url


class AuthStore:
    def __init__(self, database_url: str | None = None):
        self.path = sqlite_path(database_url)
        # SQLite allows one writer. Queue simultaneous renewals in this worker
        # rather than making every connection compete in SQLite's busy handler.
        self._renewal_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: list[tuple[str, str, Future]] = []
        if self.path != ":memory:":
            Path(self.path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def initialize(self, initial_password: str | None = None) -> None:
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS owner_account (
                    owner_id INTEGER PRIMARY KEY CHECK(owner_id = 1),
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    password_changed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS auth_sessions (
                    session_id TEXT PRIMARY KEY,
                    owner_id INTEGER NOT NULL REFERENCES owner_account(owner_id),
                    token_hash TEXT NOT NULL UNIQUE,
                    client_type TEXT NOT NULL CHECK(client_type IN ('web','android','browser_extension','windows_agent')),
                    collector_id TEXT,
                    created_at TEXT NOT NULL,
                    last_used_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT,
                    CHECK((client_type = 'web' AND collector_id IS NULL) OR
                          (client_type <> 'web' AND collector_id IS NOT NULL))
                );
                CREATE INDEX IF NOT EXISTS idx_auth_sessions_live ON auth_sessions(revoked_at, expires_at, created_at, session_id);
                CREATE INDEX IF NOT EXISTS idx_auth_sessions_collector ON auth_sessions(collector_id);
                CREATE TABLE IF NOT EXISTS collectors (
                    collector_id TEXT PRIMARY KEY,
                    client_type TEXT NOT NULL,
                    name TEXT NOT NULL,
                    name_key TEXT NOT NULL UNIQUE
                );
            """)
            # Preserve identities from all sessions, including expired and revoked ones.
            db.execute("BEGIN IMMEDIATE")
            for old in db.execute(
                "SELECT collector_id,client_type FROM auth_sessions WHERE collector_id IS NOT NULL "
                "GROUP BY collector_id ORDER BY MIN(created_at),collector_id"
            ).fetchall():
                canonical_id = str(uuid.UUID(old["collector_id"]))
                if canonical_id != old["collector_id"]:
                    db.execute("UPDATE auth_sessions SET collector_id=? WHERE collector_id=?",
                               (canonical_id, old["collector_id"]))
                self.ensure_collector(db, canonical_id, old["client_type"])
            row = db.execute("SELECT 1 FROM owner_account WHERE owner_id=1").fetchone()
            if not row and initial_password is None:
                raise RuntimeError("An initial password is required for a new Gaze instance")
            if not row and initial_password is not None:
                now = iso_utc()
                db.execute("INSERT INTO owner_account(owner_id,password_hash,created_at,password_changed_at) VALUES(1,?,?,?)",
                           (hash_password(initial_password), now, now))

    def password_hash(self) -> str | None:
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT password_hash FROM owner_account WHERE owner_id=1").fetchone()
            return row[0] if row else None

    @staticmethod
    def ensure_collector(db: sqlite3.Connection, collector_id: str, client_type: str,
                         variant: str | None = None) -> str:
        """Allocate a unique name inside the caller's write transaction."""
        existing = db.execute("SELECT name FROM collectors WHERE collector_id=?", (collector_id,)).fetchone()
        if existing:
            return existing["name"]
        prefix = {"windows_agent": "Windows", "android": "Android",
                  "browser_extension": {"chrome": "Chrome", "edge": "Edge"}.get(variant, "Browser")}[client_type]
        number = 1
        while True:
            name = f"{prefix} {number}"
            if not db.execute("SELECT 1 FROM collectors WHERE name_key=?", (name.casefold(),)).fetchone():
                db.execute("INSERT INTO collectors VALUES(?,?,?,?)", (collector_id, client_type, name, name.casefold()))
                return name
            number += 1

    def create_session(self, session_id: str, token_hash: str, client_type: str, collector_id: str | None, now: str,
                       variant: str | None = None) -> tuple[str | None, bool]:
        expires = iso_utc(datetime.fromisoformat(now.replace("Z", "+00:00")) + timedelta(days=SESSION_DAYS))
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            is_new = bool(collector_id and not db.execute(
                "SELECT 1 FROM collectors WHERE collector_id=?", (collector_id,)).fetchone())
            name = self.ensure_collector(db, collector_id, client_type, variant) if collector_id else None
            db.execute("INSERT INTO auth_sessions VALUES(?,1,?,?,?,?,?,?,NULL)",
                       (session_id, token_hash, client_type, collector_id, now, now, expires))
            return name, is_new

    def authenticate(self, token: str, now: str) -> dict[str, Any] | None:
        # Group requests already waiting for SQLite into one durable commit.
        # There is no timer, and no caller sees a result before commit succeeds.
        result = Future()
        with self._pending_lock:
            self._pending.append((hash_token(token), now, result))
        with self._renewal_lock:
            if not result.done():
                with self._pending_lock:
                    batch, self._pending = self._pending, []
                try:
                    with closing(self.connect()) as db, db:
                        rows = [self._renew(db, digest, used) for digest, used, _ in batch]
                except Exception as exc:
                    for _, _, waiting in batch:
                        waiting.set_exception(exc)
                else:
                    for (_, _, waiting), row in zip(batch, rows):
                        waiting.set_result(row)
        return result.result()

    @staticmethod
    def _renew(db: sqlite3.Connection, digest: str, now: str) -> dict[str, Any] | None:
        row = db.execute(
            "SELECT * FROM auth_sessions WHERE token_hash=? AND revoked_at IS NULL AND expires_at>?",
            (digest, now),
        ).fetchone()
        if row is None:
            return None
        # Timestamps have one-second precision. Requests may acquire the
        # lock out of order, so a late request must not shorten a session.
        if row["last_used_at"] >= now:
            return dict(row)
        expires = iso_utc(datetime.fromisoformat(now.replace("Z", "+00:00")) + timedelta(days=SESSION_DAYS))
        db.execute(
            "UPDATE auth_sessions SET last_used_at=?,expires_at=? "
            "WHERE session_id=? AND last_used_at<? AND revoked_at IS NULL",
            (now, expires, row["session_id"], now),
        )
        renewed = db.execute(
            "SELECT * FROM auth_sessions WHERE session_id=? AND revoked_at IS NULL AND expires_at>?",
            (row["session_id"], now),
        ).fetchone()
        return dict(renewed) if renewed else None
