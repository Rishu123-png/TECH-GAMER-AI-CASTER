"""S2: ElevenLabs credit manager — budget, estimates vs actuals, cache,
fallback chain. No real API calls (fake transports only)."""
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tech_gamer_caster.app import CasterEngine
from tech_gamer_caster.audio.credits import CreditTracker
from tech_gamer_caster.audio.tts import ElevenLabsProvider, build_tts_provider
from tech_gamer_caster.config import AppConfig
from tech_gamer_caster.models import default_casters


class FakeFallback:
    name = "fake-fallback"

    def __init__(self):
        self.spoken = []

    def speak(self, text, profile, master_volume):
        self.spoken.append(text)
        return True


class TestCreditTracker(unittest.TestCase):
    def test_budget_gate_never_exceeded(self):
        t = CreditTracker(session_budget=100)
        ok, est = t.can_afford("A", "x" * 90)
        self.assertTrue(ok)
        self.assertEqual(est, 90)
        t.record("A", "x" * 90)
        ok, _ = t.can_afford("A", "y" * 20)
        self.assertFalse(ok)                      # would exceed → hard stop
        ok, _ = t.can_afford("B", "y" * 10)
        self.assertTrue(ok)
        st = t.status()
        self.assertEqual(st["estimated_used"], 90)
        self.assertEqual(st["remaining_estimated"], 10)
        self.assertTrue(st["warning"])            # 90% >= 80%
        self.assertFalse(st["exhausted"])

    def test_exhaustion_and_per_caster_split(self):
        t = CreditTracker(session_budget=50)
        t.record("A", "a" * 30)
        t.record("B", "b" * 25)
        st = t.status()
        self.assertTrue(st["exhausted"])
        self.assertEqual(st["per_caster"]["A"]["estimated"], 30)
        self.assertEqual(st["per_caster"]["B"]["estimated"], 25)

    def test_cache_hit_costs_zero(self):
        t = CreditTracker(session_budget=1000)
        t.record("A", "hello world line", cache_hit=True)
        st = t.status()
        self.assertEqual(st["estimated_used"], 0)
        self.assertEqual(st["per_caster"]["A"]["cache_hits"], 1)

    def test_provider_reported_actual_governs(self):
        t = CreditTracker(session_budget=8000)
        t.set_provider_reported(7990, 10000)
        self.assertFalse(t.can_afford("A", "x" * 20)[0])
        st = t.status()
        self.assertEqual(st["provider_reported_total"], 7990)
        self.assertEqual(st["provider_reported_limit"], 10000)
        self.assertEqual(st["estimated_used"], 0)   # estimates stay separate

    def test_reset_session_keeps_provider_totals(self):
        t = CreditTracker(session_budget=1000)
        t.record("A", "x" * 100)
        t.set_provider_reported(500, 10000)
        t.reset_session()
        st = t.status()
        self.assertEqual(st["estimated_used"], 0)
        self.assertEqual(st["provider_reported_total"], 500)


