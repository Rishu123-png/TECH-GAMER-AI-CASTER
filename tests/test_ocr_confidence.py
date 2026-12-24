"""OCR confidence propagation: engine confidences → parser → name gate.

The regression this locks in: PaddleOCR/Tesseract confidences were
discarded and the parser invented fixed confidences. Now a name may only
be announced when its own OCR confidence (plus multi-frame confirmation
for mid-range reads) clears the gate.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tech_gamer_caster.models import EventType, VisionSettings
from tech_gamer_caster.vision.detector import EventDetector, Frame
from tech_gamer_caster.vision.killfeed import parse_feed_line
from tech_gamer_caster.vision.ocr import OcrResult, OcrWord

W, H = 320, 180  # killfeed ROI on this frame: x 198..317, y 4..54


def feed_words(pairs, y=12):
    """pairs: [(text, conf)] laid out left→right inside the killfeed ROI."""
    words, x = [], 205
    for text, conf in pairs:
        words.append(OcrWord(text, conf, (x, y, x + 36, y + 12)))
        x += 40
    return words


def result(words, text="", count=None):
    joined = text or " ".join(w.text for w in words)
    return OcrResult(text=joined, player_count=count, words=words)


class WordOCR:
    """Word-aware stub: read_hud_words only (the new interface)."""
    name = "stub-words"

    def __init__(self, sequence):
        self.sequence = sequence
        self.calls = 0

    def read_hud_words(self, frame):
        idx = min(self.calls, len(self.sequence) - 1)
        self.calls += 1
        return self.sequence[idx]


def changed(frame):
    return frame.with_roi_filled(0.62, 0.02, 0.99, 0.30, 230)


def elim_words(conf_k, conf_v):
    return feed_words([("ShadowFox", conf_k), ("—", conf_k), ("RahulVerma", conf_v)])


class TestParserTokenConfidence(unittest.TestCase):
    def test_token_conf_attached_and_derived(self):
        e = parse_feed_line("ShadowFox — RahulVerma",
                            {"shadowfox": 0.91, "rahulverma": 0.85})
        self.assertEqual(e.ocr_confidence, 0.85)          # min of the two names
        self.assertEqual(e.confidence_source, "ocr")
        self.assertEqual(e.killer_confidence, 0.91)
        self.assertEqual(e.victim_confidence, 0.85)
        self.assertLess(e.confidence, 0.9)                # derived, not a fixed 0.9
        self.assertAlmostEqual(e.confidence, 0.20 + 0.75 * 0.85, places=3)

    def test_no_token_conf_keeps_labelled_prior(self):
        e = parse_feed_line("ShadowFox — RahulVerma")
        self.assertIsNone(e.ocr_confidence)
        self.assertEqual(e.confidence_source, "parser_prior")
        self.assertEqual(e.confidence, 0.82)


class TestDetectorNameGate(unittest.TestCase):
    def _detector(self, sequence, **vision_kw):
        return EventDetector(VisionSettings(**vision_kw), ocr=WordOCR(sequence))

    def test_low_confidence_name_rejected_never_announced(self):
        seq = [result([]), result(elim_words(0.3, 0.3))]
        d = self._detector(seq)
        f1 = Frame.solid(W, H, 10)
        d.detect(f1)
        events = d.detect(changed(f1))
        self.assertFalse(any(e.type == EventType.CONFIRMED_ELIMINATION for e in events))
        self.assertTrue(d.rejected_names)
        self.assertIn("ocr_confidence", d.rejected_names[-1]["reason"])
        # generic ROI event may fire, but it carries no invented name
        for e in events:
            self.assertIsNone(e.player_name)

    def test_killer_low_victim_high_still_rejected(self):
        seq = [result([]), result(elim_words(0.4, 0.96))]
        d = self._detector(seq)
        f1 = Frame.solid(W, H, 10)
        d.detect(f1)
        events = d.detect(changed(f1))
        self.assertFalse(any(e.type == EventType.CONFIRMED_ELIMINATION for e in events))

    def test_mid_confidence_needs_two_frames_then_fires_once(self):
        seq = [result([]), result(elim_words(0.7, 0.7)),
               result(elim_words(0.7, 0.7)), result(elim_words(0.7, 0.7))]
        d = self._detector(seq)
        f1 = Frame.solid(W, H, 10)
        d.detect(f1)
        ev2 = d.detect(changed(f1))
        self.assertFalse(any(e.type == EventType.CONFIRMED_ELIMINATION for e in ev2))
        self.assertEqual(len(d.pending_names), 1)
        self.assertEqual(d.pending_names[0]["sightings"], 1)
        ev3 = d.detect(changed(f1).with_roi_filled(0.62, 0.02, 0.99, 0.30, 180))
        elims = [e for e in ev3 if e.type == EventType.CONFIRMED_ELIMINATION]
        self.assertEqual(len(elims), 1)
        self.assertEqual(elims[0].player_name, "RahulVerma")
        self.assertEqual(elims[0].metadata["ocr_confidence"], 0.7)
        self.assertEqual(elims[0].metadata["confidence_source"], "ocr")
        # two agreeing reads combine: 1-(1-.7)^2 = .91 → event conf clears 0.80
        self.assertEqual(elims[0].metadata["confirmations"], 2)
        self.assertAlmostEqual(elims[0].metadata["ocr_confidence_combined"], 0.91, places=3)
        self.assertGreaterEqual(elims[0].confidence, 0.80)
        self.assertIn("ocr_conf=0.70", elims[0].evidence)
        ev4 = d.detect(changed(f1).with_roi_filled(0.62, 0.02, 0.99, 0.30, 60))
        self.assertFalse(any(e.type == EventType.CONFIRMED_ELIMINATION for e in ev4),
                         "persisting feed line must not re-fire")

    def test_high_confidence_single_frame_fires(self):
        seq = [result([]), result(elim_words(0.95, 0.95))]
        d = self._detector(seq)
        f1 = Frame.solid(W, H, 10)
        d.detect(f1)
        events = d.detect(changed(f1))
        elims = [e for e in events if e.type == EventType.CONFIRMED_ELIMINATION]
        self.assertEqual(len(elims), 1)
        self.assertEqual(elims[0].metadata["gate"], "single_high_confidence_read")
        self.assertEqual(elims[0].metadata["killer"], "ShadowFox")

    def test_words_outside_killfeed_roi_never_form_entries(self):
        outside = [OcrWord("ShadowFox", 0.99, (40, 90, 74, 102)),
                   OcrWord("—", 0.99, (76, 90, 88, 102)),
                   OcrWord("RahulVerma", 0.99, (90, 90, 124, 102))]
        d = self._detector([result([]), result(outside)])
        f1 = Frame.solid(W, H, 10)
        d.detect(f1)
        events = d.detect(changed(f1))
        self.assertFalse(any(e.type == EventType.CONFIRMED_ELIMINATION for e in events))
        for e in events:
            self.assertIsNone(e.player_name)

    def test_legacy_text_engine_keeps_prior_path(self):
        class LegacyOCR:
            name = "legacy"

            def read_hud(self, frame):
                inside_roi = frame.gray[20 * frame.width + 250] == 230
                return ("ShadowFox — RahulVerma", None) if inside_roi else ("", None)

        d = EventDetector(VisionSettings(), ocr=LegacyOCR())
        f1 = Frame.solid(W, H, 10)
        d.detect(f1)
        events = d.detect(changed(f1))
        elims = [e for e in events if e.type == EventType.CONFIRMED_ELIMINATION]
        self.assertEqual(len(elims), 1)
        self.assertEqual(elims[0].metadata["confidence_source"], "parser_prior")
        self.assertIsNone(elims[0].metadata["ocr_confidence"])

    def test_ocr_latency_recorded(self):
        d = self._detector([result(elim_words(0.95, 0.95))])
        d.detect(Frame.solid(W, H, 10))
        self.assertIsNotNone(d.last_ocr_latency_ms)
        self.assertGreaterEqual(d.ocr_latency_avg_ms, 0.0)
        self.assertEqual(len(d._recent_ocr_reads), 1)
        self.assertEqual(d._recent_ocr_reads[0]["words"], 3)

    def test_booyah_low_confidence_rejected_high_accepted_with_match_end(self):
        low = self._detector([result([OcrWord("BOOYAH", 0.3, (10, 10, 60, 24))], text="BOOYAH")])
        f1 = Frame.solid(W, H, 10)
        ev = low.detect(f1)
        self.assertFalse(any(e.type == EventType.BOOYAH for e in ev))
        self.assertTrue(low.rejected_names)

        high = self._detector([result([OcrWord("BOOYAH", 0.92, (10, 10, 60, 24))], text="BOOYAH")])
        ev = high.detect(f1)
        self.assertTrue(any(e.type == EventType.BOOYAH for e in ev))
        self.assertTrue(any(e.type == EventType.MATCH_END for e in ev))

    def test_match_start_heuristic_once_from_first_count(self):
        count_word = [OcrWord("48/48", 0.9, (8, 10, 40, 22))]
        seq = [result(count_word, count=48), result(count_word, count=47)]
        d = self._detector(seq)
        f1 = Frame.solid(W, H, 10)
        ev1 = d.detect(f1)
        ev2 = d.detect(f1)
        starts = [e for e in ev1 + ev2 if e.type == EventType.MATCH_START]
        self.assertEqual(len(starts), 1)
        self.assertIn("heuristic", starts[0].evidence)
        self.assertEqual(starts[0].metadata["ocr_confidence"], 0.9)

    def test_ocr_every_n_frames_skips_between_runs(self):
        seq = [result([])]
        d = self._detector(seq, ocr_every_n_frames=2)
        ocr = d.ocr
        f1 = Frame.solid(W, H, 10)
        for _ in range(4):
            d.detect(f1)
        self.assertEqual(ocr.calls, 2)   # frames 2 and 4 only


if __name__ == "__main__":
    unittest.main()
