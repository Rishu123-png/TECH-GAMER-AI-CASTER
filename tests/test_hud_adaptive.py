"""S3: HUD profiles (no invented coords) + adaptive sampling policy."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tech_gamer_caster.app import CasterEngine
from tech_gamer_caster.capture.adaptive import AdaptiveSampler
from tech_gamer_caster.capture.obs_source import OBSFrameSource
from tech_gamer_caster.config import AppConfig
from tech_gamer_caster.models import EventType, VisionSettings
from tech_gamer_caster.vision.detector import EventDetector, Frame
from tech_gamer_caster.vision.hud_profiles import (HudProfileStore,
                                                   default_profile,
                                                   profile_from_dict)
from tech_gamer_caster.vision.ocr import OcrResult, OcrWord


class TestHudProfiles(unittest.TestCase):
    def test_default_profile_has_no_invented_minimap(self):
        p = default_profile({"killfeed": (0.62, 0.02, 0.99, 0.30),
                             "player_count": (0.01, 0.02, 0.20, 0.14),
                             "zone": (0.35, 0.02, 0.62, 0.16)})
        self.assertIsNotNone(p.roi("killfeed"))
        self.assertIsNone(p.roi("minimap"))            # unavailable, not guessed
        self.assertIsNone(p.roi("spectator_info"))

    def test_select_exact_aspect_and_default(self):
        store = HudProfileStore(profiles=[
            {"name": "720p-cast", "width": 1280, "height": 720,
             "rois": {"killfeed": [0.6, 0.02, 0.99, 0.3], "minimap": [0.7, 0.6, 0.95, 0.9]}},
            {"name": "1080p", "width": 1920, "height": 1080,
             "rois": {"killfeed": [0.62, 0.02, 0.99, 0.3]}},
        ], fallback_rois={"killfeed": (0.62, 0.02, 0.99, 0.30)})
        self.assertEqual(store.select(1280, 720).name, "720p-cast")
        self.assertEqual(store.select(1920, 1080).name, "1080p")
        # same-aspect nearest for an unlisted 16:9 size
        self.assertIn(store.select(1600, 900).name, ("720p-cast", "1080p"))
        # portrait/unknown aspect falls back to default profile
        self.assertEqual(store.select(720, 1280).name.startswith("default"), True)
        self.assertIsNotNone(store.select(1280, 720).roi("minimap"))

    def test_invalid_profile_skipped_not_fatal(self):
        store = HudProfileStore(profiles=[
            {"name": "bad", "width": 800, "height": 450,
             "rois": {"killfeed": [0.9, 0.1, 0.2, 0.5]}},      # x1<=x0 invalid
            {"name": "good", "width": 800, "height": 600,
             "rois": {"killfeed": [0.6, 0.02, 0.99, 0.3]}},
        ])
        self.assertEqual([p.name for p in store.profiles], ["good"])

    def test_profile_from_dict_rejects_unknown_roi(self):
        with self.assertRaises(ValueError):
            profile_from_dict({"name": "x", "rois": {"bogus_roi": [0, 0, 1, 1]}})

    def test_config_profiles_parse(self):
        cfg = AppConfig()
        cfg._apply({"vision": {"profiles": [
            {"name": "phone-cast", "width": 1280, "height": 720,
             "rois": {"minimap": [0.7, 0.6, 0.95, 0.9]}}]}})
        self.assertEqual(cfg.vision.hud_profiles[0]["name"], "phone-cast")


class LeftWordsOCR:
    name = "stub-left"

    def read_hud_words(self, frame):
        words = [OcrWord("ShadowFox", 0.95, (20, 12, 90, 24)),
                 OcrWord("—", 0.95, (95, 12, 115, 24)),
                 OcrWord("RahulVerma", 0.95, (120, 12, 190, 24))]
        return OcrResult(text="ShadowFox — RahulVerma", words=words)


class TestDetectorUsesActiveProfile(unittest.TestCase):
    def _detector(self):
        settings = VisionSettings(hud_profiles=[
            {"name": "left-feed-640", "width": 640, "height": 360,
             "rois": {"killfeed": [0.02, 0.02, 0.40, 0.30]}}])
        return EventDetector(settings, ocr=LeftWordsOCR())

    def test_words_outside_active_profile_roi_ignored(self):
        d = self._detector()
        f_small = Frame.solid(320, 180, 10)   # default profile: feed is top-RIGHT
        events = d.detect(f_small)
        self.assertFalse(any(e.type == EventType.CONFIRMED_ELIMINATION for e in events))
        for e in events:
            self.assertIsNone(e.player_name)

    def test_words_inside_active_profile_roi_fire(self):
        d = self._detector()
        f_big = Frame.solid(640, 360, 10)     # profile: feed is top-LEFT
        events = d.detect(f_big)
        elims = [e for e in events if e.type == EventType.CONFIRMED_ELIMINATION]
        self.assertEqual(len(elims), 1)
        self.assertEqual(d.active_profile_name, "left-feed-640")


class TestAdaptiveSampler(unittest.TestCase):
    def test_high_activity_drops_to_min_low_rises_to_max(self):
        s = AdaptiveSampler(base_interval=0.5, min_interval=0.25, max_interval=2.0)
        for _ in range(5):
            s.update(activity=0.6)
        self.assertEqual(s.current_interval(), 0.25)
        for _ in range(30):
            s.update(activity=0.0)
        self.assertEqual(s.current_interval(), 2.0)
        st = s.status()
        self.assertEqual(st["max_interval"], 2.0)
        self.assertGreater(st["updates"], 0)

    def test_disabled_returns_base(self):
        s = AdaptiveSampler(base_interval=0.5, enabled=False)
        s.update(activity=1.0)
        self.assertEqual(s.current_interval(), 0.5)

    def test_never_outside_bounds(self):
        s = AdaptiveSampler(base_interval=0.5, min_interval=0.25, max_interval=1.0)
        for act in (1.0, 0.0, 0.5, 0.0, 1.0):
            iv = s.update(activity=act)
            self.assertTrue(0.25 <= iv <= 1.0)

    def test_latency_pressure_flag(self):
        s = AdaptiveSampler(ocr_latency_budget_ms=900)
        s.update(activity=0.1, ocr_latency_ms=1500)
        self.assertTrue(s.latency_pressure)
        self.assertTrue(s.status()["latency_pressure"])


class FakeOBSClient:
    connected = True
    last_error = None

    def verify_source(self, scene, source):
        return {"exists": True, "in_scene": True, "kind": "game_capture", "checked": True}

    def get_source_screenshot(self, *a, **k):
        return b"img"


class TestOBSSamplerPacing(unittest.TestCase):
    def test_obs_source_consults_sampler(self):
        calls = []

        class StubSampler:
            def current_interval(self):
                calls.append(1)
                return 0.05

            def status(self):
                return {"enabled": True}

        src = OBSFrameSource(FakeOBSClient(), scene_name="Main", source_name="Game Capture",
                             sample_interval_sec=0.5, decode_fn=lambda b: Frame.solid(320, 180, 7))
        src.set_sampler(StubSampler())
        gen = src.frames()
        next(gen)
        next(gen)
        gen.close()
        src.stop()
        self.assertTrue(calls, "sampler.current_interval must be consulted for pacing")
        self.assertEqual(src.status()["effective_interval_sec"], 0.05)
        self.assertIsNotNone(src.status()["adaptive"])


class TestEngineAttachesSampler(unittest.TestCase):
    def test_sampler_attached_and_fed_by_worker(self):
        class FakeSource:
            name = "fake-obs"
            sample_interval_sec = 0.05

            def __init__(self):
                self.sampler = None
                self._stopped = False

            def set_sampler(self, sampler):
                self.sampler = sampler

            def stop(self):
                self._stopped = True

            def status(self):
                return {"name": "fake-obs", "connected": True}

            def frames(self):
                i = 0
                while not self._stopped:
                    i += 1
                    yield Frame.solid(320, 180, 40 + (i % 2) * 100)
                    time.sleep(0.02)

        engine = CasterEngine(AppConfig(), db_path=":memory:")
        try:
            src = FakeSource()
            engine.start()
            engine.start_capture(src)
            self.assertIsNotNone(src.sampler)
            deadline = time.time() + 3
            while time.time() < deadline and (src.sampler.status()["updates"] < 2
                                              if src.sampler else False):
                time.sleep(0.02)
            self.assertGreaterEqual(src.sampler.status()["updates"], 2)
            vr = engine.vision_readout()
            self.assertIn("hud_profile", vr)
            self.assertIn("last_activity", vr)
        finally:
            engine.stop_capture()
            engine.close()


if __name__ == "__main__":
    unittest.main()
