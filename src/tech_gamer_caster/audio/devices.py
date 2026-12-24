"""Windows audio output-device selection (S4).

For OBS: the app must play commentary ONLY through a dedicated device
that OBS captures (Application Audio Capture on that process, or a
virtual cable fed into OBS) — never the streamer's monitors blindly.
This module lists real output devices (sounddevice/pyaudio when
present) and provides a process-wide setting that playback honours.

No backend installed (sandbox/tests)? ``list_output_devices`` returns
an honest ``available: False`` with an install hint instead of an
empty list pretending success.
"""
from __future__ import annotations

import os
import threading

from ..logging_setup import get_logger

log = get_logger(__name__)

_cache: dict = {"ts": 0.0, "devices": [], "backend": None}
_lock = threading.Lock()

# Process-wide selected output device: None = system default.
_selected: dict = {"index": None, "name": None}


def list_output_devices(force_refresh: bool = False) -> dict:
    """{available, backend, devices:[{index,name,is_default,channels,
    default_sample_rate}], error}. Enumerates via sounddevice first,
    then pyaudio. Never raises."""
    import time as _t
    now = _t.time()
    with _lock:
        if not force_refresh and _cache["devices"] and now - _cache["ts"] < 30:
            return {"available": True, "backend": _cache["backend"],
                    "devices": list(_cache["devices"]), "error": None}
    devices: list[dict] = []
    backend = None
    error = None
    try:
        import sounddevice as sd  # optional dep
        backend = "sounddevice"
        try:
            default_out = sd.default.device[1]
        except Exception:
            default_out = None
        for idx, info in enumerate(sd.query_devices()):
            if int(info.get("max_output_channels", 0)) <= 0:
                continue
            devices.append({
                "index": idx,
                "name": str(info.get("name", f"Device {idx}")),
                "is_default": idx == default_out,
                "channels": int(info.get("max_output_channels", 0)),
                "default_sample_rate": info.get("default_samplerate"),
            })
    except ImportError:
        try:
            import pyaudio  # optional dep
            backend = "pyaudio"
            pa = pyaudio.PyAudio()
            try:
                default_info = pa.get_default_output_device_info()
                default_idx = default_info.get("index")
            except Exception:
                default_idx = None
            for idx in range(pa.get_device_count()):
                info = pa.get_device_info_by_index(idx)
                if int(info.get("maxOutputChannels", 0)) <= 0:
                    continue
                devices.append({
                    "index": idx,
                    "name": str(info.get("name", f"Device {idx}")),
                    "is_default": idx == default_idx,
                    "channels": int(info.get("maxOutputChannels", 0)),
                    "default_sample_rate": info.get("defaultSampleRate"),
                })
            pa.terminate()
        except ImportError:
            error = ("no audio backend installed — pip install -e \".[audio]\" "
                     "(sounddevice) to list/select output devices")
        except Exception as exc:  # pragma: no cover - backend present but broken
            error = f"device enumeration failed: {type(exc).__name__}"
    with _lock:
        _cache.update({"ts": now, "devices": devices, "backend": backend})
    if devices:
        error = None
    return {"available": bool(devices), "backend": backend,
            "devices": devices, "error": error}


def set_output_device(index, name: str | None = None) -> dict:
    """Select the commentary playback device (None = system default).
    Stored process-wide so every playback path honours it WITHOUT the
    app UI ever needing to be a stream source for its own control."""
    with _lock:
        _selected["index"] = None if index is None else int(index)
        _selected["name"] = name
    log.info("commentary output device set: %s (%s)", _selected["index"], _selected["name"])
    return output_device_status()


def output_device_status() -> dict:
    with _lock:
        sel = dict(_selected)
    env_override = os.environ.get("TGAC_AUDIO_DEVICE")
    manual = None
    if env_override is not None:
        try:
            manual = int(env_override)
        except ValueError:
            manual = env_override
    return {"selected_index": sel["index"], "selected_name": sel["name"],
            "env_override": manual,
            "routing_note": ("point OBS Application Audio Capture at this app, "
                             "or route this device into OBS via virtual cable; "
                             "the app UI must never appear as a stream source")}


def resolve_output_device(settings_index=None):
    """Effective sounddevice device: explicit settings > env > UI > default.

    Settings value may be an int index, a device-name substring, or
    None. Name matching is by case-insensitive substring against the
    enumerated list; no match → None (system default) with a warning,
    never a guessed device.
    """
    status = output_device_status()
    choice = settings_index if settings_index is not None else status["env_override"]
    if choice is None:
        choice = status["selected_index"]
        if choice is None and status["selected_name"]:
            choice = status["selected_name"]
    if choice is None:
        return None
    if isinstance(choice, int):
        return choice
    listing = list_output_devices()
    needle = str(choice).lower()
    for dev in listing["devices"]:
        if needle in dev["name"].lower():
            return dev["index"]
    log.warning("audio output device %r not found among %d enumerated devices; "
                "using system default", choice, len(listing["devices"]))
    return None


def reset_output_device_for_tests() -> None:
    with _lock:
        _selected.update({"index": None, "name": None})
        _cache.update({"ts": 0.0, "devices": [], "backend": None})
