"""OCR providers.

``read_hud(frame) -> (text, player_count_or_None)``

The detector only ever attaches a player name / count to an event when
this layer actually read it. ``NullOCR`` (default) reads nothing, which
keeps the whole pipeline safe and honest on machines without OCR.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .detector import Frame

_COUNT_PATTERNS = [
    re.compile(r"(\d+)\s*/\s*\d+"),          # Free Fire HUD: alive/total
    re.compile(r"(\d+)\s+alive", re.I),
    re.compile(r"players?\s*[:#]?\s*(\d+)", re.I),
]


def parse_player_count(text: str) -> int | None:
    for pat in _COUNT_PATTERNS:
        m = pat.search(text or "")
        if m:
            try:
                return int(m.group(1))
            except ValueError:
                continue
    return None


class OCRProvider:
    def read_hud(self, frame: Frame) -> tuple[str, int | None]:
        return "", None


class NullOCR(OCRProvider):
    """Reads nothing. Kill-feed ROI diffs still work; no names/counts claimed."""
    pass


class TesseractOCR(OCRProvider):
    """Uses the `tesseract` binary if installed (Windows: install UB-Mannheim build)."""

    def __init__(self, binary: str = "tesseract"):
        self.binary = binary
        self.name = "tesseract" if shutil.which(binary) is not None else "none"
        self.available = shutil.which(binary) is not None

    def read_hud(self, frame: "Frame") -> tuple[str, int | None]:
        from .detector import KILLFEED_ROI, PLAYERCOUNT_ROI, ZONE_ROI, roi_bytes
        if not self.available:
            return "", None
        try:
            from PIL import Image  # optional dep (vision extra)
        except Exception:
            return "", None
        texts: list[str] = []
        for roi in (PLAYERCOUNT_ROI, KILLFEED_ROI, ZONE_ROI):
            data = roi_bytes(frame, *roi)
            w = int((roi[2] - roi[0]) * frame.width)
            h = int((roi[3] - roi[1]) * frame.height)
            if w <= 0 or h <= 0 or len(data) != w * h:
                continue
            img = Image.frombytes("L", (w, h), data)
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
                tmp_path = Path(tmp.name)
            try:
                img.save(tmp_path)
                out = subprocess.run([self.binary, str(tmp_path), "stdout", "--psm", "6"],
                                     capture_output=True, text=True, timeout=10)
                texts.append(out.stdout or "")
            finally:
                tmp_path.unlink(missing_ok=True)
        text = "\n".join(texts)
        return text, parse_player_count(text)


class PaddleOCRProvider(OCRProvider):  # pragma: no cover - needs heavy optional dep
    """Adapter for paddleocr>=2.7 when installed. Falls back to no-read."""

    def __init__(self, lang: str = "en"):
        self._ocr = None
        try:
            from paddleocr import PaddleOCR  # type: ignore
            self._ocr = PaddleOCR(lang=lang, use_angle_cls=False, show_log=False)
        except Exception:
            self._ocr = None

    def read_hud(self, frame: Frame) -> tuple[str, int | None]:
        if self._ocr is None:
            return "", None
        try:
            import numpy as np
            img = np.frombuffer(frame.gray, dtype=np.uint8).reshape(frame.height, frame.width)
        except Exception:
            return "", None  # numpy ships with the .[ocr]/.[vision] extras
        result = self._ocr.ocr(img, cls=False)
        parts = []
        for page in result or []:
            for item in page or []:
                try:
                    parts.append(item[1][0])
                except Exception:
                    continue
        text = " ".join(parts)
        return text, parse_player_count(text)


def build_ocr_provider(name: str = "auto") -> OCRProvider:
    """Resolve an OCR engine by name; 'auto' = Paddle → Tesseract → Null.

    Returns a provider whose ``name`` attribute says what was actually
    selected (dashboards show this so the user knows if reading is real
    or simulated). Never raises: worst case is NullOCR (reads nothing,
    ROI-diff detection still works).
    """
    wanted = (name or "auto").lower()
    if wanted in ("paddle", "auto"):
        paddle = PaddleOCRProvider()
        if paddle._ocr is not None:
            paddle.name = "paddle"
            return paddle
        if wanted == "paddle":
            paddle.name = "none (paddleocr not installed)"
            return paddle
    if wanted in ("tesseract", "auto"):
        tess = TesseractOCR()
        if tess.available:
            tess.name = "tesseract"
            return tess
        if wanted == "tesseract":
            tess.name = "none (tesseract binary not found)"
            return tess
    null = NullOCR()
    null.name = "none"
    return null


# Provider display name attribute (set by build_ocr_provider; default for direct use)
NullOCR.name = "none"
TesseractOCR.name = "tesseract"
PaddleOCRProvider.name = "paddle"
