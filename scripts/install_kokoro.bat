@echo off
rem =====================================================================
rem  TECH GAMER AI CASTER - Kokoro-82M local neural TTS installer
rem
rem  IMPORTANT (verified Dec 2026): kokoro 0.9.4 + misaki require
rem  Python >=3.10,<3.13. Python 3.14 CANNOT install Kokoro today.
rem  This script uses Python 3.12 (py launcher) when available and
rem  stops with instructions otherwise. Do NOT use
rem  --ignore-requires-python as a workaround.
rem =====================================================================
setlocal
cd /d "%~dp0.."

rem --- pick a supported interpreter -----------------------------------
set "PYCMD="
py -3.12 --version >nul 2>&1 && set "PYCMD=py -3.12"
if not defined PYCMD python --version >nul 2>&1 && set "PYCMD=python"
if not defined PYCMD (
  echo ERROR: Python 3.12 not found. Install it from python.org
  echo ^(tick "py launcher"^), then re-run this script.
  pause
  exit /b 2
)

%PYCMD% -c "import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] < (3,13) else 1)"
if errorlevel 1 (
  echo.
  echo ERROR: "%PYCMD%" is Python ^ version ^>= 3.13 — Kokoro/misaki do not support it yet.
  echo Fix: install Python 3.12 ^(python.org^), or wait for a kokoro release
  echo      that allows Python 3.14, then re-run this script.
  %PYCMD% --version
  pause
  exit /b 2
)
echo Using interpreter:
%PYCMD% --version

rem --- virtualenv -------------------------------------------------------
if not exist ".venv\Scripts\python.exe" (
  echo Creating .venv ...
  %PYCMD% -m venv .venv
  if errorlevel 1 (
    echo ERROR: venv creation failed.
    pause
    exit /b 1
  )
)

echo Installing Kokoro extra ^(torch is large — first install takes a while^) ...
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -e ".[kokoro,audio]"
if errorlevel 1 (
  echo ERROR: pip install failed — check internet connection and Python version above.
  pause
  exit /b 1
)

rem --- model download + integrity check --------------------------------
echo.
echo Downloading Kokoro-82M weights ^(~330MB, one-time^) and verifying integrity ...
.venv\Scripts\python scripts\download_kokoro.py
if errorlevel 1 (
  echo.
  echo Model download/verification failed. Re-run: .venv\Scripts\python scripts\download_kokoro.py
  pause
  exit /b 1
)

echo.
echo =====================================================================
echo  Kokoro installed. Next steps:
echo  1. espeak-ng install karo ^(misaki fallback ke liye^):
echo     https://github.com/espeak-ng/espeak-ng/releases  ^(latest *.msi^)
echo  2. App Settings mein Voice Provider = kokoro select karo,
echo     config [audio] mein: kokoro_model_path = "models/kokoro"
echo  3. Demo samples sunne ke liye:
echo     .venv\Scripts\python scripts\kokoro_demo.py
echo =====================================================================
pause
