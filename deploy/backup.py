"""Self-validating Gaze backups, including encrypted legacy archives.

Database snapshot and restore operations are provided by the deploy layer.
"""
from __future__ import annotations

import hashlib
import errno
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"GAZEBK01"
FORMAT_VERSION = 2
_SALT_SIZE = 16
_NONCE_SIZE = 12
_MAX_ARCHIVE_SIZE = 20 * 1024 * 1024 * 1024
_MAX_UNCOMPRESSED_SIZE = 40 * 1024 * 1024 * 1024
_MAX_ENTRIES = 100_000
_MAX_MANIFEST_SIZE = 1024 * 1024


class BackupError(ValueError):
    """The backup could not be created, decrypted, or validated."""


def _key(password: str, salt: bytes) -> bytes:
    if not isinstance(password, str) or not 15 <= len(password) <= 128:
        raise BackupError("Backup password must contain 15 to 128 characters")
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode("utf-8"))


def _files(root: Path) -> list[Path]:
    result = []
    for path in root.rglob("*"):
        if path.is_symlink():
            raise BackupError("Backup snapshots cannot contain symbolic links")
        if path.is_file():
            result.append(path)
    return sorted(result, key=lambda p: p.relative_to(root).as_posix())


def _make_archive(root: Path, metadata: dict[str, Any], *, format_version: int = FORMAT_VERSION) -> Path:
    files = _files(root)
    if not files:
        raise BackupError("Snapshot is empty")
    if any(p.relative_to(root).as_posix() == "manifest.json" for p in files):
        raise BackupError("Snapshot uses a reserved archive filename")
    required = {"gaze_version", "sqlite_schema_version", "clickhouse_schema_version"}
    if not required.issubset(metadata):
        raise BackupError("Backup metadata must include Gaze and both schema versions")
    manifest = {
        "format": "gaze-backup",
        "format_version": format_version,
        "metadata": metadata,
        "files": {
            p.relative_to(root).as_posix(): {
                "size": p.stat().st_size,
                "sha256": _sha256_file(p),
            }
            for p in files
        },
    }
    archive_path = root.parent / "payload.zip"
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, sort_keys=True, separators=(",", ":")))
        for path in files:
            zf.write(path, path.relative_to(root).as_posix())
    return archive_path


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _publish_new(staged: Path, target: Path) -> None:
    if os.name == "nt":
        # Windows rename fails when the destination already exists.
        os.rename(staged, target)
        return
    try:
        os.link(staged, target)
    except OSError as exc:
        if exc.errno not in {errno.EPERM, errno.EOPNOTSUPP, errno.ENOSYS}:
            raise
        # Some filesystems lack hard links. Linux supports no-replace rename.
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        rename = getattr(libc, "renameat2", None)
        if rename is None:
            raise exc
        if rename(-100, os.fsencode(staged), -100, os.fsencode(target), 1) != 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), str(target)) from exc


