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
import importlib.util
import json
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
        played = play_audio_file(out, profile.volume * master_volume)
        if not played:
            log.warning("edge-tts audio saved to %s but NOT played (no playback backend). "
                        "Install: pip install -e \".[audio]\"  (sounddevice+soundfile), "
                        "ya Audio Studio mein TTS provider 'windows' rakho.", out)
        return played


def play_audio_file(path, volume: float = 0.9, output_device=None) -> bool:
    """Play a generated audio file through the best available backend.

    Chain: sounddevice+soundfile (proper, volume-scaled, blocking so the
    queue stays sequential) → Windows default player (os.startfile) →
    False with a clear hint. Returns True only if audio actually played.

    ``output_device`` (S4): int index | name substring | None. Resolved
    through audio.devices (settings > env > UI selection > system
    default) and passed to sounddevice so commentary can be routed
    ONLY to the device OBS captures.
    """
    path = Path(path)
    if not path.is_file():
        return False
    device = None
    try:
        from .devices import resolve_output_device
        device = resolve_output_device(output_device)
    except Exception:
        device = None
    try:
        import sounddevice as sd  # optional dep
        import soundfile as sf  # optional dep
        data, samplerate = sf.read(str(path), dtype="float32")
        if getattr(data, "ndim", 1) > 1:
            data = data.mean(axis=1)
        if device is not None:
            sd.play(data * max(0.0, min(1.0, float(volume))), samplerate, device=device)
        else:
            sd.play(data * max(0.0, min(1.0, float(volume))), samplerate)
        sd.wait()
        return True
    except ImportError:
        pass
    except Exception as exc:
        log.warning("sounddevice playback failed (%s); trying fallback", exc)
    if sys.platform == "win32":
        try:
            import os
            os.startfile(str(path))  # noqa: S606 - user-generated file in our data dir
            log.info("playing via Windows default player: %s", path)
            return True
        except Exception as exc:
            log.warning("Windows default-player fallback failed: %s", exc)
    return False


def playback_available() -> bool:
    """True if a real (non-simulated) playback backend is importable/available."""
    if sys.platform == "win32":
        return True  # Windows SAPI path works without extra deps
    try:
        import sounddevice  # noqa: F401
        import soundfile  # noqa: F401
        return True
    except ImportError:
        return False


def tts_diagnostics(provider_name: str) -> dict:
    """Human-actionable voice status for dashboards (why no sound, how to fix)."""
    name = (provider_name or "null").lower()
    if name == "null":
        hint = ("SIMULATED voice — koi sound device use nahi hota, isliye awaaz NAHI aayegi. "
                "Real voice ke liye: Windows par TTS provider 'windows' (offline SAPI) ya 'edge' "
                "(pip install -e \".[tts,audio]\"); web preview mein browser-voice toggle ON karo.")
        simulated = True
    elif name == "windows" and sys.platform != "win32":
        hint = "Windows SAPI sirf Windows par bolta hai; is OS par simulated chal raha hai."
        simulated = True
    elif name == "edge" and not playback_available():
        hint = ("Edge voices mp3 banati hain lekin playback backend missing hai. "
                "Install: pip install -e \".[audio]\" (sounddevice+soundfile).")
        simulated = False
    elif name == "elevenlabs":
        hint = ("ElevenLabs realistic cloud voice — Settings mein ElevenLabs key paste karo "
                "(voice_id har caster par set karo). Key bina ye simulated chalega.")
        simulated = False  # becomes real the moment a key is configured; speak() warns otherwise
    elif name == "piper":
        hint = ("Piper offline neural voice — voice .onnx file chahiye (scripts/download_piper_voice.bat). "
                "File bina ye simulated chalega.")
        simulated = False
    elif name == "kokoro":
        from .kokoro_tts import kokoro_environment
        env = kokoro_environment()
        if not env["python_supported"]:
            hint = (f"Kokoro Python {env['python']} par NAHI chalega — kokoro/misaki "
                    ">=3.10,<3.13 chahiye. Python 3.12 venv banao (scripts\\install_kokoro.bat).")
        elif not env["kokoro_installed"]:
            hint = ("Kokoro local neural voice install nahi hai — scripts\\install_kokoro.bat "
                    "chalao (Python 3.12 venv), phir pehli baar ~330MB model download hoga.")
        else:
            hint = ("Kokoro offline neural voice ready hai (pehli line par model load hoga, "
                    "phir offline chalega). Roman Hinglish quality listening test pending hai.")
        simulated = False
    else:
        hint = "Real voice output active hai — test button par awaaz aani chahiye."
        simulated = False
    return {"provider": name, "simulated": simulated,
            "playback_available": playback_available(), "hint": hint}


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


