@echo off
REM TECH GAMER AI CASTER — build Windows .exe via PyInstaller (needs packaging extra)
cd /d "%~dp0.."
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" scripts\build_exe.py %*
) else (
  python scripts\build_exe.py %*
)
if errorlevel 1 pause
