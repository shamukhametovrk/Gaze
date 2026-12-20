"""Verify the native Windows collector across a planned API stop on an isolated stack."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from deploy import gaze


def main():
    if sys.platform != "win32":
        raise SystemExit("Run on an interactive Windows desktop.")
    root = Path.cwd()
    project = "gaze-qr-" + uuid.uuid4().hex[:12]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    password = "isolated-stage4-test-password"
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GAZE_", "CLICKHOUSE_")) and k not in
           {"API_PORT", "INITIAL_PASSWORD", "COMPOSE_PROJECT_NAME"}}
    with tempfile.TemporaryDirectory(prefix=project + "-") as temporary:
        temp = Path(temporary)
        auth = temp / "auth"
        auth.mkdir()
        envfile = temp / "gaze.env"
        envfile.write_text(
            f"API_PORT={port}\nINITIAL_PASSWORD={password}\nGAZE_ENV_FILE={envfile.as_posix()}\n"
            f"GAZE_API_IMAGE={project}:local\nGAZE_AUTH_STORAGE={auth.as_posix()}\n"
            "GAZE_CLICKHOUSE_STORAGE=gaze-activity\n", encoding="utf-8")
        base = ["docker", "compose", "--project-name", project, "--project-directory", str(root),
                "-f", str(root / "docker-compose.yml"), "--env-file", str(envfile)]

        def compose(*args, **kwargs):
            return subprocess.run(base + list(args), env=env, check=True, capture_output=True,
                                  text=True, timeout=600, **kwargs)

        children = []
        try:
            compose("build", "api")
            compose("up", "-d", "--no-build")
            ok, detail = gaze.health(port, timeout=90)
            if not ok:
                raise RuntimeError(detail)
            compose("exec", "-T", "clickhouse", "clickhouse-client", "-d", "gaze", "--multiquery",
                    input=(root / "tests/perf/seed.sql").read_text())
            ready, pause = temp / "ready", temp / "pause.json"
            child_env = dict(env, INITIAL_PASSWORD=password, QR_GAZE_URL=f"http://127.0.0.1:{port}",
                             QR_READY_FILE=str(ready), QR_PAUSE_FILE=str(pause))
            pause.write_text(json.dumps({"start": 0, "end": 0, "start_monotonic": 0, "end_monotonic": 0}))
            with (temp / "windows.log").open("w") as windows_log, (temp / "load.log").open("w") as load_log:
                windows = subprocess.Popen([sys.executable, "tests/perf/qr_windows.py"], env=child_env,
                                           stdout=windows_log, stderr=subprocess.STDOUT)
                children.append(windows)
                deadline = time.monotonic() + 120
                while not ready.exists() and windows.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.1)
                if not ready.exists():
                    raise RuntimeError("Windows collector did not start")
                load = subprocess.Popen([sys.executable, "tests/perf/load.py", "--url",
                                         f"http://127.0.0.1:{port}/api", "--collectors", "9", "--rounds", "30"],
                                        env=child_env, stdout=load_log, stderr=subprocess.STDOUT)
                children.append(load)
                time.sleep(55)
                start, mono = time.time(), time.monotonic()
                compose("stop", "-t", "30", "api")
                time.sleep(10)
                compose("up", "-d", "api")
                ok, detail = gaze.health(port, timeout=90)
                if not ok:
                    raise RuntimeError(detail)
                pause.write_text(json.dumps({"start": start, "end": time.time(),
                                             "start_monotonic": mono, "end_monotonic": time.monotonic()}))
                code = windows.wait(timeout=240)
                load.wait(timeout=180)
            print((temp / "windows.log").read_text())
            print((temp / "load.log").read_text()[-1500:])
            if code:
                raise RuntimeError(f"Windows verification failed: {code}")
        finally:
            for child in children:
                if child.poll() is None:
                    child.terminate()
                    child.wait(timeout=15)
            compose("down", "--volumes", "--remove-orphans")
            subprocess.run(["docker", "image", "rm", f"{project}:local"], capture_output=True)


if __name__ == "__main__":
    main()