class ElevenLabsProvider(TTSProvider):
    """ElevenLabs realistic cloud voices (Hindi+English multilingual model).

    Key comes from the secure store / ELEVENLABS_API_KEY env (Settings UI),
    never from config files. voice_id is per-caster (Commentators page) —
    e.g. Rachel `21m00Tcm4TlvDq8ikWAM`, Adam `pNInz6obpgDQGcFmaJgB`,
    Bella `EXAVITQu4vr4xnSDxMaL`. Without a key it simulates + warns once.
    """
    name = "elevenlabs"
    API_ROOT = "https://api.elevenlabs.io/v1"

    def __init__(self, api_key: str | None = None, model: str = "eleven_multilingual_v2",
                 out_dir: str = "data/tts", http_post=None, credit_tracker=None,
                 fallback=None, cache_dir: str | None = None):
        self.api_key = api_key
        self.model = model or "eleven_multilingual_v2"
        self.out_dir = Path(out_dir)
        self.http_post = http_post  # injectable for offline tests: (url, headers, payload)->bytes
        self._warned_no_key = False
        # S2 credit control: budget gate + usage recording (optional so
        # direct construction in tests stays simple), local fallback
        # provider (Piper) used instead of ever silently overspending,
        # and an mp3 cache so identical lines are never re-billed.
        self.credit_tracker = credit_tracker
        self.fallback = fallback
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.cache_hits = 0
        self.fallback_uses = 0

    def _post(self, url: str, headers: dict, payload: dict) -> bytes:
        if self.http_post is not None:
            return self.http_post(url, headers, payload)
        import urllib.request
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read()

    def _fallback_speak(self, text, profile, master_volume, reason: str) -> bool:
        """Local fallback (Piper if configured, else simulated). Counted
        and logged — a fallback is never silent about itself."""
        self.fallback_uses += 1
        log.warning("ElevenLabs unavailable (%s) — using %s voice for caster %s",
                    reason, (self.fallback.name if self.fallback else "simulated"),
                    profile.caster_id)
        if self.fallback is not None:
            return self.fallback.speak(text, profile, master_volume)
        return NullTTS().speak(text, profile, master_volume)

    def _resolve_voice(self, profile) -> str:
        voice = (getattr(profile, "elevenlabs_voice_id", "") or "").strip()
        if not voice:
            voice = (profile.voice_id or "").strip()
        if not voice or voice.startswith("hi-IN-"):
            voice = "21m00Tcm4TlvDq8ikWAM"  # Rachel (warm female, multilingual model)
            log.info("ElevenLabs: no valid voice_id for caster %s, using default Rachel", profile.caster_id)
        return voice

    def _cache_path(self, voice: str, profile, text: str, stability: float, similarity: float, speed: float):
        if self.cache_dir is None:
            return None
        import hashlib
        key_src = f"{voice}|{self.model}|{stability}|{similarity}|{speed}|{text}"
        return self.cache_dir / (hashlib.sha256(key_src.encode()).hexdigest()[:32] + ".mp3")

    def speak(self, text: str, profile: CasterProfile, master_volume: float) -> bool:
        if not self.api_key:
            if not self._warned_no_key:
                log.warning("ElevenLabs provider selected but no API key configured "
                            "(Settings → ElevenLabs key paste karo); simulating speech")
                self._warned_no_key = True
            return self._fallback_speak(text, profile, master_volume, "no API key")
        voice = self._resolve_voice(profile)
        stability = float(getattr(profile, "elevenlabs_stability", 0.5) or 0.5)
        similarity = float(getattr(profile, "elevenlabs_similarity", 0.75) or 0.75)
        speed = max(0.7, min(1.2, float(profile.speed or 1.0)))
        # Cache first: identical approved lines are never re-billed.
        cache_path = self._cache_path(voice, profile, text, stability, similarity, speed)
        if cache_path is not None and cache_path.exists():
            self.cache_hits += 1
            if self.credit_tracker is not None:
                self.credit_tracker.record(profile.caster_id, text, cache_hit=True)
            log.info("ElevenLabs cache hit for caster %s (%s)", profile.caster_id, cache_path.name)
            return play_audio_file(cache_path, profile.volume * master_volume)
        # Budget gate BEFORE any spend: hard stop at exhaustion.
        if self.credit_tracker is not None:
            ok, est = self.credit_tracker.can_afford(profile.caster_id, text)
            if not ok:
                return self._fallback_speak(
                    text, profile, master_volume,
                    f"session credit budget exhausted (needs ~{est} more)")
        url = f"{self.API_ROOT}/text-to-speech/{voice}"
        payload = {
            "text": text,
            "model_id": self.model,
            "voice_settings": {
                "stability": stability, "similarity_boost": similarity,
                "speed": speed,
            },
        }
        headers = {"xi-api-key": self.api_key, "Content-Type": "application/json",
                   "Accept": "audio/mpeg"}
        try:
            audio = self._post(url, headers, payload)
        except Exception as exc:
            code = getattr(exc, "code", None)   # HTTPError: 401/403/429 = auth/quota
            reason = (f"HTTP {code} (auth/quota)" if code in (401, 403, 429)
                      else type(exc).__name__)
            log.warning("ElevenLabs TTS failed (%s) — check key/quota/voice_id", reason)
            return self._fallback_speak(text, profile, master_volume, reason)
        if not audio:
            log.warning("ElevenLabs returned empty audio; simulating")
            return self._fallback_speak(text, profile, master_volume, "empty audio")
        # Charge recorded only after a successful synthesis.
        if self.credit_tracker is not None:
            self.credit_tracker.record(profile.caster_id, text, actual_chars=None)
        if cache_path is not None:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_bytes(audio)
            out = cache_path
        else:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            out = self.out_dir / f"el_{profile.caster_id}_{int(time.time()*1000)}.mp3"
            out.write_bytes(audio)
        if play_audio_file(out, profile.volume * master_volume):
            return True
        log.warning("ElevenLabs audio saved (%s) but playback backend missing — "
                    "pip install -e \".[audio]\"", out)
        return False


