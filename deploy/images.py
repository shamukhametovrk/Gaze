"""Track Docker references owned by this installation across updates and uninstalls."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

_REFERENCE = re.compile(
    r"(?:ghcr\.io/shamukhametovrk/gaze-api|clickhouse/clickhouse-server)@sha256:[0-9a-f]{64}"
)


def _docker(*args: str) -> str:
    result = subprocess.run(["docker", *args], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"Docker failed: {args[0]}")
    return result.stdout.strip()


def _exists(ref: str) -> bool:
    result = subprocess.run(["docker", "image", "inspect", ref, "--format", "{{.Id}}"],
                            capture_output=True, text=True)
    if result.returncode and "no such image" not in result.stderr.lower() and "no such object" not in result.stderr.lower():
        raise RuntimeError(result.stderr.strip() or "Cannot inspect Docker image")
    return result.returncode == 0


def pull(config: Path, ref: str) -> None:
    if not _REFERENCE.fullmatch(ref):
        raise ValueError(f"Unexpected image reference: {ref}")
    if _exists(ref):
        return
    print(f"Pulling {ref}", file=sys.stderr, flush=True)
    _docker("pull", ref)
    with (config / "managed-images").open("a", encoding="ascii") as ledger:
        ledger.write(ref + "\n")


def remove_owned(config: Path, current_api: str) -> list[str]:
    ledger = config / "managed-images"
    refs = set(ledger.read_text(encoding="ascii").splitlines()) if ledger.exists() else set()
    # Older source installations built this tag locally without an ownership file.
    if current_api == "gaze-api:local":
        refs.add(current_api)
    errors = []
    for ref in sorted(refs):
        if not _REFERENCE.fullmatch(ref) and ref != "gaze-api:local":
            errors.append(f"Invalid managed image reference: {ref}")
            continue
        try:
            if not _exists(ref):
                continue
            image_id = _docker("image", "inspect", ref, "--format", "{{.Id}}")
            if _docker("ps", "-aq", "--filter", f"ancestor={image_id}"):
                print(f"Keeping shared image used by another container: {ref}")
                continue
            _docker("image", "rm", ref)
        except RuntimeError as exc:
            errors.append(f"{ref}: {exc}")
    return errors
