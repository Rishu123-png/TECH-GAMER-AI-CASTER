"""OBS WebSocket (v5) client — status/control AND screenshot video input.

OBS does the streaming + audio routing on the streamer's PC; this app
connects to read status (scene list, streaming/recording state), verify
routing, and — since the OBS-first evolution — to pull sampled frames of
one selected source via ``GetSourceScreenshot`` (see
``capture/obs_source.py``). Screenshot requests are read-only: they never
start/stop streaming, recording, scenes or the virtual camera.

The auth handshake implements the obs-websocket v5 protocol:
``base64(sha256(base64(sha256(password+salt)) + challenge))``.

Requires the `obs` extra (websockets). Without it, ``connect()`` returns
a clear "not installed" status instead of crashing the app.

Threading: requests are serialised with a lock because the sync websocket
carries request/response pairs — the capture worker thread (screenshots)
and UI polls (status refresh) must never interleave on one socket.
"""
from __future__ import annotations

import base64
import hashlib
import json
import threading
import time

from .logging_setup import get_logger

log = get_logger(__name__)


def obs_auth_response(password: str, salt: str, challenge: str) -> str:
    secret = base64.b64encode(hashlib.sha256((password + salt).encode()).digest()).decode()
    return base64.b64encode(hashlib.sha256((secret + challenge).encode()).digest()).decode()


class OBSClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 4455, password: str | None = None):
        self.host, self.port, self.password = host, port, password
        self.connected = False
        self.current_scene: str | None = None
        self.streaming = False
        self.recording = False
        self.last_error: str | None = None
        self._ws = None
        self._request_id = 0
        self._lock = threading.RLock()   # re-entrant: connect() may call disconnect()

    def status(self) -> dict:
        return {"connected": self.connected, "host": self.host, "port": self.port,
                "current_scene": self.current_scene, "streaming": self.streaming,
                "recording": self.recording, "last_error": self.last_error,
                "client_library": "websockets" }

    def connect(self, timeout: float = 5.0) -> dict:
        with self._lock:
            return self._connect_locked(timeout)

    def reconnect(self, timeout: float = 5.0) -> dict:
        """Drop and re-establish the websocket (used by the frame source)."""
        self.disconnect()
        return self.connect(timeout=timeout)

    def _connect_locked(self, timeout: float = 5.0) -> dict:
        try:
            import asyncio
            import websockets.sync.client as ws_client  # optional dep
        except ImportError:
            self.last_error = "websockets not installed (pip install -e .[obs])"
            log.warning("OBS connect skipped: %s", self.last_error)
            return self.status()
        try:
            self._ws = ws_client.connect(f"ws://{self.host}:{self.port}", open_timeout=timeout)
            hello = json.loads(self._ws.recv(timeout=timeout))
            auth = (hello.get("d") or {}).get("authentication")
            identify: dict = {"op": 1, "d": {"rpcVersion": 1}}
            if auth:
                if not self.password:
                    self.last_error = "OBS requires a password (set OBS_PASSWORD env)"
                    self.disconnect()
                    return self.status()
                identify["d"]["authentication"] = obs_auth_response(
                    self.password, auth.get("salt", ""), auth.get("challenge", ""))
            self._ws.send(json.dumps(identify))
            _identified = json.loads(self._ws.recv(timeout=timeout))
            self.connected = True
            self.last_error = None
            self.refresh_status()
            log.info("connected to OBS at %s:%d", self.host, self.port)
        except Exception as exc:
            self.connected = False
            self.last_error = f"OBS unreachable: {type(exc).__name__}"
            log.warning("OBS connect failed: %s", self.last_error)
        return self.status()

    def _request(self, request_type: str, request_data: dict | None = None) -> dict:
        ok, data, _err = self._request_full(request_type, request_data)
        return data if ok else {}

    def _request_full(self, request_type: str, request_data: dict | None = None,
                      timeout_sec: float = 5.0) -> tuple[bool, dict, str]:
        """One request/response round-trip. Returns (ok, responseData, error).

        ``ok`` honours obs-websocket's ``requestStatus.result`` when present
        (a missing requestStatus is treated as success for compatibility
        with minimal test doubles). Socket errors mark the client
        disconnected so callers can reconnect deliberately.
        """
        with self._lock:
            if not self.connected or self._ws is None:
                return False, {}, "not connected"
            self._request_id += 1
            rid = f"tgac-{self._request_id}"
            try:
                self._ws.send(json.dumps({"op": 6, "d": {"requestType": request_type,
                                                          "requestId": rid,
                                                          "requestData": request_data or {}}}))
                deadline = time.time() + timeout_sec
                while time.time() < deadline:
                    msg = json.loads(self._ws.recv(timeout=max(0.1, deadline - time.time())))
                    if msg.get("op") == 7 and (msg.get("d") or {}).get("requestId") == rid:
                        d = msg.get("d") or {}
                        status = d.get("requestStatus") or {}
                        if status.get("result") is False:
                            err = f"OBS rejected {request_type}: {status.get('comment') or 'code ' + str(status.get('code'))}"
                            self.last_error = err
                            return False, {}, err
                        return True, d.get("responseData") or {}, ""
                self.last_error = f"OBS request {request_type} timed out"
                return False, {}, self.last_error
            except Exception as exc:
                self.connected = False
                self.last_error = f"OBS socket error on {request_type}: {type(exc).__name__}"
                log.warning("%s", self.last_error)
                return False, {}, self.last_error

    def refresh_status(self) -> dict:
        if not self.connected:
            return self.status()
        try:
            scene = self._request("GetCurrentProgramScene")
            self.current_scene = scene.get("currentProgramSceneName") or self.current_scene
            stream = self._request("GetStreamStatus")
            self.streaming = bool(stream.get("outputActive"))
            record = self._request("GetRecordStatus")
            self.recording = bool(record.get("outputActive"))
        except Exception as exc:
            self.last_error = f"OBS status refresh failed: {type(exc).__name__}"
            log.warning("%s", self.last_error)
        return self.status()

    def list_audio_inputs(self) -> list[dict]:
        """List OBS audio-capable inputs (for routing verification).

        Uses GetInputList (obs-websocket v5) and keeps inputs whose kind
        looks audio-related (wasapi/pulse/coreaudio/output-capture …).
        Returns [] when disconnected or on any protocol hiccup — the
        runbook checklist treats 'unknown' honestly, never as success.
        """
        if not self.connected:
            return []
        try:
            data = self._request("GetInputList")
        except Exception as exc:
            log.warning("OBS GetInputList failed: %s", exc)
            return []
        out = []
        for item in data.get("inputs") or []:
            kind = str(item.get("inputKind", "")).lower()
            name = str(item.get("inputName", ""))
            if any(k in kind for k in ("audio", "capture", "wasapi", "pulse", "coreaudio", "alsa")) \
                    or "audio" in name.lower():
                out.append({"name": name, "kind": item.get("inputKind", "")})
        return out

    # -- scene / source discovery (OBS-first video input) -------------------------
    def list_scenes(self) -> list[dict]:
        """All scenes: [{"name": ..., "index": n}]. [] when disconnected."""
        if not self.connected:
            return []
        ok, data, _err = self._request_full("GetSceneList")
        if not ok:
            return []
        return [{"name": str(s.get("sceneName")), "index": s.get("sceneIndex")}
                for s in (data.get("scenes") or []) if s.get("sceneName")]

    def list_inputs(self) -> list[dict]:
        """ALL OBS inputs (video + audio): [{name, kind}]. [] when disconnected."""
        if not self.connected:
            return []
        ok, data, _err = self._request_full("GetInputList")
        if not ok:
            return []
        return [{"name": str(i.get("inputName")), "kind": str(i.get("inputKind", ""))}
                for i in (data.get("inputs") or []) if i.get("inputName")]

    def list_scene_items(self, scene_name: str) -> list[dict]:
        """Items on one scene: [{source_name, kind, visible}]. [] on error."""
        if not self.connected or not scene_name:
            return []
        ok, data, _err = self._request_full("GetSceneItemList", {"sceneName": scene_name})
        if not ok:
            return []
        return [{"source_name": str(i.get("sourceName")), "kind": str(i.get("inputKind", "")),
                 "visible": bool(i.get("sceneItemEnabled", True))}
                for i in (data.get("sceneItems") or []) if i.get("sourceName")]

    def verify_source(self, scene_name: str, source_name: str) -> dict:
        """Does this exact source exist, and is it on the chosen scene?

        Screenshot input requires an exact sourceName. ``exists`` = found in
        the input list OR on the scene (scene items are sources too);
        ``in_scene`` = present on the named scene. Never guesses.
        """
        out = {"scene": scene_name or "", "source": source_name or "",
               "exists": False, "in_scene": False, "kind": "", "checked": False}
        if not self.connected or not source_name:
            out["error"] = "not connected to OBS" if not self.connected else "no source selected"
            return out
        out["checked"] = True
        for item in self.list_inputs():
            if item["name"] == source_name:
                out["exists"] = True
                out["kind"] = item["kind"]
        if scene_name:
            for item in self.list_scene_items(scene_name):
                if item["source_name"] == source_name:
                    out["exists"] = True
                    out["in_scene"] = True
                    out["kind"] = out["kind"] or item["kind"]
        return out

    def get_source_screenshot(self, source_name: str, image_format: str = "png",
                              width: int = 0, height: int = 0,
                              quality: int | None = None) -> bytes | None:
        """One still frame of an exact OBS source (GetSourceScreenshot).

        Returns raw image bytes (png/jpg) or None on any failure (with
        ``last_error`` set). Read-only: does not touch streaming/recording.
        ``width``/``height`` 0 = source's native size.
        """
        if not self.connected or not source_name:
            self.last_error = "screenshot requested without OBS connection/source"
            return None
        request: dict = {"sourceName": source_name,
                         "imageFormat": (image_format or "png").lower()}
        if width:
            request["imageWidth"] = int(width)
        if height:
            request["imageHeight"] = int(height)
        if quality is not None:
            request["imageCompressionQuality"] = int(quality)
        ok, data, _err = self._request_full("GetSourceScreenshot", request, timeout_sec=10.0)
        if not ok:
            return None
        uri = str(data.get("imageData") or "")
        if "," in uri:                       # data:image/png;base64,....
            uri = uri.split(",", 1)[1]
        try:
            return base64.b64decode(uri) if uri else None
        except Exception as exc:
            self.last_error = f"bad screenshot payload: {type(exc).__name__}"
            return None

    def disconnect(self) -> None:
        with self._lock:
            try:
                if self._ws is not None:
                    self._ws.close()
            except Exception:
                pass
            self._ws = None
            self.connected = False
