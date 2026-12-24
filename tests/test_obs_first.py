"""OBS-first input: client discovery/screenshot + OBSFrameSource behaviour.

Uses protocol fakes only — real OBS on Windows is verified separately via
docs/OBS_INTEGRATION_TEST.md. Nothing here claims live OBS was tested.
"""
import base64
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tech_gamer_caster.capture.base import CaptureError
from tech_gamer_caster.capture.obs_source import OBSFrameSource
from tech_gamer_caster.capture.worker import CaptureWorker
from tech_gamer_caster.obs_client import OBSClient
from tech_gamer_caster.vision.detector import Frame

PNG_BYTES = b"\x89PNG-fake-frame-bytes"


def ok(data):
    return {"requestStatus": {"result": True, "code": 100}, "responseData": data}


def fail(comment="no such source"):
    return {"requestStatus": {"result": False, "code": 600, "comment": comment},
            "responseData": {}}


class FakeOBSWS:
    """Answers op-6 requests from a handler(requestType, requestData) -> dict."""

    def __init__(self, handler):
        self.handler = handler
        self.sent = None
        self.closed = False

    def send(self, msg):
        self.sent = json.loads(msg)

    def recv(self, timeout=None):
        d = self.sent["d"]
        resp = self.handler(d["requestType"], d.get("requestData") or {})
        return json.dumps({"op": 7, "d": {"requestId": d["requestId"],
                                          "requestType": d["requestType"], **resp}})

    def close(self):
        self.closed = True


def make_client(handler):
    client = OBSClient()
    client.connected = True
    client._ws = FakeOBSWS(handler)
    return client


def standard_handler(request_type, data):
    if request_type == "GetSceneList":
        return ok({"currentProgramSceneName": "Main",
                   "scenes": [{"sceneName": "Main", "sceneIndex": 0},
                              {"sceneName": "Lobby", "sceneIndex": 1}]})
    if request_type == "GetInputList":
        return ok({"inputs": [{"inputName": "Game Capture", "inputKind": "game_capture"},
                              {"inputName": "Mic", "inputKind": "pulse_input_capture"}]})
    if request_type == "GetSceneItemList":
        return ok({"sceneItems": [{"sourceName": "Game Capture", "inputKind": "game_capture",
                                   "sceneItemEnabled": True},
                                  {"sourceName": "Overlay", "inputKind": "browser_source",
                                   "sceneItemEnabled": False}]})
    if request_type == "GetSourceScreenshot":
        uri = "data:image/png;base64," + base64.b64encode(PNG_BYTES).decode()
        return ok({"imageData": uri})
    return ok({})


class TestOBSClientDiscovery(unittest.TestCase):
    def test_list_scenes(self):
        scenes = make_client(standard_handler).list_scenes()
        self.assertEqual([s["name"] for s in scenes], ["Main", "Lobby"])

    def test_list_inputs_all_kinds(self):
        inputs = make_client(standard_handler).list_inputs()
        self.assertEqual([i["name"] for i in inputs], ["Game Capture", "Mic"])

    def test_scene_items_flags(self):
        items = make_client(standard_handler).list_scene_items("Main")
        by_name = {i["source_name"]: i for i in items}
        self.assertTrue(by_name["Game Capture"]["visible"])
        self.assertFalse(by_name["Overlay"]["visible"])

    def test_verify_source_found_and_missing(self):
        client = make_client(standard_handler)
        found = client.verify_source("Main", "Game Capture")
        self.assertTrue(found["exists"])
        self.assertTrue(found["in_scene"])
        missing = client.verify_source("Main", "NopeCapture")
        self.assertFalse(missing["exists"])
        self.assertTrue(missing["checked"])

    def test_verify_source_unconnected_is_honest(self):
        client = OBSClient()  # never connected
        out = client.verify_source("Main", "Game Capture")
        self.assertFalse(out["exists"])
        self.assertFalse(out["checked"])

    def test_screenshot_decodes_data_uri(self):
        client = make_client(standard_handler)
        data = client.get_source_screenshot("Game Capture")
        self.assertEqual(data, PNG_BYTES)

    def test_screenshot_rejection_returns_none_with_error(self):
        client = make_client(lambda rt, d: fail())
        self.assertIsNone(client.get_source_screenshot("Game Capture"))
        self.assertIn("no such source", client.last_error)


