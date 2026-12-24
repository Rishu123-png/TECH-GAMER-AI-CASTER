"""Build the Windows desktop .exe with PyInstaller.

  python scripts/build_exe.py            # build → dist/TECH-GAMER-AI-CASTER/
  python scripts/build_exe.py --dry-run  # print the command, build nothing
  python scripts/build_exe.py --clean    # wipe build/ + dist/ first

Prereqs (inside .venv):  pip install -e ".[desktop,vision,obs,tts,audio,packaging]"
Must run on the target OS (PyInstaller does not cross-compile): build on Windows for Windows.
"""
from __future__ import annotations

import argparse
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "packaging" / "tech_gamer_caster.spec"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--clean", action="store_true")
    args = ap.parse_args(argv)

    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(SPEC)]
    if args.dry_run:
        print("DRY RUN — would execute:\n  " + " ".join(cmd))
        print(f"spec exists: {SPEC.is_file()}  ({SPEC})")
        print(f"PyInstaller installed: {importlib.util.find_spec('PyInstaller') is not None}")
        print(f"PySide6 installed: {importlib.util.find_spec('PySide6') is not None}")
        print("output will be: dist/TECH-GAMER-AI-CASTER/TECH-GAMER-AI-CASTER.exe")
        return 0

    if importlib.util.find_spec("PyInstaller") is None:
        print("PyInstaller is not installed. Inside your venv run:\n"
              '  pip install -e ".[packaging]"\nthen re-run this script.', file=sys.stderr)
        return 2
    if importlib.util.find_spec("PySide6") is None:
        print("PySide6 is not installed (desktop app needs it). Run:\n"
              '  pip install -e ".[desktop]"\nthen re-run.', file=sys.stderr)
        return 2
    if args.clean:
        for name in ("build", "dist"):
            target = ROOT / name
            if target.is_dir():
                shutil.rmtree(target)
                print(f"cleaned {target}")
    print(f"Building with: {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=ROOT)
    exe = ROOT / "dist" / "TECH-GAMER-AI-CASTER" / "TECH-GAMER-AI-CASTER.exe"
    if result.returncode == 0 and exe.is_file():
        print(f"\nDONE → {exe}\nZip the whole dist/TECH-GAMER-AI-CASTER folder to share/install.")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
