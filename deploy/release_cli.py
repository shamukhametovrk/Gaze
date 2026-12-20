"""Apply a validated, digest-pinned stable Gaze release with rollback."""
from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import subprocess
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from pathlib import PurePosixPath

from . import gaze as lifecycle
from . import images, release


def _image_pull(reference: str) -> None:
    images.pull(lifecycle.CONFIG, reference)


def stage_management_bundle(payload: bytes, root: Path) -> Path:
    """Verify archive structure and stage a bundle without altering installed files."""
    if len(payload) > 100 * 1024 * 1024:
        raise ValueError("Management bundle exceeds the 100 MiB limit")
    work = Path(tempfile.mkdtemp(prefix=".gaze-update-", dir=root))
    extracted = work / "staged"
    extracted.mkdir()
    allowed_root_files = {"docker-compose.yml"}
    try:
        with tarfile.open(fileobj=__import__("io").BytesIO(payload), mode="r:gz") as archive:
            members = archive.getmembers()
            if len(members) > 5000 or sum(member.size for member in members) > 200 * 1024 * 1024:
                raise ValueError("Management bundle exceeds supported entry or expansion limits")
            seen = set()
            for member in members:
                name = member.name
                rel = PurePosixPath(name)
                if (not name or rel.is_absolute() or ".." in rel.parts or "\\" in name
                        or name.startswith("./") or member.issym() or member.islnk()
                        or not (member.isfile() or member.isdir())):
                    raise ValueError(f"Unsafe management bundle entry: {name!r}")
                if name in seen:
                    raise ValueError(f"Duplicate management bundle entry: {name!r}")
                seen.add(name)
                if not (rel.parts[0] == "deploy" or name in allowed_root_files):
                    raise ValueError(f"Unexpected management bundle entry: {name!r}")
                target = extracted.joinpath(*rel.parts)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                source = archive.extractfile(member)
                if source is None:
                    raise ValueError(f"Cannot read management bundle entry: {name!r}")
                with source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)
        required = (extracted / "deploy/gaze", extracted / "deploy/gaze.py",
                    extracted / "deploy/images.py", extracted / "deploy/release.py",
                    extracted / "deploy/release_cli.py",
                    extracted / "deploy/backup_cli.py", extracted / "deploy/backup_disk.xml",
                    extracted / "deploy/backup.py", extracted / "deploy/backup_history.py",
                    extracted / "deploy/backup_migrations.py", extracted / "deploy/backup_state.py",
                    extracted / "deploy/backup_schedule.py",
                    extracted / "deploy/VERSION",
                    extracted / "docker-compose.yml")
        if not all(path.is_file() for path in required):
            raise ValueError("Management bundle is missing required deploy files")
        (extracted / "deploy/gaze").chmod(0o755)
        old = work / "old"
        old.mkdir()
        shutil.copytree(root / "deploy", old / "deploy")
        shutil.copy2(root / "docker-compose.yml", old / "docker-compose.yml")
        return work
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise


def activate_management_bundle(work: Path, root: Path) -> None:
    staged = work / "staged"
    shutil.rmtree(root / "deploy")
    os.replace(staged / "deploy", root / "deploy")
    os.replace(staged / "docker-compose.yml", root / "docker-compose.yml")


def restore_management_bundle(work: Path, root: Path) -> None:
    old = work / "old"
    failed = work / "failed-current"
    if (root / "deploy").exists():
        os.replace(root / "deploy", failed)
    shutil.copytree(old / "deploy", root / "deploy")
    os.replace(old / "docker-compose.yml", root / "docker-compose.yml")


def _save(values: dict[str, str], previous: dict[str, str | None]) -> None:
    for key, value in previous.items():
        if value is None:
            values.pop(key, None)
        else:
            values[key] = value
    lifecycle.save_config(values)


