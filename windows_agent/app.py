"""Tkinter setup and status window for the Windows collector."""
from __future__ import annotations

import json
import locale
import os
import sqlite3
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

from .agent import Collector
from .theme import ACCENT, apply_theme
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
               "Pause collection": "Pause", "Resume collection": "Resume",
               "Collection paused": "Paused",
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
               "Queue: {} pending, {} lost": "Queue: {} pending, {} lost",
               "This app reads the foreground process name only.": "This app reads the foreground process name only.",
               "Разрешите сбор активности": "Permission required", "Ожидается подключение к системе": "Waiting for Gaze connection",
               "Сбор активен": "Active", "Устройство заблокировано": "Device is locked",
               "Сбор остановлен": "Collection stopped",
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
               "Collector name": "Имя сборщика",
               "Enter a name of up to 80 characters.": "Введите имя длиной до 80 символов.",
               "This collector name is already in use.": "Это имя сборщика уже используется.",
               "Could not rename the collector.": "Не удалось переименовать сборщик.",
               "Sign in": "Войти", "Sign out": "Выйти", "Quit": "Завершить работу",
               "Pause collection": "Приостановить", "Resume collection": "Возобновить",
               "Collection paused": "На паузе",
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
               "Queue: {} pending, {} lost": "В очереди: {} ожидают, {} потеряны",
               "This app reads the foreground process name only.": "Приложение читает только имя активного процесса.",
               "Разрешите сбор активности": "Нужно разрешение", "Ожидается подключение к системе": "Ожидается подключение к системе",
               "Сбор активен": "Сбор активен", "Устройство заблокировано": "Устройство заблокировано",
               "Устройство спит": "Устройство спит",
               "Ожидается активное приложение": "Ожидается активное приложение", "Incorrect password": "Неверный пароль",
               "Connection error": "Ошибка подключения", "Connecting…": "Подключение…", "Signing out…": "Выполняется выход…",
               "Signed out locally": "Выход выполнен на устройстве", "Enter your Gaze password.": "Введите пароль Gaze.",
               "Incompatible Gaze server API": "Версия API сервера Gaze несовместима",
               "Gaze server did not report its API version": "Сервер Gaze не сообщил версию API",
               "This address does not point to a Gaze API": "По этому адресу нет API Gaze",
               "Server error": "Ошибка сервера Gaze",
               "Invalid Gaze server address": "Проверьте адрес сервера. Пример: gaze.example.org",
               "Invalid Gaze server path": "Проверьте путь к серверу. Пример: example.org/gaze",
               "Enter a complete HTTPS Gaze server address": "Укажите адрес сервера, например https://gaze.example.org",
               "HTTP is allowed only for localhost or 127.0.0.1": "HTTP разрешён только для localhost и 127.0.0.1",
               "Credentials must not be included in the server address": "Укажите адрес без логина и пароля",
               "Sign out before changing the Gaze server address.": "Выйдите из аккаунта, прежде чем менять адрес сервера Gaze.",
               "Wait for the previous server request to finish before signing in.":
                   "Дождитесь завершения предыдущего запроса к серверу перед входом.",
               "Queued activity belongs to another Gaze server. Sign out there first.":
                   "В очереди есть данные для другого сервера Gaze. Сначала выйдите из аккаунта."}}

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Gaze Windows agent")
        self.root.withdraw()
        self.root.minsize(460, 360)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.config_path = data_dir() / "settings.json"
        try:
            self.config = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.config = {}
        self.api = GazeApi(self.config.get("api_url", "https://localhost"))
        self.store = QueueStore(data_dir() / "queue.sqlite3")
        self._last_dropped_count = int(getattr(self.store, "dropped_count", 0))
        self.vault = TokenVault(data_dir() / "session.dpapi")
        self._restore_session()
        self.collector = Collector(self.store, self.api)
        self._worker = None
        self._logging_out = False
        self._workers = set()
        self._workers_lock = threading.Lock()
        self._closing = False
        self._agent_thread = None
        self._instance = None
        self._startup = StartupRegistration()
        self._available_update = None
        self._checking_server = None
        self._installing = False
        self.tray = None
        self.language = tk.StringVar(value=self.config.get("language", default_language()))
        self._build()
        self.root.update_idletasks()
        screen_limit = max(420, self.root.winfo_screenheight() - 80)
        height = min(self.root.winfo_reqheight() + 24, screen_limit)
        width = max(490, self.root.winfo_reqwidth())
        self.root.geometry(f"{width}x{height}")
        self.root.minsize(width, height)
        self.root.maxsize(width, height)
        self.root.attributes("-alpha", 0.0)
        self.root.deiconify()
        self.root.bind("<Alt-F4>", lambda _: self.close())
        self.root.update_idletasks()
        self._install_power_listener()
        self.root.update_idletasks()
        self.collector.set_allowed(bool(self.config.get("consent", False)))
        if "autostart" not in self.config:
            self.config["autostart"] = True
            self._save()
        self._startup.set_enabled(bool(self.config.get("autostart", True)))
        if self.config.get("consent"):
            self.consent_var.set(True)
        self.root.after(500, self._refresh)

    def _build(self):
        apply_theme(self.root)
        self.pages = {}
        self.labels = []
        self.pending_login = False
        self.consent_var = tk.BooleanVar(value=bool(self.config.get("consent")))
        self.paused_var = tk.BooleanVar(value=self.collector.paused)
        self.autostart_var = tk.BooleanVar(value=self.config.get("autostart", True))
        self.url_var = tk.StringVar(value=self.api.base_url)
        icons = Path(__file__).with_name("icons")
        self.eyes = {state: tk.PhotoImage(file=str(icons / f"{state}.png"))
                     for state in ("idle", "active", "paused", "offline")}
        self.eye_state = None
        self.eye_strips = {state: tk.PhotoImage(file=str(icons / f"open-{state}.png"))
                           for state in self.eyes}
        self.eye_frame = tk.PhotoImage(width=64, height=64)
        self.eye_timer = None

        def label(parent, en, ru, **options):
            widget = ttk.Label(parent, **options)
            self.labels.append((widget, en, ru))
            return widget

        def button(parent, en, ru, command, primary=False):
            widget = ttk.Button(parent, command=command, width=0,
                                style="Primary.TButton" if primary else "TButton")
            self.labels.append((widget, en, ru))
            return widget

        header = ttk.Frame(self.root, padding=(16, 0, 10, 0))
        header.pack(fill="x")
        brand = self.brand = ttk.Label(header, image=self.eyes["idle"], text="GAZE", compound="left", style="Brand.TLabel")
        brand.pack(side="left")
        for widget in (header, brand):
            widget.bind("<ButtonPress-1>", self._begin_drag)
            if sys.platform != "win32":
                widget.bind("<B1-Motion>", self._drag)
        for text, action in (("×", self.close), ("−", self.root.iconify)):
            ttk.Button(header, text=text, width=2, command=action).pack(side="right", padx=2)
        self.nav_icons = {key: tk.PhotoImage(file=str(icons / f"{key}.png")) for key in ("settings", "back")}
        self.navigation = ttk.Button(header, command=self._navigate)
        self.navigation.pack(side="right", padx=4)
        self.update_badge = button(header, "Update available", "Есть обновление", self.show_update, True)
        tk.Frame(self.root, height=2, background=ACCENT).pack(fill="x")
        body = ttk.Frame(self.root, padding=(24, 16, 24, 20))
        body.pack(fill="both", expand=True)
        for key, en, ru in (("login", "Waiting for Gaze connection", "Ожидается подключение к системе"),
                            ("consent", "Can I remember your activity?", "Разрешишь мне запоминать твою активность?"),
                            ("home", "Activity", "Активность"),
                            ("settings", "Settings", "Настройки")):
            page = ttk.Frame(body)
            page.grid(row=0, column=0, sticky="nsew")
            self.pages[key] = page
            if key != "home":
                label(page, en, ru, wraplength=415, font=("Segoe UI", 15, "bold")).pack(anchor="w", pady=(0, 12))
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        login = self.pages["login"]
        label(login, "Server address", "Адрес сервера").pack(anchor="w")
        self.url_entry = ttk.Entry(login, textvariable=self.url_var)
        self.url_entry.pack(fill="x", pady=(4, 12))
        label(login, "Password", "Пароль").pack(anchor="w")
        row = ttk.Frame(login)
        row.pack(fill="x", pady=4)
        self.password = ttk.Entry(row, show="•")
        self.password.pack(side="left", fill="x", expand=True)
        self.password.bind("<Return>", lambda _: self.login())
        self.reveal = ttk.Button(row, width=9, command=self._reveal)
        self.reveal.pack(side="right", padx=(6, 0))
        self.feedback = ttk.Label(login, wraplength=420, foreground="#ff8194")
        self.feedback.pack(anchor="w", pady=8)
        self.login_button = button(login, "Connect", "Подключиться", self.login, True)
        self.login_button.pack(side="bottom", fill="x")

        consent = self.pages["consent"]
        label(consent, "Gaze records foreground app names and usage times. After sign-in, it sends these and interval identifiers to your server. It does not record window titles, file paths, keystrokes or screenshots.",
              "Gaze записывает имена активных приложений и время использования. После входа он отправляет их и идентификаторы интервалов на твой сервер. Заголовки окон, пути к файлам, нажатия клавиш и снимки экрана не записываются.",
              wraplength=400, justify="left").pack(anchor="w", pady=14)
        label(consent, "You can revoke permission in Settings.",
              "Ты можешь отозвать разрешение в настройках.", style="Muted.TLabel").pack(anchor="w")
        actions = ttk.Frame(consent)
        actions.pack(side="bottom", fill="x", pady=(14, 0))
        button(actions, "Are you crazy?", "С ума сошел?", self._deny).pack(side="left")
        button(actions, "Allow", "Разрешить", self._allow, True).pack(side="right")

        home = self.pages["home"]
        panel = ttk.Frame(home, style="Panel.TFrame", padding=(14, 26))
        panel.pack(fill="both", expand=True, pady=(0, 10))
        self.server = ttk.Label(panel, background="#242532", font=("Segoe UI", 19, "bold"),
                                wraplength=396, justify="center")
        self.server.pack(expand=True)
        self.status = ttk.Label(panel, style="Queue.TLabel", wraplength=385)
        self.status.pack(pady=(6, 0))
        self.queue_label = ttk.Label(panel, style="Queue.TLabel", wraplength=385)
        self.queue_label.pack(pady=(6, 0))
        button(home, "Open in browser ↗", "Открыть в браузере ↗",
               self._open_web).pack(side="bottom", fill="x")
        self.pause_button = ttk.Button(home, command=self.toggle_pause, style="Primary.TButton")
        self.pause_button.pack(side="bottom", fill="x", pady=10)

        settings = self.pages["settings"]
        def setting(en, ru):
            line = ttk.Frame(settings, style="Panel.TFrame", padding=(12, 6))
            line.pack(fill="x", pady=1)
            label(line, en, ru, background="#242532").pack(side="left")
            return line

        language = setting("Language", "Язык")
        self.languages = {}
        for code, text in (("en", "EN"), ("ru", "RU")):
            choice = ttk.Button(language, text=text, width=3,
                                command=lambda value=code: self._switch_language(value))
            choice.pack(side="right", padx=1)
            self.languages[code] = choice

        def toggle(line, variable, command):
            control = tk.Canvas(line, width=46, height=28, background="#242532",
                                highlightthickness=1, highlightbackground="#242532",
                                highlightcolor="#ff8194", takefocus=True, cursor="hand2")
            control.pack(side="right")

            def paint(*_):
                enabled = variable.get()
                control.delete("all")
                control.create_line(12, 14, 34, 14, width=20, capstyle="round",
                                    fill=ACCENT if enabled else "#515363")
                x = 34 if enabled else 12
                control.create_oval(x-7, 7, x+7, 21, fill="#ffffff", outline="")

            def change(_):
                variable.set(not variable.get())
                command()

            variable.trace_add("write", paint)
            control.bind("<Button-1>", change)
            control.bind("<space>", change)
            paint()

        if self._startup.available():
            toggle(setting("Start with Windows", "Автозапуск"), self.autostart_var, self.toggle_autostart)
        self.permission = tk.BooleanVar()
        toggle(setting("Activity tracking", "Запись активности"), self.permission, self._permission_changed)
        name_row = setting("Collector name", "Имя сборщика")
        button(name_row, "Rename", "Переименовать", self.rename_collector).pack(side="right")
        version = setting(f"Version {VERSION}", f"Версия {VERSION}")
        self.update_button = button(version, "Check for updates", "Проверить обновления", self.check_updates)
        self.update_button.pack(side="right")
        row = ttk.Frame(settings)
        row.pack(side="bottom", fill="x", pady=(16, 0))
        self.logout_button = button(row, "Sign out", "Выйти из аккаунта", self.logout)
        self.logout_button.pack(side="left")
        self.quit_button = button(row, "Quit", "Завершить работу", self.quit_app)
        self.quit_button.pack(side="right")
        self._rebuild_labels()
        self.root.update_idletasks()
        body.configure(width=body.winfo_reqwidth(), height=max(330, body.winfo_reqheight()+30))
        body.grid_propagate(False)
        self._page(self._main_page())
        self._sync_tray()

    def _main_page(self):
        if not self.consent_var.get():
            return "consent"
        return "home" if self.api.token else "login"

    def _begin_drag(self, event):
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            # Move the outer HWND as a unit. Tk geometry still assumes a caption.
            user32 = ctypes.windll.user32
            post = user32.PostMessageW
            post.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            point = (event.x_root & 0xFFFF) | ((event.y_root & 0xFFFF) << 16)
            user32.ReleaseCapture()
            post(top_level_hwnd(self.root.winfo_id()), 0x00A1, 2, point)  # WM_NCLBUTTONDOWN, HTCAPTION
            return "break"
        self._offset = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _drag(self, event):
        x, y = self._offset
        self.root.geometry(f"+{event.x_root-x}+{event.y_root-y}")

    def _page(self, name):
        self.page = name
        for key, frame in self.pages.items():
            if key == name:
                frame.grid()
            else:
                frame.grid_remove()
        self.server.configure(text=self.api.base_url.split("://", 1)[-1])
        self.permission.set(self.consent_var.get())
        self.navigation.configure(image=self.nav_icons["back" if name == "settings" else "settings"])
        self.signed_in = bool(self.api.token)
        self.logout_button.configure(state="normal" if self.signed_in else "disabled")
        if name == "login":
            self.password.configure(show="•")
            self._rebuild_labels()
            self.password.focus_set()
        else:
            self.root.focus_set()

    def _navigate(self):
        self._page(self._main_page() if self.page == "settings" else "settings")

    def _switch_language(self, code):
        self.language.set(code)
        self._save()
        self._rebuild_labels()

    def _reveal(self):
        self.password.configure(show="" if self.password.cget("show") else "•")
        self._rebuild_labels()

    def _rebuild_labels(self):
        ru = self.language.get() == "ru"
        self.root.title(self.t("Gaze Windows agent"))
        for code, choice in self.languages.items():
            choice.configure(style="Primary.TButton" if code == self.language.get() else "TButton")
        for widget, english, russian in self.labels:
            widget.configure(text=russian if ru else english)
        visible = not self.password.cget("show")
        self.reveal.configure(text=("Скрыть" if ru else "Hide") if visible else ("Показать" if ru else "Show"))
        self.pause_button.configure(text=self.t("Resume collection" if self.collector.paused else "Pause collection"))

    def _allow(self):
        self.consent_var.set(True)
        self.toggle_consent()
        self._page(self._main_page())

    def _deny(self):
        self.consent_var.set(False)
        self.toggle_consent()
        self.root.withdraw()

    def _permission_changed(self):
        if self.permission.get():
            self.permission.set(False)
            self._page("consent")
        else:
            self.consent_var.set(False)
            self.toggle_consent()

    def _open_web(self):
        import webbrowser
        webbrowser.open(self.api.base_url)

    def _login_finished(self, error):
        self.pending_login = False
        self.login_button.configure(state="normal")
        self.url_entry.configure(state="normal")
        self.feedback.configure(text=error)
        if self.api.token and not error:
            self._page(self._main_page())
            if getattr(self.api, "collector_name_prompt", False):
                self.rename_collector()

    def rename_collector(self):
        if not self.api.token:
            return
        name = self.api.collector_name
        while True:
            value = simpledialog.askstring("Gaze", self.t("Collector name"), initialvalue=name or "", parent=self.root)
            if value is None:
                return
            name = value.strip()
            if not name or len(name) > 80:
                messagebox.showerror("Gaze", self.t("Enter a name of up to 80 characters."))
                continue
            try:
                self.api.rename_collector(self.store.collector_id, name)
                return
            except ApiError as exc:
                if exc.code == "collector_name_conflict":
                    messagebox.showerror("Gaze", self.t("This collector name is already in use."))
                    continue
                messagebox.showerror("Gaze", self.t("Could not rename the collector."))
                return
            except OSError:
                messagebox.showerror("Gaze", self.t("Could not rename the collector."))
                return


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
        # Keep the native top-level handle for the tray, Alt+Tab and minimize.
        style = get_long(hwnd, -16)
        set_long(hwnd, -16, style & ~0x00C50000)  # caption, sizing frame, maximize
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        width, height = self.root.minsize()
        # Tell Windows about the style change, then reapply Tk's client-area
        # geometry. Tk may have cached the old caption/frame extents when the
        # first geometry request was made; if left stale, the first move can
        # snap the window to a different size.
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x37)  # NOMOVE|NOSIZE|NOZORDER|NOACTIVATE|FRAMECHANGED
        self.root.geometry(f"{width}x{height}")
        self.root.update_idletasks()

        class MINMAXINFO(ctypes.Structure):
            _fields_ = [("ptReserved", wintypes.POINT), ("ptMaxSize", wintypes.POINT),
                        ("ptMaxPosition", wintypes.POINT), ("ptMinTrackSize", wintypes.POINT),
                        ("ptMaxTrackSize", wintypes.POINT)]

        self._old_wndproc = get_long(hwnd, -4)  # GWLP_WNDPROC
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                           wintypes.WPARAM, wintypes.LPARAM)
        call_proc = user32.CallWindowProcW
        call_proc.argtypes = [ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        call_proc.restype = ctypes.c_ssize_t
        user32.RedrawWindow.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.HANDLE, wintypes.UINT]

        def wndproc(window, message, wparam, lparam):
            if message == 0x0024:  # WM_GETMINMAXINFO
                # Keep the native tracking bounds equal to the fixed client
                # geometry, even when Windows recalculates bounds during a
                # caption drag or restore from the notification area.
                result = call_proc(self._old_wndproc, window, message, wparam, lparam)
                info = ctypes.cast(lparam, ctypes.POINTER(MINMAXINFO)).contents
                info.ptMinTrackSize.x = width
                info.ptMinTrackSize.y = height
                info.ptMaxTrackSize.x = width
                info.ptMaxTrackSize.y = height
                return 0
            elif message == 0x0232:  # WM_EXITSIZEMOVE
                user32.RedrawWindow(window, None, None, 0x0085)  # invalidate, erase, all children
            elif message == 0x0218:  # WM_POWERBROADCAST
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
        # Set the final outer HWND size only after the subclass can enforce it.
        user32.SetWindowPos(hwnd, None, 0, 0, width, height, 0x36)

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

    def _save(self):
        self.config["api_url"] = self.api.base_url if hasattr(self, "api") else self.url_var.get().strip().rstrip("/")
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
        if not self.root.winfo_ismapped():
            self._closed_eye()
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.focus_force()

    def tray_status(self):
        ru = self.language.get() == "ru"
        if not self.consent_var.get():
            return "Нужно разрешение" if ru else "Permission required"
        if not self.api.token:
            return self.t("Ожидается подключение к системе")
        if self.collector.paused:
            return self.t("Collection paused")
        return self.t(self.collector.status)

    def queue_status(self):
        return self.t("Queue: {} pending, {} lost").format(
            self.store.pending_count, self.store.dropped_count)

    def tray_summary(self):
        if not self.api.token:
            return self.tray_status()
        network = ""
        if getattr(self.api, "connected", None) is False:
            network = "Нет связи · " if self.language.get() == "ru" else "Offline · "
        return f"{self.tray_status()} · {network}{self.queue_status()}"

    def window_status(self):
        ru = self.language.get() == "ru"
        login = ("Вход выполнен" if ru else "Signed in") if self.api.token else ("Вход не выполнен" if ru else "Not signed in")
        consent = ("Разрешение получено" if ru else "Permission granted") if self.consent_var.get() else ("Нужно разрешение" if ru else "Permission required")
        connection = ("Нет связи" if ru else "Offline") if self.api.connected is False else ("Есть связь" if ru else "Online") if self.api.connected is True else ("Связь не проверена" if ru else "Connection unknown")
        collection = (self.t("Collection paused") if self.collector.paused else
                      self.t("Сбор активен") if self.collector.running else
                      self.t("Сбор остановлен"))
        return f"{collection} · {login} · {consent} · {connection}"

    def _animate_eye(self, event=None):
        if event is not None and event.widget is not self.root:
            return
        self._stop_eye()
        self._closed_eye()
        self.eye_timer = self.root.after(400, self._open_eye)

    def _closed_eye(self):
        strip = self.eye_strips[self.eye_state or "idle"]
        self.root.tk.call(str(self.eye_frame), "copy", str(strip), "-from", 0, 0, 64, 64,
                          "-to", 0, 0, "-compositingrule", "set")
        self.brand.configure(image=self.eye_frame)

    def _open_eye(self):
        self.eye_started = time.monotonic()
        self._draw_eye()

    def _stop_eye(self, event=None):
        if event is not None and event.widget is not self.root:
            return
        if self.eye_timer is not None:
            self.root.after_cancel(self.eye_timer)
            self.eye_timer = None

    def _draw_eye(self):
        fraction = (time.monotonic() - self.eye_started) / 0.780
        if fraction >= 1 or self._closing:
            self.eye_timer = None
            self.brand.configure(image=self.eyes[self.eye_state])
            return
        strip = self.eye_strips[self.eye_state]
        y = int(fraction * (strip.height() // 64)) * 64
        self.root.tk.call(str(self.eye_frame), "copy", str(strip), "-from", 0, y, 64, y + 64,
                          "-to", 0, 0, "-compositingrule", "set")
        self.brand.configure(image=self.eye_frame)
        self.eye_timer = self.root.after(16, self._draw_eye)

    def _sync_tray(self):
        state = "active"
        if not self.api.token or not self.consent_var.get():
            state = "idle"
        elif self.collector.paused:
            state = "paused"
        elif self.api.connected is False:
            state = "offline"
        if state != self.eye_state:
            self.eye_state = state
            if self.eye_timer is None:
                self.brand.configure(image=self.eyes[state])
            self.root.iconphoto(True, self.eyes[state])
        if self.tray:
            self.tray.language = self.language.get()
            self.tray.set_status(self.tray_summary(), state)
            if not self.api.token:
                return
            dropped = self.store.dropped_count
            if dropped > self._last_dropped_count:
                self.tray.warn_loss(dropped - self._last_dropped_count)
            self._last_dropped_count = dropped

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
            return self.t(str(exc))
        return self.t("Connection error")

    def _schedule_updates(self):
        if not self._closing:
            self.root.after(86_400_000, self._schedule_updates)
            self.check_updates(background=True)

    def check_updates(self, background=False):
        from .updater import UpdateCheck, check_for_update
        server = self.api.base_url
        if self._checking_server == server or self._installing:
            return
        self._checking_server = server
        request = self._update_request = object()
        self.update_button.configure(state="disabled")

        def finish(check):
            if request is self._update_request:
                self._update_ready(check, server, background)

        def work():
            try:
                check = check_for_update(VERSION, server, LOCAL_DATA_FORMAT)
            except Exception as exc:
                check = UpdateCheck(False, error=str(exc) or type(exc).__name__)
            if not self._closing:
                self.root.after(0, lambda: finish(check))

        # A GitHub timeout must never block login, collection or shutdown.
        threading.Thread(target=work, daemon=True, name="GazeUpdateCheck").start()

    def _update_ready(self, check, server, background):
        if self._closing or server != self.api.base_url:
            return
        self._checking_server = None
        self.update_button.configure(state="normal")
        if check.error:
            if not background:
                messagebox.showerror("Gaze", f"{self.t('Update check failed')}: {check.error}")
            return
        self._available_update = check if check.available else None
        if check.available:
            self.update_badge.pack(side="right", padx=4)
            if not background:
                self.show_update()
        else:
            self.update_badge.pack_forget()
            if not background:
                messagebox.showinfo("Gaze", self.t("Gaze is up to date."))

    def show_update(self):
        import webbrowser
        check = self._available_update
        if not check or self._installing:
            return
        self.show()
        ru = self.language.get() == "ru"
        dialog = tk.Toplevel(self.root)
        dialog.title("Обновление Gaze" if ru else "Gaze update")
        dialog.transient(self.root)
        dialog.grab_set()
        versions = (f"Установлена {VERSION} · Доступна {check.version}" if ru else
                    f"Installed {VERSION} · Available {check.version}")
        ttk.Label(dialog, text=versions).pack(padx=16, pady=12)
        from tkinter.scrolledtext import ScrolledText
        notes = ScrolledText(dialog, wrap="word", width=56, height=10)
        notes.insert("1.0", check.notes or ("Нет описания" if ru else "No release notes"))
        notes.configure(state="disabled")
        notes.pack(fill="both", expand=True, padx=16)
        ttk.Button(dialog, text="Открыть выпуск на GitHub" if ru else "View release on GitHub",
                   command=lambda: webbrowser.open(check.release_url)).pack(pady=8)

        def install():
            dialog.destroy()
            if self._available_update is check and not self._installing:
                self._install_update(check)

        ttk.Button(dialog, text="Закрыть" if ru else "Close", command=dialog.destroy).pack(
            side="left", padx=16, pady=12)
        ttk.Button(dialog, text="Установить" if ru else "Install", command=install).pack(
            side="right", padx=16, pady=12)

    def _install_update(self, check):
        from .updater import download_update, launch_update
        self._installing = True
        self.update_button.configure(state="disabled")

        def failed(error):
            self._installing = False
            self.update_button.configure(state="normal")
            messagebox.showerror("Gaze", error)

        def install():
            try:
                package = download_update(check)
                launch_update(package, check.sha256)
            except Exception as exc:
                self.root.after(0, lambda error=str(exc): failed(error))
                return
            self.root.after(0, self.quit_app)

        self._worker = self._start_worker(install)

    def login(self):
        if self.pending_login or self._logging_out or (self._worker and self._worker.is_alive()):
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
            if not self.consent_var.get():
                self._page("consent")
                return
            self.api = GazeApi(self.url_var.get().strip())
        except ValueError as exc:
            messagebox.showerror("Gaze", self.login_error(exc))
            return
        changed_server = self.collector.api.base_url != self.api.base_url
        self.collector.api = self.api
        if changed_server:
            self._available_update = None
            self.update_badge.pack_forget()
            self.check_updates(background=True)
        self.url_var.set(self.api.base_url)
        self._save()
        self.pending_login = True
        self.url_entry.configure(state="disabled")
        self.login_button.configure(state="disabled")
        self.feedback.configure(text="Подключение…" if self.language.get() == "ru" else "Connecting…")

        def work():
            error = ""
            try:
                self.collector.login(password)
                self.vault.save(self.api.token)
            except Exception as exc:
                self.api.token = None
                error = self.login_error(exc)
                self.collector.status = error
            finally:
                self.root.after(0, lambda: self._login_finished(error))

        self._worker = self._start_worker(work)

    def _restore_session(self):
        # A stale vault file must not undo logout or authenticate a different server.
        self.api.token = self.vault.load() if self.store.server_url == self.api.base_url else None

    def logout(self):
        deadline = time.monotonic() + 2.7
        if self._logging_out:
            return
        if not self.api.token:
            self.collector.status = "Signed out locally"
            return
        self._logging_out = True
        # Stop collection and delivery before removing the persisted token.
        self.collector.begin_logout(deadline=deadline)
        self._vault_error = None
        try:
            self.vault.save(None)
        except OSError as exc:
            self._vault_error = str(exc)

        def work():
            try:
                self.collector.logout()
            finally:
                self.root.after(0, self._logout_finished)
        self._start_worker(work)

    def _logout_finished(self):
        self._logging_out = False
        if self._closing:
            return
        self.feedback.configure(text=self.t("Signed out locally"))
        self._page(self._main_page())
        self._sync_tray()
        if self._vault_error:
            messagebox.showerror("Gaze", self._vault_error)

    def _refresh(self):
        if self._closing:
            return
        if self.signed_in and not self.api.token and not self.pending_login and not self._logging_out:
            self.vault.save(None)
            self.feedback.configure(text=self.t(self.collector.status))
            self._page(self._main_page())
        self.status.configure(text=self.window_status())
        self.pause_button.configure(text=self.t("Resume collection") if self.collector.paused
                                    else self.t("Pause collection"))
        try:
            self.queue_label.configure(text=self.queue_status() if self.api.token else "")
            self._sync_tray()
        except sqlite3.OperationalError as exc:
            # Keep the refresh loop alive when a lock predates the logout click.
            if (getattr(exc, "sqlite_errorcode", 0) & 0xff) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
        self.root.after(500, self._refresh)

    def run(self):
        if sys.platform == "win32":
            self.tray = NativeTray(self.root, {
                "signed_in": lambda: bool(self.api.token),
                "update_available": lambda: self._available_update is not None, "update": self.show_update,
                "open": self.show, "toggle_pause": self.tray_toggle_pause, "paused": lambda: self.collector.paused,
                "logout": self.logout, "quit": self.quit_app, "status": self.tray_summary,
            }, self.language.get())
            self._sync_tray()
        self._agent_thread = threading.Thread(
            target=self.collector.run, args=(lambda: self._closing,), daemon=True)
        self._agent_thread.start()
        if self.api.token:
            self._start_worker(self.collector.refresh_capability)
        if self._background and self.config.get("consent") and self.api.token:
            self.root.withdraw()
        else:
            self._animate_eye()
        self.root.attributes("-alpha", 1.0)
        self.root.bind("<Map>", self._animate_eye, add="+")
        self.root.bind("<Unmap>", self._stop_eye, add="+")
        if self._update_health_file:
            self.root.update_idletasks()
            self.root.update()
            Path(self._update_health_file).write_text("ready", encoding="utf-8")
        self.root.after_idle(self._schedule_updates)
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
