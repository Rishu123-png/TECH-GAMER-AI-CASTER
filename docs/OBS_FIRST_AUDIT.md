# OBS-First Audit & Architecture — TECH GAMER AI CASTER

Date: 2026-12-24 · Baseline commit: `525007d` (branch
`arena/0aebae33-tech-gamer-ai-caster`) · Tests at baseline: **88 OK**

This document is the audit requested before the OBS-first evolution: what
the current PR actually does today, where it falls short of the blueprint,
and the architecture chosen to fix it **without replacing the existing
architecture** (one `CasterEngine`, replaceable `FrameSource`/OCR/TTS/LLM
providers, stdlib-only core).

---

## 1. What was already working (verified at `525007d`)

| Area | State |
|---|---|
| Engine pipeline | `CasterEngine`: capture → detector → validator → memory → orchestrator → mixer → DB. Desktop/web/CLI all drive the same engine. |
| Event safety | Names only from OCR text; unverified events suppressed (0.70 / 0.80 elimination thresholds); silence/cooldown/repetition/backlog guards in the orchestrator; sequential audio (no overlap by default); emergency stop works. |
| Kill-feed parsing | `vision/killfeed.py` parses killer/victim/knock/elimination with gamer-tag validation + stoplist; garbage OCR yields no name. |
| OCR engines | `build_ocr_provider(auto)`: PaddleOCR → Tesseract → Null. ROI-diff fallback works with no OCR. |
| Capture sources | Replay (OpenCV), Direct Screen (MSS/window-title), Synthetic rehearsal — all behind `FrameSource`, pumped by `CaptureWorker` with preview + stats. |
| OBS client | WebSocket v5 auth + status (scene/streaming/recording) + audio-input listing. **Control only — no video frames.** |
| Match memory | Per-session isolation, dedupe windows, player-count history, phase tracking. Events persisted to SQLite (evidence/confidence/name stored; **metadata was not**). |
| Settings/TTS/LLM | Any-provider key paste + recognition, ElevenLabs + Piper voices, template brain fallback. |
| Tests | 88 unit tests green (core, calibration/packaging, voice/capture/OBS-audio, AI providers, real-reading OCR). |

## 2. Gaps found by this audit

1. **OBS is not a gameplay input.** `OBSClient` never requests video.
   The desktop Input page's "obs" mode literally told the user to capture
   the OBS preview window with Direct Capture — i.e. desktop capture
   labelled as OBS. That violates the honesty rule and the OBS-first
   requirement. There was no scene/source selection, no source-existence
   check, no OBS frame status (fps/resolution/last-frame), no reconnect.
2. **OCR confidence is discarded.** `PaddleOCRProvider` kept only
   `item[1][0]` (text) and threw away `item[1][1]` (probability) and the
   bounding boxes. `TesseractOCR` used plain-text mode (no per-word
   confidence). The kill-feed parser then assigned **fixed** confidences
   (0.9 / 0.82) regardless of what the OCR engine actually believed.
3. **No multi-frame name verification.** A name read once, however shaky,
   produced a named event immediately. The same feed line persisting for
   several seconds could re-fire detections frame after frame (only the
   memory/orchestrator layers suppressed repeats).
4. **No match-start / match-end vision cues.** Only Booyah was detected
   from screen text. Match start/end existed only as manual events.
5. **Timeline is thin.** `MatchMemory.events` holds the objects, but
   there is no structured timeline view (evidence + OCR confidence +
   event confidence + names) shared as one surface, and the DB did not
   persist event `metadata`, so OCR evidence was lost after the session.
6. **Latency is partially measured.** The engine recorded whole-pipeline
   latency, but OCR time, OBS acquisition time, LLM generate time and
   TTS speak time were not surfaced per stage.
7. **Defaults point the wrong way.** `input_mode` defaulted to `replay`;
   OBS scene/source were not configurable anywhere.

