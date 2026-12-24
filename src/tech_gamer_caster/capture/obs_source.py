"""OBS video input: sampled frames of ONE selected OBS source.

Primary gameplay input for the streamer workflow (OBS-first): the game
is already captured inside OBS (Game Capture / Window Capture), and this
source pulls still frames of that exact source over obs-websocket
``GetSourceScreenshot`` — read-only, so it never interferes with OBS
streaming/recording.

Why screenshots and not the OBS Virtual Camera? (see
docs/OBS_FIRST_AUDIT.md §3) Screenshots select an exact source, need no
extra OBS surface, and match our HUD-sampling workload (~2 fps). The
virtual camera outputs the program-scene composite at full video rate —
wrong granularity and heavier — so it stays a possible future
``FrameSource`` behind the same interface, not this one.

Honesty: this source is named ``"obs"`` and only ever yields frames that
OBS itself rendered from the selected source. Direct desktop capture
(`ScreenSource`) remains a separate fallback and is never relabelled.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Iterator

from ..logging_setup import get_logger
from ..vision.detector import Frame
from .base import CaptureError, FrameSource

log = get_logger(__name__)


def decode_image_bytes(data: bytes) -> Frame:
    """Decode png/jpg bytes → grayscale Frame (Pillow, from the vision extra)."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise CaptureError(
            "OBS frame decoding needs Pillow: pip install -e .[vision]") from exc
    import io
    with Image.open(io.BytesIO(data)) as img:
        gray = img.convert("L")
        return Frame(gray.width, gray.height, gray.tobytes(), time.time())