class FakeOBSClient:
    """Duck-typed OBS client for OBSFrameSource tests (no websocket)."""

    def __init__(self, exists=True, fail_first=0, always_fail=False):
        self.connected = True
        self.last_error = None
        self.exists = exists
        self.fail_first = fail_first
        self.always_fail = always_fail
        self.shots = 0
        self.reconnect_calls = 0

    def verify_source(self, scene, source):
        return {"scene": scene, "source": source, "exists": self.exists,
                "in_scene": self.exists, "kind": "game_capture", "checked": True}

    def list_scenes(self):
        return [{"name": "Main"}]

    def list_inputs(self):
        return [{"name": "Game Capture", "kind": "game_capture"}]

    def reconnect(self, timeout=5.0):
        self.reconnect_calls += 1
        self.connected = True
        return {}

    def get_source_screenshot(self, source_name, image_format="png", width=0,
                              height=0, quality=None):
        self.shots += 1
        if self.always_fail or self.shots <= self.fail_first:
            self.last_error = "fake OBS failure"
            return None
        return b"fake-image-bytes"


def fake_decode(_data):
    return Frame.solid(320, 180, 7)


def obs_source(client, **kw):
    kw.setdefault("sample_interval_sec", 0.05)
    kw.setdefault("reconnect_backoff_sec", 0.05)
    kw.setdefault("decode_fn", fake_decode)
    return OBSFrameSource(client, scene_name="Main", source_name="Game Capture", **kw)


class TestOBSFrameSource(unittest.TestCase):
    def test_yields_frames_and_reports_status(self):
        src = obs_source(FakeOBSClient())
        gen = src.frames()
        frame = next(gen)
        next(gen)
        self.assertEqual((frame.width, frame.height), (320, 180))
        gen.close()
        src.stop()
        st = src.status()
        self.assertEqual(st["name"], "obs")
        self.assertEqual(st["kind"], "obs-screenshot")
        self.assertEqual(st["scene"], "Main")
        self.assertEqual(st["source"], "Game Capture")
        self.assertEqual(st["width"], 320)
        self.assertGreaterEqual(st["frames_ok"], 2)
        self.assertIsNotNone(st["last_frame_at"])
        self.assertTrue(st["verified"]["exists"])

    def test_missing_source_fails_fast_with_clear_error(self):
        src = obs_source(FakeOBSClient(exists=False))
        with self.assertRaises(CaptureError) as ctx:
            next(src.frames())
        self.assertIn("not found", str(ctx.exception))
        self.assertIn("Game Capture", str(ctx.exception))

    def test_reconnects_after_transient_failures(self):
        client = FakeOBSClient(fail_first=2)
        src = obs_source(client)
        frame = next(src.frames())
        self.assertEqual(frame.width, 320)
        self.assertGreaterEqual(client.reconnect_calls, 1)
        self.assertGreaterEqual(src.status()["reconnects"], 1)
        src.stop()

    def test_gives_up_after_max_attempts(self):
        src = obs_source(FakeOBSClient(always_fail=True), max_reconnect_attempts=2)
        with self.assertRaises(CaptureError):
            next(src.frames())

    def test_no_source_selected_is_error_not_synthetic_frames(self):
        src = OBSFrameSource(FakeOBSClient(), scene_name="Main", source_name="",
                             decode_fn=fake_decode)
        with self.assertRaises(CaptureError):
            next(src.frames())

    def test_worker_status_exposes_source_status(self):
        import time
        src = obs_source(FakeOBSClient())

        class _Engine:
            state = "PAUSED"   # worker stores preview but does not process

        worker = CaptureWorker(_Engine(), src)
        worker.start()
        try:
            deadline = time.time() + 3
            while time.time() < deadline and worker.frames_seen < 2:
                time.sleep(0.02)
            st = worker.status()
            self.assertEqual(st["source"], "obs")
            self.assertEqual(st["source_status"]["name"], "obs")
            self.assertEqual(st["source_status"]["source"], "Game Capture")
        finally:
            worker.stop()


if __name__ == "__main__":
    unittest.main()