## 3. OBS video input: options compared

### Option A — `GetSourceScreenshot` (obs-websocket v5) ✅ CHOSEN

Request a still image of one exact OBS source on demand
(`sourceName`, format png/jpg, optional width/quality). The response is a
base64 data URI.

- **Exact source selection** — screenshots that source directly, even if
  it is not on the program scene; no dependence on what is composited.
- **Zero interference** — read-only request; streaming/recording paths in
  OBS are untouched. No extra OBS surface is started.
- **Sampling-native** — our pipeline processes HUD samples (~0.5s), not
  60fps video. Polling matches the workload; screenshot size can be
  capped by width to cut encode/bandwidth cost.
- **No extra configuration** — works with the Game Capture source the
  streamer already has.
- Cons: not a continuous video stream, so the preview is sampled frames
  (seconds-scale stutter); each poll pays an encode cost (PNG 1080p is
  the expensive case; JPEG + width cap keeps it cheap); effective rate
  is a few fps, which is sufficient for HUD OCR but not for motion
  analysis.

### Option B — OBS Virtual Camera (DirectShow) ❌ deferred

Continuous frames from OBS's virtual camera device via OpenCV.

- Pros: smooth 30/60fps video.
- Cons: outputs the **program scene composite**, not a chosen source —
  wrong granularity for HUD reading; device-index hunting and DSHOW
  latency spikes are common; starting/stopping the virtual camera is a
  visible side-effect on the user's OBS setup; another consumer of the
  device can conflict; heavier CPU path for zero benefit at 0.5s HUD
  sampling.

### Decision

Implement **Option A** behind the existing `FrameSource` interface as
`OBSFrameSource` (name `"obs"` — never labelled screen/direct). Keep
Direct Capture (`screen`) and Replay as separate fallback modes. The
virtual-camera path can be added later behind the same interface if a
continuous preview is ever required; it is explicitly out of scope here.

Safety properties of the chosen design:

- The source verifies the selected source exists (scene items + input
  list) before the first frame; a missing source fails with a clear
  `CaptureError`, never with invented frames.
- Screenshot failures trigger bounded reconnect attempts with exponential
  backoff (configurable); a dead OBS becomes a visible error state on the
  worker, not a silent stall and not a crash of the commentary engine.
- Requests are serialised with a lock (the sync websocket cannot
  interleave request/response pairs between the worker thread and status
  refreshes).
- Nothing in this path starts/stops OBS streaming, recording, scenes or
  the virtual camera. `GetSourceScreenshot` is read-only.

## 4. OCR confidence architecture

- Providers now return `OcrResult{text, player_count, words, latency_ms}`
  where each `OcrWord` carries its text, the engine's own confidence
  (0..1, or `None` when the engine gives none) and its bounding box.
  - PaddleOCR: probability + box from the raw result tuples (previously
    discarded).
  - Tesseract: TSV output gives per-word confidences and boxes per ROI;
    boxes are translated back into full-frame coordinates.
- The kill-feed parser attaches the **name tokens' OCR confidences** to
  each `FeedEntry` (`ocr_confidence`, `confidence_source="ocr"`). Event
  confidence is then derived from OCR confidence
  (`0.20 + 0.75 × ocr_conf`, capped) instead of a fixed constant. When an
  engine provides no confidence (legacy text path), the old parser prior
  is kept and explicitly labelled `confidence_source="parser_prior"`.
- **Name acceptance gate** in the detector:
  - OCR confidence below `ocr_name_min_confidence` (0.50) → the name is
    rejected, recorded in diagnostics (`rejected_names`), and never
    attached to an event.
  - OCR confidence at/above `name_single_frame_confidence` (0.90) →
    accepted from a single frame.
  - In between → the name must be read in `name_confirmations` (2)
    frames within `name_confirm_window_sec` (4s) before it can fire.
    Pending sightings are visible in the Vision Readout.
