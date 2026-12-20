import uuid
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import auth
from app.auth_models import AuthStore, hash_token


@pytest.fixture(autouse=True)
def isolate_login_rate_limit(monkeypatch):
    monkeypatch.setattr(auth, "_attempts", defaultdict(deque))


def test_legacy_sessions_migrate_even_when_revoked(tmp_path):
    path = str(tmp_path / "legacy.sqlite")
    store = AuthStore(path)
    store.initialize("initial correct horse")
    cid = str(uuid.uuid4())
    store.create_session(str(uuid.uuid4()), hash_token("old"), "windows_agent", cid, "2026-01-01T00:00:00Z")
    with closing(store.connect()) as db, db:
        db.execute("UPDATE auth_sessions SET revoked_at='2026-01-02T00:00:00Z'")
        db.execute("DROP TABLE collectors")
    reopened = AuthStore(path)
    reopened.initialize()
    _, is_new = reopened.create_session(str(uuid.uuid4()), hash_token("new"), "windows_agent", cid, "2026-01-03T00:00:00Z")
    assert not is_new
    with closing(reopened.connect()) as db:
        assert db.execute("SELECT name FROM collectors WHERE collector_id=?", (cid,)).fetchone()[0] == "Windows 1"


def test_concurrent_names_and_rename_conflicts(tmp_path):
    class Settings:
        database_url = str(tmp_path / "auth.sqlite")
        initial_password = "initial correct horse"
    auth.init_auth_db(Settings())
    app = FastAPI()
    app.add_exception_handler(auth.AuthError, auth.auth_error_handler)
    app.include_router(auth.router)
    http = TestClient(app)
    ids = [str(uuid.uuid4()) for _ in range(2)]
    def login(cid):
        return http.post("/auth/sessions", json={"password": "initial correct horse", "client_type": "browser_extension",
                                                 "client_variant": "edge", "collector_id": cid}).json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(login, ids))
    assert {r["collector_name"] for r in responses} == {"Edge 1", "Edge 2"}
    headers = {"Authorization": "Bearer " + responses[0]["session_token"]}
    assert http.put("/auth/collectors/" + ids[0], headers=headers, json={"name": "Work"}).status_code == 200
    headers2 = {"Authorization": "Bearer " + responses[1]["session_token"]}
    assert http.put("/auth/collectors/" + ids[1], headers=headers2, json={"name": "work"}).status_code == 409
    again = login(ids[0])
    assert again["collector_name"] == "Work" and not again["collector_name_prompt"]
    assert http.delete("/auth/sessions/current", headers=headers).status_code == 204
    assert login(ids[0])["collector_name"] == "Work"


def test_concurrent_rename_has_one_winner(tmp_path):
    class Settings:
        database_url = str(tmp_path / "auth.sqlite")
        initial_password = "initial correct horse"
    auth.init_auth_db(Settings())
    app = FastAPI()
    app.add_exception_handler(auth.AuthError, auth.auth_error_handler)
    app.include_router(auth.router)
    http = TestClient(app)
    ids = [str(uuid.uuid4()) for _ in range(2)]
    tokens = []
    for cid in ids:
        response = http.post("/auth/sessions", json={"password": "initial correct horse",
            "client_type": "windows_agent", "collector_id": cid}).json()
        tokens.append(response["session_token"])
    def rename(index):
        return http.put("/auth/collectors/" + ids[index],
            headers={"Authorization": "Bearer " + tokens[index]}, json={"name": "Shared"}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(rename, range(2)))
    assert sorted(statuses) == [200, 409]
    with closing(auth._store.connect()) as db:
        names = {r["collector_id"]: r["name"] for r in db.execute("SELECT collector_id,name FROM collectors")}
    loser = statuses.index(409)
    assert names[ids[loser]] == f"Windows {loser + 1}"


def test_legacy_browser_name_is_preserved_when_variant_becomes_known(tmp_path):
    store = AuthStore(str(tmp_path / "auth.sqlite"))
    store.initialize("initial correct horse")
    cid = str(uuid.uuid4())
    name, _ = store.create_session(str(uuid.uuid4()), hash_token("old"), "browser_extension", cid, "2026-01-01T00:00:00Z")
    assert name == "Browser 1"
    with closing(store.connect()) as db, db:
        db.execute("UPDATE collectors SET name='My browser',name_key='my browser' WHERE collector_id=?", (cid,))
    name, is_new = store.create_session(str(uuid.uuid4()), hash_token("new"), "browser_extension", cid, "2026-01-02T00:00:00Z", "chrome")
    assert name == "My browser" and not is_new


def test_default_names_are_numbered_by_platform(tmp_path):
    store = AuthStore(str(tmp_path / "auth.sqlite"))
    store.initialize("initial correct horse")
    for kind, variant, prefix in [("windows_agent", None, "Windows"), ("android", None, "Android"),
                                  ("browser_extension", "chrome", "Chrome"), ("browser_extension", "edge", "Edge")]:
        for number in (1, 2):
            name, is_new = store.create_session(str(uuid.uuid4()), hash_token(str(uuid.uuid4())),
                kind, str(uuid.uuid4()), "2026-01-01T00:00:00Z", variant)
            assert name == f"{prefix} {number}" and is_new
