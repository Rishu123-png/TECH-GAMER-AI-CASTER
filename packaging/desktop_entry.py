"""PyInstaller entry point for the TECH GAMER AI CASTER desktop app.

In the frozen .exe this file is the entry script (PyInstaller resolves
PySide6 etc. from the build environment). In dev mode it also works:
it adds the repo's src/ to sys.path when run from a checkout.
"""
import sys
from pathlib import Path

_here = Path(__file__).resolve()
for _candidate in (_here.parents[1] / "src", _here.parent / "src"):
    if _candidate.is_dir() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

from tech_gamer_caster.desktop.launcher import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
