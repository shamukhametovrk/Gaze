"""Проверка архивов исходных версий на изолированном Docker Compose."""
import hashlib
import gc
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import uuid
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

TAGS = ("v0.5.0", "v0.6.0", "v0.6.1", "v0.6.2", "v0.6.3")
PASSWORD = "isolated legacy backup password"
ACCOUNT = "isolated legacy account password"

# Executed with the tagged tree as the working directory and import root.
HISTORICAL = r"""
import json, os, re, subprocess, sys
from pathlib import Path
from backend.app.auth_models import AuthStore, hash_token
from deploy import gaze, backup_cli as cli
import backend.app.auth_models as auth_module
assert Path(auth_module.__file__).resolve().is_relative_to(Path.cwd())
assert Path(cli.__file__).resolve().is_relative_to(Path.cwd())
data = Path(os.environ["LEGACY_DATA"])
base = json.loads(os.environ["LEGACY_COMPOSE"])
gaze.ROOT = Path(os.environ["LEGACY_ROOT"])
gaze.DATA = data
gaze.CONFIG = Path(os.environ["LEGACY_ENV"]).parent
gaze.ENV = Path(os.environ["LEGACY_ENV"])
gaze.COMPOSE = gaze.API = gaze.ROOT / "docker-compose.yml"
def compose(*args, check=True, **kwargs):
    result = subprocess.run(base + list(args), capture_output=True, text=True, timeout=150)
    if check and result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    return result
gaze.compose = compose
def cli_compose(*args, **kwargs):
    return compose(*args)
cli._compose = cli_compose
original_sql = cli._sql
def sql(query, **kwargs):
    result = original_sql(query, **kwargs)
    match = re.search(r"BACKUP DATABASE.*'([^']+\.zip)'", query)
    if match:
        name = match.group(1)
        destination = data / "clickhouse" / "backups" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        compose("cp", "clickhouse:/var/lib/clickhouse/backups/" + name, str(destination))
    return result
cli._sql = sql
store = AuthStore(str(data / "auth/gaze.sqlite3"))
store.initialize("isolated legacy account password")
for index, kind in enumerate(("windows_agent", "android", "browser_extension"), 1):
    store.create_session("session-" + str(index), hash_token("token-" + str(index)),
                         kind, "00000000-0000-0000-0000-%012d" % index, "2025-01-01T00:00:00Z")
cli.create_managed_backup(Path(os.environ["LEGACY_ARCHIVE"]), "isolated legacy backup password")
"""


