"""S4: audio output-device selection + playback honoring + engine wiring.

No real audio hardware in the sandbox: enumeration must report
unavailable honestly, selection/resolution logic is tested with fake
backends injected via sys.modules-style patching of the import path.
"""
import os
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tech_gamer_caster.app import CasterEngine
from tech_gamer_caster.audio import devices as devmod
from tech_gamer_caster.config import AppConfig


def _fake_sounddevice(with_defaults=True):
    sd = types.ModuleType("sounddevice")
    devs = [
        {"name": "Speakers (Realtek)", "max_output_channels": 2, "default_samplerate": 48000.0},
        {"name": "CABLE Input (VB-Audio)", "max_output_channels": 2, "default_samplerate": 48000.0},
        {"name": "Mic Array", "max_output_channels": 0, "default_samplerate": 44100.0},
    ]
    sd.default = types.SimpleNamespace(device=(0, 0)) if with_defaults else None
    sd.query_devices = lambda: devs
    return sd


class TestDeviceEnumeration(unittest.TestCase):
    def setUp(self):
        devmod.reset_output_device_for_tests()

    def tearDown(self):
        devmod.reset_output_device_for_tests()
        sys.modules.pop("sounddevice", None)

    def test_lists_outputs_only_and_marks_default(self):
        sys.modules["sounddevice"] = _fake_sounddevice()
        listing = devmod.list_output_devices(force_refresh=True)
        self.assertTrue(listing["available"])
        self.assertEqual(listing["backend"], "sounddevice")
        names = [d["name"] for d in listing["devices"]]
        self.assertEqual(names, ["Speakers (Realtek)", "CABLE Input (VB-Audio)"])
        self.assertTrue(listing["devices"][0]["is_default"])

    def test_no_backend_reports_unavailable_honestly(self):
        # Ensure both optional backends look absent.
        real_sd = sys.modules.get("sounddevice")
        sys.modules.pop("sounddevice", None)
        sys.modules.pop("pyaudio", None)
        with patch.dict(sys.modules, {"sounddevice": None, "pyaudio": None}):
            listing = devmod.list_output_devices(force_refresh=True)
        self.assertFalse(listing["available"])
        self.assertIn("pip install", listing["error"])
        if real_sd is not None:
            sys.modules["sounddevice"] = real_sd

    def test_name_substring_resolution(self):
        sys.modules["sounddevice"] = _fake_sounddevice()
        devmod.list_output_devices(force_refresh=True)
        devmod.reset_output_device_for_tests()
        # reset clears cache; re-enumerate then resolve by name
        sys.modules["sounddevice"] = _fake_sounddevice()
        devmod.list_output_devices(force_refresh=True)
        self.assertEqual(devmod.resolve_output_device("vb-audio"), 1)
        self.assertEqual(devmod.resolve_output_device("SPEAKERS"), 0)
        self.assertIsNone(devmod.resolve_output_device("nonexistent-device-xyz"))
        self.assertEqual(devmod.resolve_output_device(1), 1)
        self.assertIsNone(devmod.resolve_output_device(None))


class TestSelectionPriority(unittest.TestCase):
    def setUp(self):
        devmod.reset_output_device_for_tests()

    def tearDown(self):
        devmod.reset_output_device_for_tests()

    def test_env_beats_ui_selection(self):
        devmod.set_output_device(0, "speakers")
        with patch.dict(os.environ, {"TGAC_AUDIO_DEVICE": "3"}):
            self.assertEqual(devmod.resolve_output_device(None), 3)

    def test_settings_beat_env(self):
        with patch.dict(os.environ, {"TGAC_AUDIO_DEVICE": "3"}):
            self.assertEqual(devmod.resolve_output_device(5), 5)

    def test_status_carries_routing_note(self):
        st = devmod.output_device_status()
        self.assertIn("Application Audio Capture", st["routing_note"])


