"""Exercise the previous and current Windows HTTP clients against a test API."""

import argparse
import subprocess
import sys
import types
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from windows_agent.api import GazeApi


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy-server", action="store_true")
    parser.add_argument("--legacy-ref", default="6568039ac2ba7f05e24e119727dae879ddb91c7a")
    args = parser.parse_args()
    import os
    password = os.environ["INITIAL_PASSWORD"]
    legacy = types.ModuleType("legacy_gaze_api")
    sys.modules[legacy.__name__] = legacy
    source = subprocess.check_output(
        ["git", "show", f"{args.legacy_ref}:windows_agent/api.py"], cwd=ROOT, text=True, encoding="utf-8")
    exec(compile(source, "legacy_gaze_api.py", "exec"), legacy.__dict__)
    for label, client_class in (("previous", legacy.GazeApi), ("current", GazeApi)):
        client = client_class("http://127.0.0.1:19800")
        collector = str(uuid.uuid4())
        client.login(password, collector)
        expected = "/api/v1" if args.legacy_server or label == "previous" else "/api"
        assert client.api_url.endswith(expected), client.api_url
        try:
            now = datetime.now(timezone.utc)
            event = {
                "interval_id": str(uuid.uuid4()), "collector_id": collector,
                "source": "windows_agent", "target_type": "application", "target_id": "test.exe",
                "measurement_basis": "windows_foreground_process",
                "started_at": (now - timedelta(seconds=5)).isoformat(),
                "ended_at": now.isoformat(), "end_reason": "periodic_flush",
            }
            client.send([event])
            query = urlencode({"from": event["started_at"], "to": event["ended_at"], "collector_id": collector})
            _, page = client._request("GET", "/activity-intervals?" + query)
            assert sum(item["interval_id"] == event["interval_id"] for item in page["items"]) == 1
            print(f"{label} client: {expected} login, send and read OK")
        finally:
            assert client.logout()


if __name__ == "__main__":
    main()
