"""Spectator-vision signals (S5 framework — footage pending).

Honesty contract (binding): everything here is either

* **unavailable** — minimap/spectator ROI not calibrated from real
  spectator footage yet (the shipped default leaves them ``None``), or
* **inference-lane candidates** — generic change magnitudes, never
  presented as facts. Minimap activity can say "something changed on
  the minimap"; it can NEVER say who moved, which team is where, or
  where anyone is. Camera-switch detection is a candidate flag only
  until evaluated on real footage (S6).

Roster association uses only feed-verified names from match memory and
never assigns teams without verified evidence. Visible-player tracking
and marker identification require real footage + evaluation and are
reported unavailable until then.
"""
from __future__ import annotations

import threading

from ..logging_setup import get_logger
from .detector import mean_abs_diff, roi_bytes

log = get_logger(__name__)


class SpectatorVision:
    def __init__(self, enabled: bool = True, camera_switch_threshold: float = 0.35,
                 minimap_activity_threshold: float = 0.02):
        self.enabled = bool(enabled)
        self.camera_switch_threshold = float(camera_switch_threshold)
        self.minimap_activity_threshold = float(minimap_activity_threshold)
        self._prev_minimap: bytes | None = None
        self._prev_frame_sig: tuple[int, ...] | None = None
        self._prev_size: tuple[int, int] | None = None
        self._lock = threading.Lock()
        self._frames_analyzed = 0
        self._last: dict = {"available": False, "reason": "not analyzed yet"}

    # -- helpers ---------------------------------------------------------------
    @staticmethod
    def _frame_signature(frame, samples: int = 256) -> tuple[int, ...]:
        """Cheap whole-frame signature: evenly strided gray samples."""
        data = frame.gray
        n = len(data)
        if n == 0:
            return ()
        step = max(1, n // samples)
        return tuple(data[i] for i in range(0, n, step))

    # -- main entry -------------------------------------------------------------
    def analyze(self, frame, rois: dict, killfeed_diff: float = 0.0,
                memory=None) -> dict:
        """Return spectator signals for one frame. Never raises.

        Output keys: available, reason, minimap_roi_calibrated,
        minimap_activity, minimap_active, camera_switch_candidate,
        global_diff, visible_roster, lane (always "inference" or
        "unavailable"), notes[].
        """
        result: dict = {
            "available": False, "lane": "unavailable",
            "reason": "", "minimap_roi_calibrated": False,
            "minimap_activity": None, "minimap_active": False,
            "camera_switch_candidate": False, "global_diff": None,
            "visible_roster": [], "notes": [],
        }
        if not self.enabled:
            result["reason"] = "spectator vision disabled in settings"
            return result
        minimap_roi = (rois or {}).get("minimap")
        size = (frame.width, frame.height)
        with self._lock:
            self._frames_analyzed += 1
            if self._prev_size != size:
                self._prev_minimap = None
                self._prev_frame_sig = None
                self._prev_size = size
            # Global sampled diff → camera-switch candidate: whole scene
            # changed a lot while the kill-feed HUD barely moved. A feed
            # burst (fight) also changes the frame, hence the feed guard.
            sig = self._frame_signature(frame)
            global_diff = None
            if self._prev_frame_sig and len(self._prev_frame_sig) == len(sig):
                global_diff = (sum(abs(a - b) for a, b in zip(sig, self._prev_frame_sig))
                               / (255.0 * len(sig)))
            self._prev_frame_sig = sig
            result["global_diff"] = (round(global_diff, 4) if global_diff is not None else None)
            if (global_diff is not None
                    and global_diff >= self.camera_switch_threshold
                    and killfeed_diff < 0.05):
                result["camera_switch_candidate"] = True
                result["notes"].append(
                    "whole-frame change without killfeed change — camera may "
                    "have switched (inference only, not a fact)")

            if minimap_roi is None:
                result["reason"] = ("minimap ROI not calibrated — real spectator "
                                    "footage pending (no coordinates invented)")
                self._last = result
                return result

            result["minimap_roi_calibrated"] = True
            crop = roi_bytes(frame, *minimap_roi)
            activity = mean_abs_diff(self._prev_minimap, crop) if self._prev_minimap else 0.0
            self._prev_minimap = crop
            result["minimap_activity"] = round(activity, 4)
            result["minimap_active"] = activity >= self.minimap_activity_threshold
            result["available"] = True
            result["lane"] = "inference"
            result["reason"] = "minimap ROI calibrated; activity is inference-lane only"
            result["notes"].append(
                "minimap activity is a change magnitude only — no player/team "
                "identity or position is inferred from it")
            if memory is not None:
                try:
                    result["visible_roster"] = sorted(memory.confirmed_names())
                except Exception:
                    result["visible_roster"] = []
                result["notes"].append(
                    "roster = feed-verified names only; team association "
                    "unavailable without a verified roster")
            self._last = result
            return result

    def status(self) -> dict:
        with self._lock:
            return {
                "enabled": self.enabled,
                "frames_analyzed": self._frames_analyzed,
                "last": dict(self._last),
                "visible_player_tracking": "unavailable (needs real footage + S6 evaluation)",
                "team_locations": "unavailable (never inferred from minimap/camera)",
            }

    def reset(self) -> None:
        with self._lock:
            self._prev_minimap = None
            self._prev_frame_sig = None
            self._prev_size = None
            self._frames_analyzed = 0
            self._last = {"available": False, "reason": "reset"}
