"""Structured timeline, DB metadata persistence, latency instrumentation."""
import os
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tech_gamer_caster.app import CasterEngine
from tech_gamer_caster.audio.queue import AudioMixer
from tech_gamer_caster.audio.tts import build_tts_provider
from tech_gamer_caster.config import AppConfig
from tech_gamer_caster.db import Database
from tech_gamer_caster.memory import MatchMemory
from tech_gamer_caster.models import (AudioSettings, CommentaryLine, EventType,
                                      GameEvent, default_casters)
from tech_gamer_caster.vision.detector import Frame
from tech_gamer_caster.vision.ocr import OcrResult, OcrWord


def named_event(ts=1000.0):
    return GameEvent(
        EventType.CONFIRMED_ELIMINATION, confidence=0.72,
        evidence="kill feed: ShadowFox -> RahulVerma (elimination, OCR) ocr_conf=0.70",
        player_name="RahulVerma", timestamp=ts, source="vision",
        metadata={"killer": "ShadowFox", "ocr_confidence": 0.70,
                  "confidence_source": "ocr", "gate": "confirmed_over_2_frames",
                  "ocr_line": "ShadowFox — RahulVerma"})


class TestTimeline(unittest.TestCase):
    def test_timeline_entry_fields_distinguish_confidences(self):
        mem = MatchMemory()
        mem.start_match(1, "T", "M1", 1)
        mem.add_event(named_event())
        tl = mem.timeline()
        self.assertEqual(len(tl), 1)
        e = tl[0]
        self.assertEqual(e["type"], "confirmed_elimination")
        self.assertEqual(e["confidence"], 0.72)          # EVENT confidence
        self.assertEqual(e["ocr_confidence"], 0.70)      # OCR confidence (distinct)
        self.assertEqual(e["player_name"], "RahulVerma")
        self.assertEqual(e["killer"], "ShadowFox")
        self.assertEqual(e["gate"], "confirmed_over_2_frames")
        self.assertEqual(e["source"], "vision")

    def test_confirmed_names_unique_and_ordered(self):
        mem = MatchMemory()
        mem.start_match(1, "T", "M1", 1)
        mem.add_event(named_event(1000.0))
        mem.add_event(named_event(2000.0))   # same names again (new timestamp)
        self.assertEqual(mem.confirmed_names(), ["RahulVerma", "ShadowFox"])

    def test_context_summary_carries_ocr_confidence(self):
        mem = MatchMemory()
        mem.start_match(1, "T", "M1", 1)
        mem.add_event(named_event())
        self.assertIn("ocr_conf=0.70", mem.context_summary())


class TestDBMetadata(unittest.TestCase):
    def test_metadata_persisted_and_parsed_back(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "t.db")
            db = Database(path)
            sid = db.create_session("T", "M", 1)
            db.save_event(sid, named_event())
            rows = db.events_for_session(sid)
            db.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["metadata"]["ocr_confidence"], 0.70)
        self.assertEqual(rows[0]["metadata"]["killer"], "ShadowFox")
        self.assertEqual(rows[0]["player_name"], "RahulVerma")

    def test_old_schema_db_migrates(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "old.db")
            conn = sqlite3.connect(path)
            conn.execute(
                "CREATE TABLE game_events (id TEXT PRIMARY KEY, session_id INTEGER,"
                " event_type TEXT, confidence REAL, evidence TEXT, player_name TEXT,"
                " team_name TEXT, player_count INTEGER, source TEXT, created_at REAL)")
            conn.execute("INSERT INTO game_events VALUES ('x',1,'booyah',0.9,'old',"
                         "NULL,NULL,NULL,'vision',1.0)")
            conn.commit()
            conn.close()
            db = Database(path)   # must add metadata column, keep old row
            sid = db.create_session("T", "M", 1)
            db.save_event(sid, named_event())
            rows = db.events_for_session(sid)
            db.close()
        self.assertEqual(len(rows), 2)
        new_row = [r for r in rows if r["player_name"] == "RahulVerma"][0]
        self.assertEqual(new_row["metadata"]["ocr_confidence"], 0.70)


class WordOCR:
    name = "stub-words"

    def read_hud_words(self, frame):
        # 480-wide frame → killfeed ROI x ≈ 298..475; keep every word inside
        words = [OcrWord("Aria", 0.95, (305, 12, 339, 24)),
                 OcrWord("knocked", 0.95, (347, 12, 381, 24)),
                 OcrWord("down", 0.95, (389, 12, 423, 24)),
                 OcrWord("Brio", 0.95, (431, 12, 465, 24))]
        return OcrResult(text="Aria knocked down Brio", words=words)


class TestEnginePerformanceSurface(unittest.TestCase):
    def test_snapshot_has_timeline_and_performance(self):
        engine = CasterEngine(AppConfig(), db_path=":memory:")
        try:
            engine.detector.ocr = WordOCR()
            engine.start_match("T", "Perf test", 1)
            engine.start()
            big = Frame.solid(480, 270, 10)
            engine.process_frame(big)
            engine.process_frame(big.with_roi_filled(0.62, 0.02, 0.99, 0.30, 230))
            snap = engine.snapshot()
            self.assertIn("timeline", snap)
            self.assertIn("performance", snap)
            perf = snap["performance"]
            self.assertIsNotNone(perf["detect_ms"])
            self.assertIsNotNone(perf["ocr_ms"])
            self.assertTrue(any(e["type"] == "knock_down" for e in snap["timeline"]))
            knock = [e for e in snap["timeline"] if e["type"] == "knock_down"][0]
            self.assertEqual(knock["ocr_confidence"], 0.95)
            self.assertEqual(knock["killer"], "Aria")
            # orchestrator decision recorded its generate timing
            self.assertTrue(snap["decisions"])
            self.assertIn("generate_ms", snap["decisions"][-1])
        finally:
            engine.close()


class TestTTSTiming(unittest.TestCase):
    def test_speak_latency_measured(self):
        casters = default_casters()
        mixer = AudioMixer(build_tts_provider("null"), AudioSettings(), casters)
        mixer.start()
        try:
            mixer.enqueue(CommentaryLine(speaker="A", text="Timing test line",
                                         event_type=None))
            deadline = time.time() + 3
            while time.time() < deadline and mixer.spoken_count < 1:
                time.sleep(0.02)
            st = mixer.status()
            self.assertEqual(mixer.spoken_count, 1)
            self.assertIsNotNone(st["last_tts_ms"])
            self.assertIsNotNone(st["avg_tts_ms"])
        finally:
            mixer.stop()


if __name__ == "__main__":
    unittest.main()
