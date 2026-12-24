"""Recorded-match evaluation framework (S6).

Purpose: reproducible accuracy measurement **without fabricating
results**. Two input kinds:

1. **Scripted manifests** (JSON) — frame fill values + OCR words per
   frame + labelled ground truth. Deterministic, runs anywhere. This
   is what the sandbox tests use.
2. **Real recorded matches** (user's Windows PC) — the same manifest
   shape, but words/labels come from actually running OCR on the
   recording and hand-labelling events. Until that footage exists,
   real-match precision/recall stay **unmeasured** — this module
   reports scripted-manifest numbers as exactly that.

Metrics: per-type and overall precision/recall/F1, false positives,
misses, false-name violations (any announced name absent from ground
truth — must be zero), and detection latency (ground-truth timestamp
→ detector timestamp) median/p95.

Manifest shape::

    {
      "name": "scripted-match-1",
      "frame": {"w": 480, "h": 270},
      "frames": [
        {"dt": 0.5, "fill": 40, "count": 48,
         "words": [{"t": "Aria", "c": 0.92, "b": [305, 12, 340, 24]}]}
      ],
      "ground_truth": [
        {"frame": 2, "type": "KNOCK_DOWN", "player": "Brio", "killer": "Aria"}
      ],
      "tolerance_sec": 3.0
    }

``type`` uses detector EventType member names. ``player``/``killer``
optional (None = any). Frame timestamps are cumulative ``dt`` sums.
"""
from __future__ import annotations

import statistics

from .logging_setup import get_logger
from .models import VisionSettings
from .vision.detector import EventDetector, Frame
from .vision.ocr import OcrResult, OcrWord

log = get_logger(__name__)


class _ScriptedOcr:
    """OCR stub feeding manifest words frame-by-frame via a cursor the
    runner advances. Implements the read_hud_words surface the detector
    probes (duck-typed like other stubs)."""

    name = "scripted-eval"

    def __init__(self, frames: list[dict]):
        self._frames = frames
        self.index = 0

    def read_hud_words(self, frame):
        spec = self._frames[min(self.index, len(self._frames) - 1)] if self._frames else {}
        words = []
        for w in spec.get("words", []):
            b = w.get("b") or [0, 0, 10, 10]
            words.append(OcrWord(str(w["t"]), float(w.get("c", 0.9)),
                                 (int(b[0]), int(b[1]), int(b[2]), int(b[3]))))
        return OcrResult(text=" ".join(wd.text for wd in words),
                         player_count=spec.get("count"), words=words)


def _event_names(det) -> tuple[str | None, str | None]:
    player = getattr(det, "player_name", None)
    killer = (getattr(det, "metadata", None) or {}).get("killer")
    return player, killer


