#!/usr/bin/env python3
"""Manage a Gaze server installation."""
from __future__ import annotations

from contextlib import contextmanager
import getpass
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(os.environ.get("GAZE_HOME", "/opt/gaze"))
CONFIG = Path(os.environ.get("GAZE_CONFIG_DIR", "/etc/gaze"))
DATA = Path(os.environ.get("GAZE_DATA_DIR", "/var/lib/gaze"))
ENV = CONFIG / "gaze.env"
COMMAND = Path(os.environ.get("GAZE_BIN_DIR", "/usr/local/bin")) / "gaze"
COMPOSE = ROOT / "docker-compose.yml"
API = ROOT / "docker-compose.yml"


def fail(message: str, code: int = 1) -> None:
    print(f"gaze: {message}", file=sys.stderr)
    raise SystemExit(code)


def compose(*args: str, check: bool = True, input_data: str | None = None) -> subprocess.CompletedProcess[str]:
    if not API.exists() or not ENV.exists():
        fail("Gaze is not installed; run the installer first.")
    cmd = ["docker", "compose", "--project-name", "gaze", "--project-directory", str(ROOT), "-f", str(API), "--env-file", str(ENV), *args]
    try:
        result = subprocess.run(cmd, text=True, capture_output=True, input=input_data)
    except FileNotFoundError:
        fail("Docker Compose is not available.")
    if check and result.returncode:
        fail((result.stderr or result.stdout).strip() or "Docker Compose failed.")
    return result


def config() -> dict[str, str]:
    if not ENV.exists():
        fail(f"Cannot read configuration: {ENV}")
    out = {}
    for line in ENV.read_text().splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            out[key] = value
    return out


def save_config(values: dict[str, str]) -> None:
    CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = ENV.with_suffix(".tmp")
    temp.write_text("".join(f"{k}={v}\n" for k, v in values.items()))
    temp.chmod(0o600)
    temp.replace(ENV)


def port() -> int:
    try:
        return int(config()["API_PORT"])
    except (KeyError, ValueError):
        fail("The configured port is invalid.")


def running_components() -> set[str]:
    result = compose("ps", "--status", "running", "--services", check=False)
    if result.returncode:
        fail((result.stderr or "Cannot determine component state.").strip())
    return set(result.stdout.split())


def running() -> bool:
    return bool(running_components())


@contextmanager
def maintenance(was_running: bool):
    """Drain the old API before the safety snapshot and gate the candidate."""
    marker = DATA / "auth" / ".maintenance"
    marker.touch(exist_ok=False)
    if was_running:
        stopped = compose("stop", "-t", "30", "api", check=False)
        if stopped.returncode:
            compose("up", "-d", "api")
            marker.unlink()
            raise RuntimeError(stopped.stderr or "Could not stop API for maintenance")
    # On error only the caller knows whether rollback completed safely.
    # An interrupted or failed recovery must leave the gate closed.
    try:
        yield marker
    except BaseException:
        if marker.exists():
            print(f"Maintenance remains active. Verify recovery before removing {marker}", file=sys.stderr)
        raise
    else:
        marker.unlink()


def health(p: int, timeout: float = 60) -> tuple[bool, str]:
    deadline = time.monotonic() + timeout
    last = "web interface did not respond"
    while time.monotonic() < deadline:
        for path in ("/", "/api/v1/health"):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{p}{path}", timeout=2) as res:
                    if res.status >= 400:
                        last = f"{path} returned HTTP {res.status}"
                        break
            except (OSError, urllib.error.URLError) as exc:
                last = f"{path}: {exc}"
                break
        else:
            return True, ""
        time.sleep(1)
    return False, last


def status() -> None:
    p = port()
    components = running_components()
    if not components:
        print(f"Gaze is stopped (127.0.0.1:{p}).")
        return
    if components != {"api", "clickhouse"}:
        fail(f"Gaze is not healthy: running components are {', '.join(sorted(components))}.")
    ok, detail = health(p)
    if ok:
        print(f"Gaze is running at http://127.0.0.1:{p}.")
    else:
        fail(f"Gaze components are running, but health checks failed on port {p}: {detail}")


def start() -> None:
    components = running_components()
    if components == {"api", "clickhouse"}:
        ok, detail = health(port())
        if not ok:
            fail(f"Components already run, health check failed: {detail}")
        print(f"Gaze is already running at http://127.0.0.1:{port()}.")
        return
    result = compose("up", "-d", "--no-build", check=False)
    if result.returncode:
        fail((result.stderr or result.stdout).strip())
    if running_components() != {"api", "clickhouse"}:
        compose("stop", check=False)
        fail("Start failed: not all server components are running.")
    ok, detail = health(port())
    if not ok:
        compose("stop", check=False)
        services = compose("ps", "--status", "running", "--services", check=False).stdout.strip()
        fail(f"Start failed ({detail}); remaining running components: {services or 'none'}.")
    print(f"Gaze is running at http://127.0.0.1:{port()}.")