class TestElevenLabsBudgetGate(unittest.TestCase):
    def setUp(self):
        self.casters = default_casters()
        self.calls = []

    def _post(self, url, headers, payload):
        self.calls.append((url, payload))
        return b"fake-mp3"

    def test_budget_exhausted_never_calls_api_uses_fallback(self):
        tracker = CreditTracker(session_budget=10)
        fallback = FakeFallback()
        provider = ElevenLabsProvider(api_key="k", http_post=self._post,
                                      credit_tracker=tracker, fallback=fallback,
                                      out_dir=tempfile.mkdtemp())
        with patch("tech_gamer_caster.audio.tts.play_audio_file", return_value=True):
            ok = provider.speak("this line is definitely longer than ten chars",
                                self.casters["A"], 0.9)
        self.assertTrue(ok)
        self.assertEqual(self.calls, [])                 # NO spend attempted
        self.assertEqual(len(fallback.spoken), 1)        # Piper-style fallback spoke
        self.assertEqual(provider.fallback_uses, 1)

    def test_successful_synthesis_records_estimate(self):
        tracker = CreditTracker(session_budget=8000)
        provider = ElevenLabsProvider(api_key="k", http_post=self._post,
                                      credit_tracker=tracker,
                                      out_dir=tempfile.mkdtemp())
        text = "ShadowFox ne RahulVerma ko eliminate kar diya hai!"
        with patch("tech_gamer_caster.audio.tts.play_audio_file", return_value=True):
            self.assertTrue(provider.speak(text, self.casters["A"], 0.9))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(tracker.status()["estimated_used"], len(text))

    def test_cache_prevents_rebilling_identical_line(self):
        tracker = CreditTracker(session_budget=8000)
        with tempfile.TemporaryDirectory() as td:
            provider = ElevenLabsProvider(api_key="k", http_post=self._post,
                                          credit_tracker=tracker,
                                          cache_dir=os.path.join(td, "cache"),
                                          out_dir=td)
            text = "Cache test line, bilkul same."
            with patch("tech_gamer_caster.audio.tts.play_audio_file", return_value=True):
                self.assertTrue(provider.speak(text, self.casters["B"], 0.9))
                self.assertTrue(provider.speak(text, self.casters["B"], 0.9))
        self.assertEqual(len(self.calls), 1)             # second speak = cache
        self.assertEqual(provider.cache_hits, 1)
        self.assertEqual(tracker.status()["estimated_used"], len(text))

    def test_per_caster_elevenlabs_voice_and_tuning(self):
        seen = {}

        def post(url, headers, payload):
            seen["url"], seen["payload"] = url, payload
            return b"x"

        provider = ElevenLabsProvider(api_key="k", http_post=post,
                                      out_dir=tempfile.mkdtemp())
        self.casters["A"].elevenlabs_voice_id = "voiceA123"
        self.casters["A"].elevenlabs_stability = 0.35
        self.casters["A"].elevenlabs_similarity = 0.9
        # Edge name in legacy field must not override the ElevenLabs one
        self.casters["A"].voice_id = "hi-IN-MadhuNeural"
        with patch("tech_gamer_caster.audio.tts.play_audio_file", return_value=True):
            provider.speak("voice test", self.casters["A"], 0.9)
        self.assertIn("voiceA123", seen["url"])
        vs = seen["payload"]["voice_settings"]
        self.assertEqual(vs["stability"], 0.35)
        self.assertEqual(vs["similarity_boost"], 0.9)

    def test_quota_error_uses_fallback(self):
        def post_429(url, headers, payload):
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)

        fallback = FakeFallback()
        provider = ElevenLabsProvider(api_key="k", http_post=post_429,
                                      fallback=fallback, out_dir=tempfile.mkdtemp())
        with patch("tech_gamer_caster.audio.tts.play_audio_file", return_value=True):
            self.assertTrue(provider.speak("quota test line", self.casters["A"], 0.9))
        self.assertEqual(len(fallback.spoken), 1)


class TestEngineCredits(unittest.TestCase):
    def test_snapshot_and_session_reset_and_db_log(self):
        engine = CasterEngine(AppConfig(), db_path=":memory:")
        try:
            engine.start_match("T", "Credits test", 1)
            engine.credit_tracker.record("A", "x" * 40)
            snap = engine.snapshot()
            self.assertEqual(snap["elevenlabs_credits"]["estimated_used"], 40)
            self.assertEqual(snap["elevenlabs_credits"]["budget"], 8000)  # default
            rows = engine.db.credit_rows(engine.session_id)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["chars_est"], 40)
            self.assertEqual(rows[0]["caster_id"], "A")
            engine.start_match("T", "Credits test 2", 2)     # new session resets
            self.assertEqual(engine.credit_tracker.status()["estimated_used"], 0)
        finally:
            engine.close()

    def test_build_tts_elevenlabs_wires_tracker_and_piper_fallback(self):
        tracker = CreditTracker(session_budget=8000)
        with tempfile.TemporaryDirectory() as td:
            provider = build_tts_provider(
                "elevenlabs", elevenlabs_key="k", credit_tracker=tracker,
                cache_enabled=True, cache_dir=os.path.join(td, "c"))
            self.assertIs(provider.credit_tracker, tracker)
            self.assertEqual(provider.fallback.name, "piper")
            self.assertIsNotNone(provider.cache_dir)


if __name__ == "__main__":
    unittest.main()
