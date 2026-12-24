"""Multi-provider keys (paste+recognize+secure store) & realistic voices."""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tech_gamer_caster.app import CasterEngine
from tech_gamer_caster.audio.tts import (ElevenLabsProvider, PiperTTSProvider,
                                         build_tts_provider)
from tech_gamer_caster.brain.presets import (PRESETS, detect_provider_from_key,
                                             mask_key)
from tech_gamer_caster.config import AppConfig
from tech_gamer_caster.models import default_casters
from tech_gamer_caster.secrets_store import get_key, key_status, set_key


class SecretsEnvCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("TECH_GAMER_SECRETS_FILE")
        os.environ["TECH_GAMER_SECRETS_FILE"] = str(Path(self._tmp.name) / "secrets.local.json")
        self._old_groq = os.environ.pop("GROQ_API_KEY", None)

    def tearDown(self):
        if self._old is None:
            os.environ.pop("TECH_GAMER_SECRETS_FILE", None)
        else:
            os.environ["TECH_GAMER_SECRETS_FILE"] = self._old
        if self._old_groq is not None:
            os.environ["GROQ_API_KEY"] = self._old_groq
        self._tmp.cleanup()

    def engine(self):
        return CasterEngine(AppConfig(), db_path=":memory:")


class TestRecognition(SecretsEnvCase):
    def test_detect_by_prefix(self):
        cases = [
            ("gsk_" + "x" * 30, "groq"),
            ("sk-or-v1-" + "x" * 30, "openrouter"),
            ("sk-ant-api03-" + "x" * 20, "anthropic"),
            ("AIza" + "x" * 30, "gemini"),
            ("sk-proj-" + "x" * 30, "openai"),
            ("sk-" + "x" * 30, "openai"),
            ("totally-random-key-material", "custom"),
            ("", "custom"),
        ]
        for key, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(detect_provider_from_key(key)["provider_id"], expected)

    def test_mask_never_shows_full_key(self):
        key = "gsk_" + "x" * 40
        masked = mask_key(key)
        self.assertNotIn("x" * 20, masked)
        self.assertTrue(masked.endswith(key[-4:]))

    def test_presets_all_have_endpoints_except_template_custom(self):
        for pid in ("groq", "openai", "openrouter", "gemini", "anthropic", "ollama"):
            self.assertTrue(PRESETS[pid].base_url.startswith(("https://", "http://")), pid)


class TestSecretsStore(SecretsEnvCase):
    def test_file_roundtrip_and_env_precedence(self):
        saved = set_key("groq", "gsk_" + "y" * 30)
        self.assertNotIn("y" * 20, saved)  # masked return
        key, source = get_key("groq")
        self.assertEqual(source, "settings-file")
        self.assertTrue(key.startswith("gsk_"))
        status = key_status("groq")
        self.assertTrue(status["configured"])
        self.assertNotIn(key, json.dumps(status))
        os.environ["GROQ_API_KEY"] = "env-key-wins"
        key2, source2 = get_key("groq")
        self.assertEqual((key2, source2), ("env-key-wins", "env:GROQ_API_KEY"))

    def test_unknown_provider_rejected(self):
        with self.assertRaises(ValueError):
            set_key("nosuchprovider", "sk-x")


class TestEnginePasteKey(SecretsEnvCase):
    def test_paste_groq_key_recognizes_and_activates(self):
        engine = self.engine()
        try:
            fake = "gsk_" + "z" * 40
            result = engine.paste_and_recognize_key(fake)
            rec = result["key_recognition"]
            self.assertEqual(rec["provider_id"], "groq")
            self.assertNotIn(fake, json.dumps(engine.snapshot()))
            self.assertEqual(engine.snapshot()["ai"]["provider_id"], "groq")
            self.assertTrue(engine.snapshot()["ai"]["key"]["configured"])
        finally:
            engine.close()

    def test_paste_openai_key_into_custom_provider_choice(self):
        engine = self.engine()
        try:
            fake = "sk-" + "q" * 40
            result = engine.paste_and_recognize_key(fake, provider_id="custom")
            self.assertEqual(result["key_recognition"]["provider_id"], "custom")
        finally:
            engine.close()

    def test_set_provider_custom_endpoint(self):
        engine = self.engine()
        try:
            set_key("custom", "sk-customfake123456")
            result = engine.set_ai_provider("custom", model="my-local-model",
                                            base_url="http://localhost:1234/v1")
            self.assertIsNone(result.get("ai_error"))
            provider = engine.orchestrator.provider
            self.assertEqual(provider.name, "custom")
            self.assertEqual(provider.base_url, "http://localhost:1234/v1")
            self.assertEqual(provider.model, "my-local-model")
        finally:
            engine.close()

    def test_save_local_never_contains_key(self):
        engine = self.engine()
        try:
            fake = "gsk_" + "w" * 40
            engine.paste_and_recognize_key(fake)
            with tempfile.TemporaryDirectory() as td:
                path = engine.config.save_local(Path(td) / "local.toml")
                text = path.read_text(encoding="utf-8")
                self.assertNotIn(fake, text)
                loaded = AppConfig.load(path)
                self.assertEqual(loaded.providers.llm_provider, "groq")
        finally:
            engine.close()


