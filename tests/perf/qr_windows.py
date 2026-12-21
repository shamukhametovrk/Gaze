"""Measure QR-001 and QR-005 with the native Windows collector and a disposable local API.

Set INITIAL_PASSWORD and run on an interactive Windows desktop. The test
waits for two consecutive periodic checkpoints without changing foreground focus.
"""
from datetime import datetime
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import urllib.request
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from windows_agent.agent import Collector
from windows_agent.api import GazeApi, _NoRedirect
from windows_agent.platform_win import WindowsProbe
from windows_agent.store import QueueStore

URL = os.environ.get("QR_GAZE_URL", "http://127.0.0.1:19800")
trace = threading.local()
formed = {}
intervals = {}
results = {}
guard = threading.Lock()


def identity(event):
    return event["interval_id"], event.get("revision", 0)


class MeasuredStore(QueueStore):
    def add(self, event, active=None):
        # Record formation before the production SQLite write.
        with guard:
            intervals[identity(event)] = event.copy()
            formed[identity(event)] = (time.monotonic(), event["end_reason"])
        super().add(event, active=active)


class MeasuredConnection(http.client.HTTPConnection):
    def send(self, data):
        # The first socket write of the batch request, after connecting.
        ids = getattr(trace, "ids", ())
        if ids and not getattr(trace, "started", False):
            if self.sock is None:
                self.connect()
            trace.started = True
            start = time.monotonic()
            with guard:
                for interval_id in ids:
                    results.setdefault(interval_id, {}).setdefault("start", start)
        return super().send(data)


class MeasuredHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(MeasuredConnection, req)


class MeasuredApi(GazeApi):
    def __init__(self):
        super().__init__(URL)
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect(), MeasuredHandler()
        )

    def send(self, events, timeout=None):
        trace.ids = [identity(event) for event in events]
        trace.started = False
        ok = False
        try:
            super().send(events, timeout)
            ok = True
        finally:
            end = time.monotonic()
            with guard:
                for interval_id in trace.ids:
                    results.setdefault(interval_id, {}).update(end=end, ok=ok)
            trace.ids = ()


def main():
    if sys.platform != "win32" or not os.environ.get("INITIAL_PASSWORD"):
        raise SystemExit("Windows and INITIAL_PASSWORD are required.")
    with tempfile.TemporaryDirectory(prefix="gaze-qr001-") as directory:
        store = MeasuredStore(Path(directory) / "queue.sqlite3")
        api = MeasuredApi()
        collector = Collector(store, api, probe=WindowsProbe())
        stop = threading.Event()
        worker = None
        failures = []

        def loop():
            try:
                collector.run(stop.is_set)
            except Exception:
                failures.append(True)

        try:
            collector.login(os.environ["INITIAL_PASSWORD"])
            collector.set_allowed(True)
            if os.environ.get("QR_READY_FILE"):
                Path(os.environ["QR_READY_FILE"]).touch()
            worker = threading.Thread(target=loop, daemon=True)
            worker.start()
            visible = {}
            deadline = time.monotonic() + 240
            while time.monotonic() < deadline:
                if failures:
                    raise RuntimeError("Collector sampling failed.")
                with guard:
                    completed = [(formed[key], value.copy()) for key, value in results.items()
                                 if key in formed and "end" in value]
                    ready = [key for key, result in results.items()
                             if result.get("ok") and key not in visible]
                for key in ready:
                    event = intervals[key]
                    query = urlencode({"from": event["started_at"], "to": event["ended_at"],
                                       "collector_id": event["collector_id"]})
                    _, page = api._request("GET", "/activity-intervals?" + query)
                    matches = [item for item in page["items"] if item["interval_id"] == key[0]]
                    if len(matches) != 1 or matches[0].get("revision", 0) < key[1]:
                        raise RuntimeError("Acknowledged interval missing or duplicated.")
                    start = datetime.fromisoformat(event["started_at"]).timestamp()
                    if key[1] > 1:
                        previous = intervals.get((key[0], key[1] - 1))
                        if previous:
                            start = datetime.fromisoformat(previous["ended_at"]).timestamp()
                    now = time.time()
                    excluded = 0.0
                    if os.environ.get("QR_PAUSE_FILE"):
                        pause = json.loads(Path(os.environ["QR_PAUSE_FILE"]).read_text())
                        excluded = max(0, min(now, pause["end"]) - max(start, pause["start"]))
                    visible[key] = now - start - excluded
                    print(f"Activity start to history read: {visible[key]:.3f}s "
                          f"(revision {key[1]})", flush=True)
                    if not 0 <= visible[key] <= 120:
                        raise RuntimeError("QR-005: history delay outside bounds.")
                observed = [intervals[key] for key in visible]
                if not any(a["end_reason"] == b["end_reason"] == "periodic_flush"
                           and a["target_id"] == b["target_id"]
                           and ((a["interval_id"] == b["interval_id"] and a.get("revision", 0) + 1 == b.get("revision"))
                                if api.interval_revisions else a["ended_at"] == b["started_at"])
                           for a, b in zip(observed, observed[1:])):
                    time.sleep(0.1)
                    continue
                if len(completed) != len(formed) or len(visible) != len(completed):
                    time.sleep(0.1)
                    continue
                if os.environ.get("QR_PAUSE_FILE"):
                    pause = json.loads(Path(os.environ["QR_PAUSE_FILE"]).read_text())
                    if not any(pause["start_monotonic"] <= formation <= pause["end_monotonic"]
                               for (formation, _), _ in completed):
                        raise RuntimeError("No interval formed during the planned API stop.")
                for (formation, reason), result in completed:
                    if not result.get("ok") or "start" not in result:
                        raise RuntimeError("HTTP batch failed or never started.")
                    origin = formation
                    if os.environ.get("QR_PAUSE_FILE"):
                        pause = json.loads(Path(os.environ["QR_PAUSE_FILE"]).read_text())
                        # The sending deadline starts at API recovery for intervals formed during the pause.
                        origin = pause["end_monotonic"] if pause["start_monotonic"] <= formation <= pause["end_monotonic"] else formation
                    delay = max(0, result["start"] - origin)
                    elapsed = result["end"] - formation
                    print(f"{reason}: formation to HTTP write: {delay:.3f}s")
                    print(f"Formation to successful response: {elapsed:.3f}s")
                    if delay > 60:
                        raise SystemExit("FAIL: QR-001 exceeds 60 seconds.")
                collector.set_paused(True)
                with guard:
                    count = len(formed)
                time.sleep(5)
                with guard:
                    if count != len(formed) or collector.current_id is not None:
                        raise RuntimeError("New activity during user pause.")
                print(f"PASS: QR-001 and QR-005 for {len(completed)} observed intervals.")
                return
            raise RuntimeError("Fewer than two periodic intervals within 240 seconds.")
        finally:
            stop.set()
            if worker:
                worker.join()
            while collector.sender_active:
                time.sleep(0.05)
            if api.token:
                api.logout()
            store.close()


if __name__ == "__main__":
    main()
