<#
.SYNOPSIS
  TECH GAMER AI CASTER — one-shot Windows setup (venv + extras + doctor check).
.DESCRIPTION
  Run from repo root in PowerShell:
      powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1
  Options:
      -Launch     launch the desktop app after setup
      -Extras     pip extras to install (default: desktop,vision,obs,tts,audio)
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1 -Launch
#>
param(
    [switch]$Launch,
    [string]$Extras = "desktop,vision,obs,tts,audio"
)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

Write-Host "== TECH GAMER AI CASTER — Windows setup ==" -ForegroundColor Cyan

# 1) Python (prefer the py launcher, fall back to python on PATH)
$Py = $null
if (Get-Command py -ErrorAction SilentlyContinue) { $Py = "py -3.11" }
elseif (Get-Command python -ErrorAction SilentlyContinue) { $Py = "python" }
if (-not $Py) {
    Write-Host "Python 3.10+ nahi mila. https://www.python.org/downloads/ se install karo (install ke time 'Add to PATH' tick karo), phir dobara chalao." -ForegroundColor Red
    exit 1
}
Write-Host "Python launcher: $Py"
Invoke-Expression "$Py --version"

# 2) Virtual environment
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating .venv ..."
    Invoke-Expression "$Py -m venv .venv"
    if ($LASTEXITCODE -ne 0) { Write-Host ".venv creation failed (purani .venv adhi bani ho toh delete karke dobara chalao)." -ForegroundColor Red; exit 1 }
}
& ".venv\Scripts\python.exe" -m pip install --upgrade pip

# 3) Package + extras
Write-Host "Installing TECH GAMER AI CASTER with extras: $Extras"
& ".venv\Scripts\python.exe" -m pip install -e ".[$Extras]"
if ($LASTEXITCODE -ne 0) { Write-Host "pip install failed — network/upar wale error dekho." -ForegroundColor Red; exit 1 }

# 4) Local config copy (secrets yahan kabhi nahi — sirf settings)
if (-not (Test-Path "config\local.toml")) {
    Copy-Item "config\default.toml" "config\local.toml"
    Write-Host "config\local.toml created from defaults (editable)."
}

# 5) Doctor check
Write-Host "== Environment check =="
& ".venv\Scripts\python.exe" -m tech_gamer_caster doctor

Write-Host ""
Write-Host "Setup done. Next steps:" -ForegroundColor Green
Write-Host "  1) Desktop app:   .venv\Scripts\tgac-desktop.exe   (ya double-click scripts\run_desktop.bat)"
Write-Host "  2) Web rehearsal: .venv\Scripts\python.exe -m tech_gamer_caster web --port 8080"
Write-Host "  3) Groq key (optional):  `$env:GROQ_API_KEY = '...'`  phir config\local.toml mein llm_provider = 'groq'"
Write-Host "  4) OBS: Tools > WebSocket Settings enable (port 4455) + `$env:OBS_PASSWORD` set karo."
Write-Host "  5) .exe banana:   scripts\build_exe.bat"

if ($Launch) {
    Write-Host "Launching desktop app ..."
    & ".venv\Scripts\tgac-desktop.exe"
}
