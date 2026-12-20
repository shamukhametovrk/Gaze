"""Measure browser history after an API restart on a disposable two-million-row database."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[2]


def main():
    for port in (19800, 19823):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    name = "gaze-stabilization-" + uuid.uuid4().hex[:12]
    env = dict(os.environ, INITIAL_PASSWORD="isolated-stabilization-password",
               PYTHONPATH=str(ROOT / "backend"))
    api = None
    load = None

    def wait_url(url):
        for _ in range(120):
            try:
                with urllib.request.urlopen(url, timeout=2):
                    return
            except OSError:
                time.sleep(1)
        raise RuntimeError("Service did not start: " + url)

    with tempfile.TemporaryDirectory(prefix=name) as temp:
        env.update(TEMP=temp, TMP=temp)
        try:
            subprocess.run(["docker", "run", "-d", "--name", name,
                            "-p", "127.0.0.1:19823:8123",
                            "-e", "CLICKHOUSE_DB=gaze",
                            "-e", "CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT=1",
                            "clickhouse/clickhouse-server:24.8"], check=True, capture_output=True)
            wait_url("http://127.0.0.1:19823/?query=SELECT%201")
            api = subprocess.Popen([sys.executable, str(ROOT / "tests/perf/serve.py")],
                                   cwd=ROOT, env=env)
            wait_url("http://127.0.0.1:19800/api/health")
            seed = subprocess.run(["docker", "exec", "-i", name, "clickhouse-client",
                                   "-d", "gaze", "--multiquery"],
                                  input=(ROOT / "tests/perf/seed.sql").read_text(),
                                  text=True, capture_output=True, check=True)
            print("Seed:", seed.stdout, flush=True)
            api.terminate()
            api.wait(timeout=30)
            api = subprocess.Popen([sys.executable, str(ROOT / "tests/perf/serve.py")],
                                   cwd=ROOT, env=env)
            wait_url("http://127.0.0.1:19800/api/health")
            with tempfile.TemporaryDirectory(prefix="gaze-load-") as load_dir:
                load = subprocess.Popen(
                    [sys.executable, str(ROOT / "tests/perf/load.py"), "--collectors", "10",
                     "--rounds", "30", "--days", "3", "--output", str(Path(load_dir) / "api.json")],
                    cwd=ROOT, env=env)
                try:
                    subprocess.run(["node", str(ROOT / "tests/perf/browser.mjs")],
                                   cwd=ROOT, env=env, check=True, timeout=300)
                    if load.wait(timeout=360):
                        raise RuntimeError("Concurrent load failed")
                finally:
                    if load.poll() is None:
                        load.terminate()
                        load.wait(timeout=30)
        finally:
            if api and api.poll() is None:
                api.terminate()
                api.wait(timeout=30)
            subprocess.run(["docker", "rm", "-fv", name], capture_output=True)


if __name__ == "__main__":
    main()
