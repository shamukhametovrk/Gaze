"""Windows desktop integration: per-user startup and a native notification icon.

The tray implementation uses Shell_NotifyIcon directly so the agent does not
need a separately installed tray package.
"""
from __future__ import annotations

import ctypes
import os
import sys
from collections import deque
import tkinter as tk
from ctypes import wintypes
from pathlib import Path


def top_level_hwnd(hwnd):
    """Return Tk's top-level HWND when winfo_id() is an internal child HWND."""
    user32 = ctypes.windll.user32
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    return user32.GetAncestor(wintypes.HWND(hwnd), 2) or wintypes.HWND(hwnd)  # GA_ROOT


class SingleInstance:
    """Own a named Windows mutex and bring an existing Gaze window forward."""
    MUTEX_NAME = "Local\\Gaze.WindowsAgent.Singleton"
    ACTIVATE_MESSAGE = 0

    def __init__(self):
        self._handle = None
        self._owned = False

    def acquire(self) -> bool:
        if sys.platform != "win32":
            self._owned = True
            return True
        kernel = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
        kernel.ReleaseMutex.restype = wintypes.BOOL
        kernel.GetLastError.restype = wintypes.DWORD
        user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        user32.RegisterWindowMessageW.restype = wintypes.UINT
        self.ACTIVATE_MESSAGE = user32.RegisterWindowMessageW("Gaze.WindowsAgent.Activate")
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostMessageW.restype = wintypes.BOOL
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateMutexW.restype = wintypes.HANDLE
        handle = kernel.CreateMutexW(None, True, self.MUTEX_NAME)
        if not handle:
            return False
        self._handle = handle
        self._owned = kernel.GetLastError() != 183  # ERROR_ALREADY_EXISTS
        if not self._owned:
            kernel.CloseHandle(handle)
            self._handle = None
            user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.PostMessageW(wintypes.HWND(0xFFFF), self.ACTIVATE_MESSAGE, 0, 0)  # HWND_BROADCAST
        return self._owned

    @staticmethod
    def show_existing() -> None:
        if sys.platform != "win32":
            return
        user32 = ctypes.windll.user32
        user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        user32.RegisterWindowMessageW.restype = wintypes.UINT
        message = user32.RegisterWindowMessageW("Gaze.WindowsAgent.Activate")
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostMessageW.restype = wintypes.BOOL
        user32.PostMessageW(wintypes.HWND(0xFFFF), message, 0, 0)

    def close(self) -> None:
        if self._handle:
            kernel = ctypes.windll.kernel32
            kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
            kernel.ReleaseMutex.restype = wintypes.BOOL
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel.CloseHandle.restype = wintypes.BOOL
            kernel.ReleaseMutex(self._handle)
            kernel.CloseHandle(self._handle)
            self._handle = None
            self._owned = False


class StartupRegistration:
    """Read and write this user's HKCU Run entry; never needs elevation."""
    VALUE_NAME = "GazeWindowsAgent"
    KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

    @staticmethod
    def available() -> bool:
        return sys.platform == "win32"

    def enabled(self) -> bool:
        if not self.available():
            return False
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY) as key:
                value, _ = winreg.QueryValueEx(key, self.VALUE_NAME)
                return bool(value)
        except FileNotFoundError:
            return False

    def set_enabled(self, enabled: bool) -> None:
        if not self.available():
            return
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, self.KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                executable = Path(sys.executable)
                # Ensure a console interpreter is not used for a login launch.
                if executable.name.lower() == "python.exe":
                    executable = executable.with_name("pythonw.exe")
                if getattr(sys, "frozen", False):
                    resolved = Path(sys.executable).resolve()
                    root = next((parent for parent in resolved.parents if (parent / "current.json").exists()),
                                resolved.parent.parent.parent)
                    launcher = root / "GazeLauncher.exe"
                    command = f'"{launcher}" --background'
                else:
                    script = Path(sys.argv[0]).resolve()
                    command = f'"{executable}" "{script}" --background'
                winreg.SetValueEx(key, self.VALUE_NAME, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, self.VALUE_NAME)
                except FileNotFoundError:
                    pass