- A confirmed feed entry **fires once**: repeat suppression
  (`feed_repeat_suppress_sec`, 12s) stops the persisting feed line from
  re-firing every sampled frame.
- Raw evidence stays available: last OCR text + timestamp, a short ring
  of recent reads, per-word confidences in the readout, and OCR
  confidence/timestamps persisted with each event (DB `metadata` JSON).
- OCR confidence remains **distinct** from event confidence: the event
  also carries vision agreement (kill-feed ROI changed) in its evidence
  and metadata, so a reviewer can see both numbers.

## 5. Real match understanding

- `MatchMemory.timeline()` exposes one structured timeline —
  `{timestamp, type, evidence, confidence, ocr_confidence, player_name,
  killer, player_count, source}` — shared by both casters (the
  orchestrator already feeds both speakers from the same memory) and
  surfaced in the dashboard snapshot. The DB now persists the same
  metadata per event.
- Detector honesty upgrades:
  - ROI diff alone still proves only "the kill-feed area changed"
    (generic event, no name) — never upgraded to kill/knock/Booyah.
  - Booyah requires the actual word read by OCR (with its confidence
    gate when known) and fires **once** per match; it also implies
    `MATCH_END`.
  - First player-count read (≥40 alive after none) emits a labelled
    `MATCH_START` heuristic ("first HUD count read") — an inference from
    evidence, recorded as such, not a claim of a start-screen read.
  - Zone timer comes from OCR text with its word confidence recorded.
- No new vision models are introduced: at 0.5s HUD sampling, OCR +
  ROI-diff covers the prioritised events; heavier models would need
  measured accuracy/latency on real footage first (see §7).

## 6. Latency instrumentation

Per-stage numbers now surface in the snapshot `performance` block and
the Vision Readout / OBS status:

- OBS acquisition: avg screenshot+decode ms per frame (source stats).
- OCR: detector-measured ms per read (+ rolling average).
- Detection+handling: engine pipeline ms (existing) split into
  detector vs event-handling time.
- LLM: `generate_ms` recorded per orchestrator decision.
- TTS: speak() ms measured in the audio queue ( rolling average).
- Event→audio total cannot be measured exactly until audio actually
  plays on the target machine; the snapshot reports the measurable
  stages and their sum is documented as an approximation, never faked.

Sampling stays configurable: per-source `sample_interval_sec`, plus
detector-side `ocr_every_n_frames` so ROI-diff can run every sampled
frame while the (slower) OCR runs less often.

## 7. What this does NOT claim

Code + unit tests in a Linux sandbox cannot verify: OBS on Windows
actually returning screenshots of a Game Capture source, PaddleOCR
accuracy on the real Free Fire HUD, event precision/recall on recorded
matches, or voice quality. Those need the user's Windows PC — the exact
procedure is in `docs/OBS_INTEGRATION_TEST.md`. Until that runbook is
executed, OBS ingestion and real-gameplay understanding remain
**implemented but unverified**, and the UI labels every mode honestly
(`obs` screenshot source vs `screen` direct capture vs `replay` vs
`synthetic` simulation).

## 8. Delivery plan (small commits on the existing branch)

1. This audit.
2. OBS client extensions (scenes/inputs/items/screenshot, locked
   requests, `requestStatus` handling) + `OBSFrameSource` with reconnect
   and rich status. Tests with a protocol-fake websocket.
3. OCR confidence propagation (words/boxes/confidence) + parser/detector
   name gates + multi-frame confirmation + rejection diagnostics. Tests.
4. Timeline + DB metadata persistence + latency instrumentation +
   sampling settings. Tests.
5. OBS-first wiring: config defaults (`input_mode="obs"`, scene/source),
   engine OBS-input methods, web/desktop/CLI surfaces. Tests.
6. Recorded-replay evaluation harness test (scripted recording), real-OBS
   integration runbook, roadmap/README updates.
