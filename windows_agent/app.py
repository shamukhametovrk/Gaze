"""Tkinter setup and status window for the Windows collector."""
from __future__ import annotations

import json
import locale
import os
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .agent import Collector
from .api import ApiError, GazeApi
from .store import QueueStore
from .token_vault import TokenVault
from .desktop_win import NativeTray, SingleInstance, StartupRegistration, top_level_hwnd
from .version import VERSION, LOCAL_DATA_FORMAT


def data_dir() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "Gaze"
    root.mkdir(parents=True, exist_ok=True)
    return root


def default_language() -> str:
    try:
        value = locale.getlocale()[0] or ""
    except (ValueError, TypeError):
        value = ""
    if not value:
        value = os.environ.get("LANG", "")
    return "ru" if value.lower().startswith("ru") else "en"


class GazeWindow:
    TEXT = {
        "en": {"Gaze Windows agent": "Gaze Windows agent", "Gaze API URL": "Gaze API URL", "Password": "Password",
               "Sign in": "Sign in", "Sign out": "Sign out", "Quit": "Quit",
               "Pause collection": "Pause collection", "Resume collection": "Resume collection",
               "Collection paused": "Collection paused",
               "Check for updates": "Check for updates", "Update check failed": "Update check failed",
               "Gaze is up to date.": "Gaze is up to date.",
               "Version {} is available. Install it?": "Version {} is available. Install it?",
               "Downloading update…": "Downloading update…",
               "Start Gaze when I sign in to Windows": "Start Gaze when I sign in to Windows",
               "Gaze is still running in the notification area. Use its icon to reopen or quit.":
                   "Gaze is still running in the notification area. Use its icon to reopen or quit.",
               "Connection": "Connection", "Signed in": "Signed in", "Not signed in": "Not signed in",
               "Allow Gaze to record the foreground app": "Allow Gaze to record the foreground app",
               "Queue: {} pending, {} rejected": "Queue: {} pending, {} rejected",
               "Queue: {} pending, {} rejected, {} lost": "Queue: {} pending, {} rejected, {} lost",
               "This app reads the foreground process name only.": "This app reads the foreground process name only.",
               "Разрешите сбор активности": "Allow activity collection", "Ожидается подключение к системе": "Waiting for Gaze connection",
               "Сбор активен": "Collection active", "Устройство заблокировано": "Device is locked",
               "Устройство спит": "Device is sleeping",
               "Ожидается активное приложение": "Waiting for a foreground app", "Incorrect password": "Incorrect password",
               "Connection error": "Connection error", "Connecting…": "Connecting…", "Signing out…": "Signing out…",
               "Signed out locally": "Signed out locally", "Enter your Gaze password.": "Enter your Gaze password.",
               "Incompatible Gaze server API": "Incompatible Gaze server API",
               "Gaze server did not report its API version": "Gaze server did not report its API version",
               "This address does not point to a Gaze API": "This address does not point to a Gaze API",
               "Server error": "Gaze server error",
               "Sign out before changing the Gaze server address.": "Sign out before changing the Gaze server address.",
               "Wait for the previous server request to finish before signing in.":
                   "Wait for the previous server request to finish before signing in.",
               "Queued activity belongs to another Gaze server. Sign out there first.":
                   "Queued activity belongs to another Gaze server. Sign out there first."},
        # Error labels shared by connection, authentication, and API version checks.
        "ru": {"Gaze Windows agent": "Агент Gaze для Windows", "Gaze API URL": "Адрес API Gaze", "Password": "Пароль",
               "Sign in": "Войти", "Sign out": "Выйти", "Quit": "Завершить работу",
               "Pause collection": "Приостановить сбор", "Resume collection": "Продолжить сбор",
               "Collection paused": "Сбор приостановлен",
               "Check for updates": "Проверить обновления", "Update check failed": "Не удалось проверить обновления",
               "Gaze is up to date.": "Установлена актуальная версия Gaze.",
               "Version {} is available. Install it?": "Доступна версия {}. Установить её?",
               "Downloading update…": "Загрузка обновления…",
               "Start Gaze when I sign in to Windows": "Запускать Gaze при входе в Windows",
               "Gaze is still running in the notification area. Use its icon to reopen or quit.":
                   "Gaze продолжает работать в области уведомлений. Используйте значок, чтобы открыть окно или завершить работу.",
               "Connection": "Соединение", "Signed in": "Вход выполнен", "Not signed in": "Вход не выполнен",
               "Allow Gaze to record the foreground app": "Разрешить Gaze записывать активное приложение",
               "Queue: {} pending, {} rejected": "В очереди: {} ожидают, {} отклонены",
               "Queue: {} pending, {} rejected, {} lost": "В очереди: {} ожидают, {} отклонены, {} потеряны",
               "This app reads the foreground process name only.": "Приложение читает только имя активного процесса.",
               "Разрешите сбор активности": "Разрешите сбор активности", "Ожидается подключение к системе": "Ожидается подключение к системе",
               "Сбор активен": "Сбор активен", "Устройство заблокировано": "Устройство заблокировано",
               "Устройство спит": "Устройство спит",
               "Ожидается активное приложение": "Ожидается активное приложение", "Incorrect password": "Неверный пароль",
               "Connection error": "Ошибка подключения", "Connecting…": "Подключение…", "Signing out…": "Выполняется выход…",
               "Signed out locally": "Выход выполнен на устройстве", "Enter your Gaze password.": "Введите пароль Gaze.",
               "Incompatible Gaze server API": "Версия API сервера Gaze несовместима",
               "Gaze server did not report its API version": "Сервер Gaze не сообщил версию API",
               "This address does not point to a Gaze API": "По этому адресу нет API Gaze",
               "Server error": "Ошибка сервера Gaze",
               "Sign out before changing the Gaze server address.": "Выйдите из аккаунта, прежде чем менять адрес сервера Gaze.",
               "Wait for the previous server request to finish before signing in.":
                   "Дождитесь завершения предыдущего запроса к серверу перед входом.",
               "Queued activity belongs to another Gaze server. Sign out there first.":
                   "В очереди есть данные для другого сервера Gaze. Сначала выйдите из аккаунта."}}

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Gaze Windows agent")
        self.root.geometry("520x480")
        self.root.minsize(460, 360)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.config_path = data_dir() / "settings.json"
        try:
            self.config = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.config = {}
        self.api = GazeApi(self.config.get("api_url", "https://localhost/api/v1"))
        self.store = QueueStore(data_dir() / "queue.sqlite3")
        self._last_dropped_count = int(getattr(self.store, "dropped_count", 0))
        self.vault = TokenVault(data_dir() / "session.dpapi")
        self.api.token = self.vault.load()
        self.collector = Collector(self.store, self.api)
        self._worker = None
        self._workers = set()
        self._workers_lock = threading.Lock()
        self._closing = False
        self._agent_thread = None
        self._instance = None
        self._startup = StartupRegistration()
        self.tray = None
        self.language = tk.StringVar(value=self.config.get("language", default_language()))
        self._build()
        self.root.update_idletasks()
        screen_limit = max(420, self.root.winfo_screenheight() - 80)
        height = min(self.root.winfo_reqheight() + 24, screen_limit)
        self.root.geometry(f"520x{height}")
        self.root.minsize(460, min(height, screen_limit))
        self._install_power_listener()
        self.collector.set_allowed(bool(self.config.get("consent", False)))
        if "autostart" not in self.config:
            self.config["autostart"] = True
            self._save()
        self._startup.set_enabled(bool(self.config.get("autostart", True)))
        if self.config.get("consent"):
            self.consent_var.set(True)
        self.root.after(500, self._refresh)

    def _build(self):
        pad = {"padx": 12, "pady": 5}
        frame = ttk.Frame(self.root, padding=12)
        frame.pack(fill="both", expand=True)
        self.heading_label = ttk.Label(frame, text=self.t("Gaze Windows agent"), font=("Segoe UI", 15, "bold"))
        self.heading_label.pack(anchor="w", **pad)
        lang = ttk.Combobox(frame, textvariable=self.language, values=("en", "ru"), state="readonly", width=6)
        lang.pack(anchor="e")
        lang.bind("<<ComboboxSelected>>", lambda _event: (self._save(), self._rebuild_labels()))
        self.url_label = ttk.Label(frame, text=self.t("Gaze API URL"))
        self.url_label.pack(anchor="w", **pad)
        self.url_var = tk.StringVar(value=self.api.base_url)
        self.url_entry = ttk.Entry(frame, textvariable=self.url_var)
        self.url_entry.pack(fill="x", **pad)
        if self.api.token:
            self.url_entry.configure(state="disabled")
        auth = ttk.Frame(frame)
        auth.pack(fill="x", **pad)
        self.password_label = ttk.Label(auth, text=self.t("Password"))
        self.password_label.pack(side="left")
        self.password = ttk.Entry(auth, show="•", width=28)
        self.password.pack(side="left", padx=8, fill="x", expand=True)
        self.login_button = ttk.Button(auth, text=self.t("Sign in"), command=self.login)
        self.login_button.pack(side="right")
        self.consent_var = tk.BooleanVar(value=False)
        self.consent = ttk.Checkbutton(frame, text=self.t("Allow Gaze to record the foreground app"), variable=self.consent_var,
                                       command=self.toggle_consent)
        self.consent.pack(anchor="w", **pad)
        self.paused_var = tk.BooleanVar(value=bool(self.collector.paused))
        self.pause_button = ttk.Button(frame, text=self.t("Pause collection"), command=self.toggle_pause)
        self.pause_button.pack(anchor="w", **pad)
        self.autostart_var = tk.BooleanVar(value=bool(self.config.get("autostart", True)))
        self.autostart = ttk.Checkbutton(frame, text=self.t("Start Gaze when I sign in to Windows"),
                                         variable=self.autostart_var, command=self.toggle_autostart)
        if self._startup.available():
            self.autostart.pack(anchor="w", **pad)
        self.status = ttk.Label(frame, text=self.collector.status, wraplength=390)
        self.status.pack(anchor="w", **pad)
        self.queue = ttk.Label(frame, text=self.t("Queue: 0 pending, 0 rejected"))
        self.queue.pack(anchor="w", **pad)
        row = ttk.Frame(frame)
        row.pack(fill="x", **pad)
        self.logout_button = ttk.Button(row, text=self.t("Sign out"), command=self.logout)
        self.logout_button.pack(side="left")
        self.quit_button = ttk.Button(row, text=self.t("Quit"), command=self.quit_app)
        self.quit_button.pack(side="right")
        self.privacy = ttk.Label(frame, text=self.t("This app reads the foreground process name only."), foreground="#666")
        self.privacy.pack(anchor="w", **pad)
        self.update_button = ttk.Button(frame, text=self.t("Check for updates"), command=self.check_updates)
        self.update_button.pack(anchor="e", **pad)

    def _install_power_listener(self):
        if sys.platform != "win32":
            return
        import ctypes
        from ctypes import wintypes

        self.root.update_idletasks()
        user32 = ctypes.windll.user32
        get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
        get_long.argtypes = [wintypes.HWND, ctypes.c_int]
        get_long.restype = ctypes.c_ssize_t
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        set_long.restype = ctypes.c_ssize_t
        hwnd = top_level_hwnd(self.root.winfo_id())
        self._old_wndproc = get_long(hwnd, -4)  # GWLP_WNDPROC
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                           wintypes.WPARAM, wintypes.LPARAM)
        call_proc = user32.CallWindowProcW
        call_proc.argtypes = [ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        call_proc.restype = ctypes.c_ssize_t

        def wndproc(window, message, wparam, lparam):
            if message == 0x0218:  # WM_POWERBROADCAST
                if wparam == 0x0004:  # PBT_APMSUSPEND
                    self.collector.system_suspend()
                elif wparam in (0x0007, 0x0012):  # PBT_APMRESUMESUSPEND / AUTOMATIC
                    self.collector.system_resume()
            elif message == 0x0011:  # WM_QUERYENDSESSION
                # Persist the current segment while Windows still gives the
                # process a chance; this never waits on the server.
                with self.collector._lock:
                    self.collector._finish("collector_stopped")
                    self.collector.running = False
                return 1
            return call_proc(self._old_wndproc, window, message, wparam, lparam)

        self._wndproc_callback = callback_type(wndproc)
        set_long(hwnd, -4, ctypes.cast(self._wndproc_callback, ctypes.c_void_p).value)
        self._wndproc_handle = hwnd

    def _restore_power_listener(self):
        if sys.platform == "win32" and hasattr(self, "_wndproc_callback"):
            import ctypes
            user32 = ctypes.windll.user32
            set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
            set_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
            set_long.restype = ctypes.c_ssize_t
            set_long(self._wndproc_handle, -4, self._old_wndproc)

    def t(self, value):
        lang = self.language.get() if self.language.get() in self.TEXT else "en"
        return self.TEXT[lang].get(value, value)

    def _rebuild_labels(self):
        self.root.title(self.t("Gaze Windows agent"))
        self.heading_label.configure(text=self.t("Gaze Windows agent"))
        self.url_label.configure(text=self.t("Gaze API URL"))
        self.password_label.configure(text=self.t("Password"))
        self.login_button.configure(text=self.t("Sign in"))
        self.logout_button.configure(text=self.t("Sign out"))
        self.quit_button.configure(text=self.t("Quit"))
        if hasattr(self, "pause_button"):
            self.pause_button.configure(text=self.t("Resume collection") if self.collector.paused
                                        else self.t("Pause collection"))
        if hasattr(self, "autostart"):
            self.autostart.configure(text=self.t("Start Gaze when I sign in to Windows"))
        if hasattr(self, "update_button"):
            self.update_button.configure(text=self.t("Check for updates"))

    def _start_worker(self, target):
        """Track background UI/API jobs so quit never closes SQLite under them."""
        def run():
            try:
                target()
            finally:
                with self._workers_lock:
                    self._workers.discard(threading.current_thread())
        worker = threading.Thread(target=run, daemon=True)
        with self._workers_lock:
            self._workers.add(worker)
        worker.start()
        return worker
        self.consent.configure(text=self.t("Allow Gaze to record the foreground app"))
        self.privacy.configure(text=self.t("This app reads the foreground process name only."))

    def _save(self):
        self.config["api_url"] = self.url_var.get().strip().rstrip("/")
        self.config["consent"] = bool(self.consent_var.get())
        self.config["language"] = self.language.get()
        self.config["autostart"] = bool(self.autostart_var.get()) if hasattr(self, "autostart_var") else bool(self.config.get("autostart", True))
        self.config_path.write_text(json.dumps(self.config, indent=2), encoding="utf-8")

    def toggle_consent(self):
        self.collector.set_allowed(bool(self.consent_var.get()))
        self._save()

    def toggle_pause(self):
        paused = not bool(self.collector.paused)
        self.collector.set_paused(paused)
        self.paused_var.set(paused)
        self.pause_button.configure(text=self.t("Resume collection") if paused else self.t("Pause collection"))
        self._save()

    def toggle_autostart(self):
        enabled = bool(self.autostart_var.get())
        try:
            self._startup.set_enabled(enabled)
            self.config["autostart"] = enabled
            self._save()
        except OSError as exc:
            self.autostart_var.set(not enabled)
            messagebox.showerror("Gaze", str(exc))

    def show(self):
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.focus_force()

    def tray_status(self):
        if not self.api.token:
            login = self.t("Not signed in")
        else:
            login = self.t("Signed in")
        pending = sum(row["state"] == "pending" for row in self.store.all())
        lost = int(getattr(self.store, "dropped_count", 0))
        state = self.t(self.collector.status)
        if not self.consent_var.get():
            state = self.t("Allow Gaze to record the foreground app")
        elif self.collector.paused:
            state = self.t("Collection paused")
        return f"{login}; {state}; queue {pending}; lost {lost}"

    def _sync_tray(self):
        if self.tray:
            self.tray.language = self.language.get()
            self.tray.set_status(self.tray_status())

    def tray_toggle_pause(self):
        self.toggle_pause()
        self._sync_tray()

    def login_error(self, exc: Exception) -> str:
        if isinstance(exc, ApiError):
            if exc.code == "invalid_password":
                status = "Incorrect password"
            elif exc.code == "api_version_unsupported":
                status = "Incompatible Gaze server API"
            elif exc.code == "api_version_missing":
                status = "Gaze server did not report its API version"
            elif exc.status == 404:
                status = "This address does not point to a Gaze API"
            elif exc.status >= 500:
                status = "Server error"
            else:
                status = "Connection error"
            return self.t(status)
        if isinstance(exc, ValueError):
            if "Queued activity belongs to a different Gaze server" in str(exc):
                return self.t("Queued activity belongs to another Gaze server. Sign out there first.")
            return str(exc)
        return self.t("Connection error")

    def check_updates(self):
        if self._worker and self._worker.is_alive():
            return
        from .updater import check_for_update, download_update, launch_update
        try:
            update_server = GazeApi(self.url_var.get().strip()).base_url
        except ValueError as exc:
            messagebox.showerror("Gaze", str(exc))
            return
        language = self.language.get()
        self.update_button.configure(state="disabled")

        def finish_button():
            self.update_button.configure(state="normal")

        def work():
            check = check_for_update(VERSION, update_server, LOCAL_DATA_FORMAT)
            if check.error:
                self.root.after(0, lambda error=check.error: (finish_button(), messagebox.showerror(
                    "Gaze", f"{self.TEXT.get(language, self.TEXT['en']).get('Update check failed')}: {error}")))
                return
            if not check.available:
                self.root.after(0, lambda: (finish_button(), messagebox.showinfo("Gaze", self.t("Gaze is up to date."))))
                return

            def offer_install():
                answer = messagebox.askyesno("Gaze", self.t("Version {} is available. Install it?").format(check.version))
                if not answer:
                    finish_button()
                    return
                self.status.configure(text=self.t("Downloading update…"))
                def install():
                    try:
                        package = download_update(check)
                        launch_update(package, check.sha256)
                    except Exception as exc:
                        self.root.after(0, lambda error=str(exc): (finish_button(), messagebox.showerror("Gaze", error)))
                        return
                    self.root.after(0, self.quit_app)
                self._start_worker(install)

            self.root.after(0, offer_install)

        self._worker = self._start_worker(work)

    def login(self):
        if self._worker and self._worker.is_alive():
            return
        password = self.password.get()
        self.password.delete(0, tk.END)
        if not password:
            messagebox.showinfo("Gaze", self.t("Enter your Gaze password."))
            return
        if self.api.token:
            messagebox.showinfo("Gaze", self.t("Sign out before changing the Gaze server address."))
            return
        if getattr(self.collector, "sender_active", False) or getattr(self.collector, "_flush_in_flight", False):
            messagebox.showinfo("Gaze", self.t("Wait for the previous server request to finish before signing in."))
            return
        try:
            self.api = GazeApi(self.url_var.get().strip())
        except ValueError as exc:
            messagebox.showerror("Gaze", str(exc))
            return
        self.collector.api = self.api
        self._save()
        self.login_button.configure(state="disabled")
        self.status.configure(text="Connecting…")

        def work():
            try:
                self.collector.login(password)
                self.vault.save(self.api.token)
            except Exception as exc:
                self.collector.status = self.login_error(exc)
            finally:
                self.root.after(0, lambda: self.login_button.configure(state="normal"))

        self._worker = self._start_worker(work)

    def logout(self):
        if not self.api.token:
            self.collector.status = "Signed out locally"
            return
        self.collector.status = "Signing out…"
        def work():
            self.collector.logout()
            self.vault.save(None)
        self._start_worker(work)

    def _refresh(self):
        if self._closing:
            return
        if self.api.token is None:
            self.vault.save(None)
        self.status.configure(text=self.t(self.collector.status))
        self.url_entry.configure(state="disabled" if self.api.token else "normal")
        items = self.store.all()
        pending = sum(item["state"] == "pending" for item in items)
        rejected = len(items) - pending
        lost = int(getattr(self.store, "dropped_count", 0))
        self.queue.configure(text=self.t("Queue: {} pending, {} rejected, {} lost").format(pending, rejected, lost))
        self.pause_button.configure(text=self.t("Resume collection") if self.collector.paused
                                    else self.t("Pause collection"))
        self._sync_tray()
        self.root.after(500, self._refresh)

    def run(self):
        if sys.platform == "win32":
            self.tray = NativeTray(self.root, {
                "open": self.show, "toggle_pause": self.tray_toggle_pause, "paused": lambda: self.collector.paused,
                "logout": self.logout, "quit": self.quit_app, "status": self.tray_status,
            }, self.language.get())
        def loop():
            while not self._closing:
                self.collector.tick()
                time.sleep(1)
        self._agent_thread = threading.Thread(target=loop, daemon=True)
        self._agent_thread.start()
        if self._background and self.config.get("consent") and self.api.token:
            self.root.withdraw()
        if self._update_health_file:
            self.root.update_idletasks()
            self.root.update()
            Path(self._update_health_file).write_text("ready", encoding="utf-8")
        self.root.mainloop()

    def close(self):
        # Explain the tray behavior once, then hide the window without ending collection.
        if not self.config.get("hide_tip_shown"):
            messagebox.showinfo("Gaze", self.t("Gaze is still running in the notification area. Use its icon to reopen or quit."))
            self.config["hide_tip_shown"] = True
            self._save()
        self.root.withdraw()

    def quit_app(self):
        # Stop local collection without changing the server session or discarding queued data.
        self._closing = True
        self.root.after(100, self._finish_quit)

    def _finish_quit(self):
        if self._agent_thread and self._agent_thread.is_alive():
            self.root.after(100, self._finish_quit)
            return
        if getattr(self.collector, "sender_active", False) or getattr(self.collector, "_flush_in_flight", False):
            self.root.after(100, self._finish_quit)
            return
        with self._workers_lock:
            workers = tuple(self._workers)
        if any(worker.is_alive() for worker in workers):
            self.root.after(100, self._finish_quit)
            return
        self.collector._finish("collector_stopped")
        self.collector.running = False
        if self.tray:
            self.tray.close()
        self.store.close()
        self._restore_power_listener()
        self.root.destroy()
        if self._instance:
            self._instance.close()


def main(background=False, update_health_file=None):
    instance = SingleInstance()
    if not instance.acquire():
        return
    app = GazeWindow()
    app._instance = instance
    app._background = background
    app._update_health_file = update_health_file
    app.run()
