# Windows Validation & Release Readiness Checklist

Date: 2026-12-24 · Baseline: `d9636a2` (226 tests at Kokoro milestone →
241 tests after Broadcast Engine) · Branch: `arena/0aebae33-tech-gamer-ai-caster`

**Rules for this validation round:** no redesign, no behaviour changes to
Kokoro/Broadcast unless a *verified defect* is found and approved, `main`
untouched, no fake results/samples, secrets stay in env/secure store only.

## Legend — who/what does each step

| Tag | Meaning |
|---|---|
| `[AUTO-REPO]` | Already automated in CI/sandbox with mocked deps. Evidence exists; re-runnable anytime. **Does not prove Windows behaviour.** |
| `[AUTO-WIN]` | A script/command runs itself on your Windows PC; you run it once and save the output. |
| `[MANUAL]` | You interact with the app/OBS/phone. |
| `[JUDGE]` | Human judgement (listening/looking). **No automated pass counts without this where marked.** |

Evidence convention: save outputs/screenshots/logs into a local folder
`validation_evidence\` on your PC (do **not** commit it; it's gitignored
by convention — keys must never appear in any evidence file).

## Current verified baseline (honest split)

| Claim | Where verified | Status |
|---|---|---|
| 241 unit/integration tests (providers, queue, broadcast, name-safety…) | Sandbox (mocked transports/pipelines) `[AUTO-REPO]` | ✅ Passing — proves logic, not Windows audio/OBS/GPU |
| Packaging inputs valid (spec datas, compile) | Sandbox preflight `[AUTO-REPO]` | ✅ Inputs only — exe never built |
| Scripted-match eval P=1.000/R=1.000 | Sandbox scripted manifest `[AUTO-REPO]` | ✅ Pipeline behaviour — **not** real-footage accuracy |
| Kokoro generation / quality | — | ⏳ Pending Phase 2 (needs your PC + listening) |
| Broadcast beats on real quiet gameplay | — | ⏳ Pending Phase 3 Windows scenarios |
| OBS live ingestion + audio routing | — | ⏳ Pending Phase 4 |
| Desktop GUI on Windows | — | ⏳ Pending Phase 5 |

---

## Phase 1 — Environment readiness

**Goal:** core app env + isolated Kokoro-capable env coexist; Python 3.14
installation untouched; model integrity proven.

### ⚠️ Read first: the two-venv trap (verified in repo scripts)

- `scripts\setup_windows.bat` → `setup_windows.ps1` prefers **`py -3.11`**
  and creates `.venv`.
- `scripts\install_kokoro.bat` prefers **`py -3.12`** but **reuses `.venv`
  if it already exists**, whatever Python it is.
- Kokoro needs **3.10–3.12** (`kokoro`/`misaki` metadata `<3.13`).
  - `.venv` on 3.11/3.12 → Kokoro installs into the app venv. ✅ single-env works.
  - `.venv` on **3.14** → pip refuses Kokoro (requires-python). The 3.14
    interpreter itself is **not modified** by the failed install.
- **Recommended target:** one `.venv` running **Python 3.12** for app +
  Kokoro together. Your separate Python 3.14 stays exactly as-is.
- Known issue (fix awaiting your approval, not yet changed): the Kokoro
  installer doesn't check an existing `.venv`'s version before reuse.

### Steps

| # | Step | Type | Command / action | Pass criteria |
|---|---|---|---|---|
| 1.1 | Inventory interpreters | `[AUTO-WIN]` | `py -0` then `py -3.12 --version`, `py -3.14 --version`, `.venv\Scripts\python.exe --version` (if exists) | Output saved; you know which versions exist |
| 1.2 | Core setup | `[MANUAL]` | `scripts\setup_windows.bat` | Finishes; doctor table printed |
| 1.3 | Doctor evidence | `[AUTO-WIN]` | `.venv\Scripts\python.exe -m tech_gamer_caster doctor > validation_evidence\doctor.txt` | Extras you need show OK (desktop/vision/obs/audio at least) |
| 1.4 | espeak-ng present | `[AUTO-WIN]` | `espeak-ng --version` (or check `C:\Program Files\eSpeak NG\espeak-ng.exe`) | Version prints; if missing install the `.msi` from espeak-ng releases, re-check |
| 1.5 | Kokoro install + model | `[MANUAL]` | `scripts\install_kokoro.bat` | Ends with integrity OK (see 1.6); `.venv` python is 3.10–3.12 |
| 1.6 | Model checksum | `[AUTO-WIN]` | `.venv\Scripts\python.exe scripts\download_kokoro.py --skip-download` | Line: `weights sha256 MATCHES published v1.0 hash` + default voice packs present. Mismatch ⇒ re-download, never hand-edit files |
| 1.7 | 3.14 untouched | `[AUTO-WIN]` | `py -3.14 -m pip list \| findstr /I kokoro` and confirm your 3.14 app usage still launches as before | No kokoro in 3.14 env (expected); 3.14 python still runs (`py -3.14 --version`) |

---

## Phase 2 — Real voice validation (Kokoro)

| # | Step | Type | Command / action | Pass criteria |
|---|---|---|---|---|
| 2.1 | Generate samples | `[AUTO-WIN]` | `.venv\Scripts\python.exe scripts\kokoro_demo.py --model-path models/kokoro` | Exit 0; 5 WAVs in `data\kokoro_demo\` |
| 2.2 | Metrics review | `[AUTO-WIN]` | Open `data\kokoro_demo\kokoro_demo_report.json` | Per sample: init_ms, first_audio_ms, generation_ms, duration_sec, real_time_factor, device, rss_mb, gpu_mem_mb recorded. Note device actually used (cpu/cuda) — GPU is **proven by this file**, not assumed |
| 2.3 | Listen: Caster A vs B | `[JUDGE]` | Play `caster_a.wav`, `caster_b.wav` | Two clearly different voices; A/B identities not swapped |
| 2.4 | Listen: English | `[JUDGE]` | Play `english.wav` | Natural enough for broadcast use (your call) |
| 2.5 | Listen: Hindi (Devanagari) | `[JUDGE]` | Play `hindi.wav` | Intelligible Hindi; note any garbled words |
| 2.6 | Listen: Roman Hinglish | `[JUDGE]` | Play `hinglish.wav`; then re-run with `--normalize` → `hinglish.wav` again and compare | **Record verdict per variant.** If Roman sounds wrong, that's a legitimate fail → options: English pipeline for Roman text / normalize on / stay ElevenLabs-Piper for Hinglish. Do not paper over it |
| 2.7 | Long-line check (optional) | `[MANUAL]` | In app, Test Voice with a long commentary line via kokoro provider | No truncation/explosion; queue continues |

**Gate:** Kokoro becomes *usable* only with your listening approval per
sample. Speed numbers (2.2) never substitute for 2.3–2.6.

---

## Phase 3 — Broadcast validation (reproducible scenarios)

Repo-side logic is already covered by `tests/test_broadcast.py`
`[AUTO-REPO]` (priority order, preemption, stale drop, simulated pause,
latency stamps, 3000-event bounds). The Windows runs below prove the same
behaviour with real audio devices + real pipeline timing. For each
scenario capture: `curl http://127.0.0.1:8080/api/status` snapshot JSON
(before/after) + screenshot of Audio queue/status → `validation_evidence\`.

| # | Scenario | How | Measure / pass criteria |
|---|---|---|---|
| 3.1 | Normal active gameplay | Replay a recorded match (`tgac replay`) or live OBS source with fights | `performance` stages present; `event_to_audio_avg_ms` sane (<~2s typical); no dropped criticals (`preempted_dropped` only bg/normal) |
| 3.2 | Quiet / paused match | Pause gameplay (lobby/menu frames) 2–3 min | `broadcast.beats_emitted` increases ≈ every `background_interval_sec`; every spoken name is feed-verified (spot-check `recent_commentary` vs screen); **zero invented events/counts** |
| 3.3 | Elimination during background beat | Trigger/await confirmed elimination while a beat is queued/playing | Critical line spoken right after current line; queued background dropped (`preempted_dropped` ↑); no overlapped audio (listen) |
| 3.4 | Booyah during lower-priority line | Queue a normal line (simulate event), then Booyah simulate | Booyah next after current finishes; stale bg not spoken afterwards |
| 3.5 | Long-running commentary | Soak 30+ min (replay loop / idle OBS) | Task Manager RSS stable (no unbounded growth); `match_state.retained_events ≤ 1000`; queue depth returns to 0 in quiet |
| 3.6 | Network failure | Kill Wi-Fi / use invalid Groq key mid-match | Commentary continues via template fallback; app/tests still responsive; failure logged, vision unaffected `[JUDGE: listen]` |
| 3.7 | TTS provider failure | Point kokoro at missing model path (or bad ElevenLabs key) | Fallback engages (Piper/simulated) with logged reason; capture/vision keep running; no crash, UI responsive |

---

## Phase 4 — OBS validation (builds on `docs/OBS_INTEGRATION_TEST.md`)

| # | Check | Type | Pass criteria |
|---|---|---|---|
| 4.1 | Android gameplay visible in OBS via intended source | `[MANUAL]` | OBS preview shows phone cast source; scene/source names noted |
| 4.2 | AI reads the correct source | `[MANUAL]` | App OBS Input page: same scene+source selected; Vision Readout shows live player count/feed entries from the real HUD (screenshot) |
| 4.3 | Commentary reaches dedicated OBS audio | `[MANUAL]` | Recording with commentary: AI voice present, game audio present, **independent volumes** (change each, verify tracking) |
| 4.4 | No leaks into AI-only output | `[MANUAL]` `[JUDGE]` | Speak into mic / play desktop audio: must **not** appear in the AI commentary track; game-audio mute must not mute commentary and vice-versa |
| 4.5 | App UI never in stream | `[MANUAL]` | Program output contains only game source + audio meters; app window never a video source |
| 4.6 | Disconnect / reconnect | `[MANUAL]` | Close OBS (or disable WS) → app shows honest error, keeps running; reopen OBS → reconnects without app restart; capture resumes |

---

## Phase 5 — Release preflight

| # | Check | Type | Pass criteria / notes |
|---|---|---|---|
| 5.1 | Desktop GUI launch | `[MANUAL]` | `tgac-desktop` (or `.venv\Scripts\python.exe -m tech_gamer_caster.desktop.launcher`) opens; visit every page incl. Audio Studio; screenshot each |
| 5.2 | Settings persistence | `[MANUAL]` | Change TTS provider → **restart app**: expected current behaviour = reverts to TOML value (DB `provider_settings` is write-only today — verified in code). Then Settings→Save → restart → persists via `config/local.toml`. Record which behaviour you accept; changing this needs approval (fix candidate) |
| 5.3 | Secret storage | `[AUTO-WIN]` | `findstr /S /I "api_key\|password" config\local.toml` ⇒ nothing; doctor shows keys only as set/masked; no key in logs (`validation_evidence` review) |
| 5.4 | Logs & diagnostics | `[MANUAL]` | Log tail after a session: no secrets, errors actionable; snapshot `performance` stages populated on Windows |
| 5.5 | Packaging deps decision | `[MANUAL]` `[JUDGE]` | Run `python scripts\check_packaging.py`. Decide bundle scope **before** build: PySide6 (required), vision/OCR extras (PaddleOCR is heavy — include only if Tesseract quality insufficient on real HUD), Kokoro/torch (very heavy ~GBs — default: **not bundled**, exe falls back to Piper loudly). Record decision in evidence notes |
| 5.6 | EXE build (gated) | `[AUTO-WIN]` | **Only when gates below pass:** `python scripts\build_exe.py --clean` → launch `dist\TECH-GAMER-AI-CASTER\TECH-GAMER-AI-CASTER.exe` → smoke test (GUI, OBS page, test voice, emergency stop). Record result; "exe exists" ≠ "exe verified" until smoke test passes |

### Release gates (all must pass before calling it release-ready)

1. Phase 2: your listening approval for the voice(s) you will actually use.
2. Phase 3: scenarios 3.1–3.7 pass with evidence saved.
3. Phase 4: 4.1–4.6 pass (audio routing is the one that cannot be faked).
4. Phase 5: 5.1–5.5 pass; 5.6 smoke test passes on the built exe.

## Known issues found while preparing (no fixes made — awaiting approval)

1. **Kokoro installer `.venv` reuse:** if `.venv` exists on Python 3.14,
   `install_kokoro.bat` installs into it and pip refuses Kokoro (exit ≠
   corruption; 3.14 untouched). Proposed fix: version-check existing
   `.venv` and stop with a clear message / use `.venv-kokoro`.
2. **Provider persistence semantics:** live provider switches write to DB
   `provider_settings` but startup reads TOML; restart reverts unsaved
   switches. Proposed fix (if you want it): load DB provider settings at
   startup as an overlay (non-secret keys only — the DB layer already
   refuses secret writes).
3. **`doctor` coverage:** doesn't report kokoro/torch/espeak-ng presence.
   Proposed fix: add Kokoro rows to `tgac doctor` output.

## Sandbox evidence captured for this checklist (2026-12-24)

- `tgac doctor` in sandbox: Python 3.11.2/linux, all optional extras
  MISSING (expected — sandbox has no Windows deps; your PC may differ).
- `scripts/check_packaging.py`: OK (inputs valid; PyInstaller/PySide6 not
  installed in sandbox).
- `scripts/kokoro_demo.py` in sandbox: exit 2 with clear diagnostics
  (kokoro not installed) — failure path verified; success path verified
  only with mocked pipeline in tests.
- `tgac eval tests/fixtures/sample_manifest.json`: PASS scripted
  (P=1.000 R=1.000, 0 false names) — pipeline behaviour only.
