"""Replay source: feed a recorded match video — the rehearsal path.

This is how the system is tested before a live tournament (blueprint
§17 M8 / §20): point it at a recorded Free Fire match, watch which
events fire, read the Hinglish commentary, fix thresholds. Needs the
`vision` extra (opencv-python). Without OpenCV it fails with a clear,
actionable message instead of a stack trace in the UI.
"""
from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

from ..vision.detector import Frame
from .base import CaptureError, FrameSource


class ReplaySource(FrameSource):
    name = "replay"

    def __init__(self, path: str, sample_interval_sec: float = 0.5, max_frames: int | None = None):
        self.path = str(path)
        self.sample_interval_sec = sample_interval_sec
        self.max_frames = max_frames
        self._stopped = False

    def stop(self) -> None:
        self._stopped = True

    def status(self) -> dict:
        return {"name": self.name, "connected": Path(self.path).is_file(), "path": self.path}

    def frames(self) -> Iterator[Frame]:
        if not Path(self.path).is_file():
            raise CaptureError(f"Replay file not found: {self.path}")
        try:
            import cv2  # optional dep
        except ImportError as exc:
            raise CaptureError(
                "opencv-python is not installed. Install the vision extra: "
                "pip install -e .[vision]") from exc
        cap = cv2.VideoCapture(self.path)
        if not cap.isOpened():
            raise CaptureError(f"OpenCV could not open replay file: {self.path}")
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        step = max(1, int(round(fps * self.sample_interval_sec)))
        idx, yielded = 0, 0
        try:
            while not self._stopped:
                ok, bgr = cap.read()
                if not ok:
                    break
                if idx % step == 0:
                    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                    h, w = gray.shape
                    yield Frame(w, h, gray.tobytes(), time.time())
                    yielded += 1
                    if self.max_frames and yielded >= self.max_frames:
                        break
                idx += 1
        finally:
            cap.release()
