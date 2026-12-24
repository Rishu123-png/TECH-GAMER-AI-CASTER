"""S7: packaging preflight validates inputs only — never claims the
.exe works (build + verification happen on the user's Windows PC)."""
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_preflight():
    path = REPO_ROOT / "scripts" / "check_packaging.py"
    spec = importlib.util.spec_from_file_location("check_packaging", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestPreflightOnRepo(unittest.TestCase):
    def test_repo_inputs_valid(self):
        mod = _load_preflight()
        report = mod.run_checks(REPO_ROOT)
        self.assertTrue(report["ok"], report["problems"])
        self.assertEqual(report["problems"], [])
        self.assertIn("gate", report)
        self.assertIn("PyInstaller", str(report["notes"]))

    def test_missing_file_reported(self):
        mod = _load_preflight()
        with tempfile.TemporaryDirectory() as td:
            report = mod.run_checks(Path(td))
        self.assertFalse(report["ok"])
        self.assertTrue(any("missing required file" in p for p in report["problems"]))


class TestFrozenConfigLookup(unittest.TestCase):
    def test_frozen_candidates_find_bundled_default(self):
        from tech_gamer_caster.config import AppConfig
        with tempfile.TemporaryDirectory() as td:
            cfg_dir = Path(td) / "config"
            cfg_dir.mkdir()
            (cfg_dir / "default.toml").write_text(
                '[audio]\ntts_provider = "edge"\n', encoding="utf-8")
            fake_exe = str(Path(td) / "TECH-GAMER-AI-CASTER.exe")
            with patch.object(sys, "frozen", True, create=True), \
                    patch.object(sys, "executable", fake_exe), \
                    patch.dict(os.environ, {}, clear=False):
                os.environ.pop("TECH_GAMER_CONFIG", None)
                cfg = AppConfig.load()
            self.assertEqual(cfg.audio.tts_provider, "edge")


if __name__ == "__main__":
    unittest.main()
