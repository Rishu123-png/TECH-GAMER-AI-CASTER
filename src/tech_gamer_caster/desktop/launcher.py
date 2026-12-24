"""Safe desktop entry point: friendly message when PySide6 is missing.

Used by the `tgac-desktop` console script and packaging/desktop_entry.py,
so importing the Qt-heavy main_window module never happens without Qt.
"""
from __future__ import annotations

import importlib.util
import sys


def main() -> int:
    if importlib.util.find_spec("PySide6") is None:
        print("PySide6 is not installed. Install the desktop extra:\n"
              '  pip install -e ".[desktop]"\n'
              "Windows par chaho toh:  scripts\\setup_windows.bat", file=sys.stderr)
        return 2
    from .main_window import main as window_main
    return window_main()


if __name__ == "__main__":
    raise SystemExit(main())
