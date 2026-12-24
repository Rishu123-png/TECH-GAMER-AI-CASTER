"""ROI calibration + packaging tests (stdlib unittest)."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
ROOT = Path(__file__).resolve().parents[1]

from tech_gamer_caster.app import CasterEngine
from tech_gamer_caster.capture.screen import SyntheticSource
from tech_gamer_caster.config import AppConfig
from tech_gamer_caster.models import EventType, VisionSettings
from tech_gamer_caster.vision.calibration import (analyze_frames,
                                                  evaluate_frames,
                                                  suggest_threshold)
from tech_gamer_caster.vision.detector import EventDetector, Frame
from tech_gamer_caster.vision.roi import (roi_map_ascii, validate_roi,
                                          validate_rois)


def synthetic_frames(n=40):
    return list(SyntheticSource(frames_total=n, killfeed_every=6,
                                sample_interval_sec=0.0).frames())


class TestROIValidation(unittest.TestCase):
    def test_valid_and_rounding(self):
        self.assertEqual(validate_roi("killfeed", [0.620001, 0, 1, 0.3]), (0.62, 0.0, 1.0, 0.3))

    def test_rejects_empty_and_out_of_range(self):
        with self.assertRaises(ValueError):
            validate_roi("killfeed", (0.5, 0.0, 0.5, 0.3))
        with self.assertRaises(ValueError):
            validate_roi("killfeed", (-0.1, 0.0, 0.9, 0.3))
        with self.assertRaises(ValueError):
            validate_roi("killfeed", (0.0, 0.0, 1.2, 0.3))

    def test_partial_merge_and_unknown_name(self):
        merged = validate_rois({"killfeed": (0.5, 0.0, 1.0, 0.25)})
        self.assertIn("zone", merged)  # defaults fill the gaps
        with self.assertRaises(ValueError):
            validate_rois({"minimap_xyz": (0, 0, 1, 1)})

    def test_ascii_map_marks(self):
        m = roi_map_ascii(validate_rois({}))
        for ch in ("K", "P", "Z"):
            self.assertIn(ch, m)


class TestCustomROIDetector(unittest.TestCase):
    def test_change_outside_killfeed_roi_does_not_fire(self):
        d = EventDetector(VisionSettings())
        d.detect(Frame.solid(100, 100, 10))
        events = d.detect(Frame.solid(100, 100, 10).with_roi_filled(0.0, 0.0, 0.3, 0.3, 230))
        self.assertFalse(any(e.type == EventType.KILL_FEED_CHANGE for e in events))

    def test_custom_roi_captures_left_side_change(self):
        settings = VisionSettings()
        settings.rois = validate_rois({"killfeed": (0.0, 0.0, 0.3, 0.3)})
        d = EventDetector(settings)
        d.detect(Frame.solid(100, 100, 10))
        events = d.detect(Frame.solid(100, 100, 10).with_roi_filled(0.0, 0.0, 0.3, 0.3, 230))
        self.assertTrue(any(e.type == EventType.KILL_FEED_CHANGE for e in events))


class TestCalibrationAnalysis(unittest.TestCase):
    def test_synthetic_profile(self):
        profile = analyze_frames(synthetic_frames(), source="test")
        self.assertGreater(profile.frames_analyzed, 10)
        self.assertTrue(0.02 <= profile.threshold <= 0.25)
        self.assertIn("killfeed", profile.stats)
        self.assertGreater(profile.stats["killfeed"]["p95_diff"], 0.1)
        snippet = profile.to_toml_snippet()
        self.assertIn("[vision.rois]", snippet)
        self.assertIn("killfeed_diff_threshold", snippet)
        data = json.loads(profile.to_json())
        self.assertEqual(data["frames_analyzed"], profile.frames_analyzed)

    def test_evaluate_timeline(self):
        result = evaluate_frames(synthetic_frames(), threshold=0.06)
        self.assertGreater(result["total"], 0)
        self.assertTrue(all("type" in e for e in result["events"]))

    def test_suggest_threshold_clamps(self):
        self.assertEqual(suggest_threshold([0.0, 0.0]), 0.06)       # too few samples
        self.assertEqual(suggest_threshold([0.9] * 20), 0.25)        # clamp high
        self.assertEqual(suggest_threshold([0.0] * 20), 0.02)        # clamp low

    def test_config_loads_calibration_profile(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "local.toml"
            path.write_text(
                "[vision]\nkillfeed_diff_threshold = 0.123\n"
                "[vision.rois]\nzone = [0.30, 0.02, 0.60, 0.16]\n", encoding="utf-8")
            cfg = AppConfig.load(path)
        self.assertAlmostEqual(cfg.vision.killfeed_diff_threshold, 0.123)
        self.assertEqual(cfg.vision.rois["zone"], (0.30, 0.02, 0.60, 0.16))
        self.assertIn("killfeed", cfg.vision.rois)  # defaults preserved

    def test_config_invalid_rois_fall_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bad.toml"
            path.write_text("[vision.rois]\nkillfeed = [0.9, 0.0, 0.1, 0.3]\n", encoding="utf-8")
            cfg = AppConfig.load(path)
        self.assertEqual(cfg.vision.rois["killfeed"], (0.62, 0.02, 0.99, 0.30))


class TestEngineRecalibrate(unittest.TestCase):
    def test_apply_and_reject(self):
        engine = CasterEngine(AppConfig(), db_path=":memory:")
        try:
            ok = engine.recalibrate({"killfeed": (0.55, 0.0, 0.99, 0.28)}, threshold=0.09)
            self.assertIsNone(ok["calibration_error"])
            self.assertEqual(engine.config.vision.rois["killfeed"], (0.55, 0.0, 0.99, 0.28))
            self.assertAlmostEqual(engine.config.vision.killfeed_diff_threshold, 0.09)
            bad = engine.recalibrate({"killfeed": (0.9, 0.0, 0.1, 0.3)})
            self.assertIn("calibration_error", bad)
            self.assertIsNotNone(bad["calibration_error"])
            # rejected change must not clobber the working profile
            self.assertEqual(engine.config.vision.rois["killfeed"], (0.55, 0.0, 0.99, 0.28))
            snap = engine.snapshot()
            self.assertIn("killfeed", snap["vision_settings"]["rois"])
            self.assertIn("latencies_ms", snap)
        finally:
            engine.close()


class TestPackaging(unittest.TestCase):
    def test_build_exe_dry_run(self):
        proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "build_exe.py"), "--dry-run"],
                              capture_output=True, text=True, timeout=60, cwd=ROOT)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("DRY RUN", proc.stdout)
        self.assertIn("PyInstaller", proc.stdout)

    def test_spec_and_setup_scripts_exist(self):
        for rel in ("packaging/tech_gamer_caster.spec", "packaging/desktop_entry.py",
                    "scripts/setup_windows.ps1", "scripts/setup_windows.bat",
                    "scripts/build_exe.bat", "scripts/run_desktop.py", "scripts/run_web.py"):
            self.assertTrue((ROOT / rel).is_file(), rel)
        spec = (ROOT / "packaging" / "tech_gamer_caster.spec").read_text()
        self.assertIn("TECH-GAMER-AI-CASTER", spec)
        self.assertIn("desktop_entry.py", spec)

    @unittest.skipUnless(importlib.util.find_spec("PySide6") is None,
                         "only testable without Qt (would open a GUI otherwise)")
    def test_launcher_friendly_without_qt(self):
        proc = subprocess.run([sys.executable, "-m", "tech_gamer_caster.desktop.launcher"],
                              capture_output=True, text=True, timeout=60, cwd=ROOT,
                              env={**os.environ, "PYTHONPATH": str(ROOT / "src")})
        self.assertEqual(proc.returncode, 2)
        self.assertIn("PySide6 is not installed", proc.stderr)


class TestWebCalibrationAPI(unittest.TestCase):
    def test_synthetic_and_apply_endpoints(self):
        from http.server import ThreadingHTTPServer
        from tech_gamer_caster.web.server import make_handler

        engine = CasterEngine(AppConfig(), db_path=":memory:")
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(engine))
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            def post(path, payload):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}", data=json.dumps(payload).encode(),
                    method="POST", headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    return json.loads(r.read())

            synth = post("/api/calibrate/synthetic", {})
            self.assertIn("profile", synth)
            self.assertGreater(synth["detected_events"], 0)
            applied = post("/api/calibrate/apply",
                           {"rois": {"killfeed": [0.6, 0.02, 0.99, 0.3]}, "threshold": 0.08})
            self.assertIsNone(applied["calibration_error"])
            rejected = post("/api/calibrate/apply", {"rois": {"killfeed": [0.9, 0, 0.1, 0.3]}})
            self.assertIsNotNone(rejected["calibration_error"])
        finally:
            server.shutdown()
            engine.close()


if __name__ == "__main__":
    unittest.main()
