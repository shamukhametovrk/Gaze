import threading
import time

from windows_agent.agent import Collector
from windows_agent.api import GazeApi
from windows_agent.store import QueueStore


def test_logout_cancels_send_waiting_at_http_boundary(tmp_path, monkeypatch):
    store = QueueStore(tmp_path / "queue.sqlite3")
    api = GazeApi("https://gaze.example")
    api.token = "old-token"
    store.set_server_url(api.base_url)
    store.add({"interval_id": "old-interval"})
    collector = Collector(store, api, probe=object())
    reached, release = threading.Event(), threading.Event()
    opened = []
    original_request = GazeApi._request

    def delayed_request(self, method, path, *args, **kwargs):
        reached.set()
        assert release.wait(2)
        return original_request(self, method, path, *args, **kwargs)

    class Opener:
        def open(self, *args, **kwargs):
            opened.append(args)
            raise AssertionError("Cancelled request reached the network")

    monkeypatch.setattr(GazeApi, "_request", delayed_request)
    api._opener = Opener()
    sender = threading.Thread(target=collector.flush)
    sender.start()
    assert reached.wait(1)
    collector.begin_logout(deadline=time.monotonic() - 1)
    assert collector.logout() is False
    release.set()
    sender.join(2)
    assert not sender.is_alive()
    assert not opened
    assert not store.pending()
    store.close()


def test_stuck_old_sender_does_not_block_new_session(tmp_path):
    started, release = threading.Event(), threading.Event()
    sent = []

    class Api:
        base_url = "https://gaze.example"
        token = "old-token"
        connected = True

        def send(self, events):
            if self.token == "old-token":
                started.set()
                assert release.wait(2)
            sent.extend((self.token, event["interval_id"]) for event in events)

        def login(self, password, collector_id):
            self.token = "new-token"

        def logout(self, timeout):
            return True

    store = QueueStore(tmp_path / "queue.sqlite3")
    api = Api()
    store.set_server_url(api.base_url)
    store.add({"interval_id": "old"})
    collector = Collector(store, api, probe=object())
    sender = threading.Thread(target=collector.flush)
    sender.start()
    assert started.wait(1)
    assert collector.logout()
    collector.login("password")
    assert not collector.sender_active
    store.add({"interval_id": "new"})
    collector.flush()
    assert ("new-token", "new") in sent
    assert not store.pending()
    release.set()
    sender.join(2)
    assert not sender.is_alive()
    assert not store.pending()
    store.close()
