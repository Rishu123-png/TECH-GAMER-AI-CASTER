"""Web rehearsal dashboard (stdlib HTTP server).

Purpose: (1) browser preview of the broadcast control panel, (2) a
rehearsal surface to fire simulated events and watch the dual-caster
brain react. The primary product remains the PySide6 Windows desktop
app; both drive the same CasterEngine.

Binds 0.0.0.0 so it is reachable via the Arena live-preview proxy.
No auth — this is a local/rehearsal tool; do not expose it to the internet.
"""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ..app import CasterEngine
from ..config import AppConfig
from ..logging_setup import get_logger

log = get_logger(__name__)
DASHBOARD = Path(__file__).with_name("dashboard.html")


def make_handler(engine: CasterEngine):
    class Handler(BaseHTTPRequestHandler):
        server_version = "TGAC-Web/0.1"

        def log_message(self, fmt, *args):  # keep console tidy; app logs go through logging
            log.debug("%s - %s", self.address_string(), fmt % args)

        # -- helpers ------------------------------------------------------
        def _send(self, code: int, body, ctype: str = "application/json"):
            if ctype == "application/json":
                payload = json.dumps(body).encode()
            else:
                payload = body if isinstance(body, bytes) else str(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if not length:
                return {}
            try:
                return json.loads(self.rfile.read(length).decode() or "{}")
            except Exception:
                return {}

        # -- routes ---------------------------------------------------------
        def do_OPTIONS(self):
            self._send(204, b"", "text/plain")

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                if DASHBOARD.is_file():
                    self._send(200, DASHBOARD.read_bytes(), "text/html")
                else:
                    self._send(500, {"error": "dashboard.html missing"}, "application/json")
            elif self.path == "/preview.png":
                from ..capture.png import frame_to_png
                frame = engine.preview_frame()
                if frame is None:
                    self._send(404, {"error": "no capture frame yet — start capture first"})
                else:
                    try:
                        self._send(200, frame_to_png(frame), "image/png")
                    except Exception as exc:
                        self._send(500, {"error": type(exc).__name__})
            elif self.path == "/api/status":
                engine.maybe_refresh_obs()
                self._send(200, engine.snapshot())
            elif self.path == "/api/history":
                self._send(200, {"sessions": engine.history(20)})
            elif self.path == "/api/ai/status":
                self._send(200, engine.ai_status())
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            body = self._body()
            try:
                if self.path == "/api/control":
                    action = body.get("action", "")
                    if action == "start":
                        result = engine.start()
                    elif action == "pause":
                        result = engine.pause()
                    elif action == "resume":
                        result = engine.resume()
                    elif action == "stop":
                        result = engine.stop()
                    elif action == "emergency":
                        result = engine.emergency_stop()
                    elif action == "clear_emergency":
                        result = engine.clear_emergency()
                    elif action == "test_audio":
                        result = engine.test_audio(str(body.get("caster", "A")))
                    else:
                        self._send(400, {"error": f"unknown action {action!r}"}); return
                elif self.path == "/api/simulate":
                    result = engine.simulate_event(
                        str(body.get("event_type", "")),
                        player_name=body.get("player_name") or None,
                        confidence=float(body.get("confidence", 0.95)),
                        player_count=body.get("player_count"),
                        source=str(body.get("source", "simulation")),
                        note=str(body.get("note", "")))
                elif self.path == "/api/match":
                    if body.get("action") == "start":
                        result = engine.start_match(
                            str(body.get("tournament", "TECH GAMER")),
                            str(body.get("match_name", "Match")), body.get("match_number"))
                    elif body.get("action") == "end":
                        result = engine.end_match()
                    else:
                        self._send(400, {"error": "action must be start|end"}); return
                elif self.path == "/api/caster":
                    changes = {k: v for k, v in body.items() if k != "caster_id"}
                    result = engine.set_caster(str(body.get("caster_id", "")), **changes)
                elif self.path == "/api/volume":
                    result = engine.set_master_volume(float(body.get("value", 0.9)))
                elif self.path == "/api/obs/test":
                    result = {"obs": engine.test_obs_connection()}
                elif self.path == "/api/obs/refresh":
                    engine.maybe_refresh_obs()
                    result = {"obs": engine.obs.status()}
                elif self.path == "/api/obs/list":
                    result = engine.obs_listing()
                elif self.path == "/api/obs/checklist":
                    result = engine.obs_checklist()
                elif self.path == "/api/ai/key":
                    # Paste ANY provider key — app auto-recognises + secure-saves it.
                    result = engine.paste_and_recognize_key(
                        str(body.get("key", "")), body.get("provider_id") or None)
                elif self.path == "/api/ai/provider":
                    result = engine.set_ai_provider(
                        str(body.get("provider_id", "template")),
                        model=body.get("model"), base_url=body.get("base_url"))
                elif self.path == "/api/ai/test":
                    result = {"test": engine.test_ai_connection()}
                elif self.path == "/api/elevenlabs/key":
                    result = engine.save_elevenlabs_key(str(body.get("key", "")))
                elif self.path == "/api/audio/output-device":
                    # S4: list/select the dedicated OBS-routed commentary
                    # output device. {action:"list"} | {action:"select",
                    # index:int|null, name:str|null}
                    action = str(body.get("action", "list"))
                    if action == "select":
                        idx = body.get("index")
                        result = engine.set_audio_output_device(
                            int(idx) if isinstance(idx, int) else None,
                            body.get("name"))
                    else:
                        result = engine.list_audio_output_devices()
                    self._send_json(200, result)
                elif self.path == "/api/tts/provider":
                    result = engine.set_tts_provider(str(body.get("provider", "null")))
                elif self.path == "/api/vision/ocr":
                    result = engine.set_ocr_provider(str(body.get("provider", "auto")))
                elif self.path == "/api/vision/readout":
                    result = {"vision": engine.vision_readout()}
                elif self.path == "/api/capture/start":
                    from ..capture.replay import ReplaySource
                    from ..capture.screen import ScreenSource, SyntheticSource
                    mode = str(body.get("mode", "synthetic"))
                    if mode == "replay":
                        result = engine.start_capture(ReplaySource(
                            str(body.get("path", "")), sample_interval_sec=0.5))
                    elif mode == "screen":
                        result = engine.start_capture(ScreenSource(
                            monitor=int(body.get("monitor", 1)),
                            window_title=body.get("window_title") or None,
                            sample_interval_sec=0.5))
                    elif mode == "obs":
                        result = engine.start_obs_capture(
                            scene=str(body.get("scene", "")),
                            source=str(body.get("source", "")),
                            sample_interval_sec=float(body.get("interval_sec", 0.5)),
                            image_format=str(body.get("image_format", "png")),
                            width=int(body.get("width", 0)))
                    else:
                        result = engine.start_capture(SyntheticSource(
                            frames_total=100000, killfeed_every=10, sample_interval_sec=0.25))
                elif self.path == "/api/capture/stop":
                    result = engine.stop_capture()
                elif self.path == "/api/calibrate/apply":
                    rois = {k: tuple(v) for k, v in (body.get("rois") or {}).items()}
                    result = engine.recalibrate(
                        rois=rois or None,
                        threshold=body.get("threshold"))
                elif self.path == "/api/calibrate/synthetic":
                    from ..capture.screen import SyntheticSource
                    from ..vision.calibration import analyze_frames, evaluate_frames
                    frames = list(SyntheticSource(frames_total=60, killfeed_every=6,
                                                  sample_interval_sec=0.0).frames())
                    profile = analyze_frames(frames, rois=engine.config.vision.rois,
                                             source="synthetic (web rehearsal)")
                    ev = evaluate_frames(frames, rois=profile.rois, threshold=profile.threshold)
                    result = {"profile": profile.to_dict(), "toml": profile.to_toml_snippet(),
                              "detected_events": ev["total"], "events": ev["events"][:10]}
                else:
                    self._send(404, {"error": "not found"}); return
                self._send(200, result)
            except Exception as exc:
                log.warning("web API error on %s: %s", self.path, exc)
                self._send(500, {"error": type(exc).__name__})

    return Handler


def serve(engine: CasterEngine, host: str = "0.0.0.0", port: int = 8080) -> None:
    server = ThreadingHTTPServer((host, port), make_handler(engine))
    log.info("TECH GAMER AI CASTER web dashboard on http://%s:%d", host, port)
    print(f"TECH GAMER AI CASTER dashboard → http://{host}:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        engine.close()


def main() -> int:
    port = int(os.environ.get("PORT", "8080"))
    engine = CasterEngine(AppConfig.load())
    serve(engine, host="0.0.0.0", port=port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
