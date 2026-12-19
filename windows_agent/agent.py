"""Foreground activity segmentation, dispatch and session lifecycle."""
from __future__ import annotations

import uuid
import threading
import time
from collections.abc import Callable
from functools import wraps
from datetime import datetime, timezone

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

    @property
    @synchronized
    def sender_active(self) -> bool:
        """Whether a queue request is still in flight; shutdown waits before closing SQLite."""
        return self._flush_in_flight or self._send_lock.locked()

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
        bound_url = self.store.server_url
        if bound_url and bound_url != self.api.base_url and self.store.all():
            raise ValueError("The queued activity belongs to a different Gaze server. Sign out there first.")
        self.api.login(password, self.store.collector_id)
        self.store.set_server_url(self.api.base_url)
        self._session_generation += 1
        self._logging_out = False
        self.status = ("Сбор приостановлен" if self.paused else
                       "Сбор активен" if self.allowed else "Разрешите сбор активности")

    def _show_status(self, message: str) -> None:
        if getattr(self.api, "connected", None) is False and message not in ("Устройство заблокировано", "Устройство спит"):
            self.status = f"{message} — нет связи с сервером"
        else:
            self.status = message

    def _finish(self, reason: str, ended: float | None = None) -> None:
        if self.current_id is None or self.started is None:
            return
        end = ended if ended is not None else self.clock.now()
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
            if self._flush_in_flight or self._logging_out:
                return
            self._flush_in_flight = True

        def send_pending():
            try:
                self.flush()
            finally:
                with self._lock:
                    self._flush_in_flight = False

        threading.Thread(target=send_pending, name="GazeQueueSender", daemon=True).start()

    def flush(self) -> None:
        """Send a queue snapshot outside the sampling lock, then apply its result safely."""
        if not self._send_lock.acquire(blocking=False):
            return
        try:
            with self._lock:
                events = self.store.pending(500)
                if not events:
                    return
                api = self.api
                if self.store.server_url != api.base_url:
                    # Never send a persisted token or queue to a changed/unbound host.
                    self._show_status("Адрес Gaze изменён; требуется повторный вход")
                    return
                token = api.token
                if not token:
                    self._show_status("Ожидается подключение к системе")
                    return
                generation = self._session_generation
                base_url = api.base_url

            error = None
            try:
                api.send(events)
            except Exception as exc:
                error = exc

            with self._lock:
                # Logout or a new login may have happened while the request was in flight.
                if (generation != self._session_generation or self.api is not api
                        or token != api.token):
                    return
                if error is None:
                    if self.store.server_url == base_url and api.base_url == base_url:
                        self.store.acknowledge([event["interval_id"] for event in events])
                    return
                if isinstance(error, ApiError):
                    if error.status == 401 and error.code == "session_invalid":
                        self.api.token = None
                        self._session_generation += 1
                        self.store.clear_session()
                        self.current_id = None
                        self.started = None
                        self.running = False
                        self.status = "Ожидается подключение к системе"
                    elif error.status in (400, 422):
                        errors = error.body.get("event_errors", [])
                        rejected = {}
                        for item in errors:
                            index = item.get("index")
                            if isinstance(index, int) and 0 <= index < len(events):
                                rejected[events[index]["interval_id"]] = str(item.get("message", "Ошибка события"))[:1024]
                        if not errors:
                            rejected = {event["interval_id"]: str(error.body.get("message", "Ошибка пакета"))[:1024]
                                        for event in events}
                        self.store.reject(rejected)
                else:
                    api.connected = False
                    if "нет связи" not in self.status:
                        self.status += " — нет связи с сервером"
        finally:
            self._send_lock.release()

    def logout(self) -> bool:
        deadline = self.clock.monotonic() + 3.0
        with self._lock:
            self._logging_out = True
            self._session_generation += 1
            self._finish("session_ended")
            self.running = False
        wait_for_sender = max(0.0, deadline - self.clock.monotonic())
        if not self._send_lock.acquire(timeout=wait_for_sender):
            with self._lock:
                self.api.token = None
                self.store.clear_session()
                self.store.set_server_url(None)
                self.status = "Ожидается подключение к системе"
                self._logging_out = False
            return False
        ok = False
        try:
            token = self.api.token
            while token and self.clock.monotonic() < deadline:
                events = self.store.pending(500)
                if not events:
                    break
                try:
                    remaining = max(0.01, deadline - self.clock.monotonic())
                    self.api.send(events, timeout=remaining)
                    self.store.acknowledge([event["interval_id"] for event in events])
                except Exception:
                    break
            remaining = max(0.01, deadline - self.clock.monotonic())
            ok = self.api.logout(timeout=remaining)
        finally:
            with self._lock:
                self.api.token = None
                self.store.clear_session()
                self.store.set_server_url(None)
                self.status = "Ожидается подключение к системе"
                self._logging_out = False
                self._session_generation += 1
            self._send_lock.release()
        return ok
