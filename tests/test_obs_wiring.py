"""OBS-first wiring: engine methods, config defaults, CLI surface.

Real OBS remains unverified here (sandbox has no OBS/websockets/PIL);
the frame source is exercised through fakes.
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import tech_gamer_caster.capture.obs_source as obs_source_mod
from tech_gamer_caster.app import CasterEngine
from tech_gamer_caster.cli import build_parser
from tech_gamer_caster.config import AppConfig
from tech_gamer_caster.models import ProviderSettings
from tech_gamer_caster.vision.detector import Frame


class FakeOBS:
    def __init__(self):
        self.connected = True
        self.password = None
        self.last_error = None
        self.current_scene = "Main"

    def connect(self, timeout=5.0):
        self.connected = True
        return {}

    def reconnect(self, timeout=5.0):
        self.connected = True
        return {}

    def disconnect(self):
        self.connected = False

    def status(self):
        return {"connected": self.connected, "host": "127.0.0.1", "port": 4455,
                "current_scene": self.current_scene, "streaming": False,
                "recording": False, "last_error": self.last_error,
                "client_library": "fake"}

    def verify_source(self, scene, source):
        return {"scene": scene, "source": source, "exists": source == "Game Capture",
                "in_scene": source == "Game Capture", "kind": "game_capture", "checked": True}

    def list_scenes(self):
        return [{"name": "Main"}]

    def list_inputs(self):
        return [{"name": "Game Capture", "kind": "game_capture"}]

    def get_source_screenshot(self, source_name, image_format="png", width=0,
                              height=0, quality=None):
        return b"fake-frame"


class TestOBSConfigDefaults(unittest.TestCase):
    def test_input_mode_defaults_obs_first(self):
        self.assertEqual(AppConfig().input_mode, "obs")
        p = ProviderSettings()
        self.assertEqual((p.obs_scene, p.obs_source), ("", ""))


class TestEngineOBSInput(unittest.TestCase):
    def test_listing_disconnected_is_honest(self):
        engine = CasterEngine(AppConfig(), db_path=":memory:")
        try:
            listing = engine.obs_listing()
            self.assertFalse(listing["connected"])
            self.assertEqual(listing["scenes"], [])
        finally:
            engine.close()

    def test_start_without_obs_returns_error_starts_nothing(self):
        engine = CasterEngine(AppConfig(), db_path=":memory:")
        try:
            result = engine.start_obs_capture(scene="Main", source="Game Capture")
            self.assertTrue(result.get("obs_input_error"))
            self.assertFalse(engine.capture_status().get("running"))
        finally:
            engine.close()

    def test_start_with_verified_fake_obs_runs_and_reports(self):
        engine = CasterEngine(AppConfig(), db_path=":memory:")
        orig_decode = obs_source_mod.decode_image_bytes
        obs_source_mod.decode_image_bytes = lambda b: Frame.solid(320, 180, 7)
        engine.obs = FakeOBS()
        try:
            result = engine.start_obs_capture(scene="Main", source="Game Capture",
                                              sample_interval_sec=0.05)
            self.assertIsNone(result.get("obs_input_error"))
            deadline = time.time() + 3
            while time.time() < deadline and engine.capture_status().get("frames_seen", 0) < 2:
                time.sleep(0.02)
            self.assertGreaterEqual(engine.capture_status()["frames_seen"], 2)
            oi = engine.obs_input_status()
            self.assertTrue(oi["running"])
            self.assertEqual(oi["live"]["source"], "Game Capture")
            self.assertEqual(oi["live"]["width"], 320)
            snap = engine.snapshot()
            self.assertEqual(snap["obs_input"]["configured"]["source"], "Game Capture")
            self.assertEqual(snap["input"]["name"], "obs (worker)")
        finally:
            engine.stop_capture()
            obs_source_mod.decode_image_bytes = orig_decode
            engine.close()

    def test_bad_source_rejected_before_worker_starts(self):
        engine = CasterEngine(AppConfig(), db_path=":memory:")
        engine.obs = FakeOBS()
        try:
            result = engine.start_obs_capture(scene="Main", source="NoSuchSource")
            self.assertIn("not verified", result.get("obs_input_error") or "")
            self.assertFalse(engine.capture_status().get("running"))
        finally:
            engine.close()


class TestCLIParsing(unittest.TestCase):
    def test_capture_obs_args(self):
        args = build_parser().parse_args(
            ["capture", "--source", "obs", "--obs-scene", "Main",
             "--obs-source", "Game Capture", "--obs-format", "jpg", "--obs-width", "960"])
        self.assertEqual(args.source, "obs")
        self.assertEqual(args.obs_source, "Game Capture")
        self.assertEqual(args.obs_format, "jpg")
        self.assertEqual(args.obs_width, 960)

    def test_obs_list_command_exists(self):
        args = build_parser().parse_args(["obs-list", "--scene", "Main"])
        self.assertEqual(args.scene, "Main")
        self.assertTrue(callable(args.func))


if __name__ == "__main__":
    unittest.main()
