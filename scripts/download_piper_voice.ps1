<#
.SYNOPSIS
  Piper offline neural voice download karne wala script (ElevenLabs-jaisi realistic awaaz, bina internet/key ke).
.DESCRIPTION
  1) Piper Windows binary GitHub release se tools\piper\ mein download+extract karta hai.
  2) Ek voice model (.onnx) download karta hai — pehle Hindi (hi_IN) try karta hai,
     na mile toh English (en_US-lessac-medium, confirmed voice). Dono HuggingFace
     rhasspy/piper-voices repo se aate hain.
  3) config snippet print karta hai — copy karke config\local.toml mein lagao,
     ya desktop app ke Audio Studio mein voice path bhar do.

  Usage (repo root se):
      powershell -ExecutionPolicy Bypass -File scripts\download_piper_voice.ps1
      powershell -ExecutionPolicy Bypass -File scripts\download_piper_voice.ps1 -English    # sirf English voice
.NOTES
  Agar Hindi voice ka file-naam badal gaya ho toh script khud bol dega —
  https://github.com/rhasspy/piper/blob/master/VOICES.md par latest naam dekho,
  aur -VoiceUrl parameter se apna URL de do.
#>
param(
    [switch]$English,
    [string]$VoiceUrl = ""
)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

$ToolsDir = "tools\piper"
$VoicesDir = "voices"
New-Item -ItemType Directory -Force -Path $ToolsDir, $VoicesDir | Out-Null

# 1) Piper binary (GitHub release)
$PiperExe = Join-Path $ToolsDir "piper.exe"
if (Test-Path $PiperExe) {
    Write-Host "Piper binary already present: $PiperExe" -ForegroundColor DarkGray
} else {
    $ZipUrl = "https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_windows_amd64.zip"
    $Zip = Join-Path $ToolsDir "piper.zip"
    Write-Host "Downloading Piper from GitHub ..."
    Invoke-WebRequest -Uri $ZipUrl -OutFile $Zip
    Expand-Archive -Path $Zip -DestinationPath $ToolsDir -Force
    Remove-Item $Zip -ErrorAction SilentlyContinue
    # release zip kabhi andar folder banata hai, kabhi root mein — exe dhoondho
    $found = Get-ChildItem -Path $ToolsDir -Recurse -Filter "piper.exe" | Select-Object -First 1
    if ($found) { $PiperExe = $found.FullName }
}
Write-Host "Piper: $PiperExe"

# 2) Voice model (.onnx + .json config dono chahiye)
$Candidates = @()
if ($VoiceUrl) { $Candidates += $VoiceUrl }
if (-not $English) {
    $Candidates += "https://huggingface.co/rhasspy/piper-voices/resolve/main/hi/hi_IN/pratham/medium/hi_IN-pratham-medium.onnx"
}
$Candidates += "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx"

$VoiceFile = $null
foreach ($url in $Candidates) {
    $name = Split-Path $url -Leaf
    $dest = Join-Path $VoicesDir $name
    if (Test-Path $dest) { $VoiceFile = $dest; break }
    Write-Host "Trying voice: $url"
    try {
        Invoke-WebRequest -Uri $url -OutFile $dest
        # saath wali .json config bhi chahiye (sample rate etc.)
        Invoke-WebRequest -Uri ($url -replace '\.onnx$', '.onnx.json') -OutFile "$dest.json"
        if ((Test-Path $dest) -and (Test-Path "$dest.json")) { $VoiceFile = $dest; break }
    } catch {
        Write-Host "  (not available: $($_.Exception.Message))" -ForegroundColor Yellow
        Remove-Item $dest, "$dest.json" -ErrorAction SilentlyContinue
    }
}

if (-not $VoiceFile) {
    Write-Host ""
    Write-Host "Voice download nahi hua. Manual tareeka:" -ForegroundColor Yellow
    Write-Host "  1) https://github.com/rhasspy/piper/blob/master/VOICES.md  -> Hindi voice ka naam dekho"
    Write-Host "  2) https://huggingface.co/rhasspy/piper-voices/tree/main/hi/hi_IN se .onnx + .onnx.json download karke voices\ mein rakho"
    Write-Host "  3) Ya pip wala rasta:  .venv\Scripts\pip install piper-tts  (binary ki zaroorat nahi padegi)"
    exit 1
}

Write-Host ""
Write-Host "Voice ready: $VoiceFile" -ForegroundColor Green
Write-Host ""
Write-Host "config\local.toml ke [audio] section mein ye add karo (ya desktop Audio Studio mein path bhar do):"
Write-Host ""
Write-Host 'tts_provider = "piper"'
Write-Host "piper_voice_path = `"$((Resolve-Path $VoiceFile).Path)`""
Write-Host "piper_bin = `"$((Resolve-Path $PiperExe -ErrorAction SilentlyContinue).Path)`""
Write-Host ""
Write-Host "Phir desktop app restart karke Test Voice dabao — ye awaaz offline neural hai, robotic nahi lagegi."
