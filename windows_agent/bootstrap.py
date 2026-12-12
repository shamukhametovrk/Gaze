"""Stable per-user launcher. Shortcuts and startup point here across updates."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

STABLE_VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def launch(root: Path | None = None) -> int:
    root = root or Path(sys.executable).resolve().parent
    current_file = root / "current.json"
    try:
        version = json.loads(current_file.read_text(encoding="utf-8"))["version"]
        if not isinstance(version, str) or not STABLE_VERSION.fullmatch(version):
            raise ValueError("bad version")
        app = root / "versions" / version / "Gaze.exe"
        if not app.is_file():
            raise FileNotFoundError(app)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        fallback = root / "fallback.json"
        try:
            version = json.loads(fallback.read_text(encoding="utf-8"))["version"]
            if not isinstance(version, str) or not STABLE_VERSION.fullmatch(version):
                raise ValueError("bad fallback version")
            app = root / "versions" / version / "Gaze.exe"
            if not app.is_file():
                raise FileNotFoundError(app)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise RuntimeError("Gaze has no valid installed version; rerun the installer") from exc
    subprocess.Popen([str(app), *sys.argv[1:]], cwd=str(root), close_fds=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(launch())
