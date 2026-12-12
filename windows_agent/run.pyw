"""Double-clickable Windows launcher (pythonw run.pyw)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from windows_agent.app import main

if __name__ == "__main__":
    health_file = None
    if "--update-health-file" in sys.argv:
        index = sys.argv.index("--update-health-file")
        if index + 1 < len(sys.argv):
            health_file = sys.argv[index + 1]
    main(background="--background" in sys.argv[1:], update_health_file=health_file)