def stop() -> None:
    result = compose("stop", check=False)
    remaining = compose("ps", "--status", "running", "--services", check=False)
    names = remaining.stdout.strip()
    if result.returncode or names:
        fail(f"Could not stop all components. Still running: {names or result.stderr.strip()}")
    print("Gaze is stopped; data and configuration are preserved.")


def port_change() -> None:
    old = port()
    if not running():
        fail("Gaze must be running to change its port; run 'gaze start' first.")
    print(f"Current local port: {old}")
    while True:
        entered = input("New port (1–65535): ").strip()
        try:
            new = int(entered)
            if not 1 <= new <= 65535:
                raise ValueError
        except ValueError:
            print("Enter a port from 1 to 65535.", file=sys.stderr)
            continue
        if new == old:
            print("Port unchanged; components were not restarted.")
            return
        try:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", new))
        except OSError:
            print(f"Port {new} is unavailable on 127.0.0.1.", file=sys.stderr)
            continue
        break
    was_running = running()
    values = config()
    values["API_PORT"] = str(new)
    save_config(values)
    try:
        if was_running:
            compose("up", "-d", "--no-build", "--force-recreate")
            ok, detail = health(new)
            if not ok:
                raise RuntimeError(detail)
    except Exception as exc:
        values["API_PORT"] = str(old)
        save_config(values)
        if was_running:
            compose("up", "-d", "--no-build", "--force-recreate", check=False)
            reverted, why = health(old)
        else:
            reverted, why = True, ""
        fail(f"Port change failed ({exc}); rollback {'succeeded' if reverted else 'failed: ' + why}.")
    print(f"Gaze is available at http://127.0.0.1:{new}. Update your reverse proxy to use this port.")


def reset_password() -> None:
    one = getpass.getpass("New Gaze password: ")
    two = getpass.getpass("Confirm password: ")
    if one != two:
        fail("Passwords do not match.")
    if not 15 <= len(one) <= 128:
        fail("Password must contain 15 to 128 Unicode code points.")
    was_running = running()
    if not was_running:
        started = compose("up", "-d", "--no-build", check=False)
        if started.returncode:
            fail(f"Could not temporarily start Gaze: {started.stderr.strip()}")
        ok, reason = health(port())
        if not ok:
            compose("stop", check=False)
            fail(f"Could not verify temporary startup; password and sessions are unchanged: {reason}")
    # Password is sent over stdin, never through argv or the environment.
    script = """import sys; sys.path.insert(0,'/service/backend'); from app.auth_models import AuthStore,hash_password,iso_utc; s=AuthStore('sqlite:////data/gaze.sqlite3'); db=s.connect(); db.execute('BEGIN IMMEDIATE'); cur=db.execute('UPDATE owner_account SET password_hash=?,password_changed_at=? WHERE owner_id=1',(hash_password(sys.stdin.readline().rstrip('\\r\\n')),iso_utc())); assert cur.rowcount == 1, 'owner account not found'; db.execute('UPDATE auth_sessions SET revoked_at=? WHERE revoked_at IS NULL',(iso_utc(),)); db.commit(); db.close()"""
    result = compose("exec", "-T", "api", "python", "-c", script, check=False, input_data=one + "\n")
    if result.returncode:
        if not was_running:
            compose("stop", check=False)
        fail("Password reset failed; the prior credentials were retained.")
    if not was_running:
        compose("stop")
    print("Password changed and existing sessions revoked.")


HELP = """Usage: gaze <command>
  status          Show component health and local port
  start | stop    Start or stop the server
  port            Change the loopback port
  reset-password  Set a new owner password (hidden input)
  backup [PATH]   Create an encrypted backup
  restore PATH    Restore from an encrypted backup
  update          Install the latest compatible release
  help [COMMAND]  Show command help
  uninstall       Remove application while preserving data
  destroy         Remove the application and all local Gaze data
"""


def confirm(prompt: str, expected: str) -> bool:
    return input(f"{prompt}\nType {expected!r} to continue: ").strip() == expected


