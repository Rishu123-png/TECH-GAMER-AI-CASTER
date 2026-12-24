# TECH GAMER AI CASTER — Desktop Application Audit

**Date:** 2026-12-24 · **Branch:** `arena/0aebae33-tech-gamer-ai-caster` · **Code audited:** `3cc87f3`
**Scope:** PySide6 desktop entry point, startup, all 11 pages, Windows setup for the HP Victus,
functional wiring, UI quality, and a redesign *proposal*. **No code or UI changes were made.**
**Screenshots:** `docs/screenshots/desktop_00…10_*.png` (see §7 for how they were captured and their limits).

---

## 1. Verdict in one paragraph

The desktop app is **real, not a mock-up**: all 11 pages are concrete classes wired to the shared
`CasterEngine` (transport controls, simulate buttons, provider switching, OBS/capture, history,
diagnostics all call live engine methods). The visual language (dark navy, orange primary, cyan
accents, card grid) is coherent and genuinely broadcast-terminal-like. **However, the desktop
cannot currently start on a correctly installed machine** — a one-line import defect (§2) crashes
module import before any window appears. That fix is approval-gated (§9); everything else in this
document is ready for the Windows run once it lands.

## 2. 🔴 P0 — Desktop crashes on import when PySide6 IS installed

`src/tech_gamer_caster/desktop/main_window.py`:

```python
28  if importlib.util.find_spec("PySide6") is None:   # pragma: no cover
29      PySide6 = None
30  else:
31      from PySide6.QtCore import Qt, QTimer          # binds Qt, QTimer — NOT the name PySide6
...
63  if PySide6 is not None:                            # NameError here
```

`from PySide6.QtCore import Qt` never binds the module-global name `PySide6`, so on any machine
where PySide6 is correctly installed, line 63 raises `NameError: name 'PySide6' is not defined`
during import — `tgac-desktop` dies before showing a window. (On a machine *without* PySide6 the
name is bound to `None` and import succeeds — the bug hits exactly the correctly-set-up case.)
Reproduced in the sandbox; the audit screenshots were captured with an in-memory patch only —
**no repository file was changed**.

**Proposed fix (1 line, awaiting approval):** add `import PySide6` inside the `else:` branch
(before line 31). Same name is also referenced at line 430 (`if PySide6 is None:` in `main()`).

## 3. Entry points & startup sequence

| Entry point | Path | Behaviour |
|---|---|---|
| `tgac-desktop` (console script) | `pyproject.toml:31` → `desktop/launcher.py:main` | Checks `find_spec("PySide6")`; friendly error if missing, else calls `main_window.main()` |
| `python -m tech_gamer_caster.desktop.launcher` | same | same |
| `python -m tech_gamer_caster desktop` | CLI subcommand | converges on the same `main_window.main()` |

`main_window.main()`: builds `QApplication`, applies `DARK_QSS`, constructs
`CasterEngine(AppConfig.load())`, shows `MainWindow` (1280×800, sidebar max-width 220, 11 pages in
a `QStackedWidget`, 1-second `QTimer` refreshing Dashboard / Audio Studio / Logs). Desktop code
total: **1185 lines** (`main_window.py` 442, `input_page.py` 305, `dashboard_page.py` 237,
`ai_engine_page.py` 162, `launcher.py` 23, `widgets.py` 15). No TODO/FIXME stubs found.

## 4. Page-by-page functional audit (code-verified)

Every page below calls the shared `CasterEngine`; none are dummy screens. "Real" = handler invokes
engine API and updates from `engine.snapshot()` where applicable.

| # | Page | What it actually does | Verdict |
|---|---|---|---|
| 0 | Dashboard | Transport: start/pause/resume/stop/emergency, test-audio (Caster A); simulate-event buttons; snapshot-driven status cards, commentary feed, last-event + confidence, latency graph | **Real** |
| 1 | Input Manager | OBS scene/source listing + test, capture start/stop, preview poll, replay/synthetic/screen status, recalibrate | **Real** (needs OBS/capture extras to do anything visible) |
| 2 | Match Control | `start_match` / `end_match` / `manual_event_correction` — audit-logged engine calls | **Real** |
| 3 | Commentators | `set_caster` A/B switching, per-caster test audio | **Real** |
| 4 | Commentary Studio | Mutates `engine.config.commentary` in memory on Apply | **Real but not durable** — see §5 |
| 5 | Audio Studio | Volumes, master volume, TTS provider (`set_tts_provider`), Kokoro A/B voice ids, audio-device selection, Hinglish normalize toggle | **Real** (see screenshot §7) |
| 6 | AI Engine | `paste_and_recognize_key`, `save_elevenlabs_key`, `set_ai_provider`/`set_ocr_provider`, `test_ai_connection`, **Save Settings → `config.save_local()`** (the only durable-save call in the desktop, `ai_engine_page.py:161`) | **Real** (see screenshot §7) |
| 7 | OBS Integration | Connect action + setup checklist text | **Real connect**, checklist is guidance text |
| 8 | Match History | Renders `engine.history(50)` | **Real** |
| 9 | Logs & Diagnostics | Snapshot-derived diagnostics / decisions / events text (not a raw log-file tail) | **Real data**, limited presentation |
| 10 | Settings | Informational labels (config paths/values) + in-memory "Reset to Defaults" | **Mostly informational** — durable save lives on AI Engine page |

