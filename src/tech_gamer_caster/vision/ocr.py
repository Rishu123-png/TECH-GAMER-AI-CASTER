"""OCR providers.

Two layers:

* Legacy ``read_hud(frame) -> (text, player_count_or_None)`` — kept for
  compatibility with simple test doubles.
* ``read_hud_words(frame) -> OcrResult`` — the real reading surface: every
  recognised word carries the engine's **own confidence** and bounding
  box. The detector/parser use these to decide whether a player name may
  be announced; OCR confidence is never silently replaced by a constant
  when the engine actually reported one.

The detector only ever attaches a player name / count to an event when
this layer actually read it. ``NullOCR`` (default) reads nothing, which
keeps the whole pipeline safe and honest on machines without OCR.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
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


@dataclass
class OcrWord:
    """One recognised token with the engine's own confidence + box.

    ``confidence`` is 0..1 as reported by the engine (Paddle probability /
    Tesseract TSV conf÷100), or None when the engine/path gives none.
    ``bbox`` is (x0, y0, x1, y1) in full-frame pixels when known.
    ``roi`` names the HUD region the word was read from (tesseract path).
    """
    text: str
    confidence: float | None = None
    bbox: tuple[float, float, float, float] | None = None
    roi: str = ""

    def to_dict(self) -> dict:
        return {"text": self.text,
                "confidence": None if self.confidence is None else round(self.confidence, 3),
                "bbox": [round(v, 1) for v in self.bbox] if self.bbox else None,
                "roi": self.roi}


@dataclass
class OcrResult:
    text: str = ""
    player_count: int | None = None
    words: list | None = None          # list[OcrWord]; None = engine gave no word layer
    latency_ms: float | None = None


class OCRProvider:
    name = "none"

    def read_hud(self, frame: Frame) -> tuple[str, int | None]:
        return "", None

    def read_hud_words(self, frame: Frame) -> OcrResult:
        """Words+bboxes+confidences when the engine supports them.

        Default implementation wraps the legacy text API (words=None),
        which the detector treats as "confidence unknown" (parser prior).
        """
        t0 = time.time()
        text, count = self.read_hud(frame)
        return OcrResult(text=text, player_count=count, words=None,
                         latency_ms=round((time.time() - t0) * 1000, 1))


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
        result = self.read_hud_words(frame)
        return result.text, result.player_count

    def read_hud_words(self, frame: "Frame") -> OcrResult:
        """Per-ROI tesseract with TSV output (word boxes + confidences).

        Falls back to plain text (words=None) if TSV parsing yields
        nothing — some tesseract builds differ in TSV availability.
        """
        from .detector import KILLFEED_ROI, PLAYERCOUNT_ROI, ZONE_ROI, roi_bytes
        t0 = time.time()
        if not self.available:
            return OcrResult("", None, None, 0.0)
        try:
            from PIL import Image  # optional dep (vision extra)
        except Exception:
            return OcrResult("", None, None, round((time.time() - t0) * 1000, 1))
        texts: list[str] = []
        words: list[OcrWord] = []
        for roi_name, roi in (("player_count", PLAYERCOUNT_ROI),
                              ("killfeed", KILLFEED_ROI), ("zone", ZONE_ROI)):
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
                out = subprocess.run([self.binary, str(tmp_path), "stdout",
                                      "--psm", "6", "tsv"],
                                     capture_output=True, text=True, timeout=10)
                roi_words = _parse_tsv_words(out.stdout or "", roi_name,
                                             roi[0] * frame.width, roi[1] * frame.height)
                if roi_words:
                    words.extend(roi_words)
                    texts.append("\n".join(w.text for w in roi_words))
                else:  # TSV unavailable/empty: plain-text fallback for this ROI
                    out = subprocess.run([self.binary, str(tmp_path), "stdout", "--psm", "6"],
                                         capture_output=True, text=True, timeout=10)
                    texts.append(out.stdout or "")
            finally:
                tmp_path.unlink(missing_ok=True)
        text = "\n".join(texts)
        return OcrResult(text=text, player_count=parse_player_count(text),
                         words=words if words else None,
                         latency_ms=round((time.time() - t0) * 1000, 1))


def _parse_tsv_words(tsv: str, roi_name: str, x_offset: float, y_offset: float) -> list[OcrWord]:
    """Tesseract TSV rows (level 5 = word) → OcrWord with frame-space boxes."""
    words: list[OcrWord] = []
    lines = (tsv or "").splitlines()
    if not lines:
        return words
    header = lines[0].split("\t")
    try:
        i_text = header.index("text")
        i_conf = header.index("conf")
        i_left, i_top = header.index("left"), header.index("top")
        i_w, i_h = header.index("width"), header.index("height")
        i_level = header.index("level")
    except ValueError:
        return words
    for line in lines[1:]:
        cols = line.split("\t")
        if len(cols) <= max(i_text, i_conf, i_left, i_top, i_w, i_h):
            continue
        if cols[i_level].strip() != "5":
            continue
        text = cols[i_text].strip()
        if not text:
            continue
        try:
            conf = float(cols[i_conf]) / 100.0
            left, top = float(cols[i_left]), float(cols[i_top])
            wdt, hgt = float(cols[i_w]), float(cols[i_h])
        except (ValueError, TypeError):
            continue
        words.append(OcrWord(
            text=text,
            confidence=round(max(0.0, min(1.0, conf)), 3),
            bbox=(left + x_offset, top + y_offset, left + wdt + x_offset, top + hgt + y_offset),
            roi=roi_name))
    return words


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
        result = self.read_hud_words(frame)
        return result.text, result.player_count

    def read_hud_words(self, frame: Frame) -> OcrResult:
        """Whole-frame PaddleOCR keeping (probability, box) per word.

        Previously ``item[1][1]`` (probability) and ``item[0]`` (box) were
        discarded and only the text kept — that is exactly the confidence
        loss the OBS-first audit flagged. Both are preserved now.
        """
        t0 = time.time()
        if self._ocr is None:
            return OcrResult("", None, None, 0.0)
        try:
            import numpy as np
            img = np.frombuffer(frame.gray, dtype=np.uint8).reshape(frame.height, frame.width)
        except Exception:
            return OcrResult("", None, None, round((time.time() - t0) * 1000, 1))
        try:
            result = self._ocr.ocr(img, cls=False)
        except Exception:
            return OcrResult("", None, None, round((time.time() - t0) * 1000, 1))
        words: list[OcrWord] = []
        for page in result or []:
            for item in page or []:
                try:
                    box, (text, prob) = item[0], item[1]
                    xs = [float(p[0]) for p in box]
                    ys = [float(p[1]) for p in box]
                    words.append(OcrWord(
                        text=str(text),
                        confidence=round(max(0.0, min(1.0, float(prob))), 3),
                        bbox=(min(xs), min(ys), max(xs), max(ys))))
                except Exception:
                    continue
        text = " ".join(w.text for w in words)
        return OcrResult(text=text, player_count=parse_player_count(text),
                         words=words if words else None,
                         latency_ms=round((time.time() - t0) * 1000, 1))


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