class TestPlaybackHonorsDevice(unittest.TestCase):
    def setUp(self):
        devmod.reset_output_device_for_tests()
        sys.modules.pop("sounddevice", None)
        sys.modules.pop("soundfile", None)

    def tearDown(self):
        devmod.reset_output_device_for_tests()
        sys.modules.pop("sounddevice", None)
        sys.modules.pop("soundfile", None)

    def test_play_passes_device_to_sounddevice(self):
        played = {}

        sd = types.ModuleType("sounddevice")
        sd.default = types.SimpleNamespace(device=(0, 0))

        def play(data, sr, device=None):
            played["device"] = device
            played["sr"] = sr

        sd.play = play
        sd.wait = lambda: None
        sf = types.ModuleType("soundfile")

        class FakeArray(list):
            ndim = 1

            def __mul__(self, other):
                return self

        def fake_read(path, dtype=None):
            return (FakeArray([0.0] * 10), 48000)

        sf.read = fake_read
        sys.modules["sounddevice"] = sd
        sys.modules["soundfile"] = sf

        from tech_gamer_caster.audio.tts import play_audio_file
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tf.write(b"RIFFfake")
            path = tf.name
        try:
            self.assertTrue(play_audio_file(path, 0.5, output_device=2))
            self.assertEqual(played["device"], 2)
            played.clear()
            self.assertTrue(play_audio_file(path, 0.5))
            self.assertIsNone(played["device"])   # default device, no kwarg value
        finally:
            os.unlink(path)


class TestEngineDeviceWiring(unittest.TestCase):
    def setUp(self):
        devmod.reset_output_device_for_tests()

    def tearDown(self):
        devmod.reset_output_device_for_tests()

    def test_engine_select_and_snapshot(self):
        engine = CasterEngine(AppConfig(), db_path=":memory:")
        try:
            result = engine.set_audio_output_device(index=1)
            self.assertEqual(result["selected_index"], 1)
            self.assertEqual(engine.config.audio.output_device, 1)
            snap = engine.snapshot()
            self.assertEqual(snap["audio_output"]["setting"], 1)
            self.assertEqual(snap["audio_output"]["selected_index"], 1)
            # clearing restores system default
            engine.set_audio_output_device(index=None, name=None)
            self.assertIsNone(engine.snapshot()["audio_output"]["selected_index"])
        finally:
            engine.close()

    def test_engine_lists_devices_honestly_without_backend(self):
        engine = CasterEngine(AppConfig(), db_path=":memory:")
        try:
            with patch.dict(sys.modules, {"sounddevice": None, "pyaudio": None}):
                devmod.reset_output_device_for_tests()
                listing = engine.list_audio_output_devices()
            self.assertFalse(listing["available"])
            self.assertIn("status", listing)
            self.assertIn("routing_note", listing["status"])
        finally:
            engine.close()


class TestWebEndpoint(unittest.TestCase):
    """Regression: POST /api/audio/output-device must return the listing
    JSON once (double-send bug returned {\"error\": \"AttributeError\"})."""

    def test_output_device_endpoint_list_and_select(self):
        import http.client
        import json
        import threading
        from http.server import ThreadingHTTPServer

        from tech_gamer_caster.web.server import make_handler

        engine = CasterEngine(AppConfig(), db_path=":memory:")
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(engine))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]

            def post(payload):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("POST", "/api/audio/output-device",
                             body=json.dumps(payload),
                             headers={"Content-Type": "application/json"})
                resp = conn.getresponse()
                data = json.loads(resp.read().decode())
                conn.close()
                return resp.status, data

            status, data = post({"action": "list"})
            self.assertEqual(status, 200)
            self.assertIn("available", data)
            self.assertIn("status", data)
            status, data = post({"action": "select", "index": 2})
            self.assertEqual(status, 200)
            self.assertEqual(data["selected_index"], 2)
            self.assertEqual(data["setting"], 2)
        finally:
            server.shutdown()
            engine.close()


if __name__ == "__main__":
    unittest.main()
