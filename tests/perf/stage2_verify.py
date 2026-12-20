"""Verify backup recovery on an isolated Docker Compose project."""

import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx

from deploy import backup_cli, gaze
from deploy.backup import BackupError, inspect_backup
from backend.app.auth_models import verify_password


def main():
    root = Path.cwd()
    project = "gaze-verify-" + uuid.uuid4().hex[:12]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    password = "isolated-stage2-test-password"
    with tempfile.TemporaryDirectory(prefix=project + "-") as temporary:
        temp = Path(temporary)
        data = temp / "data"
        (data / "auth").mkdir(parents=True)
        env = temp / "gaze.env"
        env.write_text(
            f"API_PORT={port}\nINITIAL_PASSWORD={password}\n"
            f"GAZE_ENV_FILE={env.as_posix()}\n"
            f"GAZE_API_IMAGE={project}:local\n"
            f"GAZE_AUTH_STORAGE={(data / 'auth').as_posix()}\n"
            "GAZE_CLICKHOUSE_STORAGE=gaze-activity\n", encoding="utf-8")
        base = ["docker", "compose", "--project-name", project, "--project-directory",
                str(root), "-f", str(root / "docker-compose.yml"), "--env-file", str(env)]
        compose_env = {key: value for key, value in os.environ.items()
                       if not key.startswith(("GAZE_", "CLICKHOUSE_"))
                       and key not in {"API_PORT", "INITIAL_PASSWORD", "COMPOSE_PROJECT_NAME"}}

        def compose(*args, timeout=150, input_data=None):
            return subprocess.run(base + list(args), capture_output=True, text=True,
                                  input=input_data, timeout=timeout, check=True, env=compose_env)

        def bounded(*args, timeout=150):
            try:
                return compose(*args, timeout=backup_cli._remaining(timeout))
            except (subprocess.SubprocessError, OSError) as exc:
                raise BackupError(str(exc)) from exc

        load = None
        try:
            compose("build", "api", timeout=600)
            compose("up", "-d", "--no-build", timeout=180)
            with patch.dict(os.environ, compose_env, clear=True), \
                 patch.object(gaze, "ROOT", root), patch.object(gaze, "DATA", data), \
                 patch.object(gaze, "CONFIG", temp), patch.object(gaze, "ENV", env), \
                 patch.object(gaze, "COMPOSE", root / "docker-compose.yml"), \
                 patch.object(backup_cli, "_compose_command", lambda *args: base + list(args)), \
                 patch.object(backup_cli, "_compose", bounded):
                healthy, detail = gaze.health(port, timeout=90)
                if not healthy:
                    raise RuntimeError(detail)
                compose("exec", "-T", "clickhouse", "clickhouse-client", "-d", "gaze",
                        "--multiquery", input_data=(root / "tests/perf/seed.sql").read_text())
                with httpx.Client(base_url=f"http://127.0.0.1:{port}/api/v1/", timeout=30,
                                  trust_env=False) as client:
                    collector = str(uuid.UUID(int=10))
                    response = client.post("auth/sessions", json={
                        "password": password, "client_type": "android", "collector_id": collector})
                    response.raise_for_status()
                    headers = {"Authorization": "Bearer " + response.json()["session_token"]}

                    def probe():
                        now = time.time()
                        from datetime import datetime, timezone
                        stamp = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
                        event = {"interval_id": str(uuid.uuid4()), "collector_id": collector,
                                 "source": "android", "target_type": "application",
                                 "target_id": "com.example.verify",
                                 "measurement_basis": "android_app_foreground",
                                 "started_at": stamp(now - 2), "ended_at": stamp(now - 1),
                                 "end_reason": "periodic_flush"}
                        response = client.post("activity-intervals/batch", headers=headers,
                                               json={"events": [event]})
                        response.raise_for_status()
                        response = client.get("activity-intervals", headers=headers, params={
                            "from": event["started_at"], "to": event["ended_at"],
                            "collector_id": collector})
                        response.raise_for_status()
                        assert sum(x["interval_id"] == event["interval_id"]
                                   for x in response.json()["items"]) == 1

                    worker_errors = []
                    worker_counts = {"verified": 0, "unavailable": 0}

                    def collector_worker():
                        started = time.monotonic()
                        for iteration in range(30):
                            try:
                                probe()
                                worker_counts["verified"] += 1
                            except httpx.TransportError:
                                worker_counts["unavailable"] += 1
                            except httpx.HTTPStatusError as exc:
                                if exc.response.status_code == 503:
                                    worker_counts["unavailable"] += 1
                                else:
                                    worker_errors.append(repr(exc))
                            except Exception as exc:
                                worker_errors.append(repr(exc))
                            time.sleep(max(0, started + (iteration + 1) * 5 - time.monotonic()))

                    child_env = dict(os.environ, INITIAL_PASSWORD=password)
                    with (temp / "load.log").open("w") as log:
                        load = subprocess.Popen(
                            [sys.executable, "tests/perf/load.py", "--url",
                             f"http://127.0.0.1:{port}/api/v1", "--collectors", "9",
                             "--rounds", "30"], env=child_env, stdout=log, stderr=subprocess.STDOUT)
                        worker = threading.Thread(target=collector_worker, daemon=True)
                        worker.start()
                        time.sleep(12)
                        original_health = gaze.health
                        original_compose = backup_cli._compose
                        original_parquet = backup_cli._parquet_backup
                        results = []
                        for case in ("success", "failure", "cancel"):
                            clock = {}
                            baseline = {}

                            def timed(*args, **kwargs):
                                if args[0] == "stop" and "api" in args:
                                    clock["start"] = time.monotonic()
                                return original_compose(*args, **kwargs)

                            def checked_health(*args, **kwargs):
                                result = original_health(*args, **kwargs)
                                if result[0]:
                                    probe()
                                    clock["recovered"] = time.monotonic() - clock["start"]
                                return result

                            def snapshot(destination):
                                if case == "failure":
                                    raise BackupError("Injected snapshot failure")
                                if case == "cancel":
                                    backup_cli._deadline.set(time.monotonic() - 1)
                                    backup_cli._remaining(1)
                                with closing(sqlite3.connect(data / "auth/gaze.sqlite3")) as db:
                                    baseline["owner"] = db.execute(
                                        "SELECT password_hash FROM owner_account WHERE owner_id=1").fetchone()[0]
                                    baseline["sessions"] = db.execute(
                                        "SELECT * FROM auth_sessions ORDER BY session_id").fetchall()
                                baseline["intervals"] = int(bounded(
                                    "exec", "-T", "clickhouse", "clickhouse-client", "-q",
                                    "SELECT count() FROM gaze.activity_intervals").stdout)
                                digest = ("SELECT groupBitXor(cityHash64(interval_id,collector_id,source,"
                                          "target_type,target_id,measurement_basis,started_at,ended_at,"
                                          "end_reason,received_at)) FROM ")
                                baseline["digest"] = bounded(
                                    "exec", "-T", "clickhouse", "clickhouse-client", "-q",
                                    digest + "gaze.activity_intervals").stdout.strip()
                                baseline["digest_query"] = digest
                                original_parquet(destination)

                            archive = temp / (case + ".backup")
                            with patch.object(backup_cli, "_compose", timed), \
                                 patch.object(backup_cli, "_parquet_backup", snapshot), \
                                 patch.object(gaze, "health", checked_health):
                                try:
                                    backup_cli.create_managed_backup(archive)
                                except BackupError as exc:
                                    if case == "success":
                                        raise
                                    expected = "Injected snapshot failure" if case == "failure" else "Backup time budget exhausted"
                                    if expected not in str(exc):
                                        raise
                                else:
                                    if case != "success":
                                        raise AssertionError("Expected backup failure")
                            assert clock["recovered"] <= backup_cli.MAX_PAUSE_SECONDS
                            assert archive.exists() == (case == "success")
                            results.append({"case": case, "read_write_recovered_seconds": clock["recovered"]})
                            if case == "success":
                                with inspect_backup(archive) as unpacked:
                                    with closing(sqlite3.connect(unpacked.root / "auth/gaze.sqlite3")) as db:
                                        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                                        owner = db.execute("SELECT password_hash FROM owner_account WHERE owner_id=1").fetchone()[0]
                                        assert owner == baseline["owner"] and verify_password(password, owner)
                                        assert db.execute(
                                            "SELECT * FROM auth_sessions ORDER BY session_id").fetchall() == baseline["sessions"]
                                    compose("exec", "-T", "clickhouse", "clickhouse-client", "-q",
                                            "CREATE DATABASE gaze_verify")
                                    compose("exec", "-T", "clickhouse", "clickhouse-client", "-q",
                                            "CREATE TABLE gaze_verify.activity_intervals AS gaze.activity_intervals")
                                    with (unpacked.root / "history/activity.parquet").open("rb") as history:
                                        subprocess.run(base + ["exec", "-T", "clickhouse", "clickhouse-client", "-q",
                                            "INSERT INTO gaze_verify.activity_intervals FORMAT Parquet"],
                                            stdin=history, capture_output=True, check=True, env=compose_env, timeout=180)
                                    count = int(compose("exec", "-T", "clickhouse", "clickhouse-client", "-q",
                                                        "SELECT count() FROM gaze_verify.activity_intervals").stdout)
                                    assert count == baseline["intervals"] and count >= 2000000
                                    restored_digest = compose(
                                        "exec", "-T", "clickhouse", "clickhouse-client", "-q",
                                        baseline["digest_query"] + "gaze_verify.activity_intervals").stdout.strip()
                                    assert restored_digest == baseline["digest"]
                                    results[-1]["restored_intervals"] = count
                                    compose("exec", "-T", "clickhouse", "clickhouse-client", "-q",
                                            "DROP DATABASE gaze_verify")
                        code = load.wait(timeout=240)
                        worker.join(timeout=180)
                        assert not worker.is_alive() and not worker_errors, worker_errors
                    marker = data / "auth/.maintenance"
                    marker.touch(exist_ok=False)
                    try:
                        assert client.get("health").status_code == 200
                        assert client.get("auth/sessions", headers=headers).status_code == 503
                        assert client.post("activity-intervals/batch", headers=headers, json={}).status_code == 503
                    finally:
                        marker.unlink()
                    probe()
                    compose("stop", "api", "clickhouse")
                    backup_cli.restore_data_from_backup(temp / "success.backup", safety_backup=False, invalidate_sessions=False)
                    compose("up", "-d", "api", "clickhouse")
                    ok, detail = gaze.health(port, timeout=90)
                    if not ok:
                        raise RuntimeError(detail)
                    probe()
                    print(json.dumps(results, indent=2))
                    print(f"Tenth collector: {worker_counts}")
                    print(f"Load exit: {code} (requests during planned pauses may fail)")
                    print((temp / "load.log").read_text()[-2500:])
        finally:
            if load is not None and load.poll() is None:
                load.terminate()
                load.wait(timeout=15)
            compose("down", "--volumes", timeout=90)
            subprocess.run(["docker", "image", "rm", f"{project}:local"], capture_output=True)


if __name__ == "__main__":
    main()