class PiperTTSProvider(TTSProvider):
    """Piper offline neural TTS — realistic voice, no internet, no key.

    Needs: piper binary or `piper-tts` pip package + a voice .onnx model
    (scripts/download_piper_voice.bat gets both). Generates wav then plays
    through the shared playback chain. Missing voice → simulated + hint.
    """
    name = "piper"

    def __init__(self, voice_path: str = "", piper_bin: str = "", out_dir: str = "data/tts",
                 runner=None):
        self.voice_path = voice_path
        self.piper_bin = piper_bin
        self.out_dir = Path(out_dir)
        self.runner = runner  # injectable: (cmd_list, input_text) -> returncode
        self._warned = False

    def _command(self, out_wav: Path) -> list[str] | None:
        if not self.voice_path or not Path(self.voice_path).is_file():
            return None
        if self.piper_bin:
            return [self.piper_bin, "-m", self.voice_path, "-f", str(out_wav)]
        import shutil
        found = shutil.which("piper")
        if found:
            return [found, "-m", self.voice_path, "-f", str(out_wav)]
        if importlib.util.find_spec("piper") is not None:
            return [sys.executable, "-m", "piper", "-m", self.voice_path, "-f", str(out_wav)]
        return None

    def speak(self, text: str, profile: CasterProfile, master_volume: float) -> bool:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        out = self.out_dir / f"piper_{profile.caster_id}_{int(time.time()*1000)}.wav"
        cmd = self._command(out)
        if cmd is None:
            if not self._warned:
                log.warning("Piper voice not ready (voice_path/piper missing) — "
                            "run scripts\\download_piper_voice.bat; simulating speech")
                self._warned = True
            return NullTTS().speak(text, profile, master_volume)
        try:
            if self.runner is not None:
                rc = self.runner(cmd, text)
            else:
                proc = subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=60)
                rc = proc.returncode
        except Exception as exc:
            log.warning("Piper TTS failed: %s", exc)
            return NullTTS().speak(text, profile, master_volume)
        if rc != 0 or not out.is_file():
            log.warning("Piper exited rc=%s without wav output", rc)
            return NullTTS().speak(text, profile, master_volume)
        return play_audio_file(out, profile.volume * master_volume)


def build_tts_provider(name: str, voice_path: str = "", piper_bin: str = "",
                       elevenlabs_model: str = "eleven_multilingual_v2",
                       elevenlabs_key: str | None = None, credit_tracker=None,
                       cache_enabled: bool = False,
                       cache_dir: str = "data/tts_cache",
                       kokoro_model_path: str = "hexgrad/Kokoro-82M",
                       kokoro_voices_path: str = "", kokoro_device: str = "auto",
                       kokoro_normalize: bool = False) -> TTSProvider:
    key = (name or "null").lower()
    if key == "windows":
        return WindowsSAPITTS()
    if key == "edge":
        return EdgeTTSProvider()
    if key == "elevenlabs":
        # S2 fallback chain: ElevenLabs → Piper (offline neural) → simulated.
        # Piper without a downloaded voice still degrades to NullTTS inside
        # its own speak(), so passing it unconditionally is safe + honest.
        fallback = PiperTTSProvider(voice_path=voice_path, piper_bin=piper_bin)
        return ElevenLabsProvider(
            api_key=elevenlabs_key, model=elevenlabs_model,
            credit_tracker=credit_tracker, fallback=fallback,
            cache_dir=cache_dir if cache_enabled else None)
    if key == "piper":
        return PiperTTSProvider(voice_path=voice_path, piper_bin=piper_bin)
    if key == "kokoro":
        # Local offline neural voice. Lazy: importing the class is cheap;
        # kokoro/torch load only on first speak(). Piper fallback mirrors
        # the ElevenLabs chain and is always logged, never silent.
        from .kokoro_tts import KokoroTTSProvider
        fallback = PiperTTSProvider(voice_path=voice_path, piper_bin=piper_bin)
        return KokoroTTSProvider(
            model_path=kokoro_model_path, voices_path=kokoro_voices_path,
            device=kokoro_device, normalize_roman_hinglish_enabled=kokoro_normalize,
            fallback=fallback)
    return NullTTS()
