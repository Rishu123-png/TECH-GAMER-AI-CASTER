"""Kokoro provider tests — fully mocked pipeline (no model download,
no GPU, no torch). Real Kokoro quality/inference is verified only by
running scripts/kokoro_demo.py on the user's Windows PC."""
import os
import sys
import tempfile
import time
import unittest
import wave
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tech_gamer_caster.audio.hinglish_text import (contains_devanagari,
                                                   detect_script,
                                                   normalize_roman_hinglish)
from tech_gamer_caster.audio.kokoro_tts import KokoroTTSProvider
from tech_gamer_caster.audio.tts import build_tts_provider, tts_diagnostics
from tech_gamer_caster.models import default_casters


class FakePipeline:
    """Records calls; yields two fake audio chunks per utterance."""

    def __init__(self, recorder, fail_mode=None):
        self.recorder = recorder
        self.fail_mode = fail_mode

    def __call__(self, text, voice=None, speed=1.0):
        self.recorder.append({"text": text, "voice": voice, "speed": speed})
        if self.fail_mode == "mid_stream":
            yield "g", "p", [0.1] * 1200
            raise RuntimeError("synthesis blew up mid-stream")
        yield "g1", "p1", [0.10] * 2400
        yield "g2", "p2", [0.20] * 2400


class FakeFactory:
    def __init__(self, fail_mode=None, fail_devices=()):
        self.calls = []
        self.fail_mode = fail_mode
        self.fail_devices = set(fail_devices)
        self.recorder = []

    def __call__(self, lang_code, repo_id, device):
        self.calls.append({"lang": lang_code, "repo_id": repo_id, "device": device})
        if device in self.fail_devices:
            raise RuntimeError(f"device {device} unavailable (fake)")
        return FakePipeline(self.recorder, fail_mode=self.fail_mode)


class FakeFallback:
    name = "fake-fallback"

    def __init__(self):
        self.spoken = []

    def speak(self, text, profile, master_volume):
        self.spoken.append(text)
        return True


def make_provider(factory=None, casters=None, **kw):
    factory = factory or FakeFactory()
    kw.setdefault("out_dir", tempfile.mkdtemp())
    kw.setdefault("cuda_probe", lambda: False)
    provider = KokoroTTSProvider(pipeline_factory=factory, **kw)
    return provider, factory


class TestLazyLoading(unittest.TestCase):
    def test_construction_loads_nothing(self):
        factory = FakeFactory()
        provider, _ = make_provider(factory=factory)
        self.assertEqual(factory.calls, [])
        self.assertEqual(provider.status()["pipelines_loaded"], [])
        self.assertNotIn("kokoro", sys.modules)

    def test_first_speak_loads_once_second_reuses(self):
        provider, factory = make_provider()
        casters = default_casters()
        with patch("tech_gamer_caster.audio.kokoro_tts.play_audio_file", return_value=True):
            self.assertTrue(provider.speak("hello caster a", casters["A"], 0.9))
            self.assertTrue(provider.speak("again caster a", casters["A"], 0.9))
        self.assertEqual(len(factory.calls), 1)   # same lang 'a' → cached

    def test_build_tts_provider_kokoro_is_lazy_with_piper_fallback(self):
        provider = build_tts_provider("kokoro")
        self.assertEqual(provider.name, "kokoro")
        self.assertEqual(provider.fallback.name, "piper")
        self.assertEqual(provider.status()["pipelines_loaded"], [])
        self.assertNotIn("kokoro", sys.modules)