def main():
    from backend.app.auth_models import verify_password
    from deploy import backup_cli, gaze
    from deploy.backup import BackupError, inspect_backup

    root = Path.cwd()
    project = "gaze-legacy-" + uuid.uuid4().hex[:12]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GAZE_", "CLICKHOUSE_"))
           and k not in {"API_PORT", "INITIAL_PASSWORD", "COMPOSE_PROJECT_NAME"}}
    with tempfile.TemporaryDirectory(prefix=project + "-") as temporary:
        temp = Path(temporary)
        data, config = temp / "data", temp / "config"
        (data / "auth").mkdir(parents=True)
        config.mkdir()
        envfile = config / "gaze.env"
        envfile.write_text(f"API_PORT=19800\nGAZE_ENV_FILE={envfile.as_posix()}\n"
                           f"GAZE_AUTH_STORAGE={(data / 'auth').as_posix()}\n"
                           "GAZE_CLICKHOUSE_STORAGE=gaze-activity\n"
                           "CLICKHOUSE_DB=gaze\nCLICKHOUSE_USER=default\nCLICKHOUSE_PASSWORD=\n",
                           encoding="utf-8")
        base = ["docker", "compose", "--project-name", project, "--project-directory", str(root),
                "-f", str(root / "docker-compose.yml"), "--env-file", str(envfile)]

        def compose(*args, timeout=150):
            result = subprocess.run(base + list(args), env=env, capture_output=True,
                                    text=True, timeout=timeout)
            if result.returncode:
                raise RuntimeError(result.stderr or result.stdout)
            return result

        def sql(query):
            return compose("exec", "-T", "clickhouse", "clickhouse-client", "-q", query).stdout.strip()

        def history():
            return hashlib.sha256(sql("SELECT * FROM gaze.activity_intervals FINAL "
                                      "ORDER BY interval_id FORMAT JSONEachRow").encode()).hexdigest()

        try:
            with patch.dict(os.environ, env, clear=True), patch.object(gaze, "ROOT", root), \
                 patch.object(gaze, "DATA", data), patch.object(gaze, "CONFIG", config), \
                 patch.object(gaze, "ENV", envfile), patch.object(gaze, "COMPOSE", root / "docker-compose.yml"), \
                 patch.object(backup_cli, "_compose_command", lambda *args: base + list(args)):
                compose("up", "-d", "clickhouse")
                backup_cli._wait_clickhouse()
                from deploy.backup_history import TABLE_DEFINITION
                sql("CREATE TABLE gaze.activity_intervals " + TABLE_DEFINITION)
                sql("""INSERT INTO gaze.activity_intervals SELECT generateUUIDv4(),
                    toUUID('00000000-0000-0000-0000-000000000001'),
                    'windows_agent','application','test.exe','windows_foreground_process',
                    toDateTime64('2025-01-01 00:00:00',6,'UTC'), toDateTime64('2025-01-01 00:01:00',6,'UTC'),
                    'periodic_flush',toDateTime64('2025-01-01 00:01:01',6,'UTC') FROM numbers(1000)""")
                expected_history = history()
                compose("stop", "clickhouse")
                for tag in TAGS:
                    compose("up", "-d", "clickhouse")
                    backup_cli._wait_clickhouse()
                    # Each release must initialize its own database through its AuthStore.
                    (data / "auth/gaze.sqlite3").unlink(missing_ok=True)
                    settings = gaze.config()
                    settings["LEGACY_TEST_SETTING"] = tag
                    settings.update({"GAZE_DATA_DIR": data.as_posix(), "GAZE_ENV_FILE": envfile.as_posix(),
                                     "GAZE_AUTH_STORAGE": (data / "auth").as_posix(),
                                     "GAZE_CLICKHOUSE_STORAGE": "gaze-activity", "GAZE_VERSION": tag.removeprefix("v"),
                                     "GAZE_API_IMAGE": "target-api", "CLICKHOUSE_IMAGE": "clickhouse/clickhouse-server:24.8",
                                     "COOKIE_SECURE": "true", "COOKIE_NAME": "target_session", "COOKIE_PATH": "/api"})
                    gaze.save_config(settings)
                    tree = temp / tag
                    tree.mkdir()
                    raw = subprocess.check_output(["git", "archive", "--format=zip", tag], cwd=root, env=env)
                    import io
                    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                        archive.extractall(tree)
                    archive = temp / (tag + ".gazebak")
                    child_env = dict(env, PYTHONPATH=str(tree), LEGACY_ROOT=str(tree),
                                     LEGACY_DATA=str(data), LEGACY_ENV=str(envfile),
                                     LEGACY_COMPOSE=json.dumps(base), LEGACY_ARCHIVE=str(archive),
                                     GAZE_HOME=str(tree), GAZE_DATA_DIR=str(data), GAZE_CONFIG_DIR=str(config))
                    subprocess.run([sys.executable, "-c", HISTORICAL], cwd=tree, env=child_env,
                                   check=True, timeout=300)
                    original = hashlib.sha256(archive.read_bytes()).digest()
                    with inspect_backup(archive, PASSWORD) as checked:
                        assert checked.metadata["gaze_version"] == tag.removeprefix("v")
                        assert checked.metadata["config"]["API_PORT"] == "19800"
                        assert checked.metadata["config"]["LEGACY_TEST_SETTING"] == tag
                        with closing(sqlite3.connect(checked.root / "auth/gaze.sqlite3")) as db:
                            owner = db.execute("SELECT * FROM owner_account").fetchone()
                            sessions = db.execute("SELECT * FROM auth_sessions ORDER BY session_id").fetchall()
                    try:
                        inspect_backup(archive, "incorrect password")
                    except BackupError:
                        pass
                    else:
                        raise AssertionError("Wrong password accepted")
                    compose("stop", "clickhouse")
                    settings["LEGACY_TEST_SETTING"] = "changed-before-restore"
                    settings.update({"GAZE_VERSION": "updated-target-version", "GAZE_API_IMAGE": "updated-target-api",
                                     "COOKIE_NAME": "updated_target_session", "COOKIE_SECURE": "false"})
                    gaze.save_config(settings)
                    target_config = gaze.config()
                    # Transfer native backups through Docker cp on Windows and Linux.
                    original_sql = backup_cli._sql
                    def restore_sql(query, **kwargs):
                        if query.startswith("RESTORE DATABASE"):
                            name = re.search(r"'(restore-[0-9a-f]+\.zip)'", query).group(1)
                            compose("cp", str(data / "clickhouse/backups" / name),
                                    "clickhouse:/var/lib/clickhouse/backups/" + name)
                        return original_sql(query, **kwargs)
                    with patch.object(backup_cli, "_sql", restore_sql):
                        backup_cli.restore_data_from_backup(archive, PASSWORD, safety_backup=False)
                    compose("up", "-d", "clickhouse")
                    backup_cli._wait_clickhouse()
                    assert history() == expected_history
                    with closing(sqlite3.connect(data / "auth/gaze.sqlite3")) as db:
                        assert db.execute("SELECT * FROM owner_account").fetchone() == owner
                        assert verify_password(ACCOUNT, owner[1])
                        restored = db.execute("SELECT * FROM auth_sessions ORDER BY session_id").fetchall()
                        assert [row[:-1] for row in restored] == [row[:-1] for row in sessions]
                        assert all(row[-1] is not None for row in restored)
                        assert db.execute("SELECT count(*) FROM collectors").fetchone()[0] == 3
                        assert db.execute("PRAGMA index_info(idx_auth_sessions_collector)").fetchall()
                    assert gaze.config()["API_PORT"] == "19800"
                    assert gaze.config()["LEGACY_TEST_SETTING"] == "changed-before-restore"
                    assert gaze.config() == target_config
                    assert hashlib.sha256(archive.read_bytes()).digest() == original
                    compose("stop", "clickhouse")
                    print(f"{tag}: 1000 intervals, account, sessions, migration and config OK", flush=True)
        finally:
            compose("down", "--volumes", "--remove-orphans")
            gc.collect()


if __name__ == "__main__":
    main()
