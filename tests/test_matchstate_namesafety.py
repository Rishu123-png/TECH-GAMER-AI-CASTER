"""S1: MatchState truth lanes + verified-name safety guard.

Adversarial cases: invented names, partial matches, look-alike names
(ShadowF0x), invented teams, sentence-start inventions — all must be
rejected before they can ever reach TTS.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__) + "/../src")

from tech_gamer_caster.app import CasterEngine
from tech_gamer_caster.brain.groq_commentary import (build_context_packet,
                                                     find_unverified_names,
                                                     line_is_safe)
from tech_gamer_caster.brain.orchestrator import CommentaryOrchestrator
from tech_gamer_caster.brain.providers import (GroqProvider,
                                               TemplateBrainProvider)
from tech_gamer_caster.config import AppConfig
from tech_gamer_caster.db import Database
from tech_gamer_caster.memory import EventValidator, MatchMemory
from tech_gamer_caster.models import (CommentaryLine, CommentarySettings,
                                      EventType, GameEvent, VisionSettings,
                                      default_casters)


def elim_event(ts=1000.0):
    return GameEvent(
        EventType.CONFIRMED_ELIMINATION, confidence=0.91,
        evidence="kill feed: ShadowFox -> RahulVerma (elimination, OCR) ocr_conf=0.95",
        player_name="RahulVerma", timestamp=ts, source="vision",
        verification_status="verified",
        metadata={"killer": "ShadowFox", "ocr_confidence": 0.95})


def seeded_memory():
    mem = MatchMemory()
    mem.start_match(1, "T", "M1", 1)
    mem.add_event(GameEvent(EventType.PLAYER_COUNT_CHANGE, 0.9,
                            "HUD player count changed to 48 (OCR)",
                            player_count=48, timestamp=900.0, source="vision",
                            metadata={"ocr_confidence": 0.9}))
    mem.add_event(GameEvent(EventType.MATCH_START, 0.72,
                            "first HUD player-count read (48 alive) — heuristic",
                            player_count=48, timestamp=901.0, source="vision",
                            verification_status="inferred"))
    mem.add_event(elim_event())
    return mem


class TestMatchStateLanes(unittest.TestCase):
    def test_lanes_separated(self):
        st = seeded_memory().match_state()
        self.assertTrue(any(f["kind"] == "player_count" and f["value"] == 48
                            for f in st["facts"]))
        self.assertTrue(any(e["type"] == "confirmed_elimination"
                            for e in st["confirmed_events"]))
        self.assertTrue(any(e["type"] == "match_start" for e in st["inferences"]),
                        "heuristic match-start must be an inference, not a fact")
        joined = " ".join(st["unknown"]).lower()
        self.assertIn("roster", joined)
        self.assertIn("minimap", joined)
        self.assertEqual(st["alive_player_count"], 48)

    def test_verified_identity_set(self):
        mem = seeded_memory()
        self.assertEqual(mem.verified_identity_set(), {"RahulVerma", "ShadowFox"})

    def test_context_packet_keeps_lanes_and_names(self):
        mem = seeded_memory()
        packet = build_context_packet(elim_event(), mem, default_casters(),
                                      CommentarySettings())
        self.assertEqual(packet["event"]["player_name"], "RahulVerma")
        self.assertEqual(packet["event"]["killer"], "ShadowFox")
        self.assertIn("RahulVerma", packet["match_state"]["verified_names"])
        self.assertTrue(packet["match_state"]["unknown_do_not_invent"])
        self.assertIn("INFERENCE", json.dumps(packet["match_state"]["inferences"]))
        json.dumps(packet)  # must be JSON-serialisable for the LLM call

    def test_db_new_columns_roundtrip_and_old_schema_migrates(self):
        import sqlite3, tempfile
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "old.db")
            conn = sqlite3.connect(path)
            conn.execute(
                "CREATE TABLE game_events (id TEXT PRIMARY KEY, session_id INTEGER,"
                " event_type TEXT, confidence REAL, evidence TEXT, player_name TEXT,"
                " team_name TEXT, player_count INTEGER, source TEXT, created_at REAL,"
                " metadata TEXT DEFAULT '')")
            conn.commit(); conn.close()
            db = Database(path)
            sid = db.create_session("T", "M", 1)
            ev = elim_event()
            ev.verification_status = "verified"
            ev.vision_confidence = 0.42
            db.save_event(sid, ev)
            rows = db.events_for_session(sid)
            db.close()
        self.assertEqual(rows[0]["verification_status"], "verified")
        self.assertEqual(rows[0]["vision_confidence"], 0.42)
        self.assertEqual(rows[0]["metadata"]["ocr_confidence"], 0.95)


class TestNameGuard(unittest.TestCase):
    VERIFIED = {"RahulVerma", "ShadowFox"}

    def assertRejected(self, text):
        bad = find_unverified_names(text, self.VERIFIED)
        self.assertTrue(bad, f"expected rejection: {text!r}")
        self.assertFalse(line_is_safe(text, self.VERIFIED))

    def assertAccepted(self, text):
        self.assertEqual(find_unverified_names(text, self.VERIFIED), [],
                         f"expected acceptance: {text!r}")

    def test_verified_names_pass(self):
        self.assertAccepted("ShadowFox ne RahulVerma ko eliminate kar diya hai!")

    def test_invented_name_rejected(self):
        self.assertRejected("GhostX ne PhantomZ ko eliminate kar diya hai!")

    def test_partial_match_rejected(self):
        self.assertRejected("ShadowFo ne RahulVerma ko hara diya!")

    def test_lookalike_digit_name_rejected(self):
        self.assertRejected("ShadowF0x ne RahulVerma ko hara diya!")

    def test_sentence_start_invention_rejected(self):
        self.assertRejected("RahulVerna aa gaya hai match mein!")

    def test_invented_team_rejected(self):
        self.assertRejected("Team Soul ne ye match jeet liya hai!")

    def test_case_variant_of_verified_passes(self):
        self.assertAccepted("shadowfox ne rahulverma ko knock kar diya!")

    def test_common_lines_pass_without_any_names(self):
        self.assertAccepted("BOOYAH! Match khatam ho gaya hai!")
        self.assertAccepted("Zone change ho raha hai! Ab teams ko rotation decide karna hoga.")
        self.assertAccepted("Live count update: ab 12 players bache hain.")
        self.assertAccepted("Ek player knock ho gaya hai! Revive race shuru ho gayi hai.")

    def test_template_lines_all_pass_guard(self):
        """Every template-brain line shape must survive the guard when its
        names are verified — otherwise the fallback path would go silent."""
        brain = TemplateBrainProvider()
        mem = seeded_memory()
        settings = CommentarySettings()
        casters = default_casters()
        cases = [
            GameEvent(EventType.MATCH_START, 0.9, "start", timestamp=1100.0),
            GameEvent(EventType.KNOCK_DOWN, 0.9, "knock", player_name="RahulVerma",
                      timestamp=1110.0, metadata={"killer": "ShadowFox"}),
            GameEvent(EventType.CONFIRMED_ELIMINATION, 0.9, "elim",
                      player_name="RahulVerma", timestamp=1120.0,
                      metadata={"killer": "ShadowFox"}),
            GameEvent(EventType.KILL_FEED_CHANGE, 0.9, "feed change", timestamp=1130.0),
            GameEvent(EventType.SAFE_ZONE_CHANGE, 0.9, "zone", timestamp=1140.0),
            GameEvent(EventType.PLAYER_COUNT_CHANGE, 0.9, "count", player_count=12,
                      timestamp=1150.0),
            GameEvent(EventType.FINAL_ZONE, 0.9, "final", player_count=8, timestamp=1160.0),
            GameEvent(EventType.MULTIPLE_ENGAGEMENTS, 0.9, "multi", timestamp=1170.0),
            GameEvent(EventType.BOOYAH, 0.95, "booyah", timestamp=1180.0),
            GameEvent(EventType.MATCH_END, 0.9, "end", timestamp=1190.0),
            GameEvent(EventType.INACTIVITY, 0.8, "idle", timestamp=1200.0),
        ]
        for ev in cases:
            lines = brain.generate(ev, mem, casters, settings)
            self.assertTrue(lines, f"no lines for {ev.type}")
            for ln in lines:
                bad = find_unverified_names(ln.text, self.VERIFIED | {"RahulVerma", "ShadowFox"})
                self.assertEqual(bad, [], f"{ev.type} line rejected by guard: {ln.text!r} bad={bad}")


class TestGroqNameSafety(unittest.TestCase):
    def _provider(self, content_lines):
        def transport(payload, timeout):
            return {"choices": [{"message": {"content": json.dumps(
                {"lines": content_lines})}}]}
        return GroqProvider("fake-key", transport=transport,
                            fallback=TemplateBrainProvider())

    def test_invented_name_line_falls_back_to_template(self):
        mem = seeded_memory()
        mem.events.clear()   # nothing verified now
        mem.player_count_history.clear()
        ev = GameEvent(EventType.KILL_FEED_CHANGE, 0.9,
                       "kill feed area changed on screen (no readable name)",
                       timestamp=1000.0)
        provider = self._provider([
            {"speaker": "A", "text": "GhostX ne PhantomZ ko eliminate kar diya hai!"},
        ])
        lines = provider.generate(ev, mem, default_casters(), CommentarySettings())
        blob = " ".join(ln.text for ln in lines)
        self.assertNotIn("GhostX", blob)
        self.assertNotIn("PhantomZ", blob)
        self.assertTrue(lines, "template fallback must produce a safe line")

    def test_verified_names_pass_through(self):
        mem = seeded_memory()
        ev = elim_event(2000.0)
        provider = self._provider([
            {"speaker": "A", "text": "ShadowFox ne RahulVerma ko finish kar diya hai!"},
            {"speaker": "B", "text": "Bilkul, yehi momentum hai is waqt."},
        ])
        lines = provider.generate(ev, mem, default_casters(), CommentarySettings())
        self.assertEqual(len(lines), 2)
        self.assertIn("ShadowFox", lines[0].text)


class TestOrchestratorSecondWall(unittest.TestCase):
    def test_bad_provider_line_never_reaches_decision(self):
        class BadBrain:
            name = "bad"

            def generate(self, event, memory, casters, settings):
                return [CommentaryLine("A", "GhostX ne sabko hara diya hai match mein!")]

        mem = MatchMemory()
        mem.start_match(1, "T", "M1", 1)
        orch = CommentaryOrchestrator(
            BadBrain(), EventValidator(VisionSettings(), CommentarySettings()),
            CommentarySettings())
        ev = GameEvent(EventType.SAFE_ZONE_CHANGE, 0.9, "zone timer read",
                       timestamp=1000.0)
        lines, decision = orch.decide(ev, mem, default_casters(), now=1000.0)
        self.assertEqual(lines, [])
        self.assertIn("name_guard", decision)


class TestEngineMatchStateSurface(unittest.TestCase):
    def test_snapshot_exposes_match_state(self):
        engine = CasterEngine(AppConfig(), db_path=":memory:")
        try:
            engine.memory = seeded_memory()
            snap = engine.snapshot()
            ms = snap["match_state"]
            self.assertIn("RahulVerma", ms["verified_names"])
            self.assertTrue(any(e["type"] == "match_start" for e in ms["inferences"]))
            self.assertTrue(snap["commentary_settings"]["name_guard_enabled"])
        finally:
            engine.close()


if __name__ == "__main__":
    unittest.main()