class NativeTray:
    """A real Windows notification area icon with a native context menu."""
    WM_TRAY = 0x8001
    NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
    NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
    WM_LBUTTONDBLCLK, WM_RBUTTONUP = 0x0203, 0x0205
    ID_OPEN, ID_PAUSE, ID_LOGOUT, ID_QUIT = 101, 102, 103, 104
    TPM_RIGHTBUTTON, TPM_RETURNCMD = 2, 0x0100

    class _NotifyIconDataW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON), ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256), ("uTimeoutOrVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON),
        ]

    def __init__(self, root, callbacks, language="en"):
        self.root, self.callbacks, self.language = root, callbacks, language
        self._native_actions = deque()
        self._closed = False
        self.user32, self.shell32 = ctypes.windll.user32, ctypes.windll.shell32
        self.user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        self.user32.RegisterWindowMessageW.restype = wintypes.UINT
        self.activate_message = self.user32.RegisterWindowMessageW("Gaze.WindowsAgent.Activate")
        self.quit_message = self.user32.RegisterWindowMessageW("Gaze.WindowsAgent.Quit")
        self.taskbar_created = self.user32.RegisterWindowMessageW("TaskbarCreated")
        self.user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
        self.user32.LoadIconW.restype = wintypes.HICON
        self.shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(self._NotifyIconDataW)]
        self.shell32.Shell_NotifyIconW.restype = wintypes.BOOL
        self.user32.CreatePopupMenu.restype = wintypes.HMENU
        self.user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        self.user32.AppendMenuW.restype = wintypes.BOOL
        self.user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        self.user32.GetCursorPos.restype = wintypes.BOOL
        self.user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        self.user32.SetForegroundWindow.restype = wintypes.BOOL
        self.user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                                               ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
        self.user32.TrackPopupMenu.restype = wintypes.UINT
        self.user32.DestroyMenu.argtypes = [wintypes.HMENU]
        self.user32.DestroyMenu.restype = wintypes.BOOL
        self.hwnd = top_level_hwnd(root.winfo_id())
        self._install_wndproc()
        self.data = self._NotifyIconDataW()
        self.data.cbSize = ctypes.sizeof(self.data)
        self.data.hWnd, self.data.uID = self.hwnd, 1
        self.data.uFlags = self.NIF_MESSAGE | self.NIF_ICON | self.NIF_TIP
        self.data.uCallbackMessage = self.WM_TRAY
        icon_resource = ctypes.cast(ctypes.c_void_p(32512), wintypes.LPCWSTR)
        self.data.hIcon = self.user32.LoadIconW(None, icon_resource)  # IDI_APPLICATION
        self.set_status("Gaze agent ready")
        self._added = bool(self.shell32.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(self.data)))
        self._poll_timer = self.root.after(40, self._drain_native_actions)

    def _install_wndproc(self):
        get_long = getattr(self.user32, "GetWindowLongPtrW", self.user32.GetWindowLongW)
        set_long = getattr(self.user32, "SetWindowLongPtrW", self.user32.SetWindowLongW)
        get_long.argtypes = [wintypes.HWND, ctypes.c_int]
        get_long.restype = ctypes.c_ssize_t
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        set_long.restype = ctypes.c_ssize_t
        hwnd = top_level_hwnd(self.root.winfo_id())
        self.old_wndproc = get_long(hwnd, -4)
        self.call_proc = self.user32.CallWindowProcW
        self.call_proc.argtypes = [ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                   wintypes.WPARAM, wintypes.LPARAM]
        self.call_proc.restype = ctypes.c_ssize_t
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                           wintypes.WPARAM, wintypes.LPARAM)

        def wndproc(hwnd, message, wparam, lparam):
            if message == self.taskbar_created:
                self._native_actions.append("readd")
                return 0
            if message == self.activate_message:
                self._native_actions.append("open")
                return 0
            if message == self.quit_message:
                self._native_actions.append("quit")
                return 0
            if message == self.WM_TRAY:
                if lparam == self.WM_LBUTTONDBLCLK:
                    self._native_actions.append("open")
                elif lparam == self.WM_RBUTTONUP:
                    self._native_actions.append("menu")
                return 0
            return self.call_proc(self.old_wndproc, hwnd, message, wparam, lparam)

        self.wndproc_callback = callback_type(wndproc)
        set_long(hwnd, -4, ctypes.cast(self.wndproc_callback, ctypes.c_void_p).value)
        self.hwnd = hwnd
        self._set_long = set_long

    def _drain_native_actions(self):
        if self._closed:
            return
        while self._native_actions:
            action = self._native_actions.popleft()
            if action == "readd":
                self._readd_icon()
            elif action == "menu":
                self._show_menu()
            elif action in self.callbacks:
                self.callbacks[action]()
        self._poll_timer = self.root.after(40, self._drain_native_actions)

    def set_status(self, summary: str) -> None:
        self.data.szTip = ("Gaze — " + summary)[:127]
        if getattr(self, "data", None) and getattr(self, "_added", False):
            self.shell32.Shell_NotifyIconW(self.NIM_MODIFY, ctypes.byref(self.data))

    def _readd_icon(self):
        self._added = bool(self.shell32.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(self.data)))

    def _show_menu(self):
        lang = self.language
        labels = ({"open": "Open Gaze", "pause": "Pause collection", "resume": "Resume collection",
                   "logout": "Sign out", "quit": "Quit Gaze", "status": "Status"} if lang == "en" else
                  {"open": "Открыть Gaze", "pause": "Приостановить сбор", "resume": "Продолжить сбор",
                   "logout": "Выйти из аккаунта", "quit": "Завершить Gaze", "status": "Состояние"})
        menu = self.user32.CreatePopupMenu()
        status = self.callbacks["status"]()
        self.user32.AppendMenuW(menu, 0x2, 0, f'{labels["status"]}: {status[:80]}')  # MF_DISABLED
        self.user32.AppendMenuW(menu, 0x800, 0, "-")
        self.user32.AppendMenuW(menu, 0, self.ID_OPEN, labels["open"])
        pause_label = labels["resume"] if self.callbacks["paused"]() else labels["pause"]
        self.user32.AppendMenuW(menu, 0, self.ID_PAUSE, pause_label)
        self.user32.AppendMenuW(menu, 0, self.ID_LOGOUT, labels["logout"])
        self.user32.AppendMenuW(menu, 0x800, 0, "-")
        self.user32.AppendMenuW(menu, 0, self.ID_QUIT, labels["quit"])
        point = wintypes.POINT()
        self.user32.GetCursorPos(ctypes.byref(point))
        self.user32.SetForegroundWindow(self.hwnd)
        command = self.user32.TrackPopupMenu(menu, self.TPM_RIGHTBUTTON | self.TPM_RETURNCMD,
                                             point.x, point.y, 0, self.hwnd, None)
        self.user32.DestroyMenu(menu)
        actions = {self.ID_OPEN: "open", self.ID_PAUSE: "toggle_pause",
                   self.ID_LOGOUT: "logout", self.ID_QUIT: "quit"}
        action = actions.get(command)
        if action:
            self.callbacks[action]()

    def close(self):
        self._closed = True
        if self._poll_timer is not None:
            try:
                self.root.after_cancel(self._poll_timer)
            except tk.TclError:
                pass
            self._poll_timer = None
        if self._added:
            self.shell32.Shell_NotifyIconW(self.NIM_DELETE, ctypes.byref(self.data))
        self._set_long(self.hwnd, -4, self.old_wndproc)
        self.wndproc_callback = None