## 5. Persistence findings (verified in code — plan around these on Windows)

1. **Live provider switches revert on restart.** `set_tts_provider` / `set_ai_provider` write to the
   DB `provider_settings` table, but startup reads `config/local.toml` and nothing overlays the DB
   values back. Only **AI Engine → Save Settings** (`save_local()` → `config/local.toml`) makes a
   switch survive a restart. This is the same trap documented in `docs/WINDOWS_VALIDATION_CHECKLIST.md`.
2. **Commentary Studio "Apply" is session-only.** It mutates `engine.config.commentary` in memory;
   no `save_local()` call exists in that handler (grep-verified: the desktop's only `save_local()`
   is `ai_engine_page.py:161`). Restart loses those tweaks unless re-applied + saved via AI Engine.
3. **Settings page "Reset to Defaults" is in-memory only** for the same reason.

None of these are data-loss bugs for the engine itself — but the Windows persistence test in the
validation checklist will (correctly) show reverts. Fix candidates are listed in §9.

## 6. Windows setup — exact commands (HP Victus, preserves your Python 3.14)

Your existing **Python 3.14 stays untouched**. The app gets its own isolated **Python 3.12** venv
(3.12 is also what Kokoro will need later, so this avoids the two-venv trap entirely). No model
downloads happen in this step. The P0 fix (§2) must land before step 6 succeeds — until then the
venv/launcher check will reproduce the crash, which is itself a useful smoke test.

```powershell
# 0. See what Pythons exist (your 3.14 must still be here at the end)
py -0p

# 1. If 3.12 is missing, install it from python.org first (3.14 install is NOT modified).
py -3.12 --version

# 2. Create the isolated environment inside the repo
cd <repo-folder>\TECH-GAMER-AI-CASTER
py -3.12 -m venv .venv312
.\.venv312\Scripts\Activate.ps1        # if blocked once: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

# 3. Install ONLY what the desktop needs (PySide6 + capture/OBS/audio/TTS extras; NO Kokoro yet)
python -m pip install --upgrade pip
pip install -e ".[desktop,vision,obs,tts,audio]"

# 4. Sanity checks
python -c "import sys; print(sys.version)"          # expect 3.12.x, path inside .venv312
tgac doctor                                          # expect PySide6/cv2/mss/websockets rows present

# 5. Launch
tgac-desktop
#    equivalents:  python -m tech_gamer_caster.desktop.launcher   |   python -m tech_gamer_caster desktop
```

Notes: `scripts/setup_windows.ps1` still creates a `.venv` with `py -3.11` — if you use it, prefer
the `.venv312` above for a single app+Kokoro environment. Kokoro (Python 3.12 + espeak-ng + model
download) is a separate, later step per `docs/KOKORO_SETUP.md`; do not add the `kokoro` extra just
to launch the desktop. API keys are entered in the AI Engine page and written only to
`config/local.toml` via Save Settings — never printed by the launcher or doctor.

## 7. Screenshots — what they are and are not

Captured in this Linux sandbox using Qt's `minimal` platform plugin at 1280×800, against an
in-memory `:memory:` database with a simulated match (one confirmed elimination + one knockdown)
so the feed/cards are populated. Honest limitations:

- **Text renders as □ boxes** — the sandbox has zero system fonts and the minimal plugin rejects
  application fonts. On Windows, Segoe UI is present and text will render normally. Judge
  **layout, hierarchy, colour and spacing** from these, not typography.
- Colours/structure are faithful Qt rendering of the real `DARK_QSS` and layouts.
- The repo's own code was **not** modified to capture them (in-memory P0 patch only).

### What the renders show

- **Dashboard (00)** — the strongest page: LIVE state pill + match timer header; 8 status cards in
  a 4×2 grid (SYSTEM / GAME INPUT / OBS / AI BRAIN / CASTER A / CASTER B / AUDIO OUTPUT / MATCH);
  wide commentary feed left, LAST EVENT (confidence bar) + LATENCY GRAPH right; transport row with
  orange primary button and dark-red emergency button; simulate-event row; bottom ticker. Speaker
  lines alternate styles — **note the harsh near-white row backgrounds in the feed**: verify on
  Windows whether that's intended alternating-row styling or a contrast bug (§8).
- **Audio Studio (05)** — single-column full-width form in one large card: 3 sliders with orange
  handles, provider combo, voice-id fields, Kokoro A/B voice fields, device combo, normalize
  checkbox, wide action button, long hint text. Functional but flat: no grouping cards, no scroll
  area (clips on short windows), no per-provider status.
- **AI Engine (06)** — two-column label/control form (provider, model, key, OCR provider,
  temperature slider), then stacked key-paste + ElevenLabs sections with full-width buttons.
  Readable hierarchy, but again one unbroken scroll-less column.
