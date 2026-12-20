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
    ID_UPDATE = 105
    ID_OPEN, ID_PAUSE, ID_LOGOUT, ID_QUIT = 101, 102, 103, 104
    ID_HEADER, ID_SEPARATOR = 105, 106
    TPM_RIGHTBUTTON, TPM_RETURNCMD = 2, 0x0100
    TPM_RIGHTALIGN, TPM_BOTTOMALIGN = 0x8, 0x20
    WM_DRAWITEM, WM_MEASUREITEM, WM_NULL = 0x002B, 0x002C, 0x0000
    ODT_MENU, ODS_SELECTED = 1, 0x0001
    MFT_OWNERDRAW, MFS_DISABLED, MFS_GRAYED = 0x0100, 0x0003, 0x0003
    MIIM_STATE, MIIM_ID, MIIM_FTYPE, MIIM_DATA = 0x1, 0x2, 0x100, 0x20
    DT_SINGLELINE, DT_VCENTER, DT_LEFT, DT_END_ELLIPSIS = 0x20, 0x4, 0, 0x8000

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

    class _MenuItemInfoW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("fMask", wintypes.UINT),
                    ("fType", wintypes.UINT), ("fState", wintypes.UINT),
                    ("wID", wintypes.UINT), ("hSubMenu", wintypes.HMENU),
                    ("hbmpChecked", wintypes.HBITMAP), ("hbmpUnchecked", wintypes.HBITMAP),
                    ("dwItemData", ctypes.c_size_t), ("dwTypeData", wintypes.LPWSTR),
                    ("cch", wintypes.UINT), ("hbmpItem", wintypes.HBITMAP)]

    class _DrawItemStruct(ctypes.Structure):
        _fields_ = [("CtlType", wintypes.UINT), ("CtlID", wintypes.UINT),
                    ("itemID", wintypes.UINT), ("itemAction", wintypes.UINT),
                    ("itemState", wintypes.UINT), ("hwndItem", wintypes.HWND),
                    ("hDC", wintypes.HDC), ("rcItem", wintypes.RECT),
                    ("itemData", ctypes.c_size_t)]

    class _MeasureItemStruct(ctypes.Structure):
        _fields_ = [("CtlType", wintypes.UINT), ("CtlID", wintypes.UINT),
                    ("itemID", wintypes.UINT), ("itemWidth", wintypes.UINT),
                    ("itemHeight", wintypes.UINT), ("itemData", ctypes.c_size_t)]

    def __init__(self, root, callbacks, language="en"):
        self.root, self.callbacks, self.language = root, callbacks, language
        self._native_actions = deque()
        self._closed = False
        self._state = "idle"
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
        self.user32.InsertMenuItemW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.BOOL,
                                                ctypes.POINTER(self._MenuItemInfoW)]
        self.user32.InsertMenuItemW.restype = wintypes.BOOL
        self.user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        self.user32.GetCursorPos.restype = wintypes.BOOL
        self.user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        self.user32.SetForegroundWindow.restype = wintypes.BOOL
        self.user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                                               ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
        self.user32.TrackPopupMenu.restype = wintypes.UINT
        self.user32.DestroyMenu.argtypes = [wintypes.HMENU]
        self.user32.DestroyMenu.restype = wintypes.BOOL
        self.user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.user32.PostMessageW.restype = wintypes.BOOL
        self.user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        self.user32.GetSystemMetrics.restype = ctypes.c_int
        self.user32.DrawIconEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HICON,
                                           ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.HBRUSH, wintypes.UINT]
        self.gdi32 = ctypes.windll.gdi32
        self.gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
        self.gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
        self.user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
        self.user32.FillRect.restype = ctypes.c_int
        self.gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        self.gdi32.DeleteObject.restype = wintypes.BOOL

        self.gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
        self.gdi32.SetTextColor.restype = wintypes.COLORREF
        self.gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
        self.gdi32.SetBkMode.restype = ctypes.c_int
        self.user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int,
                                          ctypes.POINTER(wintypes.RECT), wintypes.UINT]
        self.user32.DrawTextW.restype = ctypes.c_int
        self.hwnd = top_level_hwnd(root.winfo_id())
        self._install_wndproc()
        self.data = self._NotifyIconDataW()
        self.data.cbSize = ctypes.sizeof(self.data)
        self.data.hWnd, self.data.uID = self.hwnd, 1
        self.data.uFlags = self.NIF_MESSAGE | self.NIF_ICON | self.NIF_TIP
        self.data.uCallbackMessage = self.WM_TRAY
        icon_resource = ctypes.cast(ctypes.c_void_p(32512), wintypes.LPCWSTR)
        self.data.hIcon = self.user32.LoadIconW(None, icon_resource)  # IDI_APPLICATION
        self.user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                          ctypes.c_int, ctypes.c_int, wintypes.UINT]
        self.user32.LoadImageW.restype = wintypes.HICON
        self.user32.DestroyIcon.argtypes = [wintypes.HICON]
        size = self.user32.GetSystemMetrics(49)  # SM_CXSMICON
        self.icons = {
            state: self.user32.LoadImageW(None, str(Path(__file__).with_name("icons") / f"{state}.ico"),
                                          1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
            for state in ("idle", "active", "paused", "offline")
        }
        self.set_status("Gaze", "idle")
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
            if message == self.WM_MEASUREITEM and lparam:
                measured = ctypes.cast(lparam, ctypes.POINTER(self._MeasureItemStruct)).contents
                if measured.CtlType == self.ODT_MENU:
                    self._measure_menu_item(measured)
                    return 1
            if message == self.WM_DRAWITEM and lparam:
                drawn = ctypes.cast(lparam, ctypes.POINTER(self._DrawItemStruct)).contents
                if drawn.CtlType == self.ODT_MENU:
                    self._draw_menu_item(drawn)
                    return 1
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
                    point = wintypes.POINT()
                    if self.user32.GetCursorPos(ctypes.byref(point)):
                        self._native_actions.append(point)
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
            elif isinstance(action, wintypes.POINT):
                self._show_menu(action)
            elif action in self.callbacks:
                self.callbacks[action]()
        self._poll_timer = self.root.after(40, self._drain_native_actions)

    def set_status(self, summary: str, state: str = "idle") -> None:
        self._state = state
        tip = ("Gaze — " + summary)[:127]
        icon = self.icons.get(state) or self.data.hIcon
        if self.data.szTip == tip and self.data.hIcon == icon:
            return
        self.data.szTip = tip
        self.data.hIcon = icon
        if getattr(self, "data", None) and getattr(self, "_added", False):
            self.shell32.Shell_NotifyIconW(self.NIM_MODIFY, ctypes.byref(self.data))

    def warn_loss(self, count: int) -> None:
        """Show a notification when queued intervals were lost."""
        if not self._added or count <= 0:
            return
        self.data.szInfoTitle = "Gaze"
        self.data.szInfo = (f"Lost intervals: {count}." if self.language == "en"
                            else f"Потеряно интервалов: {count}.")
        self.data.dwInfoFlags = 2  # NIIF_WARNING
        flags = self.data.uFlags
        try:
            self.data.uFlags = 0x10  # NIF_INFO
            self.shell32.Shell_NotifyIconW(self.NIM_MODIFY, ctypes.byref(self.data))
        finally:
            self.data.uFlags = flags

    def _readd_icon(self):
        self._added = bool(self.shell32.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(self.data)))

    def _show_menu(self, point=None):
        try:
            self._native_menu(point)
        except (OSError, AttributeError, TypeError):
            self._plain_native_menu(point)


    def _menu_text(self):
        lang = self.language
        labels = ({"open": "Open Gaze", "pause": "Pause", "resume": "Resume",
                   "logout": "Sign out", "quit": "Quit Gaze", "status": "Status"} if lang == "en" else
                  {"open": "Открыть Gaze", "pause": "Приостановить", "resume": "Возобновить",
                   "logout": "Выйти из аккаунта", "quit": "Завершить Gaze", "status": "Состояние"})
        items = [(self.ID_OPEN, "open", labels["open"])]
        if self.callbacks.get("update_available", lambda: False)():
            items.append((self.ID_UPDATE, "update", "Update available" if lang == "en" else "Есть обновление"))
        if getattr(self, "_state", "active") != "idle":
            items.append((self.ID_PAUSE, "toggle_pause",
                          labels["resume"] if self.callbacks["paused"]() else labels["pause"]))
        if self.callbacks.get("signed_in", lambda: True)():
            items.append((self.ID_LOGOUT, "logout", labels["logout"]))
        items.append((self.ID_QUIT, "quit", labels["quit"]))
        return labels, items

    @staticmethod
    def _color(r, g, b):
        return r | (g << 8) | (b << 16)

    def _insert_owner_item(self, menu, item_id, disabled=False):
        item = self._MenuItemInfoW()
        item.cbSize = ctypes.sizeof(item)
        item.fMask = self.MIIM_FTYPE | self.MIIM_ID | self.MIIM_DATA | self.MIIM_STATE
        item.fType = self.MFT_OWNERDRAW
        item.fState = self.MFS_DISABLED if disabled else 0
        item.wID = item_id
        item.dwItemData = item_id
        if not self.user32.InsertMenuItemW(menu, 0xFFFFFFFF, True, ctypes.byref(item)):
            raise ctypes.WinError()

    def _measure_menu_item(self, item):
        unit = max(16, self.user32.GetSystemMetrics(49))
        item.itemWidth = unit * 10
        item.itemHeight = unit * 2 if item.itemData == self.ID_HEADER else 5 if item.itemData == self.ID_SEPARATOR else unit + 10

    def _draw_menu_item(self, item):
        row = item.rcItem
        selected = bool(item.itemState & self.ODS_SELECTED) and item.itemData not in (self.ID_HEADER, self.ID_SEPARATOR)
        background = self._color(194, 24, 91) if selected else self._color(30, 31, 40)
        if item.itemData == self.ID_HEADER:
            background = self._color(39, 40, 51)
        brush = self.gdi32.CreateSolidBrush(background)
        self.user32.FillRect(item.hDC, ctypes.byref(row), brush)
        self.gdi32.DeleteObject(brush)
        if item.itemData == self.ID_SEPARATOR:
            line = wintypes.RECT(row.left + 10, row.top + 3, row.right - 10, row.top + 4)
            brush = self.gdi32.CreateSolidBrush(self._color(65, 66, 78))
            self.user32.FillRect(item.hDC, ctypes.byref(line), brush)
            self.gdi32.DeleteObject(brush)
            return

        self.gdi32.SetBkMode(item.hDC, 1)  # TRANSPARENT
        if item.itemData == self.ID_HEADER:
            size = self.user32.GetSystemMetrics(49)
            self.user32.DrawIconEx(item.hDC, row.left + 8, row.top + size // 2, self.data.hIcon,
                                   size, size, 0, None, 3)
            row.left += size + 2
        text = self._menu_titles.get(item.itemData, "")
        if item.itemData == self.ID_QUIT and not selected:
            color = self._color(255, 129, 148)
        else:
            color = self._color(255, 255, 255) if selected else self._color(222, 223, 232)
        self.gdi32.SetTextColor(item.hDC, color)
        text_rect = wintypes.RECT(row.left + 14, row.top, row.right - 10, row.bottom)
        self.user32.DrawTextW(item.hDC, text, -1, ctypes.byref(text_rect), self.DT_LEFT | self.DT_VCENTER | self.DT_SINGLELINE | self.DT_END_ELLIPSIS)

    def _native_menu(self, point=None):
        labels, items = self._menu_text()
        menu = self.user32.CreatePopupMenu()
        if not menu:
            raise ctypes.WinError()
        try:
            self._menu_titles = {ident: text for ident, _, text in items}
            self._menu_titles[self.ID_HEADER] = self.callbacks["status"]()
            self._insert_owner_item(menu, self.ID_HEADER, True)
            separated = False
            for ident, action, _ in items:
                if not separated and action in ("logout", "quit"):
                    self._insert_owner_item(menu, self.ID_SEPARATOR, True)
                    separated = True
                self._insert_owner_item(menu, ident)
            if point is None:
                point = wintypes.POINT()
                if not self.user32.GetCursorPos(ctypes.byref(point)):
                    raise ctypes.WinError()
            flags = self.TPM_RIGHTBUTTON | self.TPM_RETURNCMD | self.TPM_RIGHTALIGN | self.TPM_BOTTOMALIGN
            self.user32.SetForegroundWindow(self.hwnd)
            command = self.user32.TrackPopupMenu(menu, flags, point.x, point.y, 0, self.hwnd, None)
        finally:
            self.user32.DestroyMenu(menu)
            # Required for TrackPopupMenu's dismissal behavior, including a withdrawn Tk owner.
            if hasattr(self.user32, "PostMessageW"):
                self.user32.PostMessageW(self.hwnd, self.WM_NULL, 0, 0)
        action = next((entry[1] for entry in items if entry[0] == command), None)
        if action:
            self.callbacks[action]()

    def _plain_native_menu(self, point=None):
        """Last-resort system menu if owner-draw menu creation fails."""
        labels, items = self._menu_text()
        menu = self.user32.CreatePopupMenu()
        if not menu:
            return
        try:
            self.user32.AppendMenuW(menu, 0x2, 0, f'{labels["status"]}: {self.callbacks["status"]()[:64]}')
            self.user32.AppendMenuW(menu, 0x800, 0, "-")
            for item_id, action, title in items:
                if action in ("logout", "quit"):
                    self.user32.AppendMenuW(menu, 0x800, 0, "-")
                self.user32.AppendMenuW(menu, 0, item_id, title)
            if point is None:
                point = wintypes.POINT()
                self.user32.GetCursorPos(ctypes.byref(point))
            self.user32.SetForegroundWindow(self.hwnd)
            flags = self.TPM_RIGHTBUTTON | self.TPM_RETURNCMD | self.TPM_RIGHTALIGN | self.TPM_BOTTOMALIGN
            command = self.user32.TrackPopupMenu(menu, flags, point.x, point.y, 0, self.hwnd, None)
        finally:
            self.user32.DestroyMenu(menu)
            if hasattr(self.user32, "PostMessageW"):
                self.user32.PostMessageW(self.hwnd, self.WM_NULL, 0, 0)
        action = next((entry[1] for entry in items if entry[0] == command), None)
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
        for icon in self.icons.values():
            if icon:
                self.user32.DestroyIcon(icon)
        self.icons.clear()
        self._set_long(self.hwnd, -4, self.old_wndproc)
        self.wndproc_callback = None

