# Real OBS Integration Test — Windows PC Procedure

**Status: NOT YET RUN.** Unit tests use protocol fakes; they prove the
code paths, not live OBS behaviour on your PC. This runbook is the
evidence procedure that closes that gap. Do not mark OBS ingestion or
real Free Fire understanding "verified" until every step below has been
executed and the outputs recorded.

Target machine: HP Victus 15-fb3364AX, Windows 11, RTX 3050 4GB.

---

## 0. Install (once)

```powershell
cd C:\path\to\TECH-GAMER-AI-CASTER
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[desktop,vision,ocr,obs,audio]"
```

First `[ocr]` install downloads PaddleOCR models on first use (~100MB).

## 1. OBS side (once)

1. OBS Studio → your normal profile/scene with a **Game Capture** source
   for Free Fire (the exact source name matters — note it, e.g.
   `Game Capture`).
2. Tools → WebSocket Server Settings → **Enable WebSocket server**
   (default port 4455). If you set a password, set env var
   `OBS_PASSWORD` (never in config files):
   ```powershell
   $env:OBS_PASSWORD = "..."
   ```
3. Start a **private test recording** (not streaming) so we can prove
   the app never interferes: Record button, note the recording running.

## 2. Discover real scenes/sources

```powershell
python -m tech_gamer_caster obs-list
```

Expected: `OBS connected`, current program scene, scene list, input list
with your exact Game Capture source name + kind, and scene items. Copy
the EXACT source name — case and spaces matter.

Failure modes to note (record message + fix):
- `websockets not installed` → re-run pip install of `.[obs]`.
- `OBS not connected` → enable websocket server / check port / password.

## 3. Screenshot smoke test (no commentary yet)

```powershell
python -m tech_gamer_caster capture --source obs --obs-scene "<your scene>" --obs-source "<exact source>" --seconds 20
```

Expected:
- `OBS INPUT verified — scene=... source=...` printed first.
- Capture stats at end: frames_seen > 0, processed counts rising.
- Dashboard (web or desktop) Vision Readout / OBS live stats show:
  resolution = your source resolution, `avg_acquire_ms` reasonable
  (tens of ms), last-frame timestamp updating.
- If OCR (Paddle) is installed: `[READ]` lines appear only when real
  feed text is confidently read. Wrong-source or missing-source must
  fail with the clear `not verified` error, **not** with fake frames.

## 4. OBS non-interference proof

While capture runs:
1. OBS recording keeps recording (watch the timer).
2. Toggle the source visibility / switch program scene briefly —
   screenshot input may pause/stutter, but recording/streaming must not
   stop or restart. The app must show reconnect/error state, not crash.
3. Stop OBS entirely for 10s → app shows OBS error/reconnect backoff,
   commentary goes quiet (no invented events). Restart OBS → capture
   resumes via reconnect (desktop/web status shows reconnects ≥ 1).

## 5. Real-gameplay reading test (recorded match first, live second)

Preferred order: rehearsal on a recorded match, then live.

1. Record one full Free Fire match in OBS (this recording is your
   evaluation dataset — keep it).
2. Run: `capture --source obs ...` is for live OBS; for the recording
   file use Replay mode (`--source replay --file match.mp4`) OR play the
   recording inside OBS on the selected source and use OBS capture.
3. Watch the Vision Readout: kill-feed entries with **correct** killer
   → victim names, player count decreasing, zone timer. Note every
   wrong/garbled name (they must appear in `rejected_names` or pending
   — never in commentary).
4. HUD calibration: if the kill-feed ROI misses your layout, tune in
   Input page → HUD ROI Calibration, then `calibrate --file match.mp4`.
5. Listen to the private recording: both voices clear, no overlap,
   commentary latency acceptable (<~3s perceived), no invented names,
   silence during uncertain moments.

## 6. Record the evidence

Fill this table in the PR/issue (paste, don't paraphrase):

| Check | Result | Evidence |
|---|---|---|
| `obs-list` shows exact source | ☐ | output paste / screenshot |
| Screenshot frames flowing (fps/res/acquire ms) | ☐ | dashboard screenshot |
| Missing source → clear error, no frames | ☐ | log line |
| OBS kill 10s → quiet + error, restart → reconnect | ☐ | log lines |
| Recording/streaming uninterrupted throughout | ☐ | OBS indicators |
| Real names read correctly on recorded match | ☐ | Vision Readout screenshot |
| Low-confidence garbage rejected (no announcement) | ☐ | rejected_names in readout |
| Commentary has no invented name/kill | ☐ | playback review notes |
| Event→voice latency acceptable | ☐ | recorded delay estimate |
| avg acquire / OCR ms on RTX 3050 | ☐ | performance block values |

## 7. Performance budget (RTX 3050 4GB)

The snapshot `performance` block reports per-stage averages. Healthy
ranges on the target machine (guidance, not guarantees):
- OBS acquire+decode: < 150ms/frame at 1080p png (lower with jpg/width cap)
- OCR (Paddle, killfeed ROI): < 800ms on first runs; ~100-300ms steady
- detect+handle: < 50ms at 0.5s sampling
- LLM generate (cloud): network-dominated, 0.5-3s typical
- Total event→first-audio: ideally < 3s perceived

If OCR is too slow, raise `ocr_every_n_frames` or cap screenshot width
(`--obs-width 1280`) before touching thresholds.
