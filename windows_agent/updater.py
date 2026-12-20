"""User initiated, integrity checked Windows agent update discovery.

Release assets are described by ``gaze-agent-release.json``.  GitHub's immutable
release metadata and asset digests authenticate both that manifest and the
selected package over HTTPS.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPOSITORY = "shamukhametovrk/Gaze"
API_ROOT = f"https://api.github.com/repos/{REPOSITORY}"
MANIFEST_ASSET = "gaze-agent-release.json"
AGENT_ASSET_PREFIX = "gaze-agent-"
AGENT_ASSET_SUFFIX = "-windows-x64.zip"
AGENT_API_VERSION = 1
LOCAL_DATA_FORMAT = 1
MAX_METADATA_BYTES = 1_000_000
MAX_PACKAGE_BYTES = 500_000_000
VERSION_RE = re.compile(r"^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
AGENT_TAG_RE = re.compile(r"^agent-v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
SHA_RE = re.compile(r"^sha256:([0-9a-f]{64})$")


@dataclass(frozen=True)
class UpdateCheck:
    available: bool
    version: str | None = None
    error: str | None = None
    asset_name: str | None = None
    download_url: str | None = None
    sha256: str | None = None
    notes: str = ""
    release_url: str = ""


def _version(value: str) -> tuple[int, int, int]:
    match = VERSION_RE.fullmatch(value)
    if not match:
        raise ValueError(f"Invalid stable version: {value!r}")
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def _json_https(url: str, *, github: bool = False) -> dict[str, Any]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Update source must use HTTPS")
    headers = {"Accept": "application/vnd.github+json"} if github else {"Accept": "application/json"}
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=15) as response:
        if response.geturl().split("?", 1)[0] != url.split("?", 1)[0]:
            final = urllib.parse.urlparse(response.geturl())
            if final.scheme != "https":
                raise ValueError("Update source redirected away from HTTPS")
        raw = response.read(MAX_METADATA_BYTES + 1)
    if len(raw) > MAX_METADATA_BYTES:
        raise ValueError("Update metadata is too large")
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError("Update metadata is malformed")
    return result


def _asset(release: dict[str, Any], name: str) -> dict[str, Any] | None:
    assets = release.get("assets")
    if not isinstance(assets, list):
        return None
    for asset in assets:
        if isinstance(asset, dict) and asset.get("name") == name:
            return asset
    return None


def _digest(asset: dict[str, Any]) -> str:
    value = asset.get("digest")
    match = SHA_RE.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise ValueError(f"GitHub did not provide a valid SHA-256 digest for {asset.get('name')}")
    return match.group(1)


def _compatible(manifest: dict[str, Any], api_version: int, local_format: int) -> bool:
    compatibility = manifest.get("compatibility")
    if not isinstance(compatibility, dict):
        raise ValueError("Release manifest is missing compatibility information")
    api = compatibility.get("api")
    local = compatibility.get("local_data_format")
    if not isinstance(api, dict) or type(api.get("min")) is not int or type(api.get("max")) is not int:
        raise ValueError("Release manifest has invalid API compatibility data")
    if type(local) is not int or local < 1:
        raise ValueError("Release manifest has invalid local data format")
    return api["min"] <= api_version <= api["max"] and local == local_format


def _server_api_version(api_base_url: str) -> int:
    parsed = urllib.parse.urlparse(api_base_url)
    local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme != "https" and not local_http:
        raise ValueError("For update compatibility, the server URL must use HTTPS (HTTP is allowed for localhost)")
    base = api_base_url.rstrip("/")
    if base.endswith("/health"):
        url = base
    elif base.endswith(("/api/v1", "/api")):
        url = base + "/health"
    else:
        url = base + "/api/health"
    fetch = _json_https if urllib.parse.urlparse(url).scheme == "https" else _json_local_http
    try:
        info = fetch(url)
    except urllib.error.HTTPError as exc:
        if exc.code != 404 or not url.endswith("/api/health"):
            raise
        info = fetch(url.removesuffix("/api/health") + "/api/v1/health")
    value = info.get("api_version")
    if type(value) is not int or value < 1:
        raise ValueError("The Gaze server did not report a supported API version")
    return value


def _json_local_http(url: str) -> dict[str, Any]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("HTTP is allowed only for a local Gaze server")
    with urllib.request.urlopen(url, timeout=8) as response:
        raw = response.read(MAX_METADATA_BYTES + 1)
    if len(raw) > MAX_METADATA_BYTES:
        raise ValueError("Server version response is too large")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Server version response is malformed")
    return data


def check_for_update(current_version: str, api_base_url: str,
                     local_data_format: int = LOCAL_DATA_FORMAT) -> UpdateCheck:
    """Find newest compatible stable release; never downloads or installs it."""
    try:
        current = _version(current_version)
        server_api = _server_api_version(api_base_url)
        releases_url = API_ROOT + "/releases?per_page=100"
        request = urllib.request.Request(releases_url, headers={"Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(request, timeout=15) as response:
            if urllib.parse.urlparse(response.geturl()).scheme != "https":
                raise ValueError("GitHub release lookup redirected away from HTTPS")
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("GitHub returned too many release records")
        releases = json.loads(raw)
        if not isinstance(releases, list):
            raise ValueError("GitHub release list is malformed")
        def release_version(release):
            tag = release.get("tag_name") if isinstance(release, dict) else None
            match = AGENT_TAG_RE.fullmatch(tag) if isinstance(tag, str) else None
            return tuple(int(part) for part in match.groups()) if match else (-1, -1, -1)

        lookup_error = None
        for release in sorted(releases, key=release_version, reverse=True):
            try:
                if not isinstance(release, dict) or release.get("draft") is not False or release.get("prerelease") is not False or release.get("immutable") is not True:
                    continue
                tag = release.get("tag_name")
                if not isinstance(tag, str):
                    continue
                match = AGENT_TAG_RE.fullmatch(tag)
                if not match:
                    continue
                candidate = tuple(int(part) for part in match.groups())
                if candidate <= current:
                    continue
                manifest_asset = _asset(release, MANIFEST_ASSET)
                if manifest_asset is None:
                    continue
                manifest_url = manifest_asset.get("browser_download_url")
                if not isinstance(manifest_url, str) or urllib.parse.urlparse(manifest_url).hostname != "github.com":
                    continue
                expected_manifest_hash = _digest(manifest_asset)
                manifest_raw = _download_bytes(manifest_url, max_bytes=MAX_METADATA_BYTES)
                if hashlib.sha256(manifest_raw).hexdigest() != expected_manifest_hash:
                    continue
                manifest = json.loads(manifest_raw)
                if not isinstance(manifest, dict) or manifest.get("version") != "{}.{}.{}".format(*candidate):
                    continue
                version = manifest["version"]
                if manifest.get("tag") != tag or manifest.get("asset") != AGENT_ASSET_PREFIX + version + AGENT_ASSET_SUFFIX:
                    continue
                if not _compatible(manifest, server_api, local_data_format):
                    continue
                package_asset = _asset(release, manifest["asset"])
                if package_asset is None:
                    continue
                package_url = package_asset.get("browser_download_url")
                if not isinstance(package_url, str) or urllib.parse.urlparse(package_url).hostname != "github.com":
                    continue
                digest = _digest(package_asset)
                return UpdateCheck(True, version, asset_name=manifest["asset"],
                                   download_url=package_url, sha256=digest,
                                       notes=release["body"] if isinstance(release.get("body"), str) else "",
                                       release_url=f"https://github.com/{REPOSITORY}/releases/tag/{tag}")
            except OSError as exc:
                lookup_error = str(exc)
            except (ValueError, TypeError, KeyError):
                # A damaged release must not hide an older compatible one.
                continue
        return UpdateCheck(False, error=lookup_error)
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError, urllib.error.URLError) as exc:
        return UpdateCheck(False, error=str(exc))


def _download_bytes(url: str, *, max_bytes: int) -> bytes:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.hostname not in {"github.com", "release-assets.githubusercontent.com"}:
        raise ValueError("Release asset URL is not an official HTTPS GitHub URL")
    request = urllib.request.Request(url, headers={"Accept": "application/octet-stream"})
    with urllib.request.urlopen(request, timeout=45) as response:
        if urllib.parse.urlparse(response.geturl()).scheme != "https":
            raise ValueError("Release asset redirected away from HTTPS")
        chunks = []
        size = 0
        while chunk := response.read(1024 * 1024):
            size += len(chunk)
            if size > max_bytes:
                raise ValueError("Release asset exceeds the allowed size")
            chunks.append(chunk)
    return b"".join(chunks)


def download_update(check: UpdateCheck, destination_dir: str | Path | None = None) -> Path:
    """Download a previously checked package and verify its immutable asset digest."""
    if not check.available or not check.asset_name or not check.download_url or not check.sha256:
        raise ValueError("No verified update is available")
    if Path(check.asset_name).name != check.asset_name:
        raise ValueError("Invalid update asset name")
    output_dir = Path(destination_dir or (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Gaze" / "updates"))
    output_dir.mkdir(parents=True, exist_ok=True)
    payload = _download_bytes(check.download_url, max_bytes=MAX_PACKAGE_BYTES)
    if hashlib.sha256(payload).hexdigest() != check.sha256:
        raise ValueError("Downloaded update digest does not match GitHub release metadata")
    archive = output_dir / check.asset_name
    temporary = archive.with_suffix(archive.suffix + ".part")
    temporary.write_bytes(payload)
    temporary.replace(archive)
    with zipfile.ZipFile(archive) as package:
        names = package.namelist()
        if names != ["Gaze.exe"] or package.getinfo("Gaze.exe").file_size > 250_000_000:
            archive.unlink(missing_ok=True)
            raise ValueError("Update package has an unexpected layout")
        if package.testzip() is not None:
            archive.unlink(missing_ok=True)
            raise ValueError("Update package is corrupt")
    return archive


def launch_update(package_path: str | Path, expected_sha256: str,
                  install_dir: str | Path | None = None) -> None:
    """Run the bundled transactional updater after the agent exits cleanly.

    Desktop UI must stop its collector, persist its state, launch this helper,
    then close its process. The helper waits for this process before swapping
    the active version pointer.
    """
    if not getattr(sys, "frozen", False):
        raise RuntimeError("Updates can only be installed by the packaged Windows agent")
    root = Path(install_dir) if install_dir else None
    if root is None:
        for parent in Path(sys.executable).resolve().parents:
            if (parent / "current.json").is_file() and (parent / "GazeUpdate.exe").is_file():
                root = parent
                break
    if root is None:
        raise FileNotFoundError("The Gaze install directory could not be located")
    helper = root / "GazeUpdate.exe"
    if not helper.is_file():
        raise FileNotFoundError("The installed update helper is missing")
    subprocess.Popen([str(helper), str(package_path), str(root), str(os.getpid()), expected_sha256],
                     cwd=str(root), close_fds=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