class OBSFrameSource(FrameSource):
    """FrameSource backed by OBS ``GetSourceScreenshot`` polling.

    Failure behaviour (deliberate, never silent invention of frames):
    - Selected source missing at verification → `CaptureError` listing
      what OBS actually has.
    - Transient screenshot failures / dropped socket → reconnect with
      exponential backoff; frames simply pause (worker keeps last
      preview, engine sees no new evidence → no commentary).
    - `max_reconnect_attempts` exhausted → `CaptureError`; the capture
      worker surfaces it as an error state instead of hanging.
    """

    name = "obs"

    def __init__(self, client, scene_name: str = "", source_name: str = "",
                 sample_interval_sec: float = 0.5, image_format: str = "png",
                 width: int = 0, height: int = 0, quality: int | None = None,
                 max_reconnect_attempts: int | None = None,
                 reconnect_backoff_sec: float = 2.0,
                 verify_on_start: bool = True, decode_fn=None):
        self.client = client
        self.scene_name = (scene_name or "").strip()
        self.source_name = (source_name or "").strip()
        self.sample_interval_sec = max(0.05, float(sample_interval_sec))
        self.image_format = (image_format or "png").lower()
        self.width = int(width or 0)
        self.height = int(height or 0)
        self.quality = quality
        self.max_reconnect_attempts = max_reconnect_attempts
        self.reconnect_backoff_sec = max(0.05, float(reconnect_backoff_sec))
        self.verify_on_start = verify_on_start
        self._decode = decode_fn or decode_image_bytes
        self._stopped = threading.Event()
        # live stats (status() surface)
        self.frames_ok = 0
        self.failures = 0
        self.reconnects = 0
        self.last_frame_at: float | None = None
        self._first_frame_at: float | None = None
        self._last_size: tuple[int, int] | None = None
        self.last_error: str | None = None
        self._acquire_ms_sum = 0.0
        self._verified: dict | None = None
        # S3 adaptive sampling: optional policy (engine-attached) that
        # modulates the pacing interval within hard bounds. None = fixed.
        self.sampler = None

    def set_sampler(self, sampler) -> None:
        self.sampler = sampler

    def _current_interval(self) -> float:
        if self.sampler is not None:
            try:
                return float(self.sampler.current_interval())
            except Exception:
                pass
        return self.sample_interval_sec

    # -- lifecycle ------------------------------------------------------------
    def stop(self) -> None:
        self._stopped.set()

    @property
    def avg_acquire_ms(self) -> float:
        return round(self._acquire_ms_sum / self.frames_ok, 1) if self.frames_ok else 0.0

    def status(self) -> dict:
        now = time.time()
        producing = (self.last_frame_at is not None
                     and now - self.last_frame_at <= max(2.0, self.sample_interval_sec * 4))
        return {
            "name": "obs",
            "kind": "obs-screenshot",
            "connected": bool(getattr(self.client, "connected", False)),
            "producing_frames": producing,
            "scene": self.scene_name,
            "source": self.source_name,
            "image_format": self.image_format,
            "width": self._last_size[0] if self._last_size else self.width,
            "height": self._last_size[1] if self._last_size else self.height,
            "frames_ok": self.frames_ok,
            "failures": self.failures,
            "reconnects": self.reconnects,
            "last_frame_at": self.last_frame_at,
            "fps_estimate": (round(self.frames_ok / max(0.1, now - self._first_frame_at), 2)
                             if self._first_frame_at and self.frames_ok > 1 else 0.0),
            "avg_acquire_ms": self.avg_acquire_ms,
            "last_error": self.last_error or getattr(self.client, "last_error", None),
            "verified": self._verified,
            "effective_interval_sec": round(self._current_interval(), 3),
            "adaptive": (self.sampler.status() if self.sampler is not None else None),
        }

    # -- verification -----------------------------------------------------------
    def _verify(self) -> None:
        if not self.verify_on_start:
            return
        if not self.source_name:
            raise CaptureError(
                "OBS input selected but no source chosen — pick the exact Game "
                "Capture source name in OBS Input settings (scene/source dropdowns).")
        if not getattr(self.client, "connected", False):
            raise CaptureError(
                "OBS websocket not connected — connect OBS first (OBS → Tools → "
                "WebSocket Server Settings), then start OBS capture.")
        check = self.client.verify_source(self.scene_name, self.source_name)
        self._verified = check
        if not check.get("exists"):
            scenes = self.client.list_scenes() if hasattr(self.client, "list_scenes") else []
            inputs = self.client.list_inputs() if hasattr(self.client, "list_inputs") else []
            hint = (f"OBS source {self.source_name!r} not found"
                    + (f" in scene {self.scene_name!r}" if self.scene_name else "")
                    + f". Available scenes: {[s.get('name') for s in scenes]}; "
                    + f"inputs include: {[i.get('name') for i in inputs][:8]}. "
                    + "Pick the exact source name.")
            raise CaptureError(hint)
        log.info("OBS source verified: scene=%r source=%r kind=%s",
                 self.scene_name, self.source_name, check.get("kind"))

    # -- frame pump ---------------------------------------------------------------
    def frames(self) -> Iterator[Frame]:
        self._verify()
        attempts = 0
        while not self._stopped.is_set():
            t0 = time.time()
            data = None
            try:
                if not getattr(self.client, "connected", False):
                    self.client.reconnect()
                    if getattr(self.client, "connected", False):
                        self.reconnects += 1
                    else:
                        raise CaptureError("OBS reconnect failed")
                data = self.client.get_source_screenshot(
                    self.source_name, image_format=self.image_format,
                    width=self.width, height=self.height, quality=self.quality)
            except CaptureError:
                data = None
            except Exception as exc:            # socket died mid-request etc.
                self.last_error = f"OBS screenshot failed: {type(exc).__name__}"
                data = None
            if data:
                try:
                    frame = self._decode(data)
                except CaptureError:
                    raise
                except Exception as exc:
                    raise CaptureError(
                        f"OBS frame decode failed ({type(exc).__name__}) — "
                        "is Pillow installed? pip install -e .[vision]") from exc
                acquire_ms = (time.time() - t0) * 1000.0
                self._acquire_ms_sum += acquire_ms
                self.frames_ok += 1
                attempts = 0
                self.failures = 0
                self.last_error = None
                now = time.time()
                self.last_frame_at = now
                self._first_frame_at = self._first_frame_at or now
                self._last_size = (frame.width, frame.height)
                yield frame
                # pace to the sampling interval (acquire time counts toward
                # it); adaptive sampler (S3) may shorten/lengthen within bounds
                remaining = self._current_interval() - (time.time() - t0)
                if remaining > 0:
                    self._stopped.wait(remaining)
                continue
            # failure path: backoff + bounded reconnect attempts
            self.failures += 1
            attempts += 1
            self.last_error = (getattr(self.client, "last_error", None)
                               or "OBS screenshot returned no frame")
            if (self.max_reconnect_attempts is not None
                    and attempts > self.max_reconnect_attempts):
                raise CaptureError(
                    f"OBS input lost ({self.last_error}) after "
                    f"{self.max_reconnect_attempts} reconnect attempt(s) — "
                    "check OBS is running and the source still exists.")
            backoff = min(30.0, self.reconnect_backoff_sec * (2 ** min(attempts - 1, 4)))
            log.warning("OBS frame unavailable (attempt %d): %s — retry in %.1fs",
                        attempts, self.last_error, backoff)
            if self._stopped.wait(backoff):
                break
            try:
                self.client.reconnect()
                if getattr(self.client, "connected", False):
                    self.reconnects += 1
            except Exception:
                pass
