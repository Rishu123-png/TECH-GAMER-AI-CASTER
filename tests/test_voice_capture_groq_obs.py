"""Voice playback, capture worker/preview, Groq harness, OBS polish tests."""
import json
import os
import struct
import sys
import threading
import time
import unittest
import urllib.request
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tech_gamer_caster.app import CasterEngine
from tech_gamer_caster.audio.tts import playback_available, tts_diagnostics
from tech_gamer_caster.brain.harness import (detect_name_leaks, run_comparison,
                                             score_lines)
from tech_gamer_caster.brain.providers import GroqProvider, TemplateBrainProvider
from tech_gamer_caster.capture.png import frame_to_png
from tech_gamer_caster.capture.screen import SyntheticSource
from tech_gamer_caster.capture.worker import CaptureWorker, downsample
from tech_gamer_caster.config import AppConfig
from tech_gamer_caster.memory import MatchMemory
from tech_gamer_caster.models import (CommentarySettings, EventType, GameEvent,
                                      default_casters)
from tech_gamer_caster.obs_client import OBSClient
from tech_gamer_caster.vision.detector import Frame


def make_engine():
    cfg = AppConfig()
    return CasterEngine(cfg, db_path=":memory:")


class TestVoice(unittest.TestCase):
    def test_null_diagnostics_explain_no_sound(self):
        d = tts_diagnostics("null")
        self.assertTrue(d["simulated"])
        self.assertIn("SIMULATED", d["hint"])
        self.assertIsInstance(playback_available(), bool)

    def test_test_audio_reaches_feed_with_real_line(self):
        engine = make_engine()
        try:
            engine.start()
            result = engine.test_audio("B")
            self.assertTrue(result["test_queued"])
            deadline = time.time() + 3
            while time.time() < deadline:
                lines = engine.snapshot()["recent_commentary"]
                if any("Caster B" in ln["text"] for ln in lines):
                    break
                time.sleep(0.02)
            lines = engine.snapshot()["recent_commentary"]
            self.assertTrue(lines and lines[-1]["speaker"] == "B")
            self.assertIn("Test audio", lines[-1]["text"])
        finally:
            engine.close()


class TestPNGEncoder(unittest.TestCase):
    def test_png_structure(self):
        png = frame_to_png(Frame.solid(4, 2, 128))
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        pos, idat = 8, b""
        width = height = None
        while pos < len(png):
            length = struct.unpack(">I", png[pos:pos + 4])[0]
            tag = png[pos + 4:pos + 8]
            data = png[pos + 8:pos + 8 + length]
            if tag == b"IHDR":
                width, height = struct.unpack(">II", data[:8])
            elif tag == b"IDAT":
                idat += data
            pos += 12 + length
        self.assertEqual((width, height), (4, 2))
        raw = zlib.decompress(idat)
        self.assertEqual(len(raw), 2 * (1 + 4))  # filter byte + 4 px per row

    def test_downsample(self):
        small = downsample(Frame.solid(1000, 10, 7), max_width=100)
        self.assertLessEqual(small.width, 100)
        self.assertEqual(len(small.gray), small.width * small.height)


class TestCaptureWorker(unittest.TestCase):
    def test_worker_pumps_synthetic_frames(self):
        engine = make_engine()
        engine.start_match("T", "Capture test", 1)
        engine.start()
        worker = CaptureWorker(engine, SyntheticSource(frames_total=200, killfeed_every=5,
                                                      sample_interval_sec=0.001))
        worker.start()
        try:
            deadline = time.time() + 5
            while time.time() < deadline and worker.frames_processed < 5:
                time.sleep(0.02)
            self.assertGreaterEqual(worker.frames_processed, 5)
            self.assertIsNotNone(worker.preview_frame())
            status = worker.status()
            self.assertEqual(status["source"], "synthetic")
            self.assertIn("fps", status)
        finally:
            worker.stop()
            engine.close()

    def test_worker_error_reported_not_silent(self):
        from tech_gamer_caster.capture.base import CaptureError, FrameSource

        class BoomSource(FrameSource):
            name = "boom"
            def frames(self):
                raise CaptureError("device exploded")
                yield  # pragma: no cover

        engine = make_engine()
        worker = CaptureWorker(engine, BoomSource())
        worker.start()
        deadline = time.time() + 3
        while time.time() < deadline and worker.state != "error":
            time.sleep(0.02)
        self.assertEqual(worker.state, "error")
        self.assertTrue(worker.errors)
        worker.stop()
        engine.close()


class _FakeWS:
    """Minimal OBS websocket stub: answers op6 requests with canned data."""
    def __init__(self, inputs):
        self.inputs = inputs
        self.sent = None
    def send(self, msg):
        self.sent = json.loads(msg)
    def recv(self, timeout=None):
        rid = self.sent["d"]["requestId"]
        return json.dumps({"op": 7, "d": {"requestId": rid, "requestType": self.sent["d"]["requestType"],
                                          "responseData": {"inputs": self.inputs}}})
    def close(self):
        pass


