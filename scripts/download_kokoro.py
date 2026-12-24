"""Download + verify Kokoro-82M weights/voices locally (one-time, ~330MB).

  python scripts/download_kokoro.py [--dir models/kokoro] [--skip-download]

What it does:
  1. Checks the interpreter: kokoro/misaki require Python >=3.10,<3.13.
     On 3.14+ it stops with an explanation (use a Python 3.12 venv —
     see scripts/install_kokoro.bat).
  2. Downloads the official snapshot `hexgrad/Kokoro-82M` into the local
     models dir (gitignored) via huggingface_hub.
  3. Integrity-checks: the weights file SHA256 must match the published
     v1.0 hash, and the voice packs used by default must exist.
  4. Prints licence info.

After this, point the app at the local copy offline by setting in
config [audio]:  kokoro_model_path = "models/kokoro"
Licences: kokoro package + Kokoro-82M weights — Apache-2.0.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

REPO_ID = "hexgrad/Kokoro-82M"
# Published v1.0 weights SHA256 (model card "Model Facts").
PUBLISHED_MODEL_SHA256 = "496dba118d1a58f5f3db2efc88dbdc216e0483fc89fe6e47ee1f2c53f18ad1e4"
MODEL_CANDIDATES = ("kokoro-v1_0.pth", "model.pth", "pytorch_model.bin", "model.safetensors")
REQUIRED_VOICES = ("af_heart", "am_michael", "hf_alpha", "hm_omega")


def python_ok(version: tuple[int, ...]) -> bool:
    return (3, 10) <= version[:2] < (3, 13)


def sha256_of(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def find_model_file(root: Path) -> Path | None:
    for name in MODEL_CANDIDATES:
        hits = sorted(root.rglob(name))
        if hits:
            return hits[0]
    return None


def verify_install(root: Path, expected_sha256: str = PUBLISHED_MODEL_SHA256) -> dict:
    """Integrity report for a downloaded Kokoro snapshot dir."""
    root = Path(root)
    report: dict = {"root": str(root), "ok": False, "checks": [], "model_file": None}
    model = find_model_file(root) if root.is_dir() else None
    if model is None:
        report["checks"].append("weights file NOT FOUND (kokoro-v1_0.pth/model.pth/…)")
        return report
    report["model_file"] = str(model)
    digest = sha256_of(model)
    match = digest.lower() == expected_sha256.lower()
    report["checks"].append(
        f"weights sha256 {'MATCHES' if match else 'MISMATCH'} published v1.0 hash"
        + ("" if match else f" (got {digest[:12]}…, expected {expected_sha256[:12]}…)"))
    voices_ok = True
    for voice in REQUIRED_VOICES:
        found = list(root.rglob(f"{voice}.pt"))
        if not found:
            voices_ok = False
            report["checks"].append(f"voice pack missing: {voice}.pt")
    if voices_ok:
        report["checks"].append(f"default voice packs present: {', '.join(REQUIRED_VOICES)}")
    report["ok"] = bool(match and voices_ok)
    return report


def download_snapshot(dest: Path) -> Path:
    from huggingface_hub import snapshot_download
    dest.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {REPO_ID} → {dest} (one-time, ~330MB)…")
    path = snapshot_download(repo_id=REPO_ID, local_dir=str(dest))
    return Path(path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dir", default="models/kokoro", help="local models directory (gitignored)")
    ap.add_argument("--skip-download", action="store_true",
                    help="only verify an existing download")
    args = ap.parse_args(argv)
    dest = Path(args.dir)

    if not python_ok(sys.version_info):
        print(f"ERROR: Python {sys.version_info.major}.{sys.version_info.minor} is not supported "
              "by kokoro/misaki (need >=3.10,<3.13).", file=sys.stderr)
        print("Fix: create a Python 3.12 venv — scripts\\install_kokoro.bat does this "
              "automatically when the py launcher has 3.12.", file=sys.stderr)
        return 2
    try:
        import huggingface_hub  # noqa: F401
    except ImportError:
        print("ERROR: huggingface_hub not installed — run scripts\\install_kokoro.bat first "
              "(pip install -e \".[kokoro]\").", file=sys.stderr)
        return 2

    if not args.skip_download:
        download_snapshot(dest)
    report = verify_install(dest)
    print(f"\nKokoro local install: {dest}")
    for check in report["checks"]:
        print(f"  - {check}")
    print("Licences: kokoro + Kokoro-82M weights — Apache-2.0 (see docs/KOKORO_SETUP.md).")
    if report["ok"]:
        print("OK — set kokoro_model_path = \"models/kokoro\" in [audio] config "
              "to run fully offline.")
        return 0
    print("INTEGRITY: FAILED — do not use this copy; re-download.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
