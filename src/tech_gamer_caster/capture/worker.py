"""Live capture worker: pumps a FrameSource into the engine on a thread.

This is the M2 remainder: a source generator (replay/screen/synthetic)
becomes a *live* feed with FPS stats, pause awareness, a latest-frame
slot for previews (desktop pixmap refresh / web /preview.png), and
error reporting back onto engine snapshot instead of dying silently.

Threading rule: the worker thread only calls engine.process_frame()
(which is lock-guarded engine-side) and writes its own stats; UI
threads read stats/last_frame via status() — never the other way round.
"""
from __future__ import annotations

import threading
import time
from collections import deque

from ..logging_setup import get_logger
from ..vision.detector import Frame
from .base import FrameSource

log = get_logger(__name__)


def downsample(frame: Frame, max_width: int = 480) -> Frame:
    """Nearest-neighbour shrink to max_width (preview copies only)."""
    if frame.width <= max_width or frame.width == 0:
        return frame
    step = (frame.width + max_width - 1) // max_width
    new_w = (frame.width + step - 1) // step
    new_h = max(1, (frame.height + step - 1) // step)
    out = bytearray(new_w * new_h)
    src = frame.gray
    for y in range(new_h):
        sy = min(frame.height - 1, y * step) * frame.width
        dy = y * new_w
        for x in range(new_w):
            out[dy + x] = src[sy + min(frame.width - 1, x * step)]
    return Frame(new_w, new_h, bytes(out), frame.timestamp)


class CaptureWorker:
    def __init__(self, engine, source: FrameSource, preview_max_width: int = 480):
        self.engine = engine
        self.source = source
        self.preview_max_width = preview_max_width
        self._thread: threading.Thread | None = None
        self._stopped = threading.Event()
        self._stopped.set()
        self.frames_seen = 0
        self.frames_processed = 0
        self.frames_skipped_paused = 0
        self.errors: list[str] = []
        self.started_at: float | None = None
        self.last_frame_at: float | None = None
        self._preview_frame: Frame | None = None
        self._preview_lock = threading.Lock()
        self._times: deque[float] = deque(maxlen=60)
        self.state = "idle"  # idle | running | stopped | error

    # -- lifecycle ------------------------------------------------------------
    def start(self) -> dict:
        if self._thread and self._thread.is_alive():
            return self.status()
        self._stopped.clear()
        self.state = "running"
        self.started_at = time.time()
        self._thread = threading.Thread(target=self._run, name="capture-worker", daemon=True)
        self._thread.start()
        log.info("capture worker started (%s)", getattr(self.source, "name", "source"))
        return self.status()

    def stop(self, timeout: float = 3.0) -> dict:
        self._stopped.set()
        try:
            self.source.stop()
        except Exception:
            pass
        if self._thread:
            self._thread.join(timeout=timeout)
            self._thread = None
        if self.state == "running":
            self.state = "stopped"
        return self.status()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # -- preview ----------------------------------------------------------------
    def preview_frame(self) -> Frame | None:
        with self._preview_lock:
            return self._preview_frame

    def _store_preview(self, frame: Frame) -> None:
        small = downsample(frame, self.preview_max_width)
        with self._preview_lock:
            self._preview_frame = small

    # -- stats ----------------------------------------------------------------------
    @property
    def fps(self) -> float:
        now = time.monotonic()
        while self._times and now - self._times[0] > 5.0:
            self._times.popleft()
        if len(self._times) < 2:
            return 0.0
        span = now - self._times[0]
        return round((len(self._times) - 1) / span, 2) if span > 0 else 0.0

    def status(self) -> dict:
        pf = self.preview_frame()
        try:
            source_status = self.source.status()
        except Exception:
            source_status = {}
        return {
            "source": getattr(self.source, "name", "unknown"),
            "source_status": source_status,
            "running": self.running,
            "state": self.state,
            "frames_seen": self.frames_seen,
            "frames_processed": self.frames_processed,
            "frames_skipped_paused": self.frames_skipped_paused,
            "fps": self.fps,
            "last_frame_at": self.last_frame_at,
            "preview_size": [pf.width, pf.height] if pf else None,
            "errors": self.errors[-3:],
            "uptime_sec": round(time.time() - self.started_at, 1) if self.started_at else None,
        }

    # -- loop --------------------------------------------------------------------------
    def _run(self) -> None:
        try:
            for frame in self.source.frames():
                if self._stopped.is_set():
                    break
                self.frames_seen += 1
                self.last_frame_at = time.time()
                self._times.append(time.monotonic())
                self._store_preview(frame)
                if getattr(self.engine, "state", "") == "RUNNING":
                    self.engine.process_frame(frame)
                    self.frames_processed += 1
                    # S3 adaptive sampling: feed live activity signals to
                    # the source's sampler (OBS pacing), if one is attached.
                    sampler = getattr(self.source, "sampler", None)
                    if sampler is not None:
                        det = getattr(self.engine, "detector", None)
                        try:
                            sampler.update(getattr(det, "last_activity", 0.0),
                                           getattr(det, "last_ocr_latency_ms", None))
                        except Exception:
                            pass
                else:
                    self.frames_skipped_paused += 1
            if self.state == "running":
                self.state = "stopped"
                log.info("capture worker finished (%s): seen=%d processed=%d",
                         self.source.name, self.frames_seen, self.frames_processed)
        except Exception as exc:
            self.state = "error"
            msg = f"capture error ({type(exc).__name__}): {exc}"
            self.errors.append(msg)
            try:
                self.engine.last_error = msg
            except Exception:
                pass
            log.warning("capture worker stopped: %s", msg)
