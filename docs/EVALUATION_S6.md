# S6 — Recorded-Match Evaluation Runbook

Framework: `src/tech_gamer_caster/evaluation.py` ·
CLI: `tgac eval --manifest <file.json> [--json-out report.json]` (exit 0 = pass, 1 = gates failed, 2 = bad manifest)
Sample fixture: `tests/fixtures/sample_manifest.json`

## What the numbers mean (honesty rules)

- **Scripted manifest** (synthetic words/fills): measures pipeline
  behaviour deterministically. Numbers are labelled `kind: "scripted"`
  in every report. They are **not** real-match accuracy.
- **Real recording**: same manifest shape, but `words` come from running
  the real OCR stack on the recording and `ground_truth` is hand-labelled
  from watching it. Only then do precision/recall describe the product.
- Gates default: precision ≥ 0.90, recall ≥ 0.80, **zero** false-name
  violations (any detected name absent from ground truth).
- Scoring counts announcement-grade detections only (GT types or named
  events). Unnamed uncertain/heuristic detections are reported as
  `excluded_unnamed_detections`, not hidden.

## Producing a real-match manifest (user's Windows PC)

1. Record one full spectator match (OBS recording of the cast source).
   Keep resolution/HUD identical to the planned stream setup.
2. Extract frames at the sampling interval the app will use
   (≈2 fps) with ffmpeg:
   `ffmpeg -i match.mkv -vf fps=2 frames/f%05d.png`
3. Run the app's OCR over those frames (Calibration/Vision Readout
   path) and dump per-frame words+confidences — or, simpler, feed the
   same frames through `tgac replay` first and sanity-check the
   timeline against what you see.
4. Hand-label `ground_truth`: for every knock/elimination you can see,
   record frame index, type, killer, victim. Also label BOOYAH/match
   end. **Do not label anything you cannot actually read on screen.**
5. Run `tgac eval --manifest real_match.json --json-out report.json`.
6. Investigate every FP/miss/violation before trusting the totals:
   - FP with names → OCR misread; check ROI/confidence gates.
   - Miss at mid confidence → single-sighting rule (by design); check
     whether the feed entry persisted on screen long enough.
   - Latency p95 → sampling interval + OCR time on the RTX 3050.

## Current status

- Scripted fixture: PASS (tp=3 fp=0 fn=0, 0 false names) — pipeline only.
- Real-footage evaluation: **pending** — needs the recorded match +
  labels described above (also unblocks S3 ROI calibration values and
  S5 minimap work). No real-match accuracy is claimed until then.