- Remaining pages (01–04, 07–10) render with the same card/QSS language; see the PNGs.

## 8. UI quality assessment vs a premium esports standard

**Strengths:** consistent dark broadcast-terminal palette (`#0a101d` bg, `#0d1424` cards, orange
`#ff8a00` primary/selection, cyan `#00d4ff` hover/progress); dashboard information hierarchy is
genuinely good — match state, inputs, OBS, brain, casters, audio, match clock all scannable in one
glance; transport/emergency affordances are colour-coded correctly; speaker-coloured feed exists.

**Weaknesses/gaps:**
1. Form pages (Audio Studio, AI Engine, Commentary Studio) are single ungrouped columns with no
   `QScrollArea` — at 720p or with Windows display scaling >100% they will clip.
2. Feed alternating rows render near-white — glare on a dark theme; needs a Windows eyeball.
3. No designed empty/loading/error/disconnected states beyond label text (e.g., OBS disconnected,
   capture idle, "no history yet") — pages just show stale/blank values.
4. Sidebar is a plain list — no branding block, no per-page status dots (e.g., OBS page could show
   connected state in the nav itself).
5. No broadcast-queue visibility: the engine already tracks priority queue depth, drops, and
   latency stages (`/api/status` proves it) — the desktop shows none of it.
6. Logs page shows derived text, not a filterable/tailable log view; no copy/export.

## 9. Redesign proposal (proposal only — nothing applied, awaiting your approval)

**Direction:** keep the palette and QSS foundation (it's coherent); evolve the desktop into a true
broadcast-terminal console:

1. **Top status bar** always visible: LIVE/PAUSED pill, match clock, OBS dot, capture dot, AI dot,
   queue depth chip (e.g. "QUEUE 3 · CRIT NEXT"), master mute. The 1s timer already refreshes
   pages — extend it to the bar.
2. **Sidebar with identity:** logo/title block, page icons + labels, small status dots for
   Input/OBS/Audio pages, collapse to icon rail on narrow widths.
3. **Dashboard:** keep the 4×2 card grid; add sparklines (latency), VU-style audio meters for
   Caster A/B, and a **Broadcast Queue inspector** card (pending lines by priority, drop counters —
   data already exists in the snapshot). Fix feed rows: speaker colour chips on dark rows, no
   white backgrounds; critical lines get a left accent bar.
4. **Form pages:** group into labelled cards (Provider / Voices / Devices / Behaviour), wrap in
   `QScrollArea`, add inline status text ("Kokoro: model not downloaded" etc. from engine checks),
   and put a real **Save** button on Commentary Studio + Audio Studio (fixes §5 traps at the UI level).
5. **States:** designed empty states ("No match running — press Match Control → Start"),
   disconnected banners with one-click navigate-to-fix, and a Logs page with level filter + tail.
6. **Scaling:** test at 125%/150% Windows scaling and 720p; sidebar collapses, cards reflow 4→2.

This is deliberately incremental: same engine wiring, same QSS tokens, layout/presentation only.

## 10. Windows verification checklist for this audit (run after §6 + P0 fix)

- [ ] `tgac-desktop` launches; all 11 sidebar pages open without error
- [ ] Dashboard: Start → simulate elimination → feed shows the verified line; Pause/Resume/Stop work
- [ ] Audio Studio: switch provider (Edge↔Piper) → Test voice speaks; switch back
- [ ] **Persistence test:** switch provider → restart app → confirm revert (expected, §5) → AI Engine → Save Settings → restart → switch now stick
- [ ] Commentary Studio: change a setting → Apply → restart → confirm session-only (expected, §5)
- [ ] Input Manager: OBS test with OBS running; capture start/stop; screen source status
- [ ] Match Control: start a match, manual correction appears and is audit-logged
- [ ] Logs & Diagnostics: values update while a match runs
- [ ] Resize to 720p and 150% scaling: note any clipping (evidence for §9.4/9.6)
- [ ] Confirm `py -0p` still lists your Python 3.14, untouched

Full release gates remain in `docs/WINDOWS_VALIDATION_CHECKLIST.md`.

## 11. Approval-gated changes (none applied)

| # | Change | Size | Why |
|---|---|---|---|
| F1 | `import PySide6` in `main_window.py` else-branch | 1 line | **P0**: desktop cannot start at all (§2) |
| F2 | Startup overlay of DB `provider_settings` (or explicit "Save to file" UX) | small | Provider switches survive restart (§5.1) |
| F3 | `save_local()` from Commentary Studio Apply / Audio Studio apply | small | Settings stop being session-only (§5.2) |
| F4 | `tgac doctor` rows for kokoro/torch/espeak-ng | small | §6 step 4 honesty |
| F5 | Desktop UI redesign per §9 | staged | Premium broadcast-terminal finish |

**Recommendation:** approve F1 immediately (nothing else can be tested without it), run §6 + §10 on
the Victus, then decide F2–F5 from real Windows evidence and screenshots.
