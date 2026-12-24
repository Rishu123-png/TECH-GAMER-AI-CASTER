@echo off
REM TECH GAMER AI CASTER — double-click Windows setup (venv + deps + doctor)
cd /d "%~dp0.."
powershell -ExecutionPolicy Bypass -File "scripts\setup_windows.ps1" %*
if errorlevel 1 pause
