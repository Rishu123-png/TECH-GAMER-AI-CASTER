"""Real screen reading: kill-feed OCR parsing → named events (no invention)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tech_gamer_caster.app import CasterEngine
from tech_gamer_caster.brain.providers import TemplateBrainProvider
from tech_gamer_caster.capture.screen import ScreenSource, list_monitors, list_windows
from tech_gamer_caster.config import AppConfig
from tech_gamer_caster.memory import MatchMemory
from tech_gamer_caster.models import (CommentarySettings, EventType, VisionSettings,
                                      default_casters)
from tech_gamer_caster.vision.detector import EventDetector, Frame
from tech_gamer_caster.vision.killfeed import (is_plausible_tag, parse_feed_line,
                                               parse_killfeed_text,
                                               parse_zone_timer)
from tech_gamer_caster.vision.ocr import build_ocr_provider


class StubOCR:
    """Returns scripted (text, count) per call; last entry repeats."""
    name = "stub"

    def __init__(self, sequence):
        self.sequence = sequence
        self.calls = 0

    def read_hud(self, frame):
        idx = min(self.calls, len(self.sequence) - 1)
        self.calls += 1
        return self.sequence[idx]


def detector_with(sequence):
    return EventDetector(VisionSettings(), ocr=StubOCR(sequence))


def changed(frame):
    return frame.with_roi_filled(0.62, 0.02, 0.99, 0.30, 230)


class TestKillfeedParser(unittest.TestCase):
    def test_verb_elimination_by(self):
        e = parse_feed_line("RahulVerma eliminated by ShadowFox")
        self.assertEqual((e.killer, e.victim, e.action), ("ShadowFox", "RahulVerma", "elimination"))

    def test_knock_pattern(self):
        e = parse_feed_line("Aria knocked down Brio")
        self.assertEqual((e.killer, e.victim, e.action), ("Aria", "Brio", "knock"))

    def test_separator_with_icon_garbage(self):
        e = parse_feed_line("ShadowFox ||| RahulVerma")
        self.assertEqual((e.killer, e.victim), ("ShadowFox", "RahulVerma"))
        self.assertGreaterEqual(e.confidence, 0.8)

    def test_victim_only(self):
        e = parse_feed_line("Brio eliminated")
        self.assertIsNone(e.killer)
        self.assertEqual(e.victim, "Brio")

    def test_garbage_and_stoplist_rejected(self):
        self.assertIsNone(parse_feed_line("AK47 ||| 12:34"))
        self.assertIsNone(parse_feed_line("zone shrinking 0:45"))
        self.assertIsNone(parse_feed_line("MP5 headshot damage"))
        self.assertFalse(is_plausible_tag("12345"))
        self.assertFalse(is_plausible_tag("AK"))
        self.assertTrue(is_plausible_tag("xViperX"))

    def test_same_name_echo_rejected_and_multiline_dedupe(self):
        self.assertIsNone(parse_feed_line("ShadowFox — ShadowFox"))
        entries = parse_killfeed_text("ShadowFox — RahulVerma\nShadowFox — RahulVerma\n12/48 alive")
        self.assertEqual(len(entries), 1)

    def test_long_sentence_not_a_feed_entry(self):
        self.assertIsNone(parse_feed_line("ShadowFox RahulVerma Brio Aria Viper extra words here now"))


class TestZoneTimer(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_zone_timer("Zone shrinking in 1:05"), 65)
        self.assertEqual(parse_zone_timer("zone in 0:45"), 45)
        self.assertIsNone(parse_zone_timer("no timer here"))


class TestDetectorNamedEvents(unittest.TestCase):
    def test_named_elimination_and_count_no_generic_dup(self):
        d = detector_with([("", None), ("ShadowFox — RahulVerma\n12/48 alive", 12)])
        f1 = Frame.solid(100, 100, 10)
        d.detect(f1)
        events = d.detect(changed(f1))
        types = [e.type for e in events]
        self.assertIn(EventType.CONFIRMED_ELIMINATION, types)
        self.assertIn(EventType.PLAYER_COUNT_CHANGE, types)
        self.assertNotIn(EventType.KILL_FEED_CHANGE, types)  # named replaces generic
        elim = [e for e in events if e.type == EventType.CONFIRMED_ELIMINATION][0]
        self.assertEqual(elim.player_name, "RahulVerma")
        self.assertEqual(elim.metadata["killer"], "ShadowFox")
        self.assertGreaterEqual(elim.confidence, 0.8)
        # readout surface holds what was read
        self.assertEqual(d.last_feed_entries[0]["victim"], "RahulVerma")
        self.assertEqual(d.last_player_count_read, 12)

    def test_knock_event(self):
        d = detector_with([("", None), ("Aria knocked down Brio", None)])
        f1 = Frame.solid(100, 100, 10)
        d.detect(f1)
        events = d.detect(changed(f1))
        knock = [e for e in events if e.type == EventType.KNOCK_DOWN]
        self.assertTrue(knock)
        self.assertEqual(knock[0].player_name, "Brio")
        self.assertEqual(knock[0].metadata["killer"], "Aria")

    def test_garbage_ocr_falls_back_to_generic_without_name(self):
        d = detector_with([("", None), ("AK47 ||| 12:34", None)])
        f1 = Frame.solid(100, 100, 10)
        d.detect(f1)
        events = d.detect(changed(f1))
        self.assertTrue(any(e.type == EventType.KILL_FEED_CHANGE for e in events))
        for e in events:
            self.assertIsNone(e.player_name)

    def test_zone_timer_emitted_once_per_change(self):
        d = detector_with([("", None), ("Zone shrinking in 1:05", None), ("Zone shrinking in 1:05", None)])
        f1 = Frame.solid(100, 100, 10)
        d.detect(f1)
        ev2 = d.detect(f1)              # same pixels: only timer logic can fire
        ev3 = d.detect(f1)
        zone2 = [e for e in ev2 if e.type == EventType.SAFE_ZONE_CHANGE]
        zone3 = [e for e in ev3 if e.type == EventType.SAFE_ZONE_CHANGE]
        self.assertTrue(zone2)
        self.assertEqual(zone2[0].metadata["zone_timer_sec"], 65)
        self.assertEqual(zone3, [])

    def test_booyah_only_once(self):
        d = detector_with([("", None), ("BOOYAH", None), ("BOOYAH", None)])
        f1 = Frame.solid(100, 100, 10)
        d.detect(f1)
        a = d.detect(changed(f1))
        b = d.detect(changed(f1).with_roi_filled(0.62, 0.02, 0.99, 0.30, 90))
        total = [e for e in a + b if e.type == EventType.BOOYAH]
        self.assertEqual(len(total), 1)


class TestNamedTemplates(unittest.TestCase):
    def setUp(self):
        self.brain = TemplateBrainProvider()
        self.mem = MatchMemory()
        self.mem.start_match(1, "T", "M1", 1)
        self.settings = CommentarySettings()

    def test_killer_and_victim_in_line(self):
        ev = EventType.CONFIRMED_ELIMINATION
        event = type("E", (), {})()
        from tech_gamer_caster.models import GameEvent
        event = GameEvent(ev, 0.9, "kill feed: ShadowFox -> RahulVerma (elimination, OCR)",
                          player_name="RahulVerma", metadata={"killer": "ShadowFox"})
        lines = self.brain.generate(event, self.mem, default_casters(), self.settings)
        self.assertIn("ShadowFox", lines[0].text)
        self.assertIn("RahulVerma", lines[0].text)

    def test_knock_template(self):
        from tech_gamer_caster.models import GameEvent
        event = GameEvent(EventType.KNOCK_DOWN, 0.9, "knock OCR", player_name="Brio",
                          metadata={"killer": "Aria"})
        lines = self.brain.generate(event, self.mem, default_casters(), self.settings)
        self.assertIn("Brio", lines[0].text)
        self.assertIn("Aria", lines[0].text)
        self.assertIn("revive", lines[0].text.lower())


class TestEngineReadoutAndCaptureConfig(unittest.TestCase):
    def test_snapshot_vision_readout(self):
        engine = CasterEngine(AppConfig(), db_path=":memory:")
        try:
            engine.detector.ocr = StubOCR([("", None), ("ViperX knocked down Neo99\n30/48", 30)])
            engine.start_match("T", "Read test", 1)
            engine.start()
            f1 = Frame.solid(120, 120, 10)
            engine.process_frame(f1)
            engine.process_frame(changed(f1))
            snap = engine.snapshot()
            self.assertEqual(snap["vision"]["ocr_provider"], "stub")
            self.assertEqual(snap["vision"]["player_count_read"], 30)
            self.assertEqual(snap["vision"]["feed_entries"][0]["victim"], "Neo99")
            lines = snap["recent_commentary"]
            self.assertTrue(any("Neo99" in ln["text"] for ln in lines))
        finally:
            engine.close()

    def test_set_ocr_provider_never_crashes(self):
        engine = CasterEngine(AppConfig(), db_path=":memory:")
        try:
            for name in ("auto", "tesseract", "paddle", "none", "bogus"):
                snap = engine.set_ocr_provider(name)
                self.assertIn("vision", snap)
        finally:
            engine.close()

    def test_build_ocr_auto_returns_readable_tuple(self):
        provider = build_ocr_provider("auto")
        text, count = provider.read_hud(Frame.solid(10, 10, 0))
        self.assertIsInstance(text, str)

    def test_screen_source_window_and_listing_shapes(self):
        src = ScreenSource(window_title="Free Fire")
        self.assertEqual(src.window_title, "Free Fire")
        self.assertIsInstance(src._locate_window(), (dict, type(None)))
        monitors = list_monitors()
        self.assertTrue(monitors and "index" in monitors[0])
        self.assertIsInstance(list_windows(), list)


if __name__ == "__main__":
    unittest.main()
