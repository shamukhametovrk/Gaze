"""Resolve and validate stable Gaze releases published on GitHub."""

from __future__ import annotations

import json
import hashlib
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

OWNER = "shamukhametovrk"
REPO = "Gaze"
MANIFEST_NAME = "gaze-release.json"
BUNDLE_NAME = "gaze-management.tar.gz"
_VERSION = re.compile(r"^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
_DIGEST_REF = re.compile(r"^[^\s@]+@sha256:[0-9a-f]{64}$")


class ReleaseError(RuntimeError):
    """The release source is unavailable or its metadata is not trustworthy."""


@dataclass(frozen=True)
class ReleaseSelection:
    version: str
    tag: str
    images: dict[str, str]
    manifest: dict[str, Any]
    asset_url: str
    bundle_url: str
    bundle_sha256: str


def _version(value: str) -> tuple[int, int, int, int, tuple[Any, ...]]:
    match = _VERSION.fullmatch(value)
    if not match:
        raise ReleaseError(f"Invalid semantic version: {value!r}")
    major, minor, patch = (int(match.group(i)) for i in range(1, 4))
    prerelease = match.group(4)
    # SemVer: a stable release sorts after prereleases of the same version.
    parts: tuple[Any, ...] = ()
    if prerelease:
        parts = tuple((0, int(p)) if p.isdigit() else (1, p) for p in prerelease.split("."))
    return major, minor, patch, 0 if prerelease else 1, parts


def _http_get(url: str) -> bytes:
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "Gaze-updater"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ReleaseError(f"Cannot access GitHub release source: {exc}") from exc


def _json_bytes(get: Callable[[str], bytes], url: str) -> Any:
    try:
        return json.loads(get(url))
    except ReleaseError:
        raise
    except (ValueError, UnicodeDecodeError, TypeError) as exc:
        raise ReleaseError(f"Invalid JSON from release source: {url}") from exc


def validate_manifest(raw: Any, tag: str) -> ReleaseSelection:
    """Validate the release manifest and bind its declared version to the tag."""
    if not isinstance(raw, dict) or raw.get("schema_version") != 1:
        raise ReleaseError("Unsupported or missing release manifest schema_version")
    version = raw.get("gaze_version")
    if not isinstance(version, str) or _version(version)[:3] != _version(tag)[:3]:
        raise ReleaseError("Release manifest version does not match the GitHub tag")
    if _version(version)[3] != 1:
        raise ReleaseError("Manifest must describe a stable release")
    compatibility = raw.get("data_schema")
    if (not isinstance(compatibility, dict)
            or type(compatibility.get("min")) is not int
            or type(compatibility.get("max")) is not int
            or compatibility["min"] < 0
            or compatibility["max"] < compatibility["min"]):
        raise ReleaseError("Invalid data_schema compatibility range")
    images = raw.get("images")
    if not isinstance(images, dict) or set(images) != {"api", "clickhouse"}:
        raise ReleaseError("Manifest images must contain exactly api and clickhouse")
    for name, reference in images.items():
        expected = {
            "api": "ghcr.io/shamukhametovrk/gaze-api@sha256:",
            "clickhouse": "clickhouse/clickhouse-server@sha256:",
        }[name]
        if (not isinstance(reference, str) or not _DIGEST_REF.fullmatch(reference)
                or not reference.startswith(expected)):
            raise ReleaseError(f"Image {name!r} must use an immutable sha256 digest")
    bundle = raw.get("management_bundle")
    if (not isinstance(bundle, dict) or bundle.get("name") != BUNDLE_NAME
            or not isinstance(bundle.get("sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", bundle["sha256"])):
        raise ReleaseError("Manifest must include a SHA256-verified management bundle")
    return ReleaseSelection(version=version, tag=tag, images=dict(images), manifest=raw,
                            asset_url="", bundle_url="", bundle_sha256=bundle["sha256"])


def resolve_update(
    current_version: str,
    current_schema: int,
    *,
    owner: str = OWNER,
    repo: str = REPO,
    api_get: Callable[[str], bytes] | None = None,
    required_version: str | None = None,
) -> ReleaseSelection | None:
    """Return the newest compatible stable release, or None when already current.

    ``api_get`` is injectable for deterministic tests and must return response bytes.
    GitHub drafts and prereleases are ignored. Invalid published stable release
    manifests fail closed instead of being silently skipped.
    """
    if type(current_schema) is not int or current_schema < 0:
        raise ValueError("current_schema must be a non-negative integer")
    get = api_get or _http_get
    url = f"https://api.github.com/repos/{owner}/{repo}/releases?per_page=100"
    releases = _json_bytes(get, url)
    if not isinstance(releases, list):
        raise ReleaseError("GitHub returned an invalid releases list")
    candidates = []
    for release in releases:
        if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
            continue
        tag = release.get("tag_name")
        if not isinstance(tag, str):
            continue
        try:
            parsed = _version(tag)
        except ReleaseError:
            continue
        if parsed[3] == 1:
            candidates.append((parsed, release, tag))
    candidates.sort(key=lambda item: item[0], reverse=True)
    current = _version(current_version)
    for parsed, release, tag in candidates:
        if parsed <= current or (required_version and parsed != _version(required_version)):
            continue
        assets = release.get("assets")
        if not isinstance(assets, list):
            raise ReleaseError(f"Release {tag} has no valid assets list")
        manifest_asset = next((a for a in assets if isinstance(a, dict) and a.get("name") == MANIFEST_NAME), None)
        if manifest_asset is None or not isinstance(manifest_asset.get("browser_download_url"), str):
            continue
        asset_url = manifest_asset["browser_download_url"]
        from urllib.parse import urlparse
        parsed_url = urlparse(asset_url)
        if parsed_url.scheme != "https" or parsed_url.hostname != "github.com":
            raise ReleaseError(f"Release {tag} has an untrusted manifest asset URL")
        manifest = _json_bytes(get, asset_url)
        selection = validate_manifest(manifest, tag)
        bundle_name = manifest["management_bundle"]["name"]
        bundle_asset = next((a for a in assets if isinstance(a, dict) and a.get("name") == bundle_name), None)
        if bundle_asset is None or not isinstance(bundle_asset.get("browser_download_url"), str):
            continue
        bundle_url = bundle_asset["browser_download_url"]
        from urllib.parse import urlparse
        bundle_parsed = urlparse(bundle_url)
        if bundle_parsed.scheme != "https" or bundle_parsed.hostname != "github.com":
            raise ReleaseError(f"Release {tag} has an untrusted management bundle URL")
        schema_range = manifest["data_schema"]
        if schema_range["min"] <= current_schema <= schema_range["max"]:
            return ReleaseSelection(selection.version, tag, selection.images, manifest, asset_url,
                                    bundle_url, selection.bundle_sha256)
    return None


def download_management_bundle(selection: ReleaseSelection, *, get: Callable[[str], bytes] | None = None) -> bytes:
    """Download the release management bundle and verify its manifest digest."""
    payload = (get or _http_get)(selection.bundle_url)
    if hashlib.sha256(payload).hexdigest() != selection.bundle_sha256:
        raise ReleaseError("Management bundle SHA256 does not match the release manifest")
    return payload
