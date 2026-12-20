import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from windows_agent import updater, update_helper


class Response:
    def __init__(self, body, url):
        self.body, self.url = body, url
        self.offset = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size=-1):
        if size < 0:
            size = len(self.body) - self.offset
        chunk = self.body[self.offset:self.offset + size]
        self.offset += len(chunk)
        return chunk

    def geturl(self):
        return self.url


def _release_fixture(*, immutable=True, api_min=1, digest=True, version="0.6.0"):
    tag = "agent-v" + version
    name = f"gaze-agent-{version}-windows-x64.zip"
    manifest = json.dumps({
        "version": version,
        "tag": tag,
        "asset": name,
        "compatibility": {"api": {"min": api_min, "max": 1}, "local_data_format": 1},
    }).encode()
    mdigest = "sha256:" + hashlib.sha256(manifest).hexdigest() if digest else None
    release = {
        "draft": False,
        "prerelease": False,
        "immutable": immutable,
        "tag_name": tag,
        "body": "Release notes " + version,
        "assets": [
            {"name": updater.MANIFEST_ASSET, "browser_download_url": "https://github.com/x/manifest",
             "digest": mdigest},
            {"name": name, "browser_download_url": "https://github.com/x/package",
             "digest": "sha256:" + "a" * 64},
        ],
    }
    return release, manifest


def test_check_for_update_accepts_only_immutable_digest_verified_compatible_release(monkeypatch):
    release, manifest = _release_fixture()
    monkeypatch.setattr(updater, "_server_api_version", lambda _url: 1)

    def open_url(request, timeout=0):
        url = request.full_url
        if url.startswith(updater.API_ROOT + "/releases?"):
            return Response(json.dumps([release]).encode(), url)
        return Response(manifest, url)

    monkeypatch.setattr(updater.urllib.request, "urlopen", open_url)
    check = updater.check_for_update("0.5.0", "https://gaze.example/api/v1")
    assert check.available and check.version == "0.6.0"
    assert check.asset_name == "gaze-agent-0.6.0-windows-x64.zip"
    assert check.sha256 == "a" * 64
    assert check.notes == "Release notes 0.6.0"
    assert check.release_url == f"https://github.com/{updater.REPOSITORY}/releases/tag/agent-v0.6.0"


@pytest.mark.parametrize("order", [(0, 1, 2, 3), (3, 2, 0, 1)])
def test_selects_newest_compatible_despite_order_and_damaged_releases(monkeypatch, order):
    fixtures = [
        _release_fixture(version="0.6.0"),
        _release_fixture(version="0.8.0"),
        _release_fixture(version="0.9.0", api_min=2),
        _release_fixture(version="1.0.0", digest=False),
    ]
    monkeypatch.setattr(updater, "_server_api_version", lambda _: 1)
    def open_url(request, timeout=0):
        url = request.full_url
        if url.startswith(updater.API_ROOT + "/releases?"):
            return Response(json.dumps([fixtures[i][0] for i in order]).encode(), url)
        # Each fixture has a distinct manifest URL.
        return Response(fixtures[int(url.rsplit("/", 1)[1])][1], url)
    for index, (release, _) in enumerate(fixtures):
        release["assets"][0]["browser_download_url"] = f"https://github.com/x/{index}"
    monkeypatch.setattr(updater.urllib.request, "urlopen", open_url)
    check = updater.check_for_update("0.5.0", "https://gaze.example")
    assert check.available and check.version == "0.8.0"
    assert check.notes == "Release notes 0.8.0"


@pytest.mark.parametrize("release_options", [
    {"immutable": False},
    {"api_min": 2},
    {"digest": False},
])
def test_check_for_update_rejects_unverified_or_incompatible_release(monkeypatch, release_options):
    release, manifest = _release_fixture(**release_options)
    monkeypatch.setattr(updater, "_server_api_version", lambda _url: 1)

    def open_url(request, timeout=0):
        url = request.full_url
        if url.startswith(updater.API_ROOT + "/releases?"):
            return Response(json.dumps([release]).encode(), url)
        return Response(manifest, url)

    monkeypatch.setattr(updater.urllib.request, "urlopen", open_url)
    check = updater.check_for_update("0.5.0", "https://gaze.example/api/v1")
    assert not check.available


def _zip_bytes():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Gaze.exe", b"verified executable")
    return buffer.getvalue()


def test_download_update_checks_asset_digest_and_archive_layout(monkeypatch, tmp_path):
    package = _zip_bytes()
    check = updater.UpdateCheck(True, "0.6.0", asset_name="gaze-agent-0.6.0-windows-x64.zip",
                                download_url="https://github.com/x/package",
                                sha256=hashlib.sha256(package).hexdigest())
    monkeypatch.setattr(updater, "_download_bytes", lambda *_args, **_kwargs: package)
    output = updater.download_update(check, tmp_path)
    assert output.is_file()
    assert zipfile.ZipFile(output).namelist() == ["Gaze.exe"]

    bad = updater.UpdateCheck(True, "0.6.0", asset_name=check.asset_name,
                              download_url=check.download_url, sha256="0" * 64)
    with pytest.raises(ValueError, match="digest"):
        updater.download_update(bad, tmp_path)


