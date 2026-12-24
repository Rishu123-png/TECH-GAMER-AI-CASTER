"""Recorded-gameplay replay evaluation (scripted recording).

No real Free Fire footage exists in this sandbox, so the "recording" is a
scripted sequence of HUD reads (words + confidences + timestamps) played
through the full engine exactly as ReplaySource frames would be. This
locks the *pipeline behaviour* on a match-shaped timeline; precision/
recall on real footage remains a Windows-side runbook step
(docs/OBS_INTEGRATION_TEST.md).

Scripted match (≈2 min compressed):
  count 48 read → zone timer → knock (conf .92) → elimination (conf .70,
  confirmed on 2nd frame, persists 3rd) → low-conf garbage names (.35,
  must be rejected) → count 47 → BOOYAH (+ implied match end, once).
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tech_gamer_caster.app import CasterEngine
from tech_gamer_caster.config import AppConfig
from tech_gamer_caster.vision.detector import Frame
from tech_gamer_caster.vision.ocr import OcrResult, OcrWord

W, H = 480, 270


def kf_words(pairs, y=12):
    words, x = [], 305
    for text, conf in pairs:
        words.append(OcrWord(text, conf, (x, y, x + 34, y + 12)))
        x += 42
    return words


COUNT_WORD = lambda txt: [OcrWord(txt, 0.9, (8, 10, 44, 22))]  # noqa: E731
ZONE_WORD = [OcrWord("1:30", 0.88, (180, 10, 214, 22))]

# (fill_value, OcrResult) per sampled frame
SCRIPT = [
    (40, OcrResult("48/48", 48, COUNT_WORD("48/48"))),
    (40, OcrResult("48/48 Zone shrinking in 1:30", 48, COUNT_WORD("48/48") + ZONE_WORD)),
    (230, OcrResult("Aria knocked down Brio", None,
                    kf_words([("Aria", 0.92), ("knocked", 0.92), ("down", 0.92), ("Brio", 0.92)]))),
    (180, OcrResult("ShadowFox — RahulVerma", None,
                    kf_words([("ShadowFox", 0.70), ("—", 0.70), ("RahulVerma", 0.70)]))),
    (180, OcrResult("ShadowFox — RahulVerma", None,
                    kf_words([("ShadowFox", 0.70), ("—", 0.70), ("RahulVerma", 0.70)]))),
    (180, OcrResult("ShadowFox — RahulVerma", None,
                    kf_words([("ShadowFox", 0.70), ("—", 0.70), ("RahulVerma", 0.70)]))),
    (120, OcrResult("GhostX — PhantomZ", None,
                    kf_words([("GhostX", 0.35), ("—", 0.35), ("PhantomZ", 0.35)]))),
    (120, OcrResult("47/48", 47, COUNT_WORD("47/48"))),
    (120, OcrResult("BOOYAH", None, [OcrWord("BOOYAH", 0.90, (180, 100, 260, 130))])),
    (120, OcrResult("BOOYAH", None, [OcrWord("BOOYAH", 0.90, (180, 100, 260, 130))])),
]


class ScriptedRecordingOCR:
    """Plays SCRIPT like OCR over recorded frames (one result per frame)."""
    name = "scripted-recording"

    def __init__(self):
        self.calls = 0

    def read_hud_words(self, frame):
        idx = min(self.calls, len(SCRIPT) - 1)
        self.calls += 1
        return SCRIPT[idx][1]


class TestRecordedReplay(unittest.TestCase):
    def test_full_match_timeline_and_no_invented_names(self):
        engine = CasterEngine(AppConfig(), db_path=":memory:")
        try:
            engine.detector.ocr = ScriptedRecordingOCR()
            engine.start_match("TECH GAMER", "Recorded Replay Eval", 1)
            engine.start()
            base = Frame.solid(W, H, 40)
            for i, (fill, _res) in enumerate(SCRIPT):
                frame = base.with_roi_filled(0.62, 0.02, 0.99, 0.30, fill)
                frame.timestamp = 1000.0 + i * 0.5
                engine.process_frame(frame)

            timeline = engine.memory.timeline()
            types = [e["type"] for e in timeline]

            def count(t):
                return types.count(t)

            # milestones, each exactly once (manual match_start excluded by evidence)
            heuristics = [e for e in timeline if e["type"] == "match_start"
                          and "heuristic" in e["evidence"]]
            self.assertEqual(len(heuristics), 1)
            self.assertEqual(count("knock_down"), 1)
            self.assertEqual(count("confirmed_elimination"), 1)
            self.assertEqual(count("booyah"), 1)
            self.assertEqual(count("match_end"), 1)
            self.assertTrue(any(e["type"] == "safe_zone_change"
                                and e["evidence"].startswith("zone shrinking in 1:30")
                                for e in timeline))

            # ordering: start < knock < elimination < booyah
            idx = {t: types.index(t) for t in
                   ("knock_down", "confirmed_elimination", "booyah")}
            self.assertLess(idx["knock_down"], idx["confirmed_elimination"])
            self.assertLess(idx["confirmed_elimination"], idx["booyah"])

            # elimination carries BOTH confidences, distinct
            elim = [e for e in timeline if e["type"] == "confirmed_elimination"][0]
            self.assertEqual(elim["player_name"], "RahulVerma")
            self.assertEqual(elim["killer"], "ShadowFox")
            self.assertEqual(elim["ocr_confidence"], 0.70)
            self.assertGreater(elim["confidence"], 0.70)   # derived event conf

            # low-confidence garbage never became a name anywhere
            blob = json.dumps(timeline) + json.dumps(engine.snapshot()["recent_commentary"])
            self.assertNotIn("GhostX", blob)
            self.assertNotIn("PhantomZ", blob)
            self.assertTrue(engine.detector.rejected_names)

            # only verified names exist in match memory
            self.assertEqual(set(engine.memory.confirmed_names()),
                             {"Brio", "Aria", "RahulVerma", "ShadowFox"})

            # commentary used the real read names
            lines = " ".join(ln["text"] for ln in engine.snapshot()["recent_commentary"])
            self.assertIn("Aria", lines)
            self.assertIn("Brio", lines)
            self.assertIn("RahulVerma", lines)

            # evidence persisted to DB with OCR metadata
            rows = engine.db.events_for_session(engine.session_id)
            elim_rows = [r for r in rows if r["event_type"] == "confirmed_elimination"]
            self.assertEqual(len(elim_rows), 1)
            self.assertEqual(elim_rows[0]["metadata"]["ocr_confidence"], 0.70)
            self.assertEqual(elim_rows[0]["metadata"]["gate"], "confirmed_over_2_frames")
        finally:
            engine.close()


if __name__ == "__main__":
    unittest.main()