class TestRealisticVoices(unittest.TestCase):
    def setUp(self):
        self.casters = default_casters()

    def test_elevenlabs_fake_http_plays(self):
        seen = {}

        def fake_post(url, headers, payload):
            seen["url"], seen["headers"], seen["payload"] = url, headers, payload
            return b"fake-mp3-bytes"

        provider = ElevenLabsProvider(api_key="el-fake-key", http_post=fake_post, out_dir=tempfile.mkdtemp())
        self.casters["A"].voice_id = "21m00Tcm4TlvDq8ikWAM"
        with patch("tech_gamer_caster.audio.tts.play_audio_file", return_value=True) as play:
            ok = provider.speak("Hello bhai, kill confirm ho gaya hai!", self.casters["A"], 0.9)
        self.assertTrue(ok)
        self.assertIn("api.elevenlabs.io", seen["url"])
        self.assertEqual(seen["headers"]["xi-api-key"], "el-fake-key")
        self.assertEqual(seen["payload"]["model_id"], "eleven_multilingual_v2")
        self.assertTrue(play.called)

    def test_elevenlabs_edge_voice_id_falls_back_to_default(self):
        seen = {}
        def _post(u, h, p):
            seen["url"] = u
            return b"x"

        provider = ElevenLabsProvider(api_key="k", http_post=_post, out_dir=tempfile.mkdtemp())
        self.casters["A"].voice_id = "hi-IN-MadhuNeural"  # edge name, invalid for elevenlabs
        with patch("tech_gamer_caster.audio.tts.play_audio_file", return_value=True):
            provider.speak("test line", self.casters["A"], 0.9)
        self.assertIn("21m00Tcm4TlvDq8ikWAM", seen["url"])

    def test_elevenlabs_no_key_simulates(self):
        provider = ElevenLabsProvider(api_key=None)
        self.assertTrue(provider.speak("hello", self.casters["A"], 0.9))  # NullTTS path

    def test_piper_fake_runner(self):
        with tempfile.TemporaryDirectory() as td:
            voice = Path(td) / "voice.onnx"
            voice.write_bytes(b"fake-model")

            def runner(cmd, text):
                out = Path(cmd[-1])
                out.write_bytes(b"RIFFfake-wav")
                return 0

            provider = PiperTTSProvider(voice_path=str(voice), out_dir=td, runner=runner)
            with patch("tech_gamer_caster.audio.tts.play_audio_file", return_value=True):
                self.assertTrue(provider.speak("नमस्ते भाई", self.casters["B"], 0.9))

    def test_piper_missing_voice_simulates(self):
        provider = PiperTTSProvider(voice_path="")
        self.assertTrue(provider.speak("hello", self.casters["A"], 0.9))

    def test_build_provider_mapping(self):
        self.assertEqual(build_tts_provider("elevenlabs", elevenlabs_key="k").name, "elevenlabs")
        self.assertEqual(build_tts_provider("piper", voice_path="x.onnx").name, "piper")
        self.assertEqual(build_tts_provider("bogus").name, "null")


class TestWebAIEndpoints(SecretsEnvCase):
    def test_paste_and_status_never_leak_key(self):
        from http.server import ThreadingHTTPServer
        from tech_gamer_caster.web.server import make_handler

        engine = self.engine()
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(engine))
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            def post(path, payload):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}", data=json.dumps(payload).encode(),
                    method="POST", headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    return json.loads(r.read())

            fake = "sk-" + "m" * 44
            result = post("/api/ai/key", {"key": fake})
            self.assertEqual(result["key_recognition"]["provider_id"], "openai")
            self.assertNotIn(fake, json.dumps(result))
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ai/status", timeout=5) as r:
                status_text = r.read().decode()
            self.assertNotIn(fake, status_text)
            self.assertIn("openai", status_text)
            switched = post("/api/ai/provider", {"provider_id": "template"})
            self.assertEqual(switched["llm_provider"], "template")
            tts = post("/api/tts/provider", {"provider": "elevenlabs"})
            self.assertEqual(tts["audio"]["tts_provider"], "elevenlabs")
        finally:
            server.shutdown()
            engine.close()


if __name__ == "__main__":
    unittest.main()
