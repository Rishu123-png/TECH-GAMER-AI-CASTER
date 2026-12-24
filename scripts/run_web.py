"""Web rehearsal dashboard helper:  python scripts/run_web.py [--port 8080]"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tech_gamer_caster.cli import main  # noqa: E402

if __name__ == "__main__":
    port = sys.argv[sys.argv.index("--port") + 1] if "--port" in sys.argv else "8080"
    raise SystemExit(main(["web", "--port", port]))
