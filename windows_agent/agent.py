"""Foreground activity segmentation, dispatch and session lifecycle."""
from __future__ import annotations

import uuid
import threading
import time
from copy import copy
from collections.abc import Callable
from functools import wraps
from datetime import datetime, timezone, timedelta, time as local_time

from .api import ApiError, GazeApi
from .platform_win import Clock, WindowsProbe
from .store import QueueStore


def synchronized(method):
    @wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapper


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Collector:
    def __init__(self, store: QueueStore, api: GazeApi, probe=None, clock=None):
        self.store, self.api = store, api
        self._lock = threading.RLock()
        self._send_lock = threading.Lock()
        self._session_generation = 0
        self._flush_in_flight = False
        self._logging_out = False
        self._logout_api = None
        self._logout_deadline = None
        self._revoking = False
        self._send_cancel = threading.Event()
        self._logout_cleanup_ok = True
        self.probe = probe or WindowsProbe()
        self.clock = clock or Clock()
        self.allowed = False
        self.paused = store.paused
        self.running = False
        self.status = "Разрешите сбор активности"
        self.current_id: str | None = None
        self.started: float | None = None
        self.last_tick: float | None = None
        self.last_wall: float | None = None
        self.system_suspended = False
        self.last_send = 0.0
        self.revision = 0
        self.checkpoint = None
        self.revision_mode = False
        self._target = ""
        if self.store.server_url == self.api.base_url:
            self.api.interval_revisions = self.store.capability(self.api.base_url)
        # A crash leaves the last durable checkpoint open. Close it without
        # counting time while the collector was not running.
        recovered = self.store.active_event()
        if recovered:
            recovered["revision"] += 1
            recovered["end_reason"] = "unknown"
            self.store.add(recovered, active=False)

    @property
    @synchronized
    def sender_active(self) -> bool:
        """Whether a queue request is still in flight; shutdown waits before closing SQLite."""
        return self._flush_in_flight or self._send_lock.locked()

    def _reset_sender(self) -> None:
        """Detach old network workers from the next session's sender."""
        self._send_cancel.set()
        self._send_cancel = threading.Event()
        self._send_lock = threading.Lock()
        self._flush_in_flight = False

    @synchronized
    def set_allowed(self, allowed: bool) -> None:
        self.allowed = allowed
        if not allowed:
            self._finish("permission_revoked")
            self.running = False
            self.status = "Разрешите сбор активности"
        else:
            self.status = "Ожидается подключение к системе" if not self.api.token else "Сбор активен"

    @synchronized
    def set_paused(self, paused: bool) -> None:
        paused = bool(paused)
        if paused == self.paused:
            return
        if paused:
            self._finish("collector_stopped")
            self.running = False
        self.paused = paused
        self.store.set_paused(paused)
        if paused:
            self.status = "Сбор приостановлен"
        elif not self.allowed:
            self.status = "Разрешите сбор активности"
        elif not self.api.token:
            self.status = "Ожидается подключение к системе"
        else:
            self.status = "Сбор активен"

    @synchronized
    def login(self, password: str) -> None:
        if self._logging_out:
            raise RuntimeError("Wait for sign out to finish before signing in again.")
        self.store.finish_session_cleanup()
        bound_url = self.store.server_url
        if bound_url and bound_url != self.api.base_url and self.store.all():
            raise ValueError("The queued activity belongs to a different Gaze server. Sign out there first.")
        self.api.login(password, self.store.collector_id)
        self.store.set_server_url(self.api.base_url)
        self.store.set_capability(self.api.base_url, bool(getattr(self.api, "interval_revisions", False)))
        self._session_generation += 1
        self._reset_sender()
        self._logging_out = False
        self.status = ("Сбор приостановлен" if self.paused else
                       "Сбор активен" if self.allowed else "Разрешите сбор активности")

    def refresh_capability(self) -> None:
        """Check a restored session once in the background without holding the sampling lock."""
        with self._lock:
            api = self.api
            token = api.token
            if not token or self._logging_out or self.store.server_url != api.base_url:
                return
            request = copy(api)
            generation = self._session_generation
        try:
            request.check_api_version()
        except (OSError, ApiError, ValueError):
            return
        with self._lock:
            if (self.api is not api or api.token != token or self._logging_out
                    or generation != self._session_generation or api.base_url != request.base_url
                    or self.store.server_url != api.base_url):
                return
            api.interval_revisions = request.interval_revisions
            api.api_url = request.api_url
            self.store.set_capability(api.base_url, api.interval_revisions)

    def _show_status(self, message: str) -> None:
        self.status = message

    def _record_revision(self, reason: str, end: float) -> None:
        if self.started is None or end <= self.started:
            return
        self.revision += 1
        event = {
            "interval_id": self.current_id,
            "revision": self.revision,
            "collector_id": self.store.collector_id,
            "source": "windows_agent",
            "target_type": "application",
            "target_id": self._target,
            "measurement_basis": "windows_foreground_process",
            "started_at": iso(self.started),
            "ended_at": iso(end),
            "end_reason": reason,
        }
        self.store.add(event, active=reason == "periodic_flush")
        self.checkpoint = end

    @staticmethod
    def _next_midnight(timestamp: float) -> float:
        tomorrow = datetime.fromtimestamp(timestamp).date() + timedelta(days=1)
        return datetime.combine(tomorrow, local_time.min).timestamp()

    def _advance_revisions(self, end: float) -> None:
        while self.current_id is not None and self.started is not None:
            midnight = self._next_midnight(self.started)
            checkpoint = (self.checkpoint if self.checkpoint is not None else self.started) + 60
            boundary = min(midnight, checkpoint)
            if boundary > end:
                return
            if boundary == midnight:
                self._record_revision("day_boundary", boundary)
                target = self._target
                self._start(target, boundary)
            else:
                self._record_revision("periodic_flush", boundary)

    def _finish(self, reason: str, ended: float | None = None) -> None:
        if self.current_id is None or self.started is None:
            return
        end = ended if ended is not None else self.clock.now()
        if self.revision_mode:
            self._advance_revisions(end)
            if self.started is not None and end > self.started:
                self._record_revision(reason, end)
            self.current_id = self.started = None
            return
        cursor = self.started
        while end > cursor:
            boundary = min(end, cursor + 60)
            final_part = boundary == end
            self.store.add({
                "interval_id": self.current_id,
                "collector_id": self.store.collector_id,
                "source": "windows_agent",
                "target_type": "application",
                "target_id": self._target,
                "measurement_basis": "windows_foreground_process",
                "started_at": iso(cursor),
                "ended_at": iso(boundary),
                "end_reason": reason if final_part else "periodic_flush",
            })
            cursor = boundary
            if cursor < end:
                self.current_id = str(uuid.uuid4())
        self.current_id = None
        self.started = None

    def _start(self, target: str, now: float) -> None:
        self.current_id = str(uuid.uuid4())
        self.started = now
        self._target = target
        self.revision = 0
        self.checkpoint = None
        self.revision_mode = bool(getattr(self.api, "interval_revisions", False))

    @synchronized
    def system_suspend(self) -> None:
        """Handle WM_POWERBROADCAST/PBT_APMSUSPEND before Windows sleeps."""
        self._finish("system_sleep", self.clock.now())
        self.system_suspended = True
        self.running = False
        self.status = "Устройство спит"

    @synchronized
    def system_resume(self) -> None:
        """Resume at the current foreground sample without filling the sleep gap."""
        self.system_suspended = False
        self.last_tick = self.clock.monotonic()
        self.last_wall = self.clock.now()
        self.running = False

    def run(self, stopping: Callable[[], bool]) -> None:
        while not stopping():
            self.tick()
            time.sleep(1)

    @synchronized
    def tick(self) -> None:
        now_mono = self.clock.monotonic()
        now = self.clock.now()
        if self.last_tick is not None and self.last_wall is not None:
            elapsed_wall = now - self.last_wall
            elapsed_mono = now_mono - self.last_tick
            if elapsed_wall - elapsed_mono > 5:
                self._finish("system_sleep", self.last_wall)
                self.current_id = self.started = None
        self.last_tick = now_mono
        self.last_wall = now
        if self._logging_out:
            self.running = False
            return
        if not self.api.token:
            self.store.retry_session_cleanup()
        if self.system_suspended:
            self.running = False
            self._show_status("Устройство спит")
            return
        if self.paused:
            self._finish("collector_stopped", now)
            self.running = False
            self._show_status("Сбор приостановлен")
            if now_mono - self.last_send >= 5:
                self._schedule_flush()
                self.last_send = now_mono
            return
        if not self.allowed or not self.api.token:
            self.running = False
            self._show_status("Разрешите сбор активности" if not self.allowed else "Ожидается подключение к системе")
            return
        if self.probe.locked():
            self._finish("device_locked", now)
            self.running = False
            self._show_status("Устройство заблокировано")
        else:
            active = self.probe.foreground()
            if active is None:
                self._finish("focus_lost", now)
                self.running = False
                self._show_status("Ожидается активное приложение")
            else:
                self.running = True
                self._show_status("Сбор активен")
                if self.current_id and active.target_id != self._target:
                    self._finish("target_changed", now)
                if self.current_id is None:
                    self._start(active.target_id[:255], now)
                elif self.revision_mode:
                    self._advance_revisions(now)
                elif now - self.started >= 60:
                    last_start = self.started
                    boundary = last_start + ((now - last_start) // 60) * 60
                    self._finish("periodic_flush", boundary)
                    self._start(active.target_id[:255], boundary)
        if now_mono - self.last_send >= 5:
            self._schedule_flush()
            self.last_send = now_mono

    def _schedule_flush(self) -> None:
        """Send in the background so network timeouts never pause sampling."""
        with self._lock:
            if self._flush_in_flight or self._logging_out or not self.api.token:
                return
            self._flush_in_flight = True
            send_lock = self._send_lock

        def send_pending():
            try:
                self.flush(expected_lock=send_lock)
            finally:
                with self._lock:
                    if self._send_lock is send_lock:
                        self._flush_in_flight = False

        threading.Thread(target=send_pending, name="GazeQueueSender", daemon=True).start()

    def flush(self, expected_lock=None) -> None:
        """Send a queue snapshot outside the sampling lock, then apply its result safely."""
        with self._lock:
            send_lock = self._send_lock
            if expected_lock is not None and expected_lock is not send_lock:
                return
            if not send_lock.acquire(blocking=False):
                return
        try:
            with self._lock:
                if self._send_lock is not send_lock:
                    return
                events = self.store.pending(500)
                if not events:
                    return
                api = self.api
                if self.store.server_url != api.base_url:
                    # Never send a persisted token or queue to a changed/unbound host.
                    self._show_status("Адрес Gaze изменён; требуется повторный вход")
                    return
                if not getattr(api, "interval_revisions", False):
                    events = [event for event in events if "revision" not in event]
                    if not events:
                        self._show_status("Сервер не поддерживает версии интервалов; очередь сохранена")
                        return
                token = api.token
                if not token:
                    self._show_status("Ожидается подключение к системе")
                    return
                generation = self._session_generation
                base_url = api.base_url
                # The request must never acquire a token from a later login.
                request_api = copy(api)
                request_api._send_cancel = self._send_cancel

            def current() -> bool:
                return (not self._logging_out and generation == self._session_generation
                        and self.api is api and api.token == token
                        and self.store.server_url == base_url and api.base_url == base_url)

            def deliver(batch: list[dict]) -> bool:
                with self._lock:
                    if not current():
                        return False
                    # Sampling may have evicted entries while an earlier
                    # sub-batch was in flight. Never retry those entries.
                    batch = self.store.matching(batch)
                    if not batch:
                        return True
                try:
                    request_api.send(batch)
                except Exception as error:
                    with self._lock:
                        if not current():
                            return False
                        if isinstance(error, ApiError):
                            if error.status == 401 and error.code == "session_invalid":
                                self._reset_sender()
                                api.token = None
                                self._session_generation += 1
                                self.store.clear_session()
                                self.current_id = self.started = None
                                self.running = False
                                self.status = "Ожидается подключение к системе"
                                return False
                            if error.status not in (400, 422):
                                return False
                            errors = error.body.get("event_errors") or []
                            # An envelope error (or a proxy's 400 page) does not
                            # establish that any individual interval is invalid.
                            if error.code not in ("invalid_event", "validation_error"):
                                return False
                            rejected = {}
                            for item in errors if isinstance(errors, list) else []:
                                if not isinstance(item, dict):
                                    continue
                                index = item.get("index")
                                if type(index) is int and 0 <= index < len(batch):
                                    rejected[batch[index]["interval_id"]] = str(item.get("message", "Ошибка события"))[:1024]
                            if not rejected and (errors or error.code != "invalid_event"):
                                return False
                            if rejected:
                                valid_ids = {item["interval_id"] for item in self.store.matching(batch)}
                                rejected = {key: value for key, value in rejected.items() if key in valid_ids}
                                self.store.reject(rejected)
                                rest = [item for item in batch if item["interval_id"] not in rejected]
                            elif len(batch) == 1:
                                reason = str(error.body.get("message", "Ошибка пакета"))[:1024]
                                if self.store.matching(batch):
                                    self.store.reject({batch[0]["interval_id"]: reason})
                                return True
                            else:
                                rest = None
                        else:
                            api.connected = False
                            return False
                    if rejected:
                        return not rest or deliver(rest)
                    middle = len(batch) // 2
                    return deliver(batch[:middle]) and deliver(batch[middle:])
                with self._lock:
                    if not current():
                        return False
                    api.connected = True
                    self.store.acknowledge_events(batch)
                    return True

            deliver(events)
        finally:
            send_lock.release()

    @synchronized
    def begin_logout(self, deadline: float | None = None) -> None:
        """Stop collection and erase local session data before any network wait."""
        if self._logging_out:
            return
        self._logging_out = True
        self._reset_sender()
        self._logout_deadline = deadline if deadline is not None else time.monotonic() + 2.7
        self._session_generation += 1
        self.current_id = self.started = None
        self.running = False
        self._logout_api = copy(self.api)
        self._logout_cleanup_ok = self.store.clear_session() is not False
        self.api.token = None
        self.status = "Ожидается подключение к системе"

    def logout(self, deadline: float | None = None) -> bool:
        with self._lock:
            self.begin_logout(deadline)
            if self._revoking:
                return False
            self._revoking = True
            request_api = self._logout_api
            deadline = self._logout_deadline
            cleanup_ok = self._logout_cleanup_ok
        result = []

        def revoke():
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    result.append(False)
                    return
                result.append(bool(request_api.logout(timeout=remaining)))
            except Exception:
                result.append(False)

        try:
            # Keep the login gate closed while a transient SQLite lock clears.
            # Never leave a cleanup worker running against a later session.
            while not cleanup_ok:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                time.sleep(min(0.05, remaining))
                cleanup_ok = self.store.retry_session_cleanup()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            worker = threading.Thread(target=revoke, name="GazeSessionRevoke", daemon=True)
            worker.start()
            worker.join(max(0.0, deadline - time.monotonic()))
            return bool(result and result[0])
        finally:
            with self._lock:
                self._logging_out = False
                self._revoking = False
                self._logout_api = self._logout_deadline = None
