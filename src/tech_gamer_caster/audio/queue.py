"""Audio mixer / speech queue.

Guarantees from the blueprint:
* NO overlapping commentary — lines are spoken strictly one after another
  (``allow_overlap`` exists in settings but the queue is sequential by design).
* Per-caster mute/volume and a master volume.
* Emergency mute/stop clears everything pending, immediately.

Continuous-broadcast queue mechanics (extend-only):
* Bounded pending list ordered by priority (critical < high < normal <
  background). The single worker still speaks one line at a time — a
  critical line never cuts off the line currently playing, it only
  jumps ahead of *queued* lines (safe preemption).
* Enqueueing a critical line drops queued background speech (and stale
  normal speech) so Booyah/eliminations are heard immediately after the
  current line finishes.
* Dequeue drops stale normal/background lines instead of speaking them
  late; critical/high are never stale-dropped.
* Overflow evicts lowest-priority oldest first. All drops are counted
  in status — nothing vanishes silently.
"""
from __future__ import annotations

import threading
import time

from ..logging_setup import get_logger
from ..models import AudioSettings, CasterProfile, CommentaryLine
from .tts import TTSProvider, tts_diagnostics

log = get_logger(__name__)

PRIORITY_RANK = {"critical": 0, "high": 1, "normal": 2, "background": 3}
_STALE_PRIORITIES = ("normal", "background")


def _rank(line: CommentaryLine) -> int:
    return PRIORITY_RANK.get(getattr(line, "priority", "normal"), 2)


