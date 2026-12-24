"""Audio mixer / speech queue.

Guarantees from the blueprint:
* NO overlapping commentary — lines are spoken strictly one after another
  (``allow_overlap`` exists in settings but the queue is sequential by design).
* Per-caster mute/volume and a master volume.
* Emergency mute/stop clears everything pending, immediately.
"""
from __future__ import annotations

import queue
import threading
import time

from ..logging_setup import get_logger
from ..models import AudioSettings, CasterProfile, CommentaryLine
from .tts import TTSProvider, tts_diagnostics

log = get_logger(__name__)


class AudioMixer:
    def __init__(self, tts: TTSProvider, settings: AudioSettings,
                 casters: dict[str, CasterProfile], on_spoken=None):
        self.tts = tts
        self.settings = settings
        self.casters = casters
        self.on_spoken = on_spoken        # callback(CommentaryLine) for UI feed
        self._q: queue.Queue[CommentaryLine] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._stopped = threading.Event()
        self._stopped.set()
        self.spoken_count = 0
        self.last_spoken_at: float | None = None
        self.speaking_now: CommentaryLine | None = None
        self.last_tts_ms: float | None = None      # last speak() wall time
        self._tts_ms_samples: list[float] = []     # rolling average source

    # -- lifecycle -----------------------------------------------------------
    def start(self) -> None:
        if self._worker and self._worker.is_alive():
            return
        self._stopped.clear()
        self._worker = threading.Thread(target=self._run, name="tts-queue", daemon=True)
        self._worker.start()

    def stop(self) -> None:
        self.emergency_stop()
        self._stopped.set()
        if self._worker:
            self._worker.join(timeout=2)
            self._worker = None

    # -- queue ops -------------------------------------------------------------
    def enqueue(self, line: CommentaryLine) -> bool:
        profile = self.casters.get(line.speaker)
        if profile is not None and (not profile.enabled or profile.muted):
            log.info("skipping %s line (disabled/muted): %r", line.speaker, line.text[:50])
            return False
        if self.settings.emergency_muted:
            return False
        self._q.put(line)
        return True

    def enqueue_many(self, lines: list[CommentaryLine]) -> int:
        return sum(1 for ln in lines if self.enqueue(ln))

    def emergency_stop(self) -> None:
        """Drop everything pending + mute until explicitly cleared."""
        self.settings.emergency_muted = True
        dropped = 0
        while True:
            try:
                self._q.get_nowait()
                dropped += 1
            except queue.Empty:
                break
        log.warning("EMERGENCY STOP: muted, dropped %d queued line(s)", dropped)

    def clear_emergency(self) -> None:
        self.settings.emergency_muted = False
        log.info("emergency mute cleared")

    @property
    def depth(self) -> int:
        return self._q.qsize()

    def is_speaking(self) -> bool:
        return self.speaking_now is not None

    # -- worker ------------------------------------------------------------------
    def _run(self) -> None:
        while not self._stopped.is_set():
            try:
                line = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            if self.settings.emergency_muted:
                continue
            profile = self.casters.get(line.speaker) or CasterProfile(line.speaker, line.speaker, "")
            self.speaking_now = line
            try:
                t_speak = time.time()
                self.tts.speak(line.text, profile, self.settings.master_volume)
                self.last_tts_ms = round((time.time() - t_speak) * 1000, 1)
                self._tts_ms_samples.append(self.last_tts_ms)
                self._tts_ms_samples = self._tts_ms_samples[-30:]
                self.spoken_count += 1
                self.last_spoken_at = time.time()
                if self.on_spoken:
                    try:
                        self.on_spoken(line)
                    except Exception as exc:
                        log.warning("on_spoken callback failed: %s", exc)
            except Exception as exc:  # one bad line must never kill the caster audio thread
                log.warning("TTS failed for line %r: %s", line.text[:50], exc)
            finally:
                self.speaking_now = None
                self._q.task_done()

    def status(self) -> dict:
        return {
            "queue_depth": self.depth,
            "speaking": self.is_speaking(),
            "speaking_speaker": self.speaking_now.speaker if self.speaking_now else None,
            "emergency_muted": self.settings.emergency_muted,
            "spoken_count": self.spoken_count,
            "last_tts_ms": self.last_tts_ms,
            "avg_tts_ms": (round(sum(self._tts_ms_samples) / len(self._tts_ms_samples), 1)
                           if self._tts_ms_samples else None),
            "tts_provider": self.tts.name,
            "tts_simulated": getattr(self.tts, "simulated", False),
            "voice_hint": tts_diagnostics(self.tts.name)["hint"],
            "tts_status": (self.tts.status() if hasattr(self.tts, "status") else None),
            "master_volume": self.settings.master_volume,
        }
