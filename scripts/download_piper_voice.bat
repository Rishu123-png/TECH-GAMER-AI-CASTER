@echo off
REM Piper offline realistic voice download (binary + Hindi/English .onnx voice)
cd /d "%~dp0.."
powershell -ExecutionPolicy Bypass -File "scripts\download_piper_voice.ps1" %*
if errorlevel 1 pause
