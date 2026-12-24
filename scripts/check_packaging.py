"""S7 packaging preflight — validates that everything the PyInstaller
build needs is present and consistent, WITHOUT building anything.

Run:  python scripts/check_packaging.py [--root PATH]

Exit codes: 0 = packaging inputs valid (build may proceed on Windows),
2 = problems found (missing files / compile errors).

Gate honesty: a passing preflight does NOT mean the .exe works. Per
plan, release packaging is only *verified* after (a) the core passes
recorded-footage evaluation on the user's Windows PC (S6 real data),
and (b) the built .exe is actually launched there. This script checks
inputs only; PyInstaller is never invoked here.
"""
from __future__ import annotations

import argparse
import compileall
import importlib.util
import py_compile
import sys
from pathlib import Path

REQUIRED_FILES = [
    "packaging/tech_gamer_caster.spec",
    "packaging/desktop_entry.py",
    "scripts/build_exe.py",
    "config/default.toml",
    "src/tech_gamer_caster/web/dashboard.html",
    "src/tech_gamer_caster/desktop/launcher.py",
    "src/tech_gamer_caster/desktop/main_window.py",
]

# Modules the frozen app imports lazily (function-level) — PyInstaller's
# analysis normally catches these, but preflight verifies they exist so a
# renamed/moved module failshere instead of at runtime on Windows.
REQUIRED_MODULE_FILES = [
    "src/tech_gamer_caster/audio/credits.py",
    "src/tech_gamer_caster/audio/devices.py",
    "src/tech_gamer_caster/audio/tts.py",
    "src/tech_gamer_caster/capture/adaptive.py",
    "src/tech_gamer_caster/capture/obs_source.py",
    "src/tech_gamer_caster/vision/hud_profiles.py",
    "src/tech_gamer_caster/vision/spectator.py",
    "src/tech_gamer_caster/evaluation.py",
    "src/tech_gamer_caster/brain/groq_commentary.py",
    "src/tech_gamer_caster/audio/kokoro_tts.py",
    "src/tech_gamer_caster/audio/hinglish_text.py",
    "scripts/download_kokoro.py",
    "scripts/kokoro_demo.py",
]


def run_checks(root: Path) -> dict:
    root = Path(root)
    problems: list[str] = []
    notes: list[str] = []

    for rel in REQUIRED_FILES + REQUIRED_MODULE_FILES:
        if not (root / rel).is_file():
            problems.append(f"missing required file: {rel}")

    # Spec must reference existing datas inputs.
    spec_path = root / "packaging" / "tech_gamer_caster.spec"
    if spec_path.is_file():
        spec_text = spec_path.read_text(encoding="utf-8", errors="replace")
        for token, rel in (('"config", "default.toml"', "config/default.toml"),
                           ('"dashboard.html"', "src/tech_gamer_caster/web/dashboard.html")):
            if token not in spec_text:
                problems.append(f"spec no longer bundles {rel} (token {token} not found)")
        if (root / "config" / "default.toml").is_file() and \
                (root / "src/tech_gamer_caster/web/dashboard.html").is_file():
            notes.append("spec datas inputs exist (default.toml + dashboard.html)")

    # Entry point + all sources must byte-compile (catches syntax rot).
    entry = root / "packaging" / "desktop_entry.py"
    if entry.is_file():
        try:
            py_compile.compile(str(entry), doraise=True)
        except Exception as exc:
            problems.append(f"desktop_entry.py does not compile: {exc}")
    src = root / "src" / "tech_gamer_caster"
    if src.is_dir() and not compileall.compile_dir(str(src), quiet=2, maxlevels=4):
        problems.append("some sources under src/tech_gamer_caster failed to compile")

    deps = {
        "PyInstaller": importlib.util.find_spec("PyInstaller") is not None,
        "PySide6": importlib.util.find_spec("PySide6") is not None,
    }
    for name, present in deps.items():
        notes.append(f"{name}: {'installed' if present else 'NOT installed in this env'}")
    if sys.platform != "win32":
        notes.append(f"host OS is {sys.platform!r} — PyInstaller does not cross-compile; "
                     "the .exe must be built on Windows")

    return {
        "root": str(root),
        "ok": not problems,
        "problems": problems,
        "notes": notes,
        "deps": deps,
        "gate": ("release-verified only after S6 passes on REAL recorded footage "
                 "and the built .exe is smoke-tested on Windows; preflight PASS "
                 "means inputs are valid, nothing more"),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    args = ap.parse_args(argv)
    report = run_checks(Path(args.root))
    print(f"packaging preflight: {'OK' if report['ok'] else 'PROBLEMS FOUND'} (root={report['root']})")
    for problem in report["problems"]:
        print(f"  PROBLEM: {problem}")
    for note in report["notes"]:
        print(f"  note: {note}")
    print(f"  gate: {report['gate']}")
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
