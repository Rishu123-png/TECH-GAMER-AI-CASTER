"""Lightweight, dependency-free event detector.

Frames are plain grayscale ``bytes`` (width x height). OpenCV / MSS /
Pillow adapters convert real captures into this shape, so the detector
itself is unit-testable with synthetic frames on any machine.

Honesty note: ROI-diff detection can reliably say *"the kill-feed area
changed"*; it cannot by itself read names. Names/counts only arrive
through the OCR provider, and only then are they attached to events.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from typing import TYPE_CHECKING

from ..models import EventType, GameEvent, VisionSettings

if TYPE_CHECKING:
    from .ocr import OCRProvider


@dataclass
class Frame:
    width: int
    height: int
    gray: bytes                      # row-major, len == width*height
    timestamp: float = 0.0

    @staticmethod
    def solid(width: int, height: int, value: int, timestamp: float = 0.0) -> "Frame":
        return Frame(width, height, bytes([value]) * (width * height), timestamp or time.time())

    def with_roi_filled(self, x0f, y0f, x1f, y1f, value: int) -> "Frame":
        """Return a copy with a fractional ROI painted (synthetic tests/demo)."""
        data = bytearray(self.gray)
        x0, x1 = int(x0f * self.width), int(x1f * self.width)
        y0, y1 = int(y0f * self.height), int(y1f * self.height)
        for y in range(max(0, y0), min(self.height, y1)):
            base = y * self.width
            for x in range(max(0, x0), min(self.width, x1)):
                data[base + x] = value
        return Frame(self.width, self.height, bytes(data), self.timestamp)


def roi_bytes(frame: Frame, x0f: float, y0f: float, x1f: float, y1f: float) -> bytes:
    x0, x1 = int(x0f * frame.width), int(x1f * frame.width)
    y0, y1 = int(y0f * frame.height), int(y1f * frame.height)
    out = bytearray()
    for y in range(max(0, y0), min(frame.height, y1)):
        base = y * frame.width
        out += frame.gray[base + max(0, x0): base + max(0, x1)]
    return bytes(out)


def roi_mean(frame: Frame, x0f: float, y0f: float, x1f: float, y1f: float) -> float:
    data = roi_bytes(frame, x0f, y0f, x1f, y1f)
    return (sum(data) / len(data)) if data else 0.0


def mean_abs_diff(a: bytes, b: bytes) -> float:
    """Mean per-byte difference normalised to 0..1 (same-length ROIs only)."""
    if not a or len(a) != len(b):
        return 0.0
    return sum(abs(x - y) for x, y in zip(a, b)) / (len(a) * 255.0)


# HUD regions (fractions of frame). Kill feed top-right, player count
# top-left, zone banner centre-top in typical Free Fire HUD layouts.
KILLFEED_ROI = (0.62, 0.02, 0.99, 0.30)
PLAYERCOUNT_ROI = (0.01, 0.02, 0.20, 0.14)
ZONE_ROI = (0.35, 0.02, 0.65, 0.16)


class EventDetector:
    def __init__(self, settings: VisionSettings | None = None, ocr: OCRProvider | None = None,
                 rois: dict | None = None):
        from .roi import validate_rois
        self.s = settings or VisionSettings()
        self.ocr = ocr
        # Tunable HUD regions (calibration). Falls back to shipped defaults,
        # and to the module constants if a profile is somehow partial.
        self.rois = validate_rois(rois if rois is not None else getattr(self.s, "rois", None))
        self._prev_killfeed: bytes | None = None
        self._prev_zone: bytes | None = None
        self._last_player_count: int | None = None
        self._killfeed_times: list[float] = []
        self._last_event_at: float | None = None
        self._frames_seen = 0

    def reset(self) -> None:
        self._prev_killfeed = None
        self._prev_zone = None
        self._last_player_count = None
        self._killfeed_times.clear()
        self._last_event_at = None
        self._frames_seen = 0

    def detect(self, frame: Frame, now: float | None = None) -> list[GameEvent]:
        now = frame.timestamp or (now if now is not None else time.time())
        self._frames_seen += 1
        events: list[GameEvent] = []

        killfeed = roi_bytes(frame, *self.rois["killfeed"])
        zone = roi_bytes(frame, *self.rois["zone"])

        # --- OCR-driven facts (player count / Booyah / names) ----------
        ocr_text, count = "", None
        if self.ocr is not None:
            try:
                ocr_text, count = self.ocr.read_hud(frame)
            except Exception:
                ocr_text, count = "", None

        if count is not None and count != self._last_player_count:
            conf = 0.9
            events.append(GameEvent(
                type=EventType.PLAYER_COUNT_CHANGE, confidence=conf,
                evidence=f"HUD player count changed to {count}",
                player_count=count, timestamp=now, source="vision",
                metadata={"ocr_text_tail": ocr_text[-80:]}))
            if count <= 10 and (self._last_player_count is None or self._last_player_count > 10):
                events.append(GameEvent(
                    type=EventType.FINAL_ZONE, confidence=conf,
                    evidence=f"only {count} players remain - late zone situation",
                    player_count=count, timestamp=now, source="vision"))
            self._last_player_count = count

        if "booyah" in ocr_text.lower():
            events.append(GameEvent(
                type=EventType.BOOYAH, confidence=0.95,
                evidence="Booyah victory text read by OCR", timestamp=now, source="vision"))

        # --- Kill-feed change (ROI diff) --------------------------------
        if self._prev_killfeed is not None:
            diff = mean_abs_diff(self._prev_killfeed, killfeed)
            if diff >= self.s.killfeed_diff_threshold:
                conf = min(0.95, 0.55 + diff * 2.0)   # bigger change => more certain
                events.append(GameEvent(
                    type=EventType.KILL_FEED_CHANGE, confidence=round(conf, 3),
                    evidence="kill feed area changed on screen", timestamp=now,
                    source="vision", metadata={"diff": round(diff, 4)}))
                self._killfeed_times.append(now)
                # Multiple engagements inside the burst window?
                recent = [t for t in self._killfeed_times if now - t <= self.s.multi_engagement_window_sec]
                if len(recent) >= self.s.multi_engagement_count:
                    events.append(GameEvent(
                        type=EventType.MULTIPLE_ENGAGEMENTS, confidence=0.85,
                        evidence=f"{len(recent)} kill-feed changes within "
                                 f"{int(self.s.multi_engagement_window_sec)}s",
                        timestamp=now, source="vision"))
        self._prev_killfeed = killfeed

        # --- Zone banner change ------------------------------------------
        if self._prev_zone is not None and not events:
            zdiff = mean_abs_diff(self._prev_zone, zone)
            if zdiff >= self.s.killfeed_diff_threshold * 1.5:
                events.append(GameEvent(
                    type=EventType.SAFE_ZONE_CHANGE, confidence=round(min(0.9, 0.5 + zdiff * 2), 3),
                    evidence="zone indicator area changed on screen",
                    timestamp=now, source="vision", metadata={"diff": round(zdiff, 4)}))
        self._prev_zone = zone

        if events:
            self._last_event_at = now
        return events
