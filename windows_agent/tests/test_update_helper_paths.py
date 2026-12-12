from pathlib import Path

import pytest

from windows_agent.update_helper import _version_from_asset


@pytest.mark.parametrize("name", [
    "gaze-agent-..-windows-x64.zip",
    "gaze-agent-1..2-windows-x64.zip",
    "gaze-agent-01.2.3-windows-x64.zip",
    "gaze-agent-.1.2-windows-x64.zip",
])
def test_update_helper_rejects_non_semver_asset_versions(name):
    with pytest.raises(ValueError):
        _version_from_asset(Path(name))