def evaluate_manifest(manifest: dict, vision_settings: VisionSettings | None = None,
                      tolerance_sec: float | None = None) -> dict:
    """Run the detector over a scripted manifest and score it.

    Returns a JSON-serialisable report. ``kind`` is always
    ``"scripted"`` — callers must not present these numbers as
    real-footage accuracy.
    """
    name = str(manifest.get("name") or "unnamed-manifest")
    frames_spec = manifest.get("frames") or []
    fw = int((manifest.get("frame") or {}).get("w", 480))
    fh = int((manifest.get("frame") or {}).get("h", 270))
    tol = float(tolerance_sec if tolerance_sec is not None
                else manifest.get("tolerance_sec", 3.0))
    ocr = _ScriptedOcr(frames_spec)
    detector = EventDetector(vision_settings or VisionSettings(), ocr=ocr)

    # Ground-truth timestamps (cumulative dt at the labelled frame).
    frame_ts: list[float] = []
    t = 0.0
    for spec in frames_spec:
        frame_ts.append(t)
        t += float(spec.get("dt", 0.5))
    gt = []
    for g in manifest.get("ground_truth") or []:
        idx = int(g.get("frame", 0))
        gt.append({
            "frame": idx, "ts": frame_ts[idx] if 0 <= idx < len(frame_ts) else t,
            "type": str(g.get("type", "")).upper(),
            "player": g.get("player"), "killer": g.get("killer"),
        })
    gt_names = {n for g in gt for n in (g["player"], g["killer"]) if n}

    detected: list[dict] = []
    for i, spec in enumerate(frames_spec):
        ocr.index = i
        frame = Frame.solid(fw, fh, int(spec.get("fill", 40)), timestamp=frame_ts[i])
        for ev in detector.detect(frame):
            player, killer = _event_names(ev)
            detected.append({
                "frame": i, "ts": float(getattr(ev, "timestamp", frame_ts[i])),
                "type": ev.type.name, "player": player, "killer": killer,
                "confidence": float(getattr(ev, "confidence", 0.0)),
            })

    # Score only announcement-grade detections: types present in ground
    # truth, or named events. Unnamed uncertain/heuristic detections
    # (match-start inference, generic ROI-diff) never reach commentary
    # by default, so counting them as false positives would misstate
    # precision. They are reported separately for transparency.
    score_types = {g["type"] for g in gt}
    scored = [d for d in detected
              if d["type"] in score_types or d["player"] or d["killer"]]
    excluded_unnamed = len(detected) - len(scored)
    detected = scored

    # Greedy nearest matching within tolerance.
    used = [False] * len(gt)
    matches: list[dict] = []
    false_positives: list[dict] = []
    latencies: list[float] = []
    for det in detected:
        best_j, best_dt = None, None
        for j, g in enumerate(gt):
            if used[j] or g["type"] != det["type"]:
                continue
            if g["player"] is not None and g["player"] != det["player"]:
                continue
            if g["killer"] is not None and g["killer"] != det["killer"]:
                continue
            dt = abs(det["ts"] - g["ts"])
            if dt <= tol and (best_dt is None or dt < best_dt):
                best_j, best_dt = j, dt
        if best_j is None:
            false_positives.append(det)
        else:
            used[best_j] = True
            matches.append({"gt": gt[best_j], "detected": det})
            latencies.append(det["ts"] - gt[best_j]["ts"])
    misses = [g for j, g in enumerate(gt) if not used[j]]

    def _prf(tp: int, fp: int, fn: int) -> dict:
        precision = tp / (tp + fp) if (tp + fp) else 1.0
        recall = tp / (tp + fn) if (tp + fn) else 1.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
        return {"tp": tp, "fp": fp, "fn": fn,
                "precision": round(precision, 4), "recall": round(recall, 4),
                "f1": round(f1, 4)}

    per_type: dict[str, dict] = {}
    for g in gt:
        per_type.setdefault(g["type"], {"gt": 0, "det": 0, "tp": 0})
        per_type[g["type"]]["gt"] += 1
    for det in detected:
        per_type.setdefault(det["type"], {"gt": 0, "det": 0, "tp": 0})
        per_type[det["type"]]["det"] += 1
    for m in matches:
        per_type[m["gt"]["type"]]["tp"] += 1
    per_type_report = {
        typ: _prf(c["tp"], c["det"] - c["tp"], c["gt"] - c["tp"])
        for typ, c in sorted(per_type.items())
    }

    total = _prf(len(matches), len(false_positives), len(misses))
    false_name_violations = [
        d for d in detected
        if any(n and gt_names and n not in gt_names for n in (d["player"], d["killer"]))
    ]
    latency = {
        "matched": len(latencies),
        "median_sec": round(statistics.median(latencies), 3) if latencies else None,
        "p95_sec": (round(sorted(latencies)[max(0, int(0.95 * len(latencies)) - 1)], 3)
                    if latencies else None),
    }
    passed = (total["precision"] >= 0.9 and total["recall"] >= 0.8
              and not false_name_violations)
    return {
        "name": name, "kind": "scripted",
        "note": ("scripted-manifest evaluation — NOT real-footage accuracy; "
                 "real-match numbers require labelled recordings (S6 runbook)"),
        "frames": len(frames_spec), "tolerance_sec": tol,
        "detected_total_raw": len(scored) + excluded_unnamed,
        "excluded_unnamed_detections": excluded_unnamed,
        "overall": total, "per_type": per_type_report,
        "false_positives": false_positives, "misses": misses,
        "false_name_violations": false_name_violations,
        "latency": latency, "passed": passed,
    }


def format_report(report: dict) -> str:
    o = report["overall"]
    lines = [
        f"Evaluation: {report['name']} ({report['kind']}, {report['frames']} frames)",
        f"  precision={o['precision']:.3f} recall={o['recall']:.3f} f1={o['f1']:.3f} "
        f"(tp={o['tp']} fp={o['fp']} fn={o['fn']})",
        f"  false-name violations: {len(report['false_name_violations'])}",
        f"  latency: {report['latency']}",
        f"  verdict: {'PASS' if report['passed'] else 'FAIL'}  ({report['note']})",
    ]
    for typ, m in report["per_type"].items():
        lines.append(f"    {typ}: P={m['precision']:.2f} R={m['recall']:.2f} "
                     f"(tp={m['tp']} fp={m['fp']} fn={m['fn']})")
    return "\n".join(lines)
