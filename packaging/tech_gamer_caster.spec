# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec — TECH GAMER AI CASTER desktop .exe (Windows).

Build (from repo root, inside the venv with .[desktop,vision,obs,tts,audio,packaging]):
    python scripts/build_exe.py
    # or directly:  pyinstaller --noconfirm --clean packaging/tech_gamer_caster.spec

Output: dist/TECH-GAMER-AI-CASTER/TECH-GAMER-AI-CASTER.exe
(folder mode — more reliable for Qt plugins than onefile; zip the folder to share).
"""
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # noqa: F821 (SPECPATH provided by PyInstaller)
SRC = os.path.join(ROOT, "src")

datas = [
    (os.path.join(ROOT, "config", "default.toml"), "config"),
    (os.path.join(ROOT, "src", "tech_gamer_caster", "web", "dashboard.html"),
     "tech_gamer_caster/web"),
]

a = Analysis(
    [os.path.join(SPECPATH, "desktop_entry.py")],  # noqa: F821
    pathex=[SRC],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "tech_gamer_caster.desktop.main_window",
        "tech_gamer_caster.web.server",
        # Lazy-imported provider modules (function-level imports are found
        # by analysis, but listing our own modules is free insurance).
        # NOTE: torch/kokoro are NOT bundled by default — the frozen exe
        # degrades Kokoro to its Piper fallback unless the build env
        # installed .[kokoro] (see docs/KOKORO_SETUP.md).
        "tech_gamer_caster.audio.kokoro_tts",
        "tech_gamer_caster.audio.hinglish_text",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib"],
    noarchive=False,
)

pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TECH-GAMER-AI-CASTER",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # GUI app on Windows (no console window)
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="TECH-GAMER-AI-CASTER",
)
