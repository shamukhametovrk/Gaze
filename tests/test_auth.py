import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import auth


def client(tmp_path):
    class Settings:
        database_url = str(tmp_path / "auth.sqlite")
        initial_password = "initial correct horse"
        cookie_secure = False
        cookie_name = "gaze_session"
        cookie_path = "/api/v1"

    auth.init_auth_db(Settings())
    app = FastAPI()
    app.add_exception_handler(auth.AuthError, auth.auth_error_handler)
    app.include_router(auth.router, prefix="/api/v1")
    return TestClient(app)


def test_login_session_and_revoke(tmp_path):
    c = client(tmp_path)
    collector_id = str(uuid.uuid4())
    response = c.post("/api/v1/auth/sessions", json={"password": "initial correct horse", "client_type": "android", "collector_id": collector_id})
    assert response.status_code == 201
    token = response.json()["session_token"]
    assert "token_hash" not in response.text
    headers = {"Authorization": f"Bearer {token}"}
    listed = c.get("/api/v1/auth/sessions", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["items"][0]["collector_id"] == collector_id
    assert "token" not in listed.text
    assert c.delete("/api/v1/auth/sessions/current", headers=headers).status_code == 204
    assert c.get("/api/v1/auth/sessions", headers=headers).status_code == 401


def test_password_validation_and_change(tmp_path):
    c = client(tmp_path)
    login = c.post("/api/v1/auth/sessions", json={"password": "initial correct horse", "client_type": "web"})
    assert login.status_code == 201
    assert "gaze_session" in login.cookies
    assert "session_token" not in login.json()
    renewed = c.get("/api/v1/auth/sessions")
    assert renewed.status_code == 200
    assert "Max-Age=7776000" in renewed.headers.get("set-cookie", "")
    bad = c.post("/api/v1/auth/password/validate", json={"current_password": "wrong", "new_password": "valid new password"})
    assert bad.status_code == 401
    ok = c.post("/api/v1/auth/password/validate", json={"current_password": "initial correct horse", "new_password": "new valid password"})
    assert ok.status_code == 204
    changed = c.put("/api/v1/auth/password", json={"current_password": "initial correct horse", "new_password": "new valid password", "revoke_all_sessions": True})
    assert changed.status_code == 204
    assert "Max-Age=0" in changed.headers.get("set-cookie", "")
    assert c.post("/api/v1/auth/sessions", json={"password": "new valid password", "client_type": "web"}).status_code == 201


def test_bad_password_and_policy(tmp_path):
    c = client(tmp_path)
    assert c.post("/api/v1/auth/sessions", json={"password": "wrong password here", "client_type": "web"}).status_code == 401
    c.post("/api/v1/auth/sessions", json={"password": "initial correct horse", "client_type": "web"})
    response = c.post("/api/v1/auth/password/validate", json={"current_password": "initial correct horse", "new_password": "short"})
    assert response.status_code == 422


def test_concurrent_session_renewals_never_shorten_or_rewrite_same_second(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing
    from app.auth_models import AuthStore, hash_token

    store = AuthStore(str(tmp_path / "sessions.sqlite"))
    store.initialize("ephemeral test password")
    store.create_session(str(uuid.uuid4()), hash_token("token"), "web", None,
                         "2026-01-01T00:00:00Z")
    with closing(store.connect()) as db, db:
        db.executescript("""
            CREATE TABLE renewals(at TEXT);
            CREATE TRIGGER count_renewals AFTER UPDATE OF last_used_at ON auth_sessions
            BEGIN INSERT INTO renewals VALUES(NEW.last_used_at); END;
        """)
    instant = "2026-01-01T00:00:02Z"
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda _: store.authenticate("token", instant), range(20)))
    assert all(r["last_used_at"] == instant for r in results)
    late = store.authenticate("token", "2026-01-01T00:00:01Z")
    assert late["last_used_at"] == instant
    assert late["expires_at"] == "2026-04-01T00:00:02Z"
    with closing(store.connect()) as db, db:
        assert db.execute("SELECT COUNT(*) FROM renewals").fetchone()[0] == 1
        db.execute("UPDATE auth_sessions SET revoked_at=?", (instant,))
    assert store.authenticate("token", instant) is None


def test_grouped_auth_isolates_tokens_and_rolls_back_as_a_unit(tmp_path, monkeypatch):
    import sqlite3
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing
    import pytest
    from app.auth_models import AuthStore, hash_token

    store = AuthStore(str(tmp_path / "sessions.sqlite"))
    store.initialize("ephemeral test password")
    created = "2026-01-01T00:00:00Z"
    tokens = ["first", "second", "unknown"]
    for token in tokens[:2]:
        store.create_session(str(uuid.uuid4()), hash_token(token), "web", None, created)

    # Admit all three requests to the queue before any can start a transaction.
    barrier = threading.Barrier(len(tokens), timeout=5)
    lock = store._renewal_lock

    class Together:
        def __enter__(self):
            barrier.wait()
            lock.acquire()

        def __exit__(self, *args):
            lock.release()

    monkeypatch.setattr(store, "_renewal_lock", Together())
    with closing(store.connect()) as db, db:
        db.executescript("""
            CREATE TABLE updates(id INTEGER);
            CREATE TRIGGER reject_second AFTER UPDATE ON auth_sessions
            BEGIN
                INSERT INTO updates VALUES(1);
                SELECT CASE WHEN (SELECT count(*) FROM updates) > 1
                       THEN RAISE(ABORT, 'group failure') END;
            END;
        """)
    now = "2026-01-01T00:00:01Z"
    with ThreadPoolExecutor(max_workers=len(tokens)) as pool:
        futures = [pool.submit(store.authenticate, token, now) for token in tokens]
        for future in futures:
            with pytest.raises(sqlite3.IntegrityError, match="group failure"):
                future.result(timeout=10)
        with closing(store.connect()) as db, db:
            assert db.execute("SELECT COUNT(*) FROM updates").fetchone()[0] == 0
            assert db.execute("SELECT MAX(last_used_at) FROM auth_sessions").fetchone()[0] == created
            db.execute("DROP TRIGGER reject_second")
        rows = list(pool.map(lambda token: store.authenticate(token, now), tokens))
        assert rows[2] is None
        assert [row["token_hash"] for row in rows[:2]] == [hash_token(t) for t in tokens[:2]]
        assert all(row["last_used_at"] == now for row in rows[:2])
