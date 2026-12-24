"""Direct screen capture (MSS / Pillow fallback) + synthetic rehearsal feed.

OBS mode: OBS itself does the capture on the streamer's PC; this app
connects to OBS over WebSocket for control/audio routing (see
``tech_gamer_caster/obs_client.py``) and can capture the OBS preview /
game window with ScreenSource. A virtual-camera feed can also be used
as a ReplaySource-style video device later — kept out of v0.1 scope.
"""
from __future__ import annotations

import time
from collections.abc import Iterator

from ..logging_setup import get_logger
from ..vision.detector import Frame
from .base import CaptureError, FrameSource

log = get_logger(__name__)


class ScreenSource(FrameSource):
    name = "screen"

    def __init__(self, monitor: int = 1, sample_interval_sec: float = 0.5, max_frames: int | None = None):
        self.monitor = monitor
        self.sample_interval_sec = sample_interval_sec
        self.max_frames = max_frames
        self._stopped = False

    def stop(self) -> None:
        self._stopped = True

    def frames(self) -> Iterator[Frame]:
        try:
            import mss  # optional dep
        except ImportError:
            mss = None
        if mss is not None:
            with mss.mss() as sct:
                mon = sct.monitors[min(self.monitor, len(sct.monitors) - 1)]
                yielded = 0
                while not self._stopped:
                    shot = sct.grab(mon)
                    # BGRA -> luminance, dependency-free
                    raw = shot.bgra
                    gray = bytes((raw[i] * 114 + raw[i + 1] * 587 + raw[i + 2] * 299) // 1000
                                 for i in range(0, len(raw), 4))
                    yield Frame(shot.width, shot.height, gray, time.time())
                    yielded += 1
                    if self.max_frames and yielded >= self.max_frames:
                        break
                    time.sleep(self.sample_interval_sec)
            return
        try:  # Pillow fallback (Windows ImageGrab)
            from PIL import ImageGrab
            import numpy as np  # noqa: F401  (Pillow path converts via numpy if present)
        except ImportError as exc:
            raise CaptureError(
                "Screen capture needs the vision extra: pip install -e .[vision] "
                "(mss + Pillow). On Windows, launching the desktop app and choosing "
                "Direct Capture will use the same path.") from exc
        yielded = 0
        while not self._stopped:
            img = ImageGrab.grab().convert("L")
            yield Frame(img.width, img.height, img.tobytes(), time.time())
            yielded += 1
            if self.max_frames and yielded >= self.max_frames:
                break
            time.sleep(self.sample_interval_sec)


class SyntheticSource(FrameSource):
    """Deterministic rehearsal feed: plain HUD-like frames where the
    kill-feed / zone regions change on a script. Used by `simulate`,
    the web rehearsal dashboard and unit tests — NO real gameplay,
    and the UI labels it as simulation everywhere it appears."""

    name = "synthetic"

    def __init__(self, width=640, height=360, frames_total=40, killfeed_every=8,
                 sample_interval_sec=0.05):
        self.width, self.height = width, height
        self.frames_total = frames_total
        self.killfeed_every = killfeed_every
        self.sample_interval_sec = sample_interval_sec
        self._stopped = False

    def stop(self) -> None:
        self._stopped = True

    def frames(self) -> Iterator[Frame]:
        base = Frame.solid(self.width, self.height, 40)
        toggle = False
        for i in range(self.frames_total):
            if self._stopped:
                break
            if i and i % self.killfeed_every == 0:
                toggle = not toggle
            frame = base.with_roi_filled(0.62, 0.02, 0.99, 0.30, 210 if toggle else 90)
            frame = frame.with_roi_filled(0.35, 0.02, 0.65, 0.16, 120 if (i // 12) % 2 else 70)
            frame.timestamp = time.time()
            yield frame
            time.sleep(self.sample_interval_sec)
