# Gaze Windows agent

The Windows agent runs as a per-user desktop app on Windows 10 and 11. The installer does not need administrator rights or a separately installed Python runtime. It installs the stable launcher and update helper under `%LOCALAPPDATA%\Programs\Gaze`, with each agent build kept in its own version directory. Settings, the DPAPI-protected session, and the bounded activity queue remain in `%LOCALAPPDATA%\Gaze`.

## Install

Download `Gaze-Setup-<version>-x64.exe` from an immutable stable GitHub Release tagged `agent-v<version>`. Run the installer in the Windows account that will use Gaze. The startup option is checked by default. A first interactive install opens the connection window; a repeat installer run offers to open the existing agent. Setup never enables activity collection: the user must sign in and separately allow collection.

The Start menu shortcut and the per-user Windows Run entry point to `GazeLauncher.exe`, which starts the version named in `current.json`. Startup is in the signed-in desktop session, not a Windows service. Uninstall through Installed Apps keeps settings, session, and queue by default; full local removal requires a second explicit confirmation. Both options leave server history intact.

The agent collects the foreground process name only. It does not record window titles, keystrokes, page contents, or screenshots. See the [Windows requirements](../docs/requirements/srs.md#fr-068) and [Windows use cases](../docs/requirements/use_cases/windows_agent.md).

## User initiated updates

The user can select **Check for updates** in Gaze. The client calls GitHub's official releases API, accepts only stable `agent-vMAJOR.MINOR.PATCH` releases for which GitHub returns `immutable: true`, verifies GitHub's SHA-256 digest for `gaze-agent-release.json`, and then checks the manifest's version, exact tag, package name, API range, and local data format. It also checks `GET /api/v1/health` on the configured server before offering an update. A missing server version, incompatible release, absent digest, or non-immutable release is not offered.

Only after user confirmation does Gaze download the package and compare its SHA-256 hash with that release asset's GitHub API digest. The detached update helper rechecks the package digest, stages the new executable in a versioned directory, launches it with a unique startup-health file, and changes `current.json` only after the new app confirms its startup. Existing versions remain available for rollback. A failed startup stops the candidate, preserves the old version pointer, reopens the prior app, and reports the error. Interrupted staging never becomes the active version.

The release manifest has this shape:

```json
{
  "version": "0.5.6",
  "tag": "agent-v0.5.6",
  "asset": "gaze-agent-0.5.6-windows-x64.zip",
  "compatibility": {
    "api": { "min": 1, "max": 1 },
    "local_data_format": 1
  }
}
```

The manifest and ZIP are attached to the same immutable GitHub Release; their authoritative hashes come from the GitHub release API asset `digest` values. GitHub-hosted hashes confirm integrity of the release assets over HTTPS. They are not a publisher code signature.

## Build and release

Use PowerShell on Windows with Python 3.12, PyInstaller, and Inno Setup 6 (`ISCC.exe`) on `PATH`:

```powershell
python -m pip install pyinstaller
.\windows_agent\build.ps1
```

The build produces:

- `dist\Gaze-Setup-<version>-x64.exe` — per-user Inno Setup installer
- `dist\gaze-agent-<version>-windows-x64.zip` — versioned updater package
- `dist\gaze-agent-release.json` — compatibility manifest

The `.github/workflows/windows-agent.yml` workflow runs Windows tests (including DPAPI), builds the three executables and installer, and publishes agent versions under `agent-v<version>` tags. Set GitHub repository Releases to immutable so the release API reports `immutable: true`; clients intentionally reject a release otherwise. Do not edit an already published immutable release; create a new agent version instead.

## Development

Run the portable source app with `python windows_agent\run.pyw`. Run its test suite with `python -m pytest windows_agent\tests`. The Win32 activity probe and installer registration tests are mocked where they run outside Windows; the native DPAPI test and installer smoke run require Windows.