def _encrypt_file(source: Path, target: Path, password: str, salt: bytes, nonce: bytes) -> None:
    encryptor = Cipher(algorithms.AES(_key(password, salt)), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(MAGIC)
    with target.open("xb") as output:
        output.write(MAGIC + salt + nonce)
        with source.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                output.write(encryptor.update(chunk))
        output.write(encryptor.finalize())
        output.write(encryptor.tag)
        output.flush()
        os.fsync(output.fileno())


def _decrypt_file(source: Path, target: Path, password: str) -> None:
    header_size = len(MAGIC) + _SALT_SIZE + _NONCE_SIZE
    size = source.stat().st_size
    if size < header_size + 16 or size > _MAX_ARCHIVE_SIZE:
        raise BackupError("Backup file has an invalid size")
    with source.open("rb") as stream:
        header = stream.read(header_size)
        if header[:len(MAGIC)] != MAGIC:
            raise BackupError("Unsupported or damaged backup file")
        salt = header[len(MAGIC):len(MAGIC) + _SALT_SIZE]
        nonce = header[-_NONCE_SIZE:]
        ciphertext_size = size - header_size - 16
        stream.seek(size - 16)
        tag = stream.read(16)
        stream.seek(header_size)
        decryptor = Cipher(algorithms.AES(_key(password, salt)), modes.GCM(nonce, tag)).decryptor()
        decryptor.authenticate_additional_data(MAGIC)
        with target.open("wb") as output:
            remaining = ciphertext_size
            while remaining:
                chunk = stream.read(min(1024 * 1024, remaining))
                if not chunk:
                    raise BackupError("Backup file is truncated")
                remaining -= len(chunk)
                output.write(decryptor.update(chunk))
            output.write(decryptor.finalize())


def _create_legacy_backup(
    destination: str | Path,
    password: str,
    *,
    snapshot: Callable[[Path], None],
    metadata: dict[str, Any],
    pause: Callable[[], bool] | None = None,
    resume: Callable[[], None] | None = None,
) -> Path:
    """Snapshot, resume writes, then encrypt and verify a backup.

    ``pause`` returns whether the service was running. If so, ``resume`` is always
    called immediately after the snapshot (including on failure), before packing,
    encryption, or verification. A stopped service is left stopped.
    """
    _key(password, b"\0" * _SALT_SIZE)  # validate policy before pausing service
    target = Path(destination).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.is_dir():
        raise BackupError("Backup destination is a directory")
    with tempfile.TemporaryDirectory(prefix="gaze-backup-") as temp_name:
        root = Path(temp_name) / "snapshot"
        root.mkdir()
        was_running = pause() if pause else False
        try:
            snapshot(root)
        finally:
            if was_running and resume:
                resume()
        payload = _make_archive(root, metadata, format_version=1)
        salt, nonce = os.urandom(_SALT_SIZE), os.urandom(_NONCE_SIZE)
        temp_target = target.with_name(target.name + f".{os.urandom(6).hex()}.tmp")
        try:
            _encrypt_file(payload, temp_target, password, salt, nonce)
            # Verify the exact bytes on disk; never report a partial output as ready.
            with inspect_backup(temp_target, password) as checked:
                if checked.metadata != metadata:
                    raise BackupError("Backup metadata verification failed")
            os.replace(temp_target, target)
        except Exception:
            temp_target.unlink(missing_ok=True)
            raise
    return target


def create_backup(
    destination: str | Path, *, snapshot: Callable[[Path], None], metadata: dict[str, Any],
    pause: Callable[[], bool] | None = None, resume: Callable[[], None] | None = None,
) -> Path:
    """Create and verify an unencrypted archive after resuming the service."""
    target = Path(destination).expanduser().absolute()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() or target.is_symlink():
        raise BackupError("Backup destination already exists")
    with tempfile.TemporaryDirectory(prefix="gaze-backup-") as temp_name:
        root = Path(temp_name) / "snapshot"
        root.mkdir()
        running = pause() if pause else False
        try:
            snapshot(root)
        finally:
            if running and resume:
                resume()
        payload = _make_archive(root, metadata)
        staged = target.with_name(target.name + "." + os.urandom(8).hex() + ".tmp")
        try:
            fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with payload.open("rb") as source, os.fdopen(fd, "wb") as output:
                shutil.copyfileobj(source, output, 1024 * 1024)
                output.flush()
                os.fsync(output.fileno())
            with inspect_backup(staged) as checked:
                if checked.metadata != metadata:
                    raise BackupError("Backup metadata verification failed")
            # Publish without replacing a file created after the initial check.
            try:
                _publish_new(staged, target)
            except FileExistsError as exc:
                raise BackupError("Backup destination already exists") from exc
            except OSError as exc:
                raise BackupError(f"Cannot publish backup without overwriting: {exc}") from exc
        finally:
            staged.unlink(missing_ok=True)
    return target


@dataclass
class BackupArchive:
    root: Path
    metadata: dict[str, Any]
    _temporary: tempfile.TemporaryDirectory[str]

    def close(self) -> None:
        self._temporary.cleanup()

    def __enter__(self) -> "BackupArchive":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def is_encrypted_backup(path: str | Path) -> bool:
    with Path(path).open("rb") as source:
        return source.read(len(MAGIC)) == MAGIC


def inspect_backup(path: str | Path, password: str | None = None) -> BackupArchive:
    """Validate a new archive or decrypt and validate a legacy archive."""
    source = Path(path)
    temp = None
    try:
        size = source.stat().st_size
        if size < 4 or size > _MAX_ARCHIVE_SIZE:
            raise BackupError("Backup file has an invalid size")
        temp = tempfile.TemporaryDirectory(prefix="gaze-restore-")
        root = Path(temp.name)
        encrypted = is_encrypted_backup(source)
        if encrypted:
            if password is None:
                raise BackupError("Legacy backup requires a password")
            archive_file = root / "payload.zip"
            _decrypt_file(source, archive_file, password)
        else:
            archive_file = source
    except BackupError:
        if temp is not None:
            temp.cleanup()
        raise
    except Exception as exc:
        if temp is not None:
            temp.cleanup()
        raise BackupError("Backup password is incorrect or the file is damaged") from exc

    try:
        seen: set[str] = set()
        with zipfile.ZipFile(archive_file) as zf:
            infos = zf.infolist()
            if len(infos) > _MAX_ENTRIES:
                raise BackupError("Backup contains too many sections")
            if len({i.filename for i in infos}) != len(infos):
                raise BackupError("Backup contains duplicate sections")
            total_size = sum(i.file_size for i in infos)
            if total_size > _MAX_UNCOMPRESSED_SIZE:
                raise BackupError("Backup expands beyond the supported size")
            for info in infos:
                rel = PurePosixPath(info.filename)
                if rel.is_absolute() or ".." in rel.parts or "\\" in info.filename:
                    raise BackupError("Backup contains an unsafe path")
                if info.file_size > _MAX_ARCHIVE_SIZE:
                    raise BackupError("Backup section is too large")
            if "manifest.json" not in zf.namelist():
                raise BackupError("Backup manifest is missing")
            if zf.getinfo("manifest.json").file_size > _MAX_MANIFEST_SIZE:
                raise BackupError("Backup manifest is too large")
            manifest = json.loads(zf.read("manifest.json"))
            if manifest.get("format") != "gaze-backup" or manifest.get("format_version") not in (1, FORMAT_VERSION):
                raise BackupError("Unsupported backup format version")
            expected = manifest.get("files")
            if not isinstance(expected, dict) or set(expected) != set(zf.namelist()) - {"manifest.json"}:
                raise BackupError("Backup manifest does not match its contents")
            for name, descriptor in expected.items():
                rel = PurePosixPath(name)
                if name in seen or rel.is_absolute() or ".." in rel.parts or "\\" in name:
                    raise BackupError("Backup contains an unsafe or duplicate path")
                seen.add(name)
                output = root.joinpath(*rel.parts)
                if output == root or root not in output.parents:
                    raise BackupError("Backup contains an unsafe path")
                output.parent.mkdir(parents=True, exist_ok=True)
                digest, written = hashlib.sha256(), 0
                with zf.open(name) as member, output.open("wb") as destination:
                    for chunk in iter(lambda: member.read(1024 * 1024), b""):
                        destination.write(chunk)
                        digest.update(chunk)
                        written += len(chunk)
                if written != descriptor.get("size") or digest.hexdigest() != descriptor.get("sha256"):
                    raise BackupError(f"Backup section failed integrity check: {name}")
        sqlite_files = list(root.rglob("*.sqlite")) + list(root.rglob("*.sqlite3")) + list(root.rglob("*.db"))
        if not sqlite_files:
            raise BackupError("Backup is missing its SQLite database")
        for database in sqlite_files:
            db = sqlite3.connect(database)
            try:
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise BackupError(f"SQLite integrity check failed: {database.name}")
            finally:
                db.close()
        clickhouse_archives = [p for p in root.rglob("*.zip") if "clickhouse" in p.parts]
        history = root / "history" / "activity.parquet"
        if manifest["format_version"] == 2:
            if not history.is_file():
                raise BackupError("Backup is missing a Parquet history section")
            from .backup_history import validate_history
            validate_history(history, manifest.get("metadata", {}).get("history_schema_version"))
        elif not clickhouse_archives:
            raise BackupError("Backup is missing the ClickHouse native backup")
        for ch_archive in clickhouse_archives:
            try:
                with zipfile.ZipFile(ch_archive) as ch_zip:
                    members = ch_zip.infolist()
                    if len(members) > _MAX_ENTRIES or sum(i.file_size for i in members) > _MAX_UNCOMPRESSED_SIZE:
                        raise BackupError("ClickHouse backup exceeds supported size")
                    # Force reading every member so unreadable sections fail before restore.
                    for info in members:
                        with ch_zip.open(info) as member:
                            while member.read(1024 * 1024):
                                pass
            except BackupError:
                raise
            except Exception as exc:
                raise BackupError(f"ClickHouse backup is unreadable: {ch_archive.name}") from exc
        metadata = manifest.get("metadata")
        if not isinstance(metadata, dict):
            raise BackupError("Backup metadata is invalid")
        required = {"gaze_version", "sqlite_schema_version", "clickhouse_schema_version"}
        if not required.issubset(metadata):
            raise BackupError("Backup metadata is missing required version information")
        if encrypted:
            archive_file.unlink(missing_ok=True)
        return BackupArchive(root=root, metadata=metadata, _temporary=temp)
    except Exception as exc:
        temp.cleanup()
        if isinstance(exc, BackupError):
            raise
        raise BackupError("Backup archive is damaged or unreadable") from exc


open_backup = inspect_backup