class TestOBSAudioInputs(unittest.TestCase):
    def test_lists_only_audio_inputs(self):
        client = OBSClient(password="x")
        client.connected = True
        client._ws = _FakeWS([
            {"inputName": "Desktop Audio", "inputKind": "wasapi_output_capture"},
            {"inputName": "Game Scene", "inputKind": "scene"},
            {"inputName": "CABLE Output", "inputKind": "wasapi_output_capture"},
            {"inputName": "Mic", "inputKind": "pulse_input_capture"},
        ])
        names = [i["name"] for i in client.list_audio_inputs()]
        self.assertIn("Desktop Audio", names)
        self.assertIn("CABLE Output", names)
        self.assertNotIn("Game Scene", names)

    def test_checklist_shape_when_disconnected(self):
        engine = make_engine()
        try:
            chk = engine.obs_checklist()
            self.assertEqual(len(chk["steps"]), 6)
            self.assertFalse(chk["steps"][0]["done"])  # honestly not connected
            self.assertEqual(chk["audio_inputs"], [])
        finally:
            engine.close()


def _fake_transport_ok(payload, timeout):
    content = {"lines": [
        {"speaker": "A", "text": "Kill confirm ho gaya hai, match mein pressure badh gaya hai!"},
        {"speaker": "B", "text": "Bilkul sahi baat hai, positioning yahan bahut important hai."},
    ]}
    return {"choices": [{"message": {"content": json.dumps(content)}}]}


def _fake_transport_boom(payload, timeout):
    raise RuntimeError("network down (simulated)")


class TestGroqHarness(unittest.TestCase):
    def _memory(self):
        m = MatchMemory()
        m.start_match(1, "T", "M1", 1)
        return m

    def test_fake_transport_generates_dual_lines(self):
        provider = GroqProvider("fake-key", transport=_fake_transport_ok)
        ev = GameEvent(EventType.KILL_FEED_CHANGE, 0.9, "feed changed")
        lines = provider.generate(ev, self._memory(), default_casters(), CommentarySettings())
        self.assertEqual([ln.speaker for ln in lines], ["A", "B"])

    def test_transport_failure_falls_back_to_template(self):
        provider = GroqProvider("fake-key", transport=_fake_transport_boom, max_retries=0)
        ev = GameEvent(EventType.BOOYAH, 0.99, "booyah text")
        lines = provider.generate(ev, self._memory(), default_casters(), CommentarySettings())
        self.assertTrue(lines)  # fallback template still speaks

    def test_name_leak_detection(self):
        ev = GameEvent(EventType.KILL_FEED_CHANGE, 0.9, "feed")  # no verified name
        leaks = detect_name_leaks("Aur yahan RahulVerma ne kamaal kar diya hai match mein", ev)
        self.assertIn("RahulVerma", leaks)
        named = GameEvent(EventType.CONFIRMED_ELIMINATION, 0.9, "feed", player_name="RahulVerma")
        self.assertEqual(detect_name_leaks("Aur yahan RahulVerma ne kamaal kar diya hai match mein", named), [])

    def test_run_comparison_template_and_fake_groq(self):
        providers = {
            "template": TemplateBrainProvider(),
            "fake-groq": GroqProvider("k", transport=_fake_transport_ok, max_retries=0),
            "broken-groq": GroqProvider("k", transport=_fake_transport_boom, max_retries=0),
        }
        results = run_comparison(providers)
        self.assertEqual(len(results), 3)
        for r in results:
            self.assertEqual(len(r["scenarios"]), 5)
            self.assertTrue(r["all_speakers_valid"])
        # named scenario must not leak for template (it uses the verified name legitimately)
        tpl = results[0]
        named = [s for s in tpl["scenarios"] if s["scenario"] == "kill_named_verified"][0]
        self.assertEqual(named["name_leaks"], [])


class TestWebCaptureAndObsEndpoints(unittest.TestCase):
    def test_preview_and_capture_lifecycle(self):
        from http.server import ThreadingHTTPServer
        from tech_gamer_caster.web.server import make_handler

        engine = make_engine()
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

            chk = post("/api/obs/checklist", {})
            self.assertIn("steps", chk)
            started = post("/api/capture/start", {"mode": "synthetic"})
            self.assertTrue(started["capture"]["running"])
            deadline = time.time() + 5
            png = b""
            while time.time() < deadline:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/preview.png", timeout=5) as r:
                    png = r.read()
                if png.startswith(b"\x89PNG"):
                    break
                time.sleep(0.1)
            self.assertTrue(png.startswith(b"\x89PNG"))
            stopped = post("/api/capture/stop", {})
            self.assertFalse(stopped["capture"]["running"])
            status_req = urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5)
            status = json.loads(status_req.read())
            self.assertIn("capture", status)
            self.assertIn("voice_hint", status["audio"])
        finally:
            server.shutdown()
            engine.close()


if __name__ == "__main__":
    unittest.main()