class TestVoiceAndLanguageRouting(unittest.TestCase):
    def setUp(self):
        self.casters = default_casters()

    def test_per_caster_voices(self):
        provider, factory = make_provider()
        self.casters["A"].kokoro_voice_id = "af_bella"
        self.casters["B"].kokoro_voice_id = "am_onyx"
        with patch("tech_gamer_caster.audio.kokoro_tts.play_audio_file", return_value=True):
            provider.speak("line for a", self.casters["A"], 0.9)
            provider.speak("line for b", self.casters["B"], 0.9)
        voices = [c["voice"] for c in factory.recorder]
        self.assertEqual(voices, ["af_bella", "am_onyx"])

    def test_devanagari_routes_to_hindi_pipeline_and_voice(self):
        provider, factory = make_provider()
        text = "राहुल वर्मा ने ज़ोन में शानदार किल किया"
        with patch("tech_gamer_caster.audio.kokoro_tts.play_audio_file", return_value=True):
            provider.speak(text, self.casters["A"], 0.9)   # A default af_heart (F)
            provider.speak(text, self.casters["B"], 0.9)   # B default am_michael (M)
        langs = [c["lang"] for c in factory.calls]
        voices = [c["voice"] for c in factory.recorder]
        self.assertEqual(langs, ["h"])
        self.assertEqual(voices, ["hf_alpha", "hm_omega"])

    def test_roman_default_stays_voice_language(self):
        provider, factory = make_provider()
        with patch("tech_gamer_caster.audio.kokoro_tts.play_audio_file", return_value=True):
            provider.speak("ShadowFox ne zone mein kamaal kar diya",
                           self.casters["A"], 0.9)
        self.assertEqual(factory.calls[0]["lang"], "a")
        self.assertEqual(factory.recorder[0]["text"],
                         "ShadowFox ne zone mein kamaal kar diya")  # untouched

    def test_normalize_on_routes_hinglish_to_hindi_preserving_names(self):
        provider, factory = make_provider(normalize_roman_hinglish_enabled=True)
        with patch("tech_gamer_caster.audio.kokoro_tts.play_audio_file", return_value=True):
            provider.speak("ShadowFox ne RahulVerma ko zone mein gira diya!",
                           self.casters["A"], 0.9)
        self.assertEqual(factory.calls[0]["lang"], "h")
        routed = factory.recorder[0]["text"]
        self.assertIn("ShadowFox", routed)        # verified name preserved exactly
        self.assertIn("RahulVerma", routed)
        self.assertIn("zone", routed)             # gaming term preserved
        self.assertTrue(contains_devanagari(routed))
        self.assertTrue(provider.last_stats["normalized"])


class TestHinglishNormalization(unittest.TestCase):
    def test_common_words_converted_rest_preserved(self):
        out = normalize_roman_hinglish("ShadowFox ne RahulVerma ko zone mein gira diya!")
        self.assertIn("ने", out)
        self.assertIn("को", out)
        self.assertIn("में", out)
        self.assertIn("ShadowFox", out)
        self.assertIn("RahulVerma", out)
        self.assertIn("zone", out)
        self.assertTrue(out.endswith("!"))

    def test_english_homographs_not_corrupted(self):
        text = "This is the zone to hold, hi there"
        self.assertEqual(normalize_roman_hinglish(text), text)

    def test_mixedcase_tags_untouched(self):
        text = "GhostX hai aur PhantomZ bhi hai"
        out = normalize_roman_hinglish(text)
        self.assertIn("GhostX", out)
        self.assertIn("PhantomZ", out)
        self.assertIn("है", out)

    def test_devanagari_passthrough(self):
        text = "यह हिंदी पाठ है"
        self.assertEqual(normalize_roman_hinglish(text), text)

    def test_detect_script(self):
        self.assertEqual(detect_script("hello world"), "roman")
        self.assertEqual(detect_script("नमस्ते दुनिया"), "devanagari")
        self.assertEqual(detect_script("hello दुनिया"), "mixed")


class TestFailuresAndFallback(unittest.TestCase):
    def setUp(self):
        self.casters = default_casters()

    def test_missing_dependency_falls_back_loudly(self):
        def boom(lang, repo, device):
            raise ImportError("No module named 'kokoro'")

        fallback = FakeFallback()
        provider, _ = make_provider(factory=boom, fallback=fallback)
        with patch("tech_gamer_caster.audio.kokoro_tts.play_audio_file", return_value=True):
            self.assertTrue(provider.speak("dependency test line", self.casters["A"], 0.9))
        self.assertEqual(len(fallback.spoken), 1)
        self.assertEqual(provider.fallback_uses, 1)
        self.assertIn("ImportError", provider.last_error)

    def test_missing_local_model_never_calls_factory(self):
        factory = FakeFactory()
        provider, _ = make_provider(factory=factory, fallback=FakeFallback(),
                                    model_path="models/kokoro-not-downloaded")
        with patch("tech_gamer_caster.audio.kokoro_tts.play_audio_file", return_value=True):
            provider.speak("model missing test", self.casters["A"], 0.9)
        self.assertEqual(factory.calls, [])
        self.assertIn("not found", provider.last_error)

    def test_mid_stream_failure_falls_back(self):
        factory = FakeFactory(fail_mode="mid_stream")
        fallback = FakeFallback()
        provider, _ = make_provider(factory=factory, fallback=fallback)
        with patch("tech_gamer_caster.audio.kokoro_tts.play_audio_file", return_value=True):
            self.assertTrue(provider.speak("explode halfway please", self.casters["A"], 0.9))
        self.assertEqual(len(fallback.spoken), 1)
        self.assertIn("RuntimeError", provider.last_error)

    def test_cuda_failure_retries_cpu(self):
        factory = FakeFactory(fail_devices={"cuda"})
        provider, _ = make_provider(factory=factory, cuda_probe=lambda: True)
        with patch("tech_gamer_caster.audio.kokoro_tts.play_audio_file", return_value=True):
            self.assertTrue(provider.speak("gpu retry line", self.casters["A"], 0.9))
        devices = [c["device"] for c in factory.calls]
        self.assertEqual(devices, ["cuda", "cpu"])
        self.assertEqual(provider.device_used, "cpu")

    def test_cpu_when_no_cuda(self):
        provider, factory = make_provider(cuda_probe=lambda: False)
        with patch("tech_gamer_caster.audio.kokoro_tts.play_audio_file", return_value=True):
            provider.speak("cpu line", self.casters["A"], 0.9)
        self.assertEqual(factory.calls[0]["device"], "cpu")


