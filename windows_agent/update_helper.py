"""Crash safe versioned install helper; invoked only after explicit user action."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

STABLE_VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def _atomic_json(path: Path, payload: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(temporary, path)


def _wait_for_process(pid: int, timeout: float = 30) -> None:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            return
        try:
            result = kernel.WaitForSingleObject(handle, int(timeout * 1000))
            if result == 0x00000102:
                raise TimeoutError("Gaze did not close; update was cancelled")
        finally:
            kernel.CloseHandle(handle)
    else:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                os.kill(pid, 0)
            except OSError:
                return
            time.sleep(.2)
        raise TimeoutError("Gaze did not close; update was cancelled")


def _version_from_asset(path: Path) -> str:
    # Asset naming is validated by release discovery and digest checked before
    # this helper is started. Version is retained for immutable side-by-side dirs.
    prefix, suffix = "gaze-agent-", "-windows-x64.zip"
    name = path.name
    if not name.startswith(prefix) or not name.endswith(suffix):
        raise ValueError("Unexpected update package name")
    version = name[len(prefix):-len(suffix)]
    if not STABLE_VERSION.fullmatch(version):
        raise ValueError("Invalid update package version")
    return version


def _show_failure(exc: Exception) -> None:
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None,
            f"The Gaze update failed and the previous version was restored.\n\n{exc}",
            "Gaze update failed", 0x10)


def _apply_transaction(package_path: Path, root: Path, parent_pid: int, expected_sha256: str) -> None:
    if not package_path.is_file() or len(expected_sha256) != 64:
        raise ValueError("Update package or digest is missing")
    digest = hashlib.sha256(package_path.read_bytes()).hexdigest()
    if digest != expected_sha256:
        raise ValueError("Update package changed after download verification")
    root = root.resolve()
    with (root / "current.json").open(encoding="utf-8") as source:
        old_version = json.load(source)["version"]
    if not isinstance(old_version, str) or not STABLE_VERSION.fullmatch(old_version):
        raise ValueError("Installed version pointer is invalid")
    new_version = _version_from_asset(package_path)
    if new_version == old_version:
        raise ValueError("The selected version is already installed")
    if tuple(map(int, new_version.split("."))) < tuple(map(int, old_version.split("."))):
        raise ValueError("The selected version is older than the installed version")
    _wait_for_process(parent_pid)

    versions = root / "versions"
    versions.mkdir(parents=True, exist_ok=True)
    if versions.is_symlink() or versions.resolve().parent != root:
        raise ValueError("Version storage path is unsafe")
    stage = versions / (new_version + ".staging")
    target = versions / new_version
    if stage.is_symlink() or target.is_symlink():
        raise ValueError("Refusing to replace a linked version directory")
    if stage.parent.resolve() != versions.resolve() or target.parent.resolve() != versions.resolve():
        raise ValueError("Version path escaped the install directory")
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir()
    journal = root / "update-journal.json"
    candidate = None
    health = root / (".update-health-" + str(os.getpid()) + ".txt")
    health.unlink(missing_ok=True)
    try:
        with zipfile.ZipFile(package_path) as archive:
            if archive.namelist() != ["Gaze.exe"] or archive.testzip() is not None:
                raise ValueError("Update archive layout or checksum is invalid")
            info = archive.getinfo("Gaze.exe")
            if info.file_size < 1 or info.file_size > 250_000_000:
                raise ValueError("Update executable size is invalid")
            executable = stage / "Gaze.exe"
            with archive.open(info) as source, executable.open("wb") as destination:
                shutil.copyfileobj(source, destination)
        _atomic_json(journal, {"phase": "prepared", "old": old_version, "new": new_version})
        if target.exists():
            shutil.rmtree(target)
        os.replace(stage, target)

        candidate = subprocess.Popen([str(target / "Gaze.exe"), "--update-health-file", str(health)],
                                     cwd=str(root), close_fds=True)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if health.is_file() and health.read_text(encoding="utf-8").strip() == "ready":
                break
            if candidate.poll() is not None:
                raise RuntimeError("Updated Gaze exited before confirming startup")
            time.sleep(.1)
        else:
            raise RuntimeError("Updated Gaze did not confirm startup within 30 seconds")

        _atomic_json(root / "fallback.json", {"version": old_version})
        _atomic_json(journal, {"phase": "committing", "old": old_version, "new": new_version})
        _atomic_json(root / "current.json", {"version": new_version})
        _atomic_json(journal, {"phase": "committed", "old": old_version, "new": new_version})
        (root / "fallback.json").unlink(missing_ok=True)
        journal.unlink(missing_ok=True)
        health.unlink(missing_ok=True)
    except Exception:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        if candidate is not None and candidate.poll() is None:
            candidate.terminate()
            try:
                candidate.wait(timeout=4)
            except subprocess.TimeoutExpired:
                candidate.kill()
        if target.exists() and not target.is_symlink():
            shutil.rmtree(target, ignore_errors=True)
        health.unlink(missing_ok=True)
        raise


def _active_version(root: Path) -> str:
    with (root / "current.json").open(encoding="utf-8") as source:
        version = json.load(source)["version"]
    if not isinstance(version, str) or not STABLE_VERSION.fullmatch(version):
        raise ValueError("Installed version pointer is invalid")
    app = root / "versions" / version / "Gaze.exe"
    if not app.is_file() or app.is_symlink():
        raise ValueError("The previous Gaze version is not available for rollback")
    return version


def _restart_previous(root: Path) -> None:
    launcher = root / "GazeLauncher.exe"
    if launcher.is_file() and not launcher.is_symlink():
        try:
            subprocess.Popen([str(launcher)], cwd=str(root), close_fds=True)
        except OSError:
            pass


def apply(package_path: Path, root: Path, parent_pid: int, expected_sha256: str) -> None:
    """Apply an update and restore the old launch path on every failure."""
    root = root.resolve()
    try:
        old_version = _active_version(root)
    except Exception:
        # With an invalid active pointer the stable launcher can still use the
        # fallback pointer written before a version switch.
        old_version = None
    try:
        _apply_transaction(package_path, root, parent_pid, expected_sha256)
    except Exception as exc:
        if old_version:
            try:
                if _active_version(root) != old_version:
                    _atomic_json(root / "current.json", {"version": old_version})
            except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                try:
                    _atomic_json(root / "current.json", {"version": old_version})
                except OSError:
                    pass
        _restart_previous(root)
        _show_failure(exc)
        raise


def request_clean_shutdown(timeout_ms: int = 20_000) -> bool:
    """Ask the per-user agent to close, then wait for its singleton mutex."""
    if os.name != "nt":
        return True
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterWindowMessageW.restype = wintypes.UINT
    user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                          wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
                                          ctypes.POINTER(ctypes.c_size_t)]
    user32.SendMessageTimeoutW.restype = wintypes.LPARAM
    message = user32.RegisterWindowMessageW("Gaze.WindowsAgent.Quit")
    result = ctypes.c_size_t()
    user32.SendMessageTimeoutW(wintypes.HWND(0xFFFF), message, 0, 0, 0x0002, 3000,
                               ctypes.byref(result))

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenMutexW(0x00100000, False, r"Local\Gaze.WindowsAgent.Singleton")
    if not handle:
        return True
    try:
        wait_result = kernel.WaitForSingleObject(handle, timeout_ms)
        return wait_result in (0x00000000, 0x00000080)  # signaled or abandoned
    finally:
        kernel.CloseHandle(handle)


def main(argv: list[str] | None = None) -> int:
    args = argv or sys.argv[1:]
    if args and args[0] == "--shutdown":
        return 0 if request_clean_shutdown() else 3
    if len(args) != 4:
        return 2
    try:
        apply(Path(args[0]), Path(args[1]), int(args[2]), args[3])
        return 0
    except Exception as exc:
        print(f"Gaze update failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
