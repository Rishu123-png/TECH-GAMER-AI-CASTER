"""Continuous broadcast engine: priority queue mechanics, director
beats during quiet play (verified facts only), latency stamps, and
long-session memory bounds. No real TTS/GPU/network involved."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tech_gamer_caster.app import CasterEngine
from tech_gamer_caster.audio.queue import AudioMixer
from tech_gamer_caster.brain.broadcast import BroadcastDirector
from tech_gamer_caster.brain.groq_commentary import find_unverified_names
from tech_gamer_caster.brain.orchestrator import CommentaryOrchestrator
from tech_gamer_caster.brain.providers import TemplateBrainProvider
from tech_gamer_caster.config import AppConfig
from tech_gamer_caster.memory import EventValidator, MatchMemory
from tech_gamer_caster.models import (AudioSettings, CommentaryLine,
                                      CommentarySettings, EventType, GameEvent,
                                      VisionSettings, default_casters,
                                      priority_for_event)
from tech_gamer_caster.vision.detector import Frame


class FakeTTS:
    name = "fake"
    simulated = True

    def __init__(self, delay=0.0):
        self.spoken: list[str] = []
        self.delay = delay

    def speak(self, text, profile, master_volume):
        if self.delay:
            time.sleep(self.delay)
        self.spoken.append(text)
        return True


def make_mixer(tts=None, **settings_kw):
    tts = tts or FakeTTS()
    settings = AudioSettings(tts_provider="fake", **settings_kw)
    casters = default_casters()
    mixer = AudioMixer(tts, settings, casters)
    return mixer, tts, casters


def wait_for(predicate, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def line(text, priority="normal", speaker="A", **kw):
    return CommentaryLine(speaker=speaker, text=text, priority=priority, **kw)


class TestPriorityMapping(unittest.TestCase):
    def test_spec_mapping(self):
        self.assertEqual(priority_for_event(EventType.BOOYAH), "critical")
        self.assertEqual(priority_for_event(EventType.CONFIRMED_ELIMINATION), "critical")
        self.assertEqual(priority_for_event(EventType.MATCH_END), "critical")
        self.assertEqual(priority_for_event(EventType.KNOCK_DOWN), "high")
        self.assertEqual(priority_for_event(EventType.MULTIPLE_ENGAGEMENTS), "high")
        self.assertEqual(priority_for_event(EventType.FINAL_ZONE), "high")
        self.assertEqual(priority_for_event(EventType.SAFE_ZONE_CHANGE), "normal")
        self.assertEqual(priority_for_event(EventType.PLAYER_COUNT_CHANGE), "normal")
        self.assertEqual(priority_for_event(EventType.INACTIVITY), "background")
        self.assertEqual(priority_for_event(None), "normal")


class TestPriorityQueue(unittest.TestCase):
    def test_priority_ordering_after_current(self):
        mixer, tts, _ = make_mixer()
        mixer.enqueue(line("critical line", "critical"))
        mixer.enqueue(line("bg line", "background"))
        mixer.enqueue(line("normal line", "normal"))
        mixer.enqueue(line("high line", "high"))
        mixer.start()
        try:
            self.assertTrue(wait_for(lambda: mixer.spoken_count == 4))
        finally:
            mixer.stop()
        self.assertEqual(tts.spoken, ["critical line", "high line", "normal line", "bg line"])

    def test_critical_preempts_queued_background(self):
        mixer, tts, _ = make_mixer()
        mixer.enqueue(line("bg one", "background"))
        mixer.enqueue(line("bg two", "background"))
        mixer.enqueue(line("normal one", "normal"))
        mixer.enqueue(line("BOOYAH now", "critical"))
        self.assertGreaterEqual(mixer.status()["preempted_dropped"], 2)
        mixer.start()
        try:
            self.assertTrue(wait_for(lambda: mixer.spoken_count == 2))
        finally:
            mixer.stop()
        self.assertEqual(tts.spoken, ["BOOYAH now", "normal one"])

    def test_stale_normal_dropped_critical_exempt(self):
        mixer, tts, _ = make_mixer(stale_after_sec=20.0)
        old = time.time() - 100
        mixer.enqueue(line("old but critical", "critical", queued_at=old))
        mixer.enqueue(line("stale normal", "normal", queued_at=old))
        mixer.start()
        try:
            self.assertTrue(wait_for(lambda: mixer.spoken_count == 1))
            time.sleep(0.15)
        finally:
            mixer.stop()
        self.assertEqual(tts.spoken, ["old but critical"])
        self.assertEqual(mixer.status()["stale_dropped"], 1)

    def test_bounded_queue_evicts_oldest_lowest(self):
        mixer, tts, _ = make_mixer(queue_max_depth=3)
        for i in range(5):
            mixer.enqueue(line(f"bg {i}", "background"))
        self.assertLessEqual(mixer.depth, 3)
        self.assertGreaterEqual(mixer.status()["preempted_dropped"], 2)
        mixer.start()
        try:
            self.assertTrue(wait_for(lambda: mixer.spoken_count == 3))
        finally:
            mixer.stop()
        self.assertEqual(tts.spoken, ["bg 2", "bg 3", "bg 4"])   # oldest evicted

    def test_emergency_still_clears_everything(self):
        mixer, tts, _ = make_mixer()
        mixer.enqueue(line("critical pending", "critical"))
        mixer.enqueue(line("bg pending", "background"))
        mixer.emergency_stop()
        self.assertEqual(mixer.depth, 0)
        self.assertFalse(mixer.enqueue(line("while muted", "critical")))


class TestDirector(unittest.TestCase):
    def _memory_with_facts(self):
        memory = MatchMemory()
        memory.start_match(1, "T", "Final", 1)
        t0 = memory.started_at
        memory.add_event(GameEvent(EventType.PLAYER_COUNT_CHANGE, confidence=0.9,
                                   player_count=37, timestamp=t0 + 1, source="manual"))
        memory.add_event(GameEvent(EventType.CONFIRMED_ELIMINATION, confidence=0.95,
                                   player_name="RahulVerma",
                                   metadata={"killer": "ShadowFox"},
                                   timestamp=t0 + 2, source="ocr"))
        return memory, t0

    def test_beat_uses_only_verified_facts(self):
        memory, t0 = self._memory_with_facts()
        settings = CommentarySettings(background_interval_sec=10.0)
        director = BroadcastDirector(settings)
        casters = default_casters()
        lines = director.maybe_beat(memory, casters, now=t0 + 11, queue_depth=0)
        self.assertTrue(lines)
        joined = " ".join(ln.text for ln in lines)
        self.assertIn("37", joined)                      # real recorded count
        verified = memory.verified_identity_set()
        for ln in lines:
            self.assertEqual(find_unverified_names(ln.text, verified), [],
                             f"unverified name in beat: {ln.text}")
        self.assertNotIn("GhostX", joined)

    def test_throttle_and_busy_queue(self):
        memory, t0 = self._memory_with_facts()
        settings = CommentarySettings(background_interval_sec=10.0)
        director = BroadcastDirector(settings)
        casters = default_casters()
        self.assertTrue(director.maybe_beat(memory, casters, now=t0 + 11, queue_depth=0))
        self.assertEqual(director.maybe_beat(memory, casters, now=t0 + 12, queue_depth=0), [])
        self.assertEqual(director.maybe_beat(memory, casters, now=t0 + 25, queue_depth=2), [])

    def test_audience_topic_is_prompt_not_fake_reply(self):
        memory, t0 = self._memory_with_facts()
        settings = CommentarySettings(background_interval_sec=5.0)
        director = BroadcastDirector(settings)
        casters = default_casters()
        found_prompt = False
        now = t0
        for _ in range(8):
            now += 6
            for ln in director.maybe_beat(memory, casters, now=now, queue_depth=0):
                low = ln.text.lower()
                if "prediction" in low and "?" in ln.text:
                    found_prompt = True
                # Never pretend viewers already answered / invented stats.
                self.assertNotIn("viewers ne kaha", low)
                self.assertNotIn("audience ne jawab diya", low)
        self.assertTrue(found_prompt, "audience prediction prompt topic never appeared")

    def test_disabled_director_silent(self):
        memory, t0 = self._memory_with_facts()
        director = BroadcastDirector(CommentarySettings(broadcast_enabled=False))
        self.assertEqual(
            director.maybe_beat(memory, default_casters(), now=t0 + 999, queue_depth=0), [])


class TestSimulatedPause(unittest.TestCase):
    def test_quiet_play_gets_beats_without_invented_facts(self):
        cfg = AppConfig()
        cfg.commentary.background_interval_sec = 5.0
        cfg.commentary.silence_tolerance_sec = 8.0
        cfg.audio.tts_provider = "null"
        engine = CasterEngine(cfg, db_path=":memory:")
        try:
            engine.start_match("T", "Pause test", 1)
            engine.start()
            base = time.time()
            for i in range(6):
                engine.process_frame(
                    Frame.solid(320, 180, 40 + i * 30, timestamp=base + i * 6))
            self.assertTrue(wait_for(lambda: engine.mixer.spoken_count >= 1))
            snap = engine.snapshot()
            self.assertGreaterEqual(snap["broadcast"]["beats_emitted"], 1)
            verified = engine.memory.verified_identity_set()
            for ln in snap["recent_commentary"]:
                self.assertEqual(find_unverified_names(ln["text"], verified), [],
                                 f"invented name in pause commentary: {ln['text']}")
                self.assertNotIn("GhostX", ln["text"])
        finally:
            engine.close()

    def test_broadcast_disabled_restores_legacy_quiet(self):
        cfg = AppConfig()
        cfg.commentary.broadcast_enabled = False
        cfg.commentary.background_interval_sec = 5.0
        engine = CasterEngine(cfg, db_path=":memory:")
        try:
            engine.start_match("T", "Pause test off", 1)
            engine.start()
            base = time.time()
            for i in range(4):
                engine.process_frame(
                    Frame.solid(320, 180, 40 + i * 30, timestamp=base + i * 6))
            self.assertEqual(engine.broadcast.status()["beats_emitted"], 0)
        finally:
            engine.close()


class TestLatencyStamps(unittest.TestCase):
    def test_orchestrator_stamps_priority_and_source_ts(self):
        memory = MatchMemory()
        memory.start_match(1, "T", "Latency", 1)
        casters = default_casters()
        orch = CommentaryOrchestrator(TemplateBrainProvider(seed=1),
                                      EventValidator(VisionSettings(), CommentarySettings()), CommentarySettings())
        ev = GameEvent(EventType.CONFIRMED_ELIMINATION, confidence=0.95,
                       player_name="RahulVerma", metadata={"killer": "ShadowFox"},
                       timestamp=1234.5, source="ocr")
        lines, decision = orch.decide(ev, memory, casters)
        self.assertEqual(decision, "speaking")
        self.assertTrue(lines)
        self.assertEqual(lines[0].priority, "critical")
        self.assertEqual(lines[0].source_event_ts, 1234.5)

    def test_mixer_measures_wait_and_event_to_audio(self):
        mixer, tts, _ = make_mixer()
        now = time.time()
        mixer.enqueue(line("latency probe", "normal",
                           source_event_ts=now - 0.25, queued_at=now - 0.1))
        mixer.start()
        try:
            self.assertTrue(wait_for(lambda: mixer.spoken_count == 1))
        finally:
            mixer.stop()
        st = mixer.status()
        self.assertIsNotNone(st["queue_wait_avg_ms"])
        self.assertIsNotNone(st["event_to_audio_avg_ms"])
        self.assertGreaterEqual(st["event_to_audio_avg_ms"], 150.0)


class TestLongSessionBounds(unittest.TestCase):
    def test_memory_bounded_with_exact_counters(self):
        memory = MatchMemory()
        memory.start_match(1, "T", "Long", 1)
        for i in range(3000):
            memory.add_event(GameEvent(
                EventType.PLAYER_COUNT_CHANGE, confidence=0.9,
                player_count=48 - (i % 40), timestamp=1000.0 + i,
                evidence=f"count-read-{i}", source="ocr"))
        self.assertLessEqual(len(memory.events), MatchMemory.MAX_RETAINED_EVENTS)
        self.assertEqual(memory.event_counts[EventType.PLAYER_COUNT_CHANGE.value], 3000)
        self.assertLessEqual(len(memory.player_count_history),
                             MatchMemory.MAX_COUNT_HISTORY)
        self.assertEqual(memory.current_player_count, 48 - (2999 % 40))
        for i in range(600):
            memory.add_commentary(CommentaryLine("A", f"line {i}"))
        self.assertLessEqual(len(memory.commentary), MatchMemory.MAX_COMMENTARY)
        state = memory.match_state()
        self.assertEqual(state["event_counts"][EventType.PLAYER_COUNT_CHANGE.value], 3000)
        self.assertLessEqual(state["retained_events"], MatchMemory.MAX_RETAINED_EVENTS)


if __name__ == "__main__":
    unittest.main()
