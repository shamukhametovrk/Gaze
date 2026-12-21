"""Run Gaze's Windows UI in disposable profiles against a loopback HTTP fixture."""
import json
import sqlite3
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from windows_agent import app


def check(mode, profile):
    requests, failures, elapsed = [], [], []
    sending = threading.Event()
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, status, body=None):
            data = json.dumps(body).encode() if body else b""
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.respond(200, {"api_version": 1, "interval_revisions": True})

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            if self.path.endswith("/sessions"):
                self.respond(200, {"session_token": "next", "session_id": "test"})
                return
            requests.append("batch")
            sending.set()
            release.wait(5)
            self.respond(503)

        def do_DELETE(self):
            requests.append(("delete", window.store.pending_count, window.vault.path.exists()))
            if mode in ("slow", "combined"):
                release.wait(5)
            if mode != "offline":
                self.respond(204)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}"
        (profile / "settings.json").write_text(json.dumps({"api_url": url, "consent": True, "autostart": False}))
        path = profile / "queue.sqlite3"
        store = app.QueueStore(path)
        store.set_paused(True)
        store.set_server_url(url)
        store.close()
        app.TokenVault(profile / "session.dpapi").save("previous")
        with patch.object(app, "data_dir", return_value=profile), patch.object(app, "StartupRegistration"):
            window = app.GazeWindow()
            window._background = False
            window._update_health_file = None
            window._schedule_updates = lambda: None
            window.collector.last_send = time.monotonic()
            window._page("settings")
            root = window.root
            other = sqlite3.connect(path)
            started = 0

            def fail(kind, error, tb):
                failures.append(error)
                other.rollback()
                release.set()
                window.quit_app()

            def begin():
                assert window.logout_button.winfo_ismapped()
                window.store.add({"interval_id": "previous-session"})
                if mode == "inflight":
                    window.collector._schedule_flush()
                    assert sending.wait(1)
                if mode in ("short", "exclusive", "combined"):
                    other.execute("BEGIN EXCLUSIVE" if mode == "exclusive" else "BEGIN IMMEDIATE")
                # Exercise a signed-in refresh before the button is pressed.
                root.after(600 if mode == "exclusive" else 0, click)

            def click():
                nonlocal started
                if mode in ("short", "exclusive", "combined"):
                    root.after(3300 if mode == "exclusive" else 350, other.rollback)
                started = time.monotonic()
                window.logout_button.invoke()
                poll()

            def poll():
                duration = time.monotonic() - started
                assert duration < 3, duration
                if window.page != "login" or not window.login_button.winfo_ismapped():
                    root.after(10, poll)
                    return
                elapsed.append(duration)
                assert window.api.token is None and not window.vault.path.exists()
                assert not window.collector.running
                release.set()
                root.after(3500 if mode == "exclusive" else 500, verify)

            def verify():
                assert not window.store.all() and not window.store._cleanup_marker.exists()
                window.collector.login("test")
                window.collector.flush()
                assert not window.store.all()
                assert requests == (["batch"] if mode == "inflight" else []) + (
                    [] if mode == "exclusive" else [("delete", 0, False)]), requests
                window.quit_app()

            root.report_callback_exception = fail
            root.after(250, begin)
            window.run()
            other.close()
            server.shutdown()
        print(mode, [round(t * 1000) for t in elapsed], "ms", requests, failures, flush=True)
        if failures:
            raise failures[0]


if __name__ == "__main__":
    if sys.platform != "win32":
        raise SystemExit("Windows required")
    for mode in sys.argv[1:] or ("fast", "offline", "slow", "inflight", "short", "combined", "exclusive"):
        with tempfile.TemporaryDirectory(prefix="gaze-logout-") as work:
            check(mode, Path(work))
