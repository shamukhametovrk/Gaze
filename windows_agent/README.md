# Gaze Windows agent

This repository currently contains a source-run prototype, not a packaged Windows installer. Closing its window minimizes it to the taskbar; startup registration is manual. The target installer, tray workflow, and automatic startup are described in the [Windows agent product plan](../docs/product/windows_agent.md).

The agent targets Windows 10 and 11. It uses only Python's standard library and runs as the signed-in desktop user; administrator rights are not required. Foreground process names are read with Win32 APIs. The agent does not capture window titles, keystrokes, or screenshots.

## Install and start

1. Install Python 3.12 or newer from python.org and select the option that installs the Python launcher (`py`).
2. Keep this repository folder in a stable location.
3. Double-click `windows_agent\start_gaze.bat`. It starts the small setup/status window without opening a console. You can also double-click `windows_agent\run.pyw` if Python is associated with `.pyw` files.
4. Enter the Gaze API URL (including `/api/v1`) and your account password, then select **Sign in**.
5. Select **Allow Gaze to record the foreground app**. Collection starts automatically after both sign-in and consent.

The status window can stay minimized while the collector works. Closing the window minimizes it to the taskbar; click its taskbar button to restore it. **Quit** stops collection and keeps the session and queue for the next launch. **Sign out** attempts to upload pending events and end the server session within three seconds, then clears the local queue. Network/API configuration, language, and consent live in `%LOCALAPPDATA%\Gaze\settings.json`; Windows protects the persisted session token with the current user's DPAPI. The durable activity queue is `%LOCALAPPDATA%\Gaze\queue.sqlite3` and is limited to 10,000,000 bytes.

When Windows makes the secure `Winlogon` desktop active, the agent ends the current interval as `device_locked`. A native suspend notification ends the interval as `system_sleep` at suspend time; resume restarts sampling at the current foreground app without filling the sleep gap. A wall-clock jump between samples remains a fallback when a suspend notification is unavailable.

## Start at Windows sign-in (optional)

Press `Win+R`, enter `shell:startup`, and press Enter. Create a shortcut to `windows_agent\start_gaze.bat` in the folder that opens. Remove that shortcut to disable automatic startup. No service installation or elevated privileges are used.

## Development

From the repository root, run `python windows_agent\run.pyw`. Unit tests can be run with `python -m pytest windows_agent\tests` (the Win32 probe is mocked, so these tests also run off Windows).