@pytest.mark.parametrize("version", ["0.5.10", "0.5.9"])
def test_update_helper_rejects_stale_package_before_wait(monkeypatch, tmp_path, version):
    pointer = tmp_path / "current.json"
    pointer.write_text('{"version":"0.5.10"}', encoding="utf-8")
    package = tmp_path / f"gaze-agent-{version}-windows-x64.zip"
    payload = _zip_bytes()
    package.write_bytes(payload)
    monkeypatch.setattr(update_helper, "_wait_for_process", lambda pid: pytest.fail("stale package"))

    with pytest.raises(ValueError, match="already installed|older"):
        update_helper._apply_transaction(package, tmp_path, 123, hashlib.sha256(payload).hexdigest())
    assert not (tmp_path / "versions").exists()


def test_update_helper_commits_only_after_startup_health_ack(monkeypatch, tmp_path):
    root = tmp_path / "install"
    (root / "versions" / "0.5.0").mkdir(parents=True)
    (root / "versions" / "0.5.0" / "Gaze.exe").write_bytes(b"old")
    (root / "current.json").write_text('{"version":"0.5.0"}', encoding="utf-8")
    (root / "GazeLauncher.exe").write_bytes(b"launcher")
    package = tmp_path / "gaze-agent-0.6.0-windows-x64.zip"
    payload = _zip_bytes()
    package.write_bytes(payload)
    monkeypatch.setattr(update_helper, "_wait_for_process", lambda *_args: None)

    class Process:
        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, **_kwargs):
            pass

    def start(args, **_kwargs):
        if "--update-health-file" in args:
            Path(args[-1]).write_text("ready", encoding="utf-8")
        return Process()

    monkeypatch.setattr(update_helper.subprocess, "Popen", start)
    update_helper.apply(package, root, 123, hashlib.sha256(payload).hexdigest())
    assert json.loads((root / "current.json").read_text()) == {"version": "0.6.0"}
    assert (root / "versions" / "0.5.0" / "Gaze.exe").read_bytes() == b"old"
    assert (root / "versions" / "0.6.0" / "Gaze.exe").is_file()
    assert not (root / "update-journal.json").exists()


def test_update_helper_keeps_old_pointer_when_candidate_does_not_ack(monkeypatch, tmp_path):
    root = tmp_path / "install"
    (root / "versions" / "0.5.0").mkdir(parents=True)
    (root / "versions" / "0.5.0" / "Gaze.exe").write_bytes(b"old")
    (root / "current.json").write_text('{"version":"0.5.0"}', encoding="utf-8")
    package = tmp_path / "gaze-agent-0.6.0-windows-x64.zip"
    payload = _zip_bytes()
    package.write_bytes(payload)
    monkeypatch.setattr(update_helper, "_wait_for_process", lambda *_args: None)
    monkeypatch.setattr(update_helper, "_show_failure", lambda *_args: None)

    class Exited:
        def poll(self):
            return 1

    monkeypatch.setattr(update_helper.subprocess, "Popen", lambda *_args, **_kwargs: Exited())
    with pytest.raises(RuntimeError, match="startup"):
        update_helper.apply(package, root, 123, hashlib.sha256(payload).hexdigest())
    assert json.loads((root / "current.json").read_text()) == {"version": "0.5.0"}
    assert not (root / "versions" / "0.6.0").exists()




@pytest.mark.parametrize("package_bytes", [None, b"tampered package"])
def test_update_preflight_failure_relaunches_old_agent_without_changing_pointer(
        monkeypatch, tmp_path, package_bytes):
    root = tmp_path / "install"
    (root / "versions" / "0.5.0").mkdir(parents=True)
    (root / "versions" / "0.5.0" / "Gaze.exe").write_bytes(b"old")
    (root / "GazeLauncher.exe").write_bytes(b"launcher")
    pointer = root / "current.json"
    pointer.write_text('{"version":"0.5.0"}', encoding="utf-8")
    original_pointer = pointer.read_bytes()
    package = tmp_path / "gaze-agent-0.6.0-windows-x64.zip"
    if package_bytes is not None:
        package.write_bytes(package_bytes)
    monkeypatch.setattr(update_helper, "_show_failure", lambda *_args: None)
    launches = []
    monkeypatch.setattr(update_helper.subprocess, "Popen",
                        lambda args, **kwargs: launches.append((args, kwargs)))
    with pytest.raises(ValueError):
        update_helper.apply(package, root, 123, "0" * 64)
    assert pointer.read_bytes() == original_pointer
    assert launches and launches[0][0][0] == str(root / "GazeLauncher.exe")