def update(args: list[str]) -> None:
    if args:
        lifecycle.fail("Usage: gaze update")
    values = lifecycle.config()
    current_version = values.get("GAZE_VERSION") or (lifecycle.ROOT / "deploy" / "VERSION").read_text().strip()
    try:
        current_schema = int(values.get("GAZE_SCHEMA_VERSION", "1"))
        selection = release.resolve_update(current_version, current_schema)
    except Exception as exc:
        lifecycle.fail(f"Could not select a trusted compatible release: {exc}")
    if selection is None:
        print(f"No newer compatible stable release is available (installed: {current_version}).")
        return

    print(f"Selected stable release {selection.version}.")
    try:
        bundle_payload = release.download_management_bundle(selection)
        bundle_work = stage_management_bundle(bundle_payload, lifecycle.ROOT)
    except Exception as exc:
        lifecycle.fail(f"Could not verify or stage the management bundle; installation was not changed: {exc}")
    # Pull by immutable reference before touching the installation. A failed pull
    # leaves config, containers, and data exactly as they were.
    try:
        for ref in selection.images.values():
            _image_pull(ref)
        if values.get("GAZE_API_IMAGE") == "gaze-api:local":
            with (lifecycle.CONFIG / "managed-images").open("a") as ledger:
                ledger.write("gaze-api:local\n")
    except Exception as exc:
        shutil.rmtree(bundle_work, ignore_errors=True)
        lifecycle.fail(f"Could not stage release images; installation was not changed: {exc}")

    if importlib.util.find_spec("pyarrow") is None:
        try:
            subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", "install",
                            "--only-binary=pyarrow", "pyarrow>=14,<24"], check=True, timeout=600)
        except (OSError, subprocess.SubprocessError) as exc:
            shutil.rmtree(bundle_work, ignore_errors=True)
            lifecycle.fail(f"Could not install Parquet support; installation was not changed: {exc}")

    was_running = lifecycle.running()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = lifecycle.DATA / "backups" / f"pre-update-{stamp}.gzbk"
    sys.path.insert(0, str(lifecycle.ROOT))
    with lifecycle.maintenance(was_running) as marker:
        try:
            from deploy.backup_cli import create_managed_backup
            create_managed_backup(backup_path, kind="update")
        except Exception as exc:
            shutil.rmtree(bundle_work, ignore_errors=True)
            if was_running:
                lifecycle.compose("up", "-d", "api")
                healthy, detail = lifecycle.health(lifecycle.port())
                if not healthy:
                    lifecycle.fail(f"Backup failed and API did not recover: {detail}. Maintenance remains active.")
            marker.unlink()
            lifecycle.fail(f"Could not create and verify the pre-update backup; installation was not changed: {exc}")

        changed = {key: values.get(key) for key in ("GAZE_API_IMAGE", "CLICKHOUSE_IMAGE", "GAZE_VERSION")}
        values["GAZE_API_IMAGE"] = selection.images["api"]
        values["CLICKHOUSE_IMAGE"] = selection.images["clickhouse"]
        values["GAZE_VERSION"] = selection.version
        candidate_started = False
        try:
            activate_management_bundle(bundle_work, lifecycle.ROOT)
            lifecycle.save_config(values)
            candidate_started = True
            deployed = lifecycle.compose("up", "-d", "--no-build", "--force-recreate", check=False)
            if deployed.returncode:
                raise RuntimeError((deployed.stderr or deployed.stdout).strip() or "Compose deployment failed")
            ok, reason = lifecycle.health(lifecycle.port())
            if not ok:
                raise RuntimeError(reason)
            if not was_running:
                stopped = lifecycle.compose("stop", check=False)
                remaining = lifecycle.compose("ps", "--status", "running", "--services", check=False)
                if stopped.returncode or remaining.stdout.strip():
                    raise RuntimeError("could not restore the previously stopped state")
        except Exception as exc:
            stopped = lifecycle.compose("stop", check=False) if candidate_started else None
            if stopped is not None and stopped.returncode:
                _save(values, changed)
                try:
                    restore_management_bundle(bundle_work, lifecycle.ROOT)
                    rollback_detail = f"management bundle restored; could not stop candidate containers: {(stopped.stderr or stopped.stdout).strip()}"
                except Exception as bundle_exc:
                    rollback_detail = f"could not stop candidate containers or restore management bundle: {bundle_exc}"
            else:
                try:
                    _save(values, changed)
                    restore_management_bundle(bundle_work, lifecycle.ROOT)
                    if candidate_started:
                        from deploy.backup_cli import restore_data_from_backup
                        restore_data_from_backup(backup_path, safety_backup=False,
                                                 invalidate_sessions=False)
                    # Previously installed images remain cached even if candidate
                    # tags were pulled; restoring the old references uses them.
                    if was_running:
                        old = lifecycle.compose("up", "-d", "--no-build", "--force-recreate", check=False)
                        if old.returncode:
                            raise RuntimeError((old.stderr or old.stdout).strip() or "old image deployment failed")
                        ok, reason = lifecycle.health(lifecycle.port())
                        if not ok:
                            raise RuntimeError(reason)
                    marker.unlink()
                    rollback_detail = "previous version restored" + (" with prior data" if candidate_started else "; data was unchanged")
                except Exception as restore_exc:
                    rollback_detail = f"rollback failed: {restore_exc}"
            lifecycle.fail(f"Update failed: {exc}; {rollback_detail}. Backup: {backup_path}")

    shutil.rmtree(bundle_work, ignore_errors=True)
    print(f"Updated to {selection.version}. Backup: {backup_path}")
