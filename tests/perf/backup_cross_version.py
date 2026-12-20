"""Verify portable history between two isolated ClickHouse versions."""

import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from deploy.backup_history import COLUMNS, TABLE_DEFINITION, validate_history


def main():
    names = []
    prefix = "gaze-cross-" + uuid.uuid4().hex[:12]

    def run(*args, **kwargs):
        return subprocess.run(["docker", *args], check=True, capture_output=True, timeout=600, **kwargs)

    def query(name, sql):
        return run("exec", name, "clickhouse-client", "-q", sql).stdout.decode().strip()

    try:
        for suffix, version in (("source", "24.8"), ("target", "25.3")):
            name = prefix + "-" + suffix
            run("run", "-d", "--name", name, "-e", "CLICKHOUSE_SKIP_USER_SETUP=1",
                "clickhouse/clickhouse-server:" + version)
            names.append(name)
            for _ in range(120):
                try:
                    query(name, "SELECT 1")
                    break
                except subprocess.CalledProcessError:
                    time.sleep(1)
            else:
                raise RuntimeError("ClickHouse did not start: " + name)
            query(name, "CREATE DATABASE gaze")
            query(name, "CREATE TABLE gaze.activity_intervals " + TABLE_DEFINITION)
            print(version, query(name, "SELECT version()"), flush=True)
        source, target = names
        query(source, """INSERT INTO gaze.activity_intervals SELECT generateUUIDv4(),
            generateUUIDv4(), 'windows_agent', 'application', concat('app', toString(number % 50)),
            'windows_foreground_process', toDateTime64('2025-01-01 00:00:00', 6, 'UTC') + toIntervalSecond(number),
            toDateTime64('2025-01-01 00:00:01', 6, 'UTC') + toIntervalSecond(number),
            'periodic_flush', toDateTime64('2025-02-01 00:00:00', 6, 'UTC') FROM numbers(10000)""")
        digest = f"SELECT count(), groupBitXor(cityHash64({COLUMNS})) FROM gaze.activity_intervals"
        expected = query(source, digest)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "activity.parquet"
            columns = "toString(interval_id) AS interval_id, toString(collector_id) AS collector_id, " + ", ".join(COLUMNS.split(", ")[2:])
            with path.open("wb") as stream:
                subprocess.run(["docker", "exec", source, "clickhouse-client", "-q",
                                f"SELECT {columns} FROM gaze.activity_intervals FINAL FORMAT Parquet"],
                               stdout=stream, stderr=subprocess.PIPE, check=True, timeout=120)
            assert validate_history(path, 1) == 10000
            with path.open("rb") as stream:
                subprocess.run(["docker", "exec", "-i", target, "clickhouse-client", "-q",
                                f"INSERT INTO gaze.activity_intervals ({COLUMNS}) FORMAT Parquet"],
                               stdin=stream, capture_output=True, check=True, timeout=120)
        actual = query(target, digest)
        assert actual == expected, (expected, actual)
        print("Restored count and all-field digest:", actual)
    finally:
        for name in reversed(names):
            subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True, timeout=60)


if __name__ == "__main__":
    main()