class TestSynthesisOutput(unittest.TestCase):
    def setUp(self):
        self.casters = default_casters()

    def test_wav_file_and_stats(self):
        provider, _ = make_provider()
        out = provider.synthesize("stats test line, thoda lamba", self.casters["A"])
        self.assertIsNotNone(out)
        self.assertTrue(out.is_file())
        with wave.open(str(out), "rb") as wf:
            self.assertEqual(wf.getframerate(), 24000)
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getnframes(), 4800)
        st = provider.last_stats
        self.assertEqual(st["chunks"], 2)
        self.assertAlmostEqual(st["duration_sec"], 0.2, places=2)
        self.assertIsNotNone(st["real_time_factor"])
        self.assertEqual(st["voice"], "af_heart")

    def test_playback_uses_shared_play_audio_file_with_volume(self):
        provider, _ = make_provider()
        self.casters["A"].volume = 0.5
        with patch("tech_gamer_caster.audio.kokoro_tts.play_audio_file",
                   return_value=True) as mock_play:
            self.assertTrue(provider.speak("volume test", self.casters["A"], 0.8))
        args = mock_play.call_args
        self.assertTrue(str(args[0][0]).endswith(".wav"))
        self.assertAlmostEqual(args[0][1], 0.4)   # 0.5 profile × 0.8 master


class TestEngineAndMixer(unittest.TestCase):
    def test_engine_snapshot_exposes_kokoro_status(self):
        from tech_gamer_caster.app import CasterEngine
        from tech_gamer_caster.config import AppConfig
        engine = CasterEngine(AppConfig(), db_path=":memory:")
        try:
            snap = engine.set_tts_provider("kokoro")
            self.assertEqual(snap["audio"]["tts_provider"], "kokoro")
            self.assertIsNotNone(snap["audio"]["tts_status"])
            self.assertEqual(snap["audio"]["tts_status"]["pipelines_loaded"], [])
        finally:
            engine.close()

    def test_mixer_speaks_sequentially_no_overlap(self):
        from tech_gamer_caster.audio.queue import AudioMixer
        from tech_gamer_caster.models import AudioSettings, CommentaryLine
        provider, _ = make_provider()
        casters = default_casters()
        active = {"now": 0, "max": 0}
        real_speak = provider.speak

        def counting_speak(text, profile, vol):
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
            try:
                time.sleep(0.02)
                return real_speak(text, profile, vol)
            finally:
                active["now"] -= 1

        provider.speak = counting_speak
        mixer = AudioMixer(provider, AudioSettings(tts_provider="kokoro"), casters)
        with patch("tech_gamer_caster.audio.kokoro_tts.play_audio_file", return_value=True):
            mixer.start()
            for i in range(3):
                mixer.enqueue(CommentaryLine(speaker="A", text=f"line {i}"))
            deadline = time.time() + 5
            while time.time() < deadline and mixer.spoken_count < 3:
                time.sleep(0.02)
            mixer.stop()
        self.assertEqual(mixer.spoken_count, 3)
        self.assertEqual(active["max"], 1)

    def test_diagnostics_kokoro_branch(self):
        diag = tts_diagnostics("kokoro")
        self.assertEqual(diag["provider"], "kokoro")
        self.assertFalse(diag["simulated"])
        self.assertIn("install_kokoro", diag["hint"])   # not installed in sandbox


