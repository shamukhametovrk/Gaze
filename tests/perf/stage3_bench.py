"""Run independent API and browser benchmarks against a source tree."""

import argparse
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--first", type=int, default=1)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--smoke", action="store_true", help="Run installed Chrome and Edge instead of load tests")
    parser.add_argument("--compat", action="store_true", help="Check previous and current Windows HTTP clients")
    parser.add_argument("--legacy-server", action="store_true")
    args = parser.parse_args()
    if args.first < 1 or args.runs < 1:
        parser.error("--first and --runs must be positive")
    source = args.source.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    for port in (19800, 19823):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    password = "isolated-stage3-perf-password"
    for run in range(args.first, args.first + args.runs):
        name = "gaze-stage3-" + uuid.uuid4().hex[:12]
        api = None
        browser = None
        with tempfile.TemporaryDirectory(prefix=name + "-") as temporary:
            env = dict(os.environ, INITIAL_PASSWORD=password,
                       PYTHONPATH=str(source / "backend"), TEMP=temporary, TMP=temporary)
            try:
                subprocess.run([
                    "docker", "run", "-d", "--name", name, "-p", "127.0.0.1:19823:8123",
                    "-e", "CLICKHOUSE_DB=gaze", "-e", "CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT=1",
                    "clickhouse/clickhouse-server:24.8"], check=True, capture_output=True)
                for _ in range(90):
                    try:
                        with urllib.request.urlopen("http://127.0.0.1:19823/?query=SELECT%201", timeout=2) as response:
                            if response.read().strip() == b"1":
                                break
                    except OSError:
                        pass
                    time.sleep(1)
                else:
                    raise RuntimeError("ClickHouse did not start")
                with (output / f"api-{run}.log").open("w") as api_log:
                    api = subprocess.Popen([sys.executable, str(source / "tests/perf/serve.py")],
                                           cwd=source, env=env, stdout=api_log, stderr=subprocess.STDOUT)
                    for _ in range(90):
                        if api.poll() is not None:
                            raise RuntimeError("API stopped; inspect its log")
                        try:
                            with urllib.request.urlopen("http://127.0.0.1:19800/api/v1/health", timeout=1):
                                break
                        except OSError:
                            time.sleep(1)
                    else:
                        raise RuntimeError("API did not start")
                    if args.compat:
                        script = Path(__file__).resolve().parents[1] / "windows_live_compat.py"
                        command = [sys.executable, str(script)]
                        if args.legacy_server:
                            command.append("--legacy-server")
                        subprocess.run(command, cwd=source, env=env, check=True, timeout=90)
                        return
                    subprocess.run(["docker", "exec", "-i", name, "clickhouse-client", "-d", "gaze", "--multiquery"],
                                   input=(source / "tests/perf/seed.sql").read_text(),
                                   text=True, capture_output=True, check=True)
                    if args.smoke:
                        subprocess.run(["node", str(source / "tests/browser_compat.mjs")],
                                       cwd=source, env=env, check=True, timeout=180)
                        return
                    with (output / f"browser-{run}.log").open("w") as browser_log:
                        browser = subprocess.Popen(["node", str(source / "tests/perf/browser.mjs")],
                                                   cwd=source, env=env, stdout=browser_log,
                                                   stderr=subprocess.STDOUT)
                        load = subprocess.run(
                            [sys.executable, str(source / "tests/perf/load.py"), "--collectors", "10",
                             "--rounds", "30", "--days", "3", "--output", str(output / f"api-{run}.json")],
                            cwd=source, env=env, capture_output=True, text=True, timeout=360)
                        (output / f"load-{run}.log").write_text(load.stdout + load.stderr, encoding="utf-8")
                        browser_code = browser.wait(timeout=180)
                        stats = subprocess.run(["docker", "exec", "-i", name, "clickhouse-client",
                                                "-d", "gaze", "--multiquery"],
                                               input=(source / "tests/perf/stats.sql").read_text(),
                                               text=True, capture_output=True, check=True)
                        (output / f"clickhouse-{run}.log").write_text(stats.stdout, encoding="utf-8")
                        print(f"Run {run}: load={load.returncode}, browser={browser_code}", flush=True)
                        if load.returncode or browser_code:
                            print("Inspect logs for failed checks.", flush=True)
            finally:
                if browser and browser.poll() is None:
                    browser.terminate()
                    browser.wait(timeout=15)
                if api and api.poll() is None:
                    api.terminate()
                    api.wait(timeout=15)
                subprocess.run(["docker", "rm", "-fv", name], capture_output=True)


if __name__ == "__main__":
    main()
