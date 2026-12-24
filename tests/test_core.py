"""Core logic tests — stdlib unittest, runs anywhere: python -m unittest"""
import os
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tech_gamer_caster.app import CasterEngine
from tech_gamer_caster.audio.queue import AudioMixer
from tech_gamer_caster.audio.tts import NullTTS
from tech_gamer_caster.brain.orchestrator import CommentaryOrchestrator
from tech_gamer_caster.brain.providers import TemplateBrainProvider
from tech_gamer_caster.config import AppConfig
from tech_gamer_caster.db import Database
from tech_gamer_caster.logging_setup import redact
from tech_gamer_caster.memory import EventValidator, MatchMemory
from tech_gamer_caster.models import (AudioSettings, CommentarySettings,
                                      EventType, GameEvent, VisionSettings,
                                      default_casters)
from tech_gamer_caster.obs_client import obs_auth_response
from tech_gamer_caster.vision.detector import EventDetector, Frame
from tech_gamer_caster.vision.ocr import parse_player_count


def make_engine():
    cfg = AppConfig()
    cfg.db_path = ":memory:"
    cfg.commentary.cooldown_sec = 0.0  # deterministic in tests (cooldown tested separately)
    return CasterEngine(cfg, db_path=":memory:")


class TestVision(unittest.TestCase):
    def test_no_event_on_identical_frames(self):
        d = EventDetector(VisionSettings())
        f = Frame.solid(100, 100, 10)
        self.assertEqual(d.detect(f), [])
        self.assertEqual(d.detect(f), [])

    def test_killfeed_change_detected_without_name_invention(self):
        d = EventDetector(VisionSettings())
        d.detect(Frame.solid(100, 100, 10))
        events = d.detect(Frame.solid(100, 100, 10).with_roi_filled(0.62, 0.02, 0.99, 0.30, 220))
        self.assertTrue(any(e.type == EventType.KILL_FEED_CHANGE for e in events))
        for e in events:
            self.assertIsNone(e.player_name)  # ROI diff never invents a name

    def test_parse_player_count(self):
        self.assertEqual(parse_player_count("12/48 alive"), 12)
        self.assertEqual(parse_player_count("Players: 7"), 7)
        self.assertIsNone(parse_player_count("no hud text"))


class TestMemoryAndValidator(unittest.TestCase):
    def test_duplicate_suppression_and_reset(self):
        m = MatchMemory(cooldown_sec=10)
        m.start_match(1, "T", "M1", 1)
        ev = GameEvent(EventType.KILL_FEED_CHANGE, 0.9, "kill feed changed", timestamp=1000.0)
        self.assertTrue(m.add_event(ev))
        dup = GameEvent(EventType.KILL_FEED_CHANGE, 0.9, "kill feed changed", timestamp=1003.0)
        self.assertFalse(m.add_event(dup))  # inside cooldown
        m.reset()
        self.assertEqual(m.events, [])
        self.assertEqual(m.commentary, [])

    def test_validator_thresholds(self):
        v = EventValidator(VisionSettings(), CommentarySettings())
        self.assertTrue(v.validate(GameEvent(EventType.SAFE_ZONE_CHANGE, 0.9))[0])
        self.assertFalse(v.validate(GameEvent(EventType.SAFE_ZONE_CHANGE, 0.4))[0])
        # eliminations need stronger evidence
        self.assertFalse(v.validate(GameEvent(EventType.CONFIRMED_ELIMINATION, 0.75))[0])
        self.assertTrue(v.validate(GameEvent(EventType.CONFIRMED_ELIMINATION, 0.85))[0])

    def test_sessions_isolated(self):
        m = MatchMemory()
        m.start_match(1, "T", "M1", 1)
        m.add_event(GameEvent(EventType.KILL_FEED_CHANGE, 0.9, "x", timestamp=1.0))
        m.start_match(2, "T", "M2", 2)
        self.assertEqual(len(m.events), 0)
        self.assertEqual(m.session_id, 2)


