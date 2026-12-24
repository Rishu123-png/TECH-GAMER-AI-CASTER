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
        # Live readout surface (what the screen actually said — dashboards show this)
        self.last_ocr_text: str = ""
        self.last_ocr_at: float | None = None
        self.last_player_count_read: int | None = None
        self.last_zone_timer: int | None = None
        self._last_zone_timer: int | None = None
        self.last_feed_entries: list[dict] = []
        self._booyah_seen = False

    def reset(self) -> None:
        self._prev_killfeed = None
        self._prev_zone = None
        self._last_player_count = None
        self._killfeed_times.clear()
        self._last_event_at = None
        self._frames_seen = 0
        self.last_ocr_text = ""
        self.last_ocr_at = None
        self.last_player_count_read = None
        self.last_zone_timer = None
        self._last_zone_timer = None
        self.last_feed_entries = []
        self._booyah_seen = False

    @property
    def ocr_name(self) -> str:
        return getattr(self.ocr, "name", "none") if self.ocr is not None else "none"

    def detect(self, frame: Frame, now: float | None = None) -> list[GameEvent]:
        from .killfeed import parse_killfeed_text, parse_zone_timer
        now = frame.timestamp or (now if now is not None else time.time())
        self._frames_seen += 1
        events: list[GameEvent] = []

        killfeed = roi_bytes(frame, *self.rois["killfeed"])
        zone = roi_bytes(frame, *self.rois["zone"])
        diff = mean_abs_diff(self._prev_killfeed, killfeed) if self._prev_killfeed is not None else 0.0
        diff_fired = diff >= self.s.killfeed_diff_threshold

        # --- OCR: read the actual HUD text (names / count / timer / booyah) ---
        ocr_text, count = "", None
        if self.ocr is not None:
            try:
                ocr_text, count = self.ocr.read_hud(frame)
            except Exception:
                ocr_text, count = "", None
        self.last_ocr_text = ocr_text
        self.last_ocr_at = now
        self.last_player_count_read = count
        feed_entries = parse_killfeed_text(ocr_text) if ocr_text else []
        self.last_feed_entries = [
            {"killer": e.killer, "victim": e.victim, "action": e.action,
             "confidence": e.confidence, "raw": e.raw_line} for e in feed_entries]
        zone_timer = parse_zone_timer(ocr_text) if ocr_text else None
        self.last_zone_timer = zone_timer

        if count is not None and count != self._last_player_count:
            events.append(GameEvent(
                type=EventType.PLAYER_COUNT_CHANGE, confidence=0.9,
                evidence=f"HUD player count changed to {count} (OCR)",
                player_count=count, timestamp=now, source="vision",
                metadata={"ocr_text_tail": ocr_text[-80:]}))
            if count <= 10 and (self._last_player_count is None or self._last_player_count > 10):
                events.append(GameEvent(
                    type=EventType.FINAL_ZONE, confidence=0.9,
                    evidence=f"only {count} players remain - late zone situation (OCR count)",
                    player_count=count, timestamp=now, source="vision"))
            self._last_player_count = count

        if "booyah" in ocr_text.lower() and not self._booyah_seen:
            self._booyah_seen = True
            events.append(GameEvent(
                type=EventType.BOOYAH, confidence=0.95,
                evidence="Booyah victory text read by OCR", timestamp=now, source="vision"))

        # --- Named feed events from OCR (real player names, when read) ----------
        named_fired = False
        for entry in feed_entries:
            conf = entry.confidence
            if diff_fired:
                conf = max(conf, 0.88)  # visual change + readable names agree
            if entry.killer and entry.victim:
                evidence = f"kill feed: {entry.killer} -> {entry.victim} ({entry.action}, OCR)"
            elif entry.victim:
                evidence = f"kill feed: {entry.victim} {entry.action} (OCR)"
            else:
                evidence = f"kill feed: {entry.killer} {entry.action} (OCR)"
            events.append(GameEvent(
                type=EventType.KNOCK_DOWN if entry.action == "knock" else EventType.CONFIRMED_ELIMINATION,
                confidence=round(min(conf, 0.97), 3), evidence=evidence,
                player_name=entry.victim, timestamp=now, source="vision",
                metadata={"killer": entry.killer, "action": entry.action,
                          "ocr_line": entry.raw_line[:120]}))
            named_fired = True
            self._killfeed_times.append(now)

        # --- Generic kill-feed change (ROI diff) when OCR gave no names ---------
        if diff_fired and not named_fired:
            events.append(GameEvent(
                type=EventType.KILL_FEED_CHANGE,
                confidence=round(min(0.95, 0.55 + diff * 2.0), 3),
                evidence="kill feed area changed on screen (no readable name)",
                timestamp=now, source="vision", metadata={"diff": round(diff, 4)}))
            self._killfeed_times.append(now)

        if diff_fired or named_fired:
            recent = [t for t in self._killfeed_times if now - t <= self.s.multi_engagement_window_sec]
            if len(recent) >= self.s.multi_engagement_count:
                events.append(GameEvent(
                    type=EventType.MULTIPLE_ENGAGEMENTS, confidence=0.85,
                    evidence=f"{len(recent)} kill-feed events within "
                             f"{int(self.s.multi_engagement_window_sec)}s",
                    timestamp=now, source="vision"))

        # --- Zone timer from OCR ---------------------------------------------------
        if zone_timer is not None and (self._last_zone_timer is None
                                       or abs(zone_timer - self._last_zone_timer) >= 5):
            events.append(GameEvent(
                type=EventType.SAFE_ZONE_CHANGE, confidence=0.85,
                evidence=f"zone shrinking in {zone_timer // 60}:{zone_timer % 60:02d} (OCR timer)",
                timestamp=now, source="vision", metadata={"zone_timer_sec": zone_timer}))
        if zone_timer is not None:
            self._last_zone_timer = zone_timer

        self._prev_killfeed = killfeed

        # --- Zone banner ROI change (fallback when OCR read nothing) ------------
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
