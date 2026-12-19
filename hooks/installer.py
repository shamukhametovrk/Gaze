"""Use the agent build version for Windows installer links."""
from pathlib import Path
from runpy import run_path


def on_page_markdown(markdown, **kwargs):
    marker = "/releases#installer-windows"
    if marker not in markdown:
        return markdown
    source = Path(__file__).resolve().parents[1] / "windows_agent" / "version.py"
    version = run_path(str(source))["VERSION"]
    return markdown.replace(marker, f"/releases/download/agent-v{version}/Gaze-Setup-{version}-x64.exe")
