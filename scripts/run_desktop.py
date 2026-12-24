"""Windows desktop launch helper:  python scripts/run_desktop.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tech_gamer_caster.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(["desktop"]))
