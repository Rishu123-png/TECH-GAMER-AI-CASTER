"""S5 framework: honest unavailable without calibrated minimap ROI;
inference-only candidates with it. No real footage exists yet — these
tests use synthetic frames and assert NO identity/position claims."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tech_gamer_caster.app import CasterEngine
from tech_gamer_caster.config import AppConfig
from tech_gamer_caster.memory import MatchMemory
from tech_gamer_caster.models import GameEvent, EventType, VisionSettings
from tech_gamer_caster.vision.detector import EventDetector, Frame
from tech_gamer_caster.vision.spectator import SpectatorVision


class TestSpectatorUnavailable(unittest.TestCase):
    def test_no_minimap_roi_is_unavailable_not_guessed(self):
        sv = SpectatorVision(enabled=True)
        f = Frame.solid(320, 180, 80)
        result = sv.analyze(f, {"killfeed": (0.6, 0.0, 1.0, 0.3)})
        self.assertFalse(result["available"])
        self.assertEqual(result["lane"], "unavailable")
        self.assertIn("not calibrated", result["reason"])
        self.assertIsNone(result["minimap_activity"])

    def test_disabled_reports_disabled(self):
        sv = SpectatorVision(enabled=False)
        result = sv.analyze(Frame.solid(320, 180, 1), {"minimap": (0.7, 0.6, 0.95, 0.9)})
        self.assertIn("disabled", result["reason"])

    def test_status_never_claims_tracking(self):
        st = SpectatorVision().status()
        self.assertIn("unavailable", st["visible_player_tracking"])
        self.assertIn("unavailable", st["team_locations"])


class TestSpectatorCalibrated(unittest.TestCase):
    ROIS = {"killfeed": (0.62, 0.02, 0.99, 0.30), "minimap": (0.70, 0.60, 0.95, 0.90)}

    def test_minimap_activity_is_magnitude_only(self):
        sv = SpectatorVision(enabled=True)
        f1 = Frame.solid(640, 360, 60)
        r1 = sv.analyze(f1, self.ROIS)
        self.assertTrue(r1["available"])
        self.assertEqual(r1["lane"], "inference")
        self.assertEqual(r1["minimap_activity"], 0.0)      # first frame: no prev
        f2 = f1.with_roi_filled(0.70, 0.60, 0.95, 0.90, 200)   # only minimap changed
        r2 = sv.analyze(f2, self.ROIS)
        self.assertGreater(r2["minimap_activity"], 0.1)
        self.assertTrue(r2["minimap_active"])
        # No identity/position keys exist — by design.
        for forbidden in ("player", "team_location", "position", "heading"):
            self.assertNotIn(forbidden, {k.lower() for k in r2.keys()})

    def test_camera_switch_candidate_needs_global_change_without_feed(self):
        sv = SpectatorVision(enabled=True, camera_switch_threshold=0.3)
        sv.analyze(Frame.solid(640, 360, 40), self.ROIS, killfeed_diff=0.0)
        # Whole frame jumps, feed quiet → candidate.
        r = sv.analyze(Frame.solid(640, 360, 220), self.ROIS, killfeed_diff=0.0)
        self.assertTrue(r["camera_switch_candidate"])
        # Feed burst explains the change → no candidate.
        sv2 = SpectatorVision(enabled=True, camera_switch_threshold=0.3)
        sv2.analyze(Frame.solid(640, 360, 40), self.ROIS, killfeed_diff=0.0)
        r2 = sv2.analyze(Frame.solid(640, 360, 220), self.ROIS, killfeed_diff=0.6)
        self.assertFalse(r2["camera_switch_candidate"])

    def test_roster_from_verified_memory_only(self):
        mem = MatchMemory()
        mem.start_match(1, "T", "M", 1)
        mem.add_event(GameEvent(type=EventType.CONFIRMED_ELIMINATION, source="ocr",
                                player_name="RahulVerma",
                                metadata={"killer": "ShadowFox"},
                                confidence=0.9))
        sv = SpectatorVision(enabled=True)
        r = sv.analyze(Frame.solid(640, 360, 60), self.ROIS, memory=mem)
        self.assertEqual(r["visible_roster"], ["RahulVerma", "ShadowFox"])
        joined_notes = " ".join(r["notes"]).lower()
        self.assertIn("never assigns", joined_notes.replace("never", "never")) \
            if "never" in joined_notes else self.assertIn("unavailable without", joined_notes)


class TestDetectorIntegration(unittest.TestCase):
    def test_default_detector_reports_unavailable(self):
        d = EventDetector(VisionSettings())
        d.detect(Frame.solid(640, 360, 50))
        last = d.last_spectator
        self.assertFalse(last["available"])
        self.assertIn("not calibrated", last["reason"])

    def test_profile_minimap_activates_detector_signal(self):
        settings = VisionSettings(hud_profiles=[
            {"name": "with-minimap", "width": 640, "height": 360,
             "rois": {"minimap": [0.70, 0.60, 0.95, 0.90]}}])
        d = EventDetector(settings)
        d.detect(Frame.solid(640, 360, 50))
        f2 = Frame.solid(640, 360, 50).with_roi_filled(0.70, 0.60, 0.95, 0.90, 190)
        d.detect(f2)
        self.assertTrue(d.last_spectator["available"])
        self.assertGreater(d.last_spectator["minimap_activity"], 0.1)
        self.assertGreater(d.last_activity, 0.0)   # feeds adaptive sampling

    def test_engine_snapshot_exposes_spectator_status(self):
        engine = CasterEngine(AppConfig(), db_path=":memory:")
        try:
            snap = engine.snapshot()
            self.assertIn("spectator_vision", snap)
            self.assertIn("unavailable", snap["spectator_vision"]["team_locations"])
        finally:
            engine.close()


if __name__ == "__main__":
    unittest.main()