class AudioMixer:
    def __init__(self, tts: TTSProvider, settings: AudioSettings,
                 casters: dict[str, CasterProfile], on_spoken=None):
        self.tts = tts
        self.settings = settings
        self.casters = casters
        self.on_spoken = on_spoken        # callback(CommentaryLine) for UI feed
        self._pending: list[CommentaryLine] = []
        self._cond = threading.Condition()
        self._worker: threading.Thread | None = None
        self._stopped = threading.Event()
        self._stopped.set()
        self.spoken_count = 0
        self.last_spoken_at: float | None = None
        self.speaking_now: CommentaryLine | None = None
        self.last_tts_ms: float | None = None      # last speak() wall time
        self._tts_ms_samples: list[float] = []     # rolling average source
        self._wait_ms_samples: list[float] = []
        self._event_to_audio_ms: list[float] = []
        self.stale_dropped = 0
        self.preempted_dropped = 0
        self.max_depth_seen = 0

    # -- settings helpers (duck-typed settings in tests stay safe) -------------
    def _max_depth(self) -> int:
        return max(1, int(getattr(self.settings, "queue_max_depth", 8) or 8))

    def _stale_after(self) -> float:
        return max(0.0, float(getattr(self.settings, "stale_after_sec", 20.0) or 0.0))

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
        with self._cond:
            self._cond.notify_all()
        if self._worker:
            self._worker.join(timeout=2)
            self._worker = None

    # -- queue ops -----------------------------------------------------------
    def enqueue(self, line: CommentaryLine) -> bool:
        profile = self.casters.get(line.speaker)
        if profile is not None and (not profile.enabled or profile.muted):
            log.info("skipping %s line (disabled/muted): %r", line.speaker, line.text[:50])
            return False
        if self.settings.emergency_muted:
            return False
        now = time.time()
        if getattr(line, "queued_at", None) is None:
            line.queued_at = now
        accepted = True
        with self._cond:
            if line.priority == "critical":
                # Safe preemption: lower-priority *queued* speech gives way.
                # The currently speaking line is never touched (no overlap,
                # no mid-word cut).
                before = len(self._pending)
                stale = self._stale_after()
                self._pending = [
                    p for p in self._pending
                    if not (p.priority == "background"
                            or (p.priority == "normal" and stale > 0
                                and p.queued_at and now - p.queued_at > stale))
                ]
                dropped = before - len(self._pending)
                if dropped:
                    self.preempted_dropped += dropped
                    log.info("critical line preempted %d queued low-priority line(s)", dropped)
            self._pending.append(line)
            self._pending.sort(key=_rank)          # stable: FIFO within a priority
            # Bounded: evict lowest-priority oldest until within depth.
            while len(self._pending) > self._max_depth():
                worst_rank = max(_rank(p) for p in self._pending)
                candidates = [p for p in self._pending if _rank(p) == worst_rank]
                victim = min(candidates, key=lambda p: p.queued_at or 0.0)
                self._pending.remove(victim)
                self.preempted_dropped += 1
                if victim is line:
                    accepted = False
                    log.info("queue full: dropped incoming %s line %r",
                             line.priority, line.text[:50])
            self.max_depth_seen = max(self.max_depth_seen, len(self._pending))
            self._cond.notify()
        return accepted

    def enqueue_many(self, lines: list[CommentaryLine]) -> int:
        return sum(1 for ln in lines if self.enqueue(ln))

    def emergency_stop(self) -> None:
        """Drop everything pending + mute until explicitly cleared."""
        self.settings.emergency_muted = True
        with self._cond:
            dropped = len(self._pending)
            self._pending.clear()
            self._cond.notify_all()
        log.warning("EMERGENCY STOP: muted, dropped %d queued line(s)", dropped)

    def clear_emergency(self) -> None:
        self.settings.emergency_muted = False
        log.info("emergency mute cleared")

    @property
    def depth(self) -> int:
        with self._cond:
            return len(self._pending)

    def is_speaking(self) -> bool:
        return self.speaking_now is not None

    # -- worker ----------------------------------------------------------------
    def _pop_next(self) -> CommentaryLine | None:
        with self._cond:
            while not self._pending and not self._stopped.is_set():
                self._cond.wait(timeout=0.2)
            if not self._pending:
                return None
            return self._pending.pop(0)

    def _run(self) -> None:
        while not self._stopped.is_set():
            line = self._pop_next()
            if line is None:
                continue
            if self.settings.emergency_muted:
                continue
            # Stale discard at dequeue: never speak old low-priority lines.
            if line.priority in _STALE_PRIORITIES and line.queued_at:
                stale = self._stale_after()
                if stale > 0 and time.time() - line.queued_at > stale:
                    self.stale_dropped += 1
                    log.info("dropping stale %s line (%.0fs queued): %r",
                             line.priority, time.time() - line.queued_at, line.text[:50])
                    continue
            profile = self.casters.get(line.speaker) or CasterProfile(line.speaker, line.speaker, "")
            self.speaking_now = line
            try:
                t_speak = time.time()
                if line.queued_at:
                    self._wait_ms_samples = (self._wait_ms_samples
                                             + [(t_speak - line.queued_at) * 1000.0])[-30:]
                if getattr(line, "source_event_ts", None):
                    e2a = (t_speak - line.source_event_ts) * 1000.0
                    if 0.0 <= e2a <= 600_000.0:
                        self._event_to_audio_ms = (self._event_to_audio_ms + [e2a])[-30:]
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

    def status(self) -> dict:
        def avg(samples):
            return round(sum(samples) / len(samples), 1) if samples else None

        with self._cond:
            pending = list(self._pending)
        by_priority: dict[str, int] = {}
        for p in pending:
            by_priority[p.priority] = by_priority.get(p.priority, 0) + 1
        return {
            "queue_depth": len(pending),
            "pending_by_priority": by_priority,
            "speaking": self.is_speaking(),
            "speaking_speaker": self.speaking_now.speaker if self.speaking_now else None,
            "emergency_muted": self.settings.emergency_muted,
            "spoken_count": self.spoken_count,
            "last_tts_ms": self.last_tts_ms,
            "avg_tts_ms": avg(self._tts_ms_samples),
            "queue_wait_avg_ms": avg(self._wait_ms_samples),
            "event_to_audio_avg_ms": avg(self._event_to_audio_ms),
            "stale_dropped": self.stale_dropped,
            "preempted_dropped": self.preempted_dropped,
            "queue_max_depth": self._max_depth(),
            "max_depth_seen": self.max_depth_seen,
            "tts_provider": self.tts.name,
            "tts_simulated": getattr(self.tts, "simulated", False),
            "voice_hint": tts_diagnostics(self.tts.name)["hint"],
            "tts_status": (self.tts.status() if hasattr(self.tts, "status") else None),
            "master_volume": self.settings.master_volume,
        }