class TestTemplateBrain(unittest.TestCase):
    def setUp(self):
        self.brain = TemplateBrainProvider()
        self.casters = default_casters()
        self.settings = CommentarySettings()
        self.mem = MatchMemory()
        self.mem.start_match(1, "TECH GAMER", "Match 1", 1)

    def test_generic_when_no_name(self):
        ev = GameEvent(EventType.KILL_FEED_CHANGE, 0.95, "feed changed")
        lines = self.brain.generate(ev, self.mem, self.casters, self.settings)
        self.assertTrue(lines)
        self.assertEqual(lines[0].speaker, "A")
        self.assertIn("ek player", lines[0].text.lower())  # generic, never invented

    def test_uses_name_only_when_verified(self):
        ev = GameEvent(EventType.CONFIRMED_ELIMINATION, 0.95, "ocr read name", player_name="ShadowFox")
        lines = self.brain.generate(ev, self.mem, self.casters, self.settings)
        self.assertIn("ShadowFox", lines[0].text)

    def test_b_reacts_after_a(self):
        ev = GameEvent(EventType.BOOYAH, 0.99, "booyah text")
        lines = self.brain.generate(ev, self.mem, self.casters, self.settings)
        self.assertEqual([ln.speaker for ln in lines], ["A", "B"])

    def test_haryanvi_off_means_no_haryanvi_openers(self):
        self.casters["B"].haryanvi_intensity = 0
        ev = GameEvent(EventType.MULTIPLE_ENGAGEMENTS, 0.9, "burst")
        lines = self.brain.generate(ev, self.mem, self.casters, self.settings)
        b_text = " ".join(ln.text for ln in lines if ln.speaker == "B")
        self.assertNotIn("Arre bhai", b_text)

    def test_muted_b_stays_silent(self):
        self.casters["B"].muted = True
        ev = GameEvent(EventType.BOOYAH, 0.99, "booyah")
        lines = self.brain.generate(ev, self.mem, self.casters, self.settings)
        self.assertEqual([ln.speaker for ln in lines], ["A"])


class TestOrchestrator(unittest.TestCase):
    def setUp(self):
        self.mem = MatchMemory()
        self.mem.start_match(1, "T", "M1", 1)
        self.settings = CommentarySettings(cooldown_sec=6.0, silence_tolerance_sec=45.0)
        self.validator = EventValidator(VisionSettings(), self.settings)
        self.orch = CommentaryOrchestrator(TemplateBrainProvider(), self.validator, self.settings)
        self.casters = default_casters()

    def test_unverified_suppressed(self):
        ev = GameEvent(EventType.KILL_FEED_CHANGE, 0.4, "blurry feed", timestamp=time.time())
        lines, decision = self.orch.decide(ev, self.mem, self.casters)
        self.assertEqual(lines, [])
        self.assertIn("suppressed_unverified", decision)

    def test_inactivity_inside_silence_window_stays_quiet(self):
        now = time.time()
        self.mem.add_event(GameEvent(EventType.KILL_FEED_CHANGE, 0.9, "x", timestamp=now))
        ev = GameEvent(EventType.INACTIVITY, 0.8, "idle", timestamp=now + 10)
        lines, decision = self.orch.decide(ev, self.mem, self.casters)
        self.assertEqual(lines, [])
        self.assertIn("silence", decision)

    def test_emergency_bypasses_cooldown(self):
        now = time.time()
        ev1 = GameEvent(EventType.BOOYAH, 0.99, "booyah", timestamp=now)
        lines1, _ = self.orch.decide(ev1, self.mem, self.casters)
        ev2 = GameEvent(EventType.BOOYAH, 0.99, "booyah again", timestamp=now + 1)
        lines2, decision = self.orch.decide(ev2, self.mem, self.casters)
        self.assertTrue(lines1)
        self.assertTrue(lines2)  # emergency types bypass cooldown
        self.assertEqual(decision, "speaking")

    def test_cooldown_blocks_normal_repeat(self):
        now = time.time()
        ev1 = GameEvent(EventType.SAFE_ZONE_CHANGE, 0.9, "zone", timestamp=now)
        self.orch.decide(ev1, self.mem, self.casters)
        ev2 = GameEvent(EventType.SAFE_ZONE_CHANGE, 0.9, "zone again", timestamp=now + 2)
        lines, decision = self.orch.decide(ev2, self.mem, self.casters)
        self.assertEqual(lines, [])
        self.assertIn("cooldown", decision)


class TestAudioQueue(unittest.TestCase):
    def test_sequential_no_overlap_and_emergency(self):
        spoken = []
        order = []

        class RecTTS(NullTTS):
            def speak(self, text, profile, master_volume):
                order.append(("start", text))
                time.sleep(0.02)
                order.append(("end", text))
                spoken.append(text)
                return True

        casters = default_casters()
        mixer = AudioMixer(RecTTS(), AudioSettings(), casters)
        mixer.start()
        from tech_gamer_caster.models import CommentaryLine
        mixer.enqueue_many([CommentaryLine("A", "line one"), CommentaryLine("B", "line two"),
                            CommentaryLine("A", "line three")])
        deadline = time.time() + 3
        while mixer.spoken_count < 3 and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(spoken, ["line one", "line two", "line three"])
        # strict start/end alternation proves no overlap
        kinds = [k for k, _ in order]
        self.assertEqual(kinds, ["start", "end"] * 3)
        mixer.enqueue(CommentaryLine("A", "should be dropped"))
        mixer.emergency_stop()
        self.assertTrue(mixer.settings.emergency_muted)
        self.assertFalse(mixer.enqueue(CommentaryLine("A", "blocked while muted")))
        mixer.stop()

    def test_muted_caster_line_skipped(self):
        casters = default_casters()
        casters["B"].muted = True
        mixer = AudioMixer(NullTTS(), AudioSettings(), casters)
        from tech_gamer_caster.models import CommentaryLine
        self.assertFalse(mixer.enqueue(CommentaryLine("B", "hello")))