def uninstall() -> None:
    print(f"The containers and application at {ROOT} will be removed. Account, activity history, configuration, and backups in {DATA} and {CONFIG} will remain.")
    if not confirm("Uninstall Gaze?", "uninstall Gaze"):
        print("Cancelled; no changes made.")
        return
    safe_deletion_paths()
    stop()
    down = compose("down", "--remove-orphans", check=False)
    if down.returncode:
        fail(f"Could not remove containers; retained app and data: {down.stderr.strip()}")
    shutil.rmtree(ROOT)
    COMMAND.unlink(missing_ok=True)
    print(f"Application removed. Data preserved at {DATA}; configuration preserved at {CONFIG}.")


def destroy() -> None:
    from deploy.images import remove_owned
    print(f"This permanently deletes Gaze containers, networks, volumes, managed images, {COMMAND}, "
          f"account, history, settings, and backups under {ROOT}, {DATA}, and {CONFIG}. "
          "Shared images and external backups remain untouched.")
    if not confirm("This cannot be undone.", "destroy Gaze permanently"):
        print("Cancelled; no changes made.")
        return
    safe_deletion_paths()
    current_api = config().get("GAZE_API_IMAGE", "")
    # Stop failure aborts before any files are removed.
    stop()
    down = compose("down", "--remove-orphans", "--volumes", check=False)
    if down.returncode:
        fail(f"Could not remove containers; no files were deleted: {down.stderr.strip()}")
    errors = remove_owned(CONFIG, current_api)
    if errors:
        fail("Could not remove images. Files retained for retry: " + "; ".join(errors))
    for path in (DATA, ROOT, CONFIG, COMMAND):
        try:
            if path == COMMAND:
                path.unlink(missing_ok=True)
            elif path.exists():
                shutil.rmtree(path)
        except OSError as exc:
            remaining = [str(p) for p in (DATA, ROOT, CONFIG, COMMAND) if p.exists()]
            fail(f"Partial removal: {exc}. Remaining: {', '.join(remaining)}")
    print("Gaze and its local data were removed.")


def safe_deletion_paths() -> None:
    paths = [ROOT, DATA, CONFIG]
    resolved = [p.resolve(strict=False) for p in paths]
    if any(p == Path("/") or p.is_symlink() for p in paths):
        fail("Refusing deletion: a managed path is a symlink or filesystem root.")
    if any(p.name != "gaze" for p in resolved):
        fail("Refusing deletion: managed paths must each be a directory named 'gaze'.")
    for i, first in enumerate(resolved):
        for second in resolved[i + 1:]:
            if first == second or first in second.parents or second in first.parents:
                fail("Refusing deletion: application, data, and configuration paths overlap.")


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"help", "--help", "-h"}:
        print(HELP)
        return
    command = args.pop(0)
    # Keep state-changing commands from racing over the same containers and
    # databases (especially backup, restore, update, and port changes).
    lock_file = None
    if command not in {"help", "status"} and os.name == "posix":
        import fcntl

        CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock_file = (CONFIG / ".operation.lock").open("a+")
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fail("Another Gaze management operation is running.")
    if command == "status" and not args: status()
    elif command == "start" and not args: start()
    elif command == "stop" and not args: stop()
    elif command == "port" and not args: port_change()
    elif command == "reset-password" and not args: reset_password()
    elif command == "uninstall" and not args: uninstall()
    elif command == "destroy" and not args: destroy()
    elif command == "backup":
        sys.path.insert(0, str(ROOT))
        from deploy.backup_cli import backup
        backup(args)
    elif command == "restore":
        sys.path.insert(0, str(ROOT))
        from deploy.backup_cli import restore
        restore(args)
    elif command == "update":
        sys.path.insert(0, str(ROOT))
        from deploy.release_cli import update
        update(args)
    elif command == "help" and len(args) == 1:
        details = {
            "status": "gaze status — show component health and local port",
            "start": "gaze start — start the installed server and verify the web interface and API",
            "stop": "gaze stop — stop all components while retaining data",
            "port": "gaze port — interactively change the loopback port and verify or roll back",
            "reset-password": "gaze reset-password — set an owner password using hidden input",
            "backup": "gaze backup [PATH] — create and verify an encrypted full backup",
            "restore": "gaze restore PATH — restore from an encrypted full backup",
            "update": "gaze update — update to a compatible stable release",
            "uninstall": "gaze uninstall — remove containers and app while preserving data",
            "destroy": "gaze destroy — permanently remove app and local data after confirmation",
            "help": "gaze help [COMMAND] — show available commands and command-specific help",
        }
        if args[0] not in details: fail(f"Unknown command {args[0]!r}. Run 'gaze help'.")
        print(details[args[0]])
    else:
        fail(f"Unknown or invalid command {command!r}. Run 'gaze help'.")


if __name__ == "__main__":
    main()
