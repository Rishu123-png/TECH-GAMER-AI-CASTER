"""Calibration: analyse frames, measure per-ROI diffs, suggest threshold.

Idea: a good threshold sits *above* idle-gameplay noise (camera sway,
particles, minimap movement) and *below* a real kill-feed popup. So we
measure consecutive-frame diffs for every ROI over a recording, then:

* ``idle_level``  = median diff (most frames are "nothing happened")
* ``activity``    = p95 diff (the busy moments)
* suggested threshold = clamp( idle_level*2.5 + 0.02 , 0.02 , 0.25 )

You then verify with the detector timeline (`evaluate_frames`) — if it
fires on every camera move, raise it; if it misses popups, lower it.
"""
from __future__ import annotations

import statistics
from collections.abc import Iterable

from ..models import DEFAULT_ROIS
from .detector import EventDetector, Frame, mean_abs_diff, roi_bytes
from .roi import ROI_NAMES, CalibrationProfile, validate_rois


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


def suggest_threshold(diffs: list[float]) -> float:
    """Idle median ×2.5 +0.02, clamped to a sane 0.02..0.25 band."""
    if len(diffs) < 3:
        return 0.06
    idle = statistics.median(diffs)
    return round(max(0.02, min(0.25, idle * 2.5 + 0.02)), 4)


def analyze_frames(frames: Iterable[Frame], rois: dict | None = None,
                   source: str = "") -> CalibrationProfile:
    rois = validate_rois(rois or dict(DEFAULT_ROIS))
    prev: dict[str, bytes] = {}
    diffs: dict[str, list[float]] = {name: [] for name in ROI_NAMES}
    count = 0
    for frame in frames:
        count += 1
        for name in ROI_NAMES:
            cur = roi_bytes(frame, *rois[name])
            if name in prev:
                diffs[name].append(mean_abs_diff(prev[name], cur))
            prev[name] = cur
    stats: dict[str, dict] = {}
    for name, values in diffs.items():
        stats[name] = {
            "frames_compared": len(values),
            "median_diff": round(statistics.median(values), 4) if values else 0.0,
            "p95_diff": round(_percentile(values, 95), 4),
            "max_diff": round(max(values), 4) if values else 0.0,
            "mean_diff": round(statistics.fmean(values), 4) if values else 0.0,
        }
    threshold = suggest_threshold(diffs.get("killfeed", []))
    return CalibrationProfile(rois=rois, threshold=threshold, stats=stats,
                              frames_analyzed=count, source=source)


def evaluate_frames(frames: Iterable[Frame], rois: dict | None = None,
                    threshold: float | None = None) -> dict:
    """Run the real EventDetector over frames; return its event timeline.

    This is the acceptance check after tuning: events should fire on
    kill-feed popups/fights, not on every camera pan.
    """
    from ..models import VisionSettings
    settings = VisionSettings()
    settings.rois = validate_rois(rois or dict(DEFAULT_ROIS))
    if threshold is not None:
        settings.killfeed_diff_threshold = threshold
    detector = EventDetector(settings)
    timeline = []
    for i, frame in enumerate(frames):
        for ev in detector.detect(frame):
            timeline.append({"frame": i, "type": ev.type.value,
                             "confidence": round(ev.confidence, 3),
                             "evidence": ev.evidence})
    return {"events": timeline, "total": len(timeline),
            "rois": {k: list(v) for k, v in settings.rois.items()},
            "killfeed_diff_threshold": settings.killfeed_diff_threshold}