class TestDBAndSecrets(unittest.TestCase):
    def test_session_roundtrip_and_no_secret_persistence(self):
        db = Database(":memory:")
        sid = db.create_session("TECH GAMER", "Match 1", 1)
        db.save_event(sid, GameEvent(EventType.BOOYAH, 0.99, "booyah"))
        db.bump_session_counters(sid, events=1, a_lines=1, b_lines=1)
        db.end_session(sid)
        sessions = db.list_sessions()
        self.assertEqual(sessions[0]["total_events"], 1)
        self.assertEqual(sessions[0]["caster_a_lines"], 1)
        with self.assertRaises(ValueError):
            db.set_provider_setting("groq_api_key", "gsk_should_never_be_stored")
        db.close()

    def test_redaction(self):
        self.assertNotIn("supersecret123", redact("api_key=supersecret123 ok"))
        fake_key = "gsk_" + "x" * 16  # constructed so secret scanners don't flag the test fixture
        self.assertNotIn(fake_key, redact(f"key {fake_key} leaked"))
        self.assertIn("hello world", redact("hello world"))


class TestOBSAuth(unittest.TestCase):
    def test_auth_vector_shape_and_determinism(self):
        a = obs_auth_response("password", "salt123", "challenge456")
        b = obs_auth_response("password", "salt123", "challenge456")
        self.assertEqual(a, b)
        self.assertEqual(len(a), 44)  # base64 sha256 digest
        self.assertNotEqual(a, obs_auth_response("wrong", "salt123", "challenge456"))


class TestEngineEndToEnd(unittest.TestCase):
    def test_simulated_kill_produces_dual_commentary(self):
        engine = make_engine()
        engine.start_match("TECH GAMER", "Match 1", 1)
        engine.start()
        snap = engine.simulate_event("confirmed_elimination")
        self.assertEqual(snap["state"], "RUNNING")
        deadline = time.time() + 3
        while time.time() < deadline:
            s = engine.snapshot()
            if s["audio"]["spoken_count"] >= 2:
                break
            time.sleep(0.02)
        s = engine.snapshot()
        self.assertGreaterEqual(s["audio"]["spoken_count"], 2)
        speakers = [ln["speaker"] for ln in s["recent_commentary"]]
        self.assertEqual(speakers[:2], ["A", "B"])
        # low-confidence rehearsal event must be suppressed, not announced
        before = engine.snapshot()["memory"]["commentary"]
        engine.simulate_event("confirmed_elimination", confidence=0.40)
        time.sleep(0.2)
        self.assertEqual(engine.snapshot()["memory"]["commentary"], before)
        self.assertGreaterEqual(engine.snapshot()["uncertain_events"], 1)
        # history persisted (in-memory DB here, schema identical for file DB)
        self.assertEqual(engine.history()[0]["match_name"], "Match 1")
        engine.stop()
        engine.close()

    def test_emergency_stop_clears_and_mutes(self):
        engine = make_engine()
        engine.start()
        snap = engine.emergency_stop()
        self.assertTrue(snap["audio"]["emergency_muted"])
        engine.clear_emergency()
        self.assertFalse(engine.snapshot()["audio"]["emergency_muted"])
        engine.close()

    def test_process_frame_pipeline(self):
        engine = make_engine()
        engine.start_match("T", "M", 1)
        engine.start()
        engine.process_frame(Frame.solid(100, 100, 10))
        changed = Frame.solid(100, 100, 10).with_roi_filled(0.62, 0.02, 0.99, 0.30, 230)
        engine.process_frame(changed)
        snap = engine.snapshot()
        self.assertGreaterEqual(snap["memory"]["events"], 1)
        engine.close()


class TestWebAPI(unittest.TestCase):
    def test_status_and_simulate_endpoints(self):
        import urllib.request
        from http.server import ThreadingHTTPServer
        from tech_gamer_caster.web.server import make_handler

        engine = make_engine()
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(engine))
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5) as r:
                self.assertEqual(r.status, 200)
                import json
                status = json.loads(r.read())
            self.assertEqual(status["app"], "TECH GAMER AI CASTER")
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/simulate",
                data=b'{"event_type":"booyah"}', method="POST",
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=5) as r:
                self.assertEqual(r.status, 200)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
                html = r.read().decode()
            self.assertIn("TECH GAMER", html)
            self.assertIn("SIMULATE", html.upper())
        finally:
            server.shutdown()
            engine.close()


if __name__ == "__main__":
    unittest.main()
