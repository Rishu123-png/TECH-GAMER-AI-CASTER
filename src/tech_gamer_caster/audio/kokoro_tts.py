"""Kokoro-82M local neural TTS provider (offline, lazy-loaded).

Design rules (Phase 1):

* **Nothing imports or loads at startup.** Construction stores config
  only; `kokoro`/`torch` are imported on the first `speak()` (which the
  AudioMixer always calls from its worker thread — never the UI thread).
* One cached KPipeline per language code. Voice/lang routing:
  Devanagari text → Hindi pipeline (`'h'`); Roman Hinglish → Hindi
  pipeline only when the optional normalization setting is on; otherwise
  the caster voice's own language.
* Device: `auto` → CUDA when `torch.cuda.is_available()`, else CPU.
  CUDA creation failure retries on CPU with a logged reason — GPU is
  never assumed from hardware presence alone.
* Playback goes through the shared `play_audio_file`, so the S4 OBS
  output-device selection applies unchanged. Sequential queue behaviour
  is inherited from AudioMixer.
* Missing package / missing model / synthesis failure → clear logged
  diagnostics + configured fallback (Piper via the factory) or simulated
  speech. Never a crash, never silence about the failure.
"""
from __future__ import annotations

import os
import struct
import threading
import time
import wave
from pathlib import Path

from ..logging_setup import get_logger
from ..models import CasterProfile
from .hinglish_text import contains_devanagari, detect_script, normalize_roman_hinglish
from .tts import NullTTS, TTSProvider, play_audio_file

log = get_logger(__name__)

SAMPLE_RATE = 24000
DEFAULT_MODEL = "hexgrad/Kokoro-82M"

# Kokoro voice-name prefix letter → KPipeline lang_code.
_VOICE_LANG = {"a": "a", "b": "b", "e": "e", "f": "f", "h": "h",
               "i": "i", "j": "j", "p": "p", "z": "z"}

# Per-caster defaults when no kokoro_voice_id is configured.
_DEFAULT_VOICES = {"A": "af_heart", "B": "am_michael"}
_HINDI_VOICES = {"f": "hf_alpha", "m": "hm_omega"}


def _default_cuda_probe() -> bool:
    try:
        import torch
        return bool(torch.cuda.is_available())
    except Exception:
        return False


def _default_pipeline_factory(lang_code: str, repo_id: str, device: str):
    from kokoro import KPipeline
    try:
        return KPipeline(lang_code=lang_code, repo_id=repo_id, device=device)
    except TypeError:
        # Older/newer kokoro without a device kwarg: retry without it
        # (device then follows torch defaults; we still report intent).
        return KPipeline(lang_code=lang_code, repo_id=repo_id)


def _chunk_to_floats(chunk) -> list[float]:
    """Kokoro yields torch tensors; tolerate tensors/arrays/lists."""
    if hasattr(chunk, "detach"):            # torch tensor
        chunk = chunk.detach().cpu()
    if hasattr(chunk, "numpy"):
        chunk = chunk.numpy()
    if hasattr(chunk, "tolist"):
        return [float(x) for x in chunk.tolist()]
    return [float(x) for x in chunk]


def write_wav_pcm16(path: Path, samples: list[float], sample_rate: int = SAMPLE_RATE) -> None:
    """Stdlib WAV writer — no soundfile dependency on the playback path."""
    frames = bytearray()
    pack = struct.Struct("<h").pack
    for s in samples:
        v = max(-1.0, min(1.0, float(s)))
        frames += pack(int(v * 32767))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))


