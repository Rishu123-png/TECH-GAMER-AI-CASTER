"""OBS WebSocket (v5) client — connection/control only.

OBS does the streaming + audio routing on the streamer's PC; this app
connects to read status (scene list, streaming/recording state) and to
verify routing. The auth handshake implements the obs-websocket v5
protocol: ``base64(sha256(base64(sha256(password+salt)) + challenge))``.

Requires the `obs` extra (websockets). Without it, ``connect()`` returns
a clear "not installed" status instead of crashing the app.
"""
from __future__ import annotations

import base64
import hashlib
import json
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

    def status(self) -> dict:
        return {"connected": self.connected, "host": self.host, "port": self.port,
                "current_scene": self.current_scene, "streaming": self.streaming,
                "recording": self.recording, "last_error": self.last_error,
                "client_library": "websockets" }

    def connect(self, timeout: float = 5.0) -> dict:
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
        if not self.connected or self._ws is None:
            return {}
        self._request_id += 1
        rid = f"tgac-{self._request_id}"
        self._ws.send(json.dumps({"op": 6, "d": {"requestType": request_type,
                                                  "requestId": rid,
                                                  "requestData": request_data or {}}}))
        deadline = time.time() + 5
        while time.time() < deadline:
            msg = json.loads(self._ws.recv(timeout=max(0.1, deadline - time.time())))
            if msg.get("op") == 7 and (msg.get("d") or {}).get("requestId") == rid:
                return (msg.get("d") or {}).get("responseData") or {}
        return {}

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

    def disconnect(self) -> None:
        try:
            if self._ws is not None:
                self._ws.close()
        except Exception:
            pass
        self._ws = None
        self.connected = False
