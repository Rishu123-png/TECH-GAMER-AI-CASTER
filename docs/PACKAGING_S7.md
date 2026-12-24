# S7 — Windows Packaging Status

**Gate (per approved plan): packaging is only *release-verified* after
the core passes recorded-footage evaluation (S6 with real data) and the
built `.exe` is launched on the user's Windows PC. Until then, status
is "inputs ready, build unverified" — never "installer works".**

## What's ready (verified in-repo)

- `packaging/tech_gamer_caster.spec` — PyInstaller onedir build
  (GUI subsystem, no console), bundles `config/default.toml` and
  `web/dashboard.html`.
- `packaging/desktop_entry.py` — frozen entry point → desktop launcher.
- `scripts/build_exe.py` — build driver (`--dry-run`, `--clean`);
  refuses with guidance when PyInstaller/PySide6 are missing.
- `scripts/check_packaging.py` — preflight: required files exist,
  spec datas inputs present, entry + sources byte-compile, deps and
  host-OS notes. Exit 0 = inputs valid (not "exe works").
- Frozen-app config lookup: when `sys.frozen`, config candidates include
  `config/` next to the exe and under `_internal/` (PyInstaller 6
  onedir layout), so launching from any CWD still finds defaults.

## Build procedure (Windows, when the gate opens)

```bat
setup_windows.bat
.venv\Scripts\activate
python scripts\check_packaging.py
python scripts\build_exe.py --clean
:: output: dist\TECH-GAMER-AI-CASTER\TECH-GAMER-AI-CASTER.exe (folder build — zip whole folder)
```

Then smoke-test the `.exe` itself: launch, open OBS Input page, check
Vision Readout with a recorded file, test a voice, emergency-stop.
Record results in this file before calling packaging done.

## Blocked on

1. **S6 real-footage pass** — needs labelled recorded match from the
   user's PC (see `docs/EVALUATION_S6.md`).
2. **Windows build machine** — PyInstaller does not cross-compile; the
   sandbox (Linux, no PySide6/PyInstaller) cannot produce or verify
   the `.exe`.

## Known unverified items

- Qt plugin loading inside the frozen build (folder mode chosen to
  reduce this risk).
- Optional extras (`.[vision]`, `.[audio]`, `.[tts]`, `.[obs]`) must be
  installed in the build venv or those features degrade inside the exe
  exactly as they do from source (honest simulated/unavailable paths).
