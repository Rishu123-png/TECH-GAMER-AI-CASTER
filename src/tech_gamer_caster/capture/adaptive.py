"""Adaptive frame sampling policy (S3).

Fixed-interval sampling wastes OCR on still menus and lags during
fights. This tiny policy adjusts the *effective* interval from two
live signals the engine already measures:

* **activity** — detector's last HUD-change magnitude (kill-feed/zone
  ROI diff). Bursts of change → sample at the minimum interval;
  sustained stillness → relax toward the maximum (less CPU/OCR).
* **OCR latency** — if reads get slow, the sampler flags latency
  pressure (status surface) so operators can raise `ocr_every_n_frames`
  or lower cast width; sampling itself stays within [min, max].

Bounds are hard: the interval can never leave
``[min_interval, max_interval]`` regardless of signals, and every
adjustment is visible via ``status()`` (no silent behaviour changes).
Sources that pace internally (OBS screenshot source) consult the
sampler; replay/screen pacing is unchanged.
"""
from __future__ import annotations

import threading

from ..logging_setup import get_logger

log = get_logger(__name__)


class AdaptiveSampler:
    def __init__(self, base_interval: float = 0.5, min_interval: float = 0.25,
                 max_interval: float = 2.0, enabled: bool = True,
                 activity_threshold: float = 0.15, quiet_threshold: float = 0.02,
                 ocr_latency_budget_ms: float = 900.0):
        self.base_interval = max(0.05, float(base_interval))
        self.min_interval = max(0.05, min(float(min_interval), self.base_interval))
        self.max_interval = max(self.min_interval, float(max_interval))
        self.enabled = bool(enabled)
        self.activity_threshold = float(activity_threshold)
        self.quiet_threshold = float(quiet_threshold)
        self.ocr_latency_budget_ms = float(ocr_latency_budget_ms)
        self._interval = self.base_interval
        self._quiet_streak = 0
        self._updates = 0
        self._last_activity: float | None = None
        self._last_ocr_latency_ms: float | None = None
        self._lock = threading.Lock()

    def current_interval(self) -> float:
        with self._lock:
            return self.base_interval if not self.enabled else self._interval

    def update(self, activity: float, ocr_latency_ms: float | None = None) -> float:
        """Feed one frame's signals; returns the new effective interval."""
        with self._lock:
            self._updates += 1
            self._last_activity = float(activity or 0.0)
            if ocr_latency_ms is not None:
                self._last_ocr_latency_ms = float(ocr_latency_ms)
            if not self.enabled:
                return self.base_interval
            if self._last_activity >= self.activity_threshold:
                # Fight/feed activity: get to minimum fast.
                self._interval = max(self.min_interval, self._interval * 0.5)
                self._quiet_streak = 0
            elif self._last_activity <= self.quiet_threshold:
                self._quiet_streak += 1
                if self._quiet_streak >= 3:
                    self._interval = min(self.max_interval, self._interval * 1.25)
            else:
                self._quiet_streak = 0
                # drift slowly back toward base in middling activity
                self._interval += (self.base_interval - self._interval) * 0.1
            self._interval = min(self.max_interval, max(self.min_interval, self._interval))
            return self._interval

    @property
    def latency_pressure(self) -> bool:
        return (self._last_ocr_latency_ms is not None
                and self._last_ocr_latency_ms > self.ocr_latency_budget_ms)

    def status(self) -> dict:
        with self._lock:
            return {
                "enabled": self.enabled,
                "base_interval": self.base_interval,
                "min_interval": self.min_interval,
                "max_interval": self.max_interval,
                "current_interval": round(self._interval if self.enabled else self.base_interval, 3),
                "last_activity": self._last_activity,
                "last_ocr_latency_ms": self._last_ocr_latency_ms,
                "latency_pressure": self.latency_pressure,
                "updates": self._updates,
            }
