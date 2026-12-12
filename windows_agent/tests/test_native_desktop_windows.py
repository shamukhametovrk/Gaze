"""Opt-in native Windows checks; these never create or access Gaze user data."""

import sys
import uuid
import ctypes
from ctypes import wintypes

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop APIs required")


def test_native_single_instance_tray_and_per_user_startup(monkeypatch):
    import tkinter as tk

    from windows_agent.desktop_win import NativeTray, SingleInstance, StartupRegistration

    # Isolate all mutable OS state under unique identifiers.
    monkeypatch.setattr(SingleInstance, "MUTEX_NAME", "Local\\Gaze.Test." + uuid.uuid4().hex)
    monkeypatch.setattr(StartupRegistration, "VALUE_NAME", "GazeTest" + uuid.uuid4().hex)
    startup = StartupRegistration()
    first = SingleInstance()
    second = SingleInstance()
    root = tk.Tk()
    tray = None
    try:
        assert startup.available()
        startup.set_enabled(True)
        assert startup.enabled()

        assert first.acquire()
        assert not second.acquire()

        root.withdraw()
        root.update_idletasks()
        root.update()
        actions = {"open": lambda: None, "toggle_pause": lambda: None,
                   "paused": lambda: False, "logout": lambda: None,
                   "quit": lambda: None, "status": lambda: "not signed in; consent needed; queue 0"}
        tray = NativeTray(root, actions)
        root.update()
        assert tray._added

        # Broadcasted custom messages must reach Tk's true top-level HWND. They
        # activate the hidden window and deliver the installer's graceful quit.
        user32 = ctypes.windll.user32
        user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        user32.RegisterWindowMessageW.restype = wintypes.UINT
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostMessageW.restype = wintypes.BOOL
        seen = []
        actions["open"] = lambda: (seen.append("open"), root.deiconify())
        actions["quit"] = lambda: seen.append("quit")
        root.withdraw()
        root.update()
        first.show_existing()
        root.update()
        tray._drain_native_actions()
        assert "open" in seen and root.state() != "withdrawn"
        quit_message = user32.RegisterWindowMessageW("Gaze.WindowsAgent.Quit")
        assert user32.PostMessageW(wintypes.HWND(0xFFFF), quit_message, 0, 0)
        root.update()
        tray._drain_native_actions()
        assert "quit" in seen
    finally:
        if tray:
            tray.close()
        second.close()
        first.close()
        startup.set_enabled(False)
        root.destroy()
