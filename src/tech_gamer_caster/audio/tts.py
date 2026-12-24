"""TTS providers behind one interface: ``speak(text, profile)``.

* ``NullTTS`` (default/dev) — simulates speech timing, produces no sound.
  The dashboard labels this SIMULATED so nobody mistakes it for live audio.
* ``WindowsSAPITTS`` — Windows System.Speech via PowerShell; no cloud,
  works offline on the streamer's Windows laptop.
* ``EdgeTTSProvider`` — optional `edge-tts` package (Microsoft neural
  voices incl. hi-IN) generating mp3s; playback handled by the mixer
  callback if sounddevice is installed, otherwise files land in
  ``data/tts/`` for inspection.

No provider is hardcoded into the engine — swap via Audio Settings.
"""
from __future__ import annotations

import asyncio
import subprocess
import sys
import time
from abc import ABC, abstractmethod
from pathlib import Path

from ..logging_setup import get_logger
from ..models import CasterProfile

log = get_logger(__name__)


class TTSProvider(ABC):
    name = "base"
    simulated = False

    @abstractmethod
    def speak(self, text: str, profile: CasterProfile, master_volume: float) -> bool:
        """Speak one line. Must block until done (queue guarantees sequencing)."""
        raise NotImplementedError


class NullTTS(TTSProvider):
    name = "null"
    simulated = True

    def speak(self, text: str, profile: CasterProfile, master_volume: float) -> bool:
        log.info("[simulated TTS %s @vol %.2f] %s", profile.caster_id,
                 profile.volume * master_volume, text)
        return True


class WindowsSAPITTS(TTSProvider):
    name = "windows"

    def speak(self, text: str, profile: CasterProfile, master_volume: float) -> bool:
        if sys.platform != "win32":
            log.warning("Windows SAPI TTS requested on non-Windows OS; simulating")
            return NullTTS().speak(text, profile, master_volume)
        rate = max(-10, min(10, int(round((profile.speed - 1.0) * 10))))
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.Rate = {rate}; $s.Volume = {int(max(0, min(100, profile.volume * master_volume * 100)))}; "
            "$s.Speak(%s)"
        ) % _ps_quote(text)
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", script],
                           capture_output=True, text=True, timeout=60, check=False)
            return True
        except Exception as exc:
            log.warning("Windows SAPI TTS failed: %s", exc)
            return False


class EdgeTTSProvider(TTSProvider):
    name = "edge"

    def __init__(self, out_dir: str = "data/tts"):
        self.out_dir = Path(out_dir)

    def speak(self, text: str, profile: CasterProfile, master_volume: float) -> bool:
        try:
            import edge_tts  # optional dep
        except ImportError:
            log.warning("edge-tts not installed (pip install -e .[tts]); simulating speech")
            return NullTTS().speak(text, profile, master_volume)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        voice = profile.voice_id or "hi-IN-MadhuNeural"
        rate = f"{int(round((profile.speed - 1.0) * 100)):+d}%"
        out = self.out_dir / f"{profile.caster_id}_{int(time.time()*1000)}.mp3"
        try:
            asyncio.run(edge_tts.Communicate(text, voice, rate=rate).save(str(out)))
        except Exception as exc:
            log.warning("edge-tts failed for %s: %s", voice, exc)
            return False
        log.info("edge-tts wrote %s (voice=%s) — playback via default output in desktop build", out, voice)
        return True


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def build_tts_provider(name: str) -> TTSProvider:
    return {"null": NullTTS(), "windows": WindowsSAPITTS(), "edge": EdgeTTSProvider()}.get(
        (name or "null").lower(), NullTTS())