class KokoroTTSProvider(TTSProvider):
    name = "kokoro"
    simulated = False

    def __init__(self, model_path: str = DEFAULT_MODEL, voices_path: str = "",
                 device: str = "auto", normalize_roman_hinglish_enabled: bool = False,
                 out_dir: str = "data/tts", fallback=None,
                 pipeline_factory=None, cuda_probe=None):
        # Config only — NO imports/loads here (startup stays light).
        self.model_path = model_path or DEFAULT_MODEL
        self.voices_path = voices_path or ""
        self.device_setting = (device or "auto").lower()
        self.normalize_roman = bool(normalize_roman_hinglish_enabled)
        self.out_dir = Path(out_dir)
        self.fallback = fallback
        self._factory = pipeline_factory or _default_pipeline_factory
        self._cuda_probe = cuda_probe or _default_cuda_probe
        self._pipelines: dict[str, object] = {}
        self._lock = threading.Lock()
        self._warned: set[str] = set()
        self.last_stats: dict = {}
        self.last_error: str | None = None
        self.fallback_uses = 0
        self.device_used: str | None = None

    # -- routing ---------------------------------------------------------------
    def resolve_voice(self, profile: CasterProfile) -> str:
        voice = (getattr(profile, "kokoro_voice_id", "") or "").strip()
        return voice or _DEFAULT_VOICES.get(profile.caster_id, "af_heart")

    @staticmethod
    def _lang_of_voice(voice: str) -> str:
        return _VOICE_LANG.get((voice[:1] or "a").lower(), "a")

    def _hindi_voice_for(self, voice: str) -> str:
        gender = voice[1:2].lower() if len(voice) > 1 else "f"
        return _HINDI_VOICES.get(gender, "hf_alpha")

    def route(self, text: str, profile: CasterProfile) -> tuple[str, str, str]:
        """(voice, lang_code, routed_text) — pure routing, no loading."""
        voice = self.resolve_voice(profile)
        script = detect_script(text)
        if contains_devanagari(text):
            hindi_voice = voice if self._lang_of_voice(voice) == "h" else self._hindi_voice_for(voice)
            return hindi_voice, "h", text
        if self.normalize_roman and script == "roman":
            normalized = normalize_roman_hinglish(text)
            if contains_devanagari(normalized):
                hindi_voice = voice if self._lang_of_voice(voice) == "h" else self._hindi_voice_for(voice)
                return hindi_voice, "h", normalized
        return voice, self._lang_of_voice(voice), text

    # -- device / pipeline -------------------------------------------------------
    def _preferred_device(self) -> str:
        if self.device_setting in ("cpu", "cuda"):
            return self.device_setting
        return "cuda" if self._cuda_probe() else "cpu"

    def _local_model_missing(self) -> bool:
        p = self.model_path.replace("\\", "/")
        is_local = (os.path.isabs(self.model_path) or p.startswith(("./", "../", "models/"))
                    or (len(p) > 2 and p[1] == ":"))
        return bool(is_local and not Path(self.model_path).exists())

    def _get_pipeline(self, lang_code: str):
        with self._lock:
            if lang_code in self._pipelines:
                return self._pipelines[lang_code]
            if self._local_model_missing():
                raise FileNotFoundError(
                    f"Kokoro local model path not found: {self.model_path} "
                    "(download via scripts/download_kokoro.py or set "
                    "kokoro_model_path to a HuggingFace repo id)")
            preferred = self._preferred_device()
            attempts = [preferred] if preferred == "cpu" else [preferred, "cpu"]
            last_exc: Exception | None = None
            for device in attempts:
                t0 = time.time()
                try:
                    pipe = self._factory(lang_code, self.model_path, device)
                except Exception as exc:
                    last_exc = exc
                    log.warning("Kokoro pipeline init failed (lang=%s device=%s): %s: %s",
                                lang_code, device, type(exc).__name__, exc)
                    continue
                self.device_used = device
                if device != preferred:
                    log.warning("Kokoro running on CPU fallback (requested %s)", preferred)
                self.last_stats = {**self.last_stats,
                                   "init_ms": round((time.time() - t0) * 1000, 1),
                                   "device": device, "lang_code": lang_code}
                self._pipelines[lang_code] = pipe
                return pipe
            if isinstance(last_exc, ImportError):
                raise last_exc   # keep the real cause visible in diagnostics
            raise RuntimeError(f"Kokoro pipeline init failed on all devices: {last_exc}")

    def _load_voice_tensor(self, voice: str):
        """Optional local voice pack: voices_path/<voice>.pt or a .pt path."""
        candidates = []
        if voice.endswith(".pt"):
            candidates.append(Path(voice))
        if self.voices_path:
            candidates.append(Path(self.voices_path) / f"{voice}.pt")
        for cand in candidates:
            if cand.is_file():
                try:
                    import torch
                    log.info("Kokoro: loading local voice pack %s", cand)
                    return torch.load(str(cand), weights_only=True)
                except Exception as exc:
                    log.warning("Kokoro voice pack %s failed to load (%s); using voice name",
                                cand, type(exc).__name__)
                    break
        return voice

    # -- synthesis ---------------------------------------------------------------
    def synthesize(self, text: str, profile: CasterProfile) -> Path | None:
        """Generate a WAV file for one line. Returns path or None (diagnostics
        in last_error / logs). Public so the demo script can measure without
        playing audio."""
        voice, lang_code, routed_text = self.route(text, profile)
        speed = max(0.7, min(1.3, float(profile.speed or 1.0)))
        t_start = time.time()
        try:
            pipeline = self._get_pipeline(lang_code)
            voice_arg = self._load_voice_tensor(voice)
            generator = pipeline(routed_text, voice=voice_arg, speed=speed)
            samples: list[float] = []
            first_audio_ms = None
            chunks = 0
            for _gs, _ps, chunk in generator:
                if first_audio_ms is None:
                    first_audio_ms = round((time.time() - t_start) * 1000, 1)
                samples.extend(_chunk_to_floats(chunk))
                chunks += 1
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            hint = _diagnose_init_failure(exc)
            log.warning("Kokoro synthesis failed for caster %s: %s — %s",
                        profile.caster_id, self.last_error, hint)
            return None
        gen_ms = round((time.time() - t_start) * 1000, 1)
        if not samples:
            self.last_error = "empty audio"
            log.warning("Kokoro produced no audio chunks for caster %s", profile.caster_id)
            return None
        self.out_dir.mkdir(parents=True, exist_ok=True)
        out = self.out_dir / f"kokoro_{profile.caster_id}_{int(time.time()*1000)}.wav"
        write_wav_pcm16(out, samples)
        duration = len(samples) / SAMPLE_RATE
        self.last_error = None
        self.last_stats = {
            "init_ms": self.last_stats.get("init_ms"),
            "first_audio_ms": first_audio_ms,
            "generation_ms": gen_ms,
            "duration_sec": round(duration, 3),
            "real_time_factor": round((gen_ms / 1000.0) / duration, 3) if duration else None,
            "samples": len(samples), "chunks": chunks,
            "sample_rate": SAMPLE_RATE, "device": self.device_used,
            "lang_code": lang_code, "voice": voice,
            "normalized": routed_text != text,
        }
        return out

    def speak(self, text: str, profile: CasterProfile, master_volume: float) -> bool:
        out = self.synthesize(text, profile)
        if out is None:
            self.fallback_uses += 1
            log.warning("Kokoro unavailable (%s) — using %s voice for caster %s",
                        self.last_error, (self.fallback.name if self.fallback else "simulated"),
                        profile.caster_id)
            if self.fallback is not None:
                return self.fallback.speak(text, profile, master_volume)
            return NullTTS().speak(text, profile, master_volume)
        if play_audio_file(out, profile.volume * master_volume):
            return True
        log.warning("Kokoro audio saved (%s) but playback backend missing — "
                    "pip install -e \".[audio]\"", out)
        return False

    def status(self) -> dict:
        return {
            "provider": self.name,
            "model_path": self.model_path,
            "voices_path": self.voices_path or None,
            "device_setting": self.device_setting,
            "device_used": self.device_used,
            "pipelines_loaded": sorted(self._pipelines.keys()),
            "roman_hinglish_normalize": self.normalize_roman,
            "fallback_uses": self.fallback_uses,
            "last_error": self.last_error,
            "last_stats": dict(self.last_stats),
        }


def _diagnose_init_failure(exc: Exception) -> str:
    if isinstance(exc, ImportError) or "No module named" in str(exc):
        return ("kokoro/torch not installed — run scripts\\install_kokoro.bat "
                "(needs Python 3.10–3.12; 3.14 is not supported by kokoro/misaki yet)")
    if isinstance(exc, FileNotFoundError):
        return ("model files missing — run scripts\\download_kokoro.py "
                "(first run downloads ~330MB from HuggingFace, then works offline)")
    return "check kokoro_model_path / voices_path settings and espeak-ng installation"


def kokoro_environment() -> dict:
    """Dependency/compat snapshot for diagnostics WITHOUT importing kokoro."""
    import importlib.util
    import sys as _sys
    ver = _sys.version_info
    return {
        "python": f"{ver.major}.{ver.minor}.{ver.micro}",
        "python_supported": (3, 10) <= ver[:2] < (3, 13),
        "kokoro_installed": importlib.util.find_spec("kokoro") is not None,
        "torch_installed": importlib.util.find_spec("torch") is not None,
        "soundfile_installed": importlib.util.find_spec("soundfile") is not None,
    }
