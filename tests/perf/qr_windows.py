"""Measure QR-001 with the native Windows collector and a disposable local API.

Set INITIAL_PASSWORD and run on an interactive Windows desktop. The test
waits for two real 60-second periodic intervals without changing foreground focus.
"""
import http.client
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from windows_agent.agent import Collector
from windows_agent.api import GazeApi, _NoRedirect
from windows_agent.platform_win import WindowsProbe
from windows_agent.store import QueueStore

URL = "http://127.0.0.1:19800"
trace = threading.local()
formed = {}
results = {}
guard = threading.Lock()


class MeasuredStore(QueueStore):
    def add(self, event):
        # Record formation before the production SQLite write.
        with guard:
            formed[event["interval_id"]] = (time.monotonic(), event["end_reason"])
        super().add(event)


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
        trace.ids = [event["interval_id"] for event in events]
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
            worker = threading.Thread(target=loop, daemon=True)
            worker.start()
            deadline = time.monotonic() + 240
            while time.monotonic() < deadline:
                if failures:
                    raise RuntimeError("Collector sampling failed.")
                with guard:
                    completed = [(formed[key], value.copy()) for key, value in results.items()
                                 if key in formed and "end" in value]
                if sum(f[1] == "periodic_flush" for f, _ in completed) < 2:
                    time.sleep(0.1)
                    continue
                if len(completed) != len(formed):
                    time.sleep(0.1)
                    continue
                for (formation, reason), result in completed:
                    if not result.get("ok") or "start" not in result:
                        raise RuntimeError("HTTP batch failed or never started.")
                    delay = result["start"] - formation
                    elapsed = result["end"] - formation
                    print(f"{reason}: formation to HTTP write: {delay:.3f}s")
                    print(f"Formation to successful response: {elapsed:.3f}s")
                    if delay > 60:
                        raise SystemExit("FAIL: QR-001 exceeds 60 seconds.")
                print(f"PASS: QR-001 for {len(completed)} observed intervals.")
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