class TestDownloadScript(unittest.TestCase):
    """Integrity verification logic (no network, no real weights)."""

    def _load(self):
        import importlib.util
        path = os.path.join(os.path.dirname(__file__), "..", "scripts", "download_kokoro.py")
        spec = importlib.util.spec_from_file_location("download_kokoro", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_python_ok_bounds(self):
        mod = self._load()
        self.assertTrue(mod.python_ok((3, 10, 0)))
        self.assertTrue(mod.python_ok((3, 12, 7)))
        self.assertFalse(mod.python_ok((3, 13, 0)))
        self.assertFalse(mod.python_ok((3, 14, 10)))   # the user's current Python
        self.assertFalse(mod.python_ok((3, 9, 9)))

    def test_verify_install_match_and_mismatch(self):
        mod = self._load()
        with tempfile.TemporaryDirectory() as td:
            root = os.path.join(td, "kokoro")
            voices = os.path.join(root, "voices")
            os.makedirs(voices)
            fake_weights = b"fake-kokoro-weights-for-test"
            model = os.path.join(root, "kokoro-v1_0.pth")
            with open(model, "wb") as fh:
                fh.write(fake_weights)
            for v in mod.REQUIRED_VOICES:
                with open(os.path.join(voices, f"{v}.pt"), "wb") as fh:
                    fh.write(b"voice")
            from pathlib import Path
            good_sha = mod.sha256_of(Path(model))
            report = mod.verify_install(Path(root), expected_sha256=good_sha)
            self.assertTrue(report["ok"], report["checks"])
            bad = mod.verify_install(Path(root), expected_sha256="0" * 64)
            self.assertFalse(bad["ok"])
            self.assertTrue(any("MISMATCH" in c for c in bad["checks"]))

    def test_verify_install_missing_everything(self):
        mod = self._load()
        with tempfile.TemporaryDirectory() as td:
            from pathlib import Path
            report = mod.verify_install(Path(td) / "nope")
        self.assertFalse(report["ok"])


class TestDemoScript(unittest.TestCase):
    """Phase 5 tooling: demo script end-to-end with a mocked pipeline.
    (Real samples can only be generated on the user's Windows PC —
    HuggingFace is unreachable from the sandbox.)"""

    def _load_demo(self):
        import importlib.util
        path = os.path.join(os.path.dirname(__file__), "..", "scripts", "kokoro_demo.py")
        spec = importlib.util.spec_from_file_location("kokoro_demo", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_demo_generates_five_samples_with_mock(self):
        import json
        mod = self._load_demo()
        factory = FakeFactory()

        def fake_provider(**kw):
            kw.pop("out_dir", None)
            return KokoroTTSProvider(pipeline_factory=factory,
                                     cuda_probe=lambda: False,
                                     out_dir=kw.pop("out_dir", tempfile.mkdtemp()),
                                     **kw)

        with tempfile.TemporaryDirectory() as td, \
                patch.object(mod, "KokoroTTSProvider", fake_provider):
            rc = mod.main(["--out", td, "--device", "cpu",
                           "--model-path", "hexgrad/Kokoro-82M"])
            self.assertEqual(rc, 0)
            for name in ("caster_a.wav", "caster_b.wav", "hindi.wav",
                         "english.wav", "hinglish.wav"):
                self.assertTrue(os.path.isfile(os.path.join(td, name)), name)
            with open(os.path.join(td, "kokoro_demo_report.json"), encoding="utf-8") as fh:
                report = json.load(fh)
            self.assertEqual(len(report["samples"]), 5)
            self.assertTrue(all(s["ok"] for s in report["samples"]))
            langs = {s["lang_code"] for s in report["samples"]}
            self.assertIn("h", langs)   # Hindi sample routed to Hindi pipeline
            self.assertIn("a", langs)

    def test_demo_exit2_when_environment_not_ready(self):
        mod = self._load_demo()

        def broken_provider(**kw):
            def boom(lang, repo, device):
                raise ImportError("No module named 'kokoro'")
            return KokoroTTSProvider(pipeline_factory=boom,
                                     out_dir=kw.get("out_dir", tempfile.mkdtemp()))

        with tempfile.TemporaryDirectory() as td, \
                patch.object(mod, "KokoroTTSProvider", broken_provider):
            rc = mod.main(["--out", td, "--model-path", "hexgrad/Kokoro-82M"])
            self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
