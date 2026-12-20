"""Run an isolated user-systemd timer with a fixture in place of Docker Compose."""
import os
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from deploy import gaze, backup_schedule as schedule, backup_state
from deploy.backup import inspect_backup


def main():
    with tempfile.TemporaryDirectory(prefix="gaze-timer-") as work:
        root = Path(work)
        gaze.CONFIG = root / "config"
        gaze.DATA = root / "data"
        gaze.COMMAND = root / "gaze"
        schedule.UNIT_DIR = Path(os.environ["XDG_RUNTIME_DIR"]) / "systemd/user"
        name = "gaze-check-" + uuid.uuid4().hex
        schedule.TIMER, schedule.SERVICE = name + ".timer", name + ".service"
        systemctl = schedule._systemctl
        schedule._systemctl = lambda *args: systemctl("--user", *args)
        gaze.COMMAND.write_text(f"""#!{sys.executable}
import sys
sys.path.insert(0, {str(Path.cwd())!r})
from pathlib import Path
from deploy import gaze, backup_cli
from deploy.backup import create_backup
import sqlite3
import pyarrow as pa
import pyarrow.parquet as pq
from deploy.backup_history import FIELDS
gaze.CONFIG = Path({str(gaze.CONFIG)!r})
gaze.DATA = Path({str(gaze.DATA)!r})
def snapshot(root):
    (root / 'auth').mkdir()
    db = sqlite3.connect(root / 'auth/gaze.sqlite3')
    db.execute('CREATE TABLE fixture (id INTEGER)')
    db.close()
    (root / 'history').mkdir()
    pq.write_table(pa.table({{k: pa.array([], type=pa.timestamp('us', tz='UTC') if k.endswith('_at') else pa.string()) for k in FIELDS}}), root / 'history/activity.parquet')
backup_cli._create_managed_backup = lambda path: create_backup(path, snapshot=snapshot, metadata={{
    'gaze_version':'test', 'sqlite_schema_version':3, 'clickhouse_schema_version':1,
    'history_schema_version':1, 'config':{{}}}})
gaze.main()
""")
        gaze.COMMAND.chmod(0o700)
        try:
            assert not schedule.settings()["enabled"]
            schedule.configure(["enable"])
            assert "03:00:00" in (schedule.UNIT_DIR / schedule.TIMER).read_text()
            when = (datetime.now(timezone.utc) + timedelta(seconds=70)).strftime("%H:%M")
            schedule.configure(["enable", when, "UTC", "2", str(root / "archives")])
            systemctl("--user", "is-active", schedule.TIMER)
            deadline = time.monotonic() + 145
            while not backup_state.status()["last_attempt"] and time.monotonic() < deadline:
                time.sleep(1)
            attempt = backup_state.status()["last_attempt"]
            assert attempt and attempt["kind"] == "automatic" and attempt["result"] == "success", attempt
            with inspect_backup(attempt["path"]):
                print("Verified scheduled archive", attempt["time"], flush=True)
            schedule.configure(["disable"])
            assert not schedule.settings()["enabled"]
            assert subprocess.run(["systemctl", "--user", "is-active", schedule.TIMER]).returncode != 0
        finally:
            schedule.remove_units()


if __name__ == "__main__":
    main()
