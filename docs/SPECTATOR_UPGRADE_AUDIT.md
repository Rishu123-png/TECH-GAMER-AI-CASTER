# Spectator Intelligence Upgrade — Phase 0 Audit & Proposed Architecture

Date: 2026-12-24 · HEAD audited: `94b0db4` (branch
`arena/0aebae33-tech-gamer-ai-caster`, clean working tree) · Tests re-run
this audit: **128 OK** (6.2s).

Product frame for this upgrade (confirmed by owner): Free Fire
**tournament spectator** mode — phone casts to the Windows PC, OBS shows
the cast as a video source, AI Caster reads that OBS source, Groq writes,
ElevenLabs speaks (~10,000 free credits — budget-critical), output is
**audio-only in OBS** (app UI never on stream), final form = Windows
desktop executable.

**This document is the deliverable for Phase 0. No major implementation
starts until it is reviewed.**

---

## 1. What works today (verified by code inspection + tests)

| Area | State |
|---|---|
| OBS input | `OBSFrameSource`: GetSourceScreenshot of exact scene/source, verify-before-start, reconnect with backoff, rich status (fps/res/last-frame/acquire ms). Desktop/web/CLI wired; defaults OBS-first. Fakes-tested; **not live-tested** (no OBS here). |
| Frame pipeline | `CaptureWorker` pump → preview → `CasterEngine.process_frame` → detector → validator → memory → orchestrator → mixer → DB. Stage latencies measured (`performance` block). |
| OCR | Paddle (prob+bbox preserved) / Tesseract TSV / Null behind `build_ocr_provider(auto)`. Kill-feed parser with tag validation. |
| Confidence gates | Per-name OCR confidence; <0.50 reject, ≥0.90 single-frame, else 2-frame confirm with combined evidence; entry fires once (12s suppression). Booyah gated; count/zone-timer from OCR. |
| Match memory | Per-session isolation, dedupe, structured `timeline()` (evidence + event/OCR confidences + verified names), DB `metadata` JSON with additive migration (live-migrated the preview DB successfully). |
| Dual casters | Shared `MatchMemory`; orchestrator decides speak/silence/speaker with cooldown, silence-tolerance, repetition (Jaccard), backlog guards. Template brain (offline) + GroqProvider (any OpenAI-compatible endpoint, template fallback on any failure). |
| Audio | Sequential no-overlap queue, per-caster mute/volume, emergency stop. ElevenLabs (per-caster `voice_id`, speed clamped 0.7–1.2) + Piper + Edge + Windows SAPI + Null, all behind one interface; playback via sounddevice chain. |
| Secrets | Env > keyring (opt-in `TECH_GAMER_USE_KEYRING=1`) > owner-only file. Never in TOML/SQLite/logs; DB refuses secret-like setting keys. |
| Packaging | PyInstaller folder-mode spec + setup/build scripts exist. **Never built.** |
| Tests | 128 unit tests: OBS protocol fakes, OCR gates, timeline/DB, recorded-replay scripted evaluation, voice/capture/Groq harness, packaging-shape checks. |

## 2. What is incomplete (mapped to the requested phases)

- **Phase 1 — Calibration profiles:** ROIs are one global set
  (`config [vision.rois]`, defaults killfeed/player_count/zone). There is
  **no minimap ROI, no spectator-info ROI, and no resolution-keyed
  profiles** — one layout is assumed for every screen/cast resolution.
  Sampling is fixed-interval (plus detector `ocr_every_n_frames`); there
  is **no adaptive sampling** (no activity/perf feedback into interval).
  Desktop preview exists (Input page pixmap + web `/preview.png`) but no
  ROI overlay visualisation on the live frame.
- **Phase 2 — Spectator vision:** No minimap analysis, no visible-player
  tracking, no camera-switch detection, no roster/team identity at all
  (zero code — confirmed by grep). `GameEvent` has `team_name` but nothing
  ever sets it from evidence. No Groq-vision path (and Groq vision model
  compatibility **cannot be checked from this sandbox** — api.groq.com
  is not an allowed host here and no key exists).
- **Phase 3 — Match intelligence:** Memory is an event list + counts +
  coarse phase. No structured `MatchState` with facts/confirmed/
  inferences/unknown lanes, no roster, no zone state object, no
  verification-status field on events (only confidence numbers), no
  vision-confidence separate from event confidence (metadata carries
  OCR confidence for OCR events only).
- **Phase 4 — Dual casters:** Personalities exist but the template brain
  is heavily scripted rotation, and B's template follow-ups are generic
  filler ("rotation bahut matter karta hai") often unrelated to the
  specific event — believable enough for rehearsal, not for broadcast.
  The Groq path sends a **free-text context summary**, not a structured
  packet; both casters are generated in one call (good — shared context)
  but there is no explicit "already covered" reasoning beyond the
  orchestrator's cooldown/repetition guards. **Known weakness (documented
  in code): `_strip_unverified_names` is a no-op** — if Groq invents a
  name in a line when `player_name is None`, nothing currently rejects
  that line. This is the single biggest commentary-trust risk.
- **Phase 5 — ElevenLabs credits:** **No credit tracking at all.** No
  pre-generation estimate, no usage logging, no session budget, no
  low-budget warning, no stop/fallback-on-exhaustion (failure silently
  degrades to simulated NullTTS), stability/similarity hardcoded
  (0.5/0.75) instead of per-caster settings, same `voice_id` field shared
  with Edge names (hi-IN- prefix hack strips it), and **no caching** —
   every line = new API call + new timestamped mp3 (repeat lines re-bill).
  Budget math (see §4) makes this urgent.
- **Phase 6 — OBS audio output:** Playback uses the default sounddevice
  output only — **no output-device selection** in app or UI, so routing
  to a virtual cable / per-app capture depends on the Windows default
  device. Runbook guidance exists (Application Audio Capture recommended)
  but the app cannot point itself at `CABLE Input` directly. Master/per-
  caster volume, mute, emergency, no-overlap queue all exist.
- **Phase 7 — Kick chat:** No extension point exists yet (deliberately
  not implemented; correct per instructions — needs API verification on
  the owner's side later).
- **Phase 8 — Packaging:** Spec + scripts written, but: PaddleOCR
  (`[ocr]` extra) is enormous and PyInstaller-hostile; bundling it in the
  .exe is a real decision (ship without paddle + Tesseract binary, or
  on-demand install). Keyring is opt-in via env flag (file fallback
  default) — for a shipped .exe, Windows Credential Manager should be
  the default when `keyring` is importable. No first-launch diagnostics
  page beyond the existing doctor command.

## 3. Untested on real Windows/OBS (nothing here is claimed verified)

Live OBS screenshot acquisition & reconnect; OBS non-interference;
PaddleOCR accuracy on real Free Fire spectator HUD (phone-cast
compression!); ROI positions for spectator layout at real resolutions;
minimap/player/camera behaviours (not implemented — nothing to test);
Groq live Hinglish quality + latency with a real key; ElevenLabs voice
quality, actual credit burn rate, quota-error behaviour; sounddevice
playback + OBS audio routing (Application Audio Capture per-app);
PySide6 GUI launch/screenshots; PyInstaller .exe build/startup; keyring
on Windows (Credential Manager).

## 4. Highest-risk technical limitations (ranked)

1. **Spectator HUD is unknown territory.** Every default ROI (killfeed
   top-right etc.) was guessed from gameplay HUD layouts. Spectator mode
   differs: kill feed placement, alive-count format/position, presence
   of a team/roster panel, minimap style — all unverified. Phone→PC cast
   adds compression + possible letterboxing/rescaling that shifts ROIs
   and blurs small text. **Mitigation:** calibration needs 2–3 real
   screenshots (§6) before any vision thresholds are tuned.
2. **ElevenLabs free budget vs. commentary volume.** ~10,000 credits ≈
   ~10k characters for standard voices. A 150-char line × 2 casters ×
   ~40 announcements/match ≈ 12,000 chars — **one match day can exhaust
   the tier.** Without estimation + budget + caching + fallback chain,
   the app will silently go simulated mid-tournament. This shapes Phase
   5 design (short lines, template-identical-line cache, hard budget
   with Piper fallback, spend dashboard).
3. **Groq name hallucination guard is a no-op.** One invented name on
   stream breaks the core trust rule. Needs a real post-generation
   guard (scan candidate names against verified roster/timeline set;
   reject line → template fallback) before Groq is trusted live.
4. **Minimap / player tracking may be unreliable on cast video.**
   Small markers, compression artefacts, camera cuts. The requirement
   allows "unavailable" as a valid output — design must treat these
   modules as evidence-gated experiments, never as fact sources, until
   measured on real footage.
5. **Packaging weight.** PaddleOCR + OpenCV + PySide6 in one PyInstaller
   folder — size/build-time/onefile pitfalls; Qt plugins and PortAudio
   DLL must be verified in a real Windows build. Possible split:
   exe ships Tesseract-OCR path, Paddle stays a dev-machine extra.
6. **Latency stack-up.** OBS screenshot poll (0.5s) + OCR (0.1–0.8s) +
   Groq (0.5–3s) + ElevenLabs (0.5–2s) — worst case ~6s event→voice.
   Adaptive sampling + shorter lines + Groq streaming/fallback policy
   need measurement on the target machine, not guesses.

## 5. Proposed module-level architecture (extend, don't rewrite)

```
capture/obs_source.py        (exists — unchanged interface)
  └─ adaptive sampling policy added in capture/worker.py:
     activity (detector ROI-diff magnitude + recent event rate) and
     OCR-latency budget modulate effective interval within [min,max];
     every change is logged + shown in worker status. OBS source stays
     a dumb, honest frame producer.

vision/
  hud_profiles.py     NEW — resolution-keyed ROI profiles:
                      {killfeed, player_count, zone, minimap, spectator_info}
                      keyed by (width,height) with nearest/fallback chain;
                      detector selects profile per frame size.
  minimap.py          NEW — minimap ROI marker observations:
                      colour/blob clusters → MarkerObs{pos, confidence, ts};
                      change tracking across frames; reports
                      available=False when ROI missing/contrast too low.
                      Stdlib-first (bytes ops like detector), OpenCV optional.
  tracking.py         NEW — visible-player screen tracks: non-HUD motion
                      blobs → screen-space tracks; global camera-motion
                      estimate subtracted before calling anything "player
                      movement"; camera-cut resets tracks. EXPERIMENTAL:
                      observations only, never event sources by default.
  roster.py           NEW — spectator roster panel OCR (when version has
                      one): team→players mapping ONLY from verified reads;
                      empty roster is a valid, honest state.
  detector.py         (extend: consume hud_profiles; emit minimap_obs /
                      camera_events as low-confidence observations, not
                      announcements; keep current gates untouched)
  ocr.py, killfeed.py (unchanged contracts; roster/minimap text reuses
                      OcrWord confidence path)

memory.py             EXTEND — MatchState inside MatchMemory:
                      lanes {facts, confirmed, inferences, unknown};
                      zone_state, roster, counts, phase from timeline;
                      state_snapshot() → structured JSON packet.
                      timeline() already exists and stays the audit log.

models.py             EXTEND — GameEvent += verification_status
                      (verified|inferred|uncertain), vision_confidence,
                      team_id/player_id (only when roster-verified);
                      additive DB columns via migration (pattern exists).
                      CasterProfile += elevenlabs_voice_id, stability,
                      similarity_boost (edge voice_id kept separate).

brain/
  providers.py        (TemplateBrain unchanged as fallback)
  groq_commentary.py  NEW — structured context packet (MatchState JSON:
                      facts vs inferences explicitly labelled), separate
                      persona system prompts for A/B, JSON-schema-ish
                      output, and the real name-guard: every proper-name
                      token in output must exist in verified set
                      (roster ∪ timeline names) else line rejected →
                      template fallback for that line.
  orchestrator.py     (extend: consume state_snapshot; "already covered"
                      check via timeline+recent lines; silence stays a
                      first-class decision; optional Groq-vision consult
                      for uncertain frames behind a settings flag, OFF
                      by default — compatibility check is a Windows-side
                      spike, not sandbox work)

audio/
  credits.py          NEW — ElevenLabsCreditTracker: char estimate before
                      call, actual logging (chars + response meta),
                      session budget (settings, default conservative),
                      warn ≥80%, hard-stop → fallback chain
                      ElevenLabs→Piper→Windows SAPI→Null with honest
                      status; cache keyed by (voice, model, settings,
                      text-hash); usage persisted in DB (new table,
                      additive migration). Optional subscription-usage
                      poll behind flag (verify endpoint on Windows).
  tts.py              (extend ElevenLabsProvider: per-caster voice/settings,
                      budget hook, cache lookup before HTTP, quota-error
                      distinguished from network error)
  queue.py            (exists — no-overlap stays; add budget-exhausted
                      drop-with-status behaviour via provider result)
  output.py           NEW — sounddevice output-device enumeration +
                      play_audio_file(device=...) selection;
                      AudioSettings.output_device; desktop picker.

chat/                 NEW (placeholder only) — ChatSource protocol +
                      NullChatSource; priority/moderation rules in
                      docstring. NO Kick implementation this round.

desktop/              input_page: profile picker + ROI overlay note;
                      audio studio: output device + credit budget/spend;
                      commentators: ElevenLabs voice/settings per caster.
                      No page redesigns — additions to existing pages.

packaging/            spec: decide paddle-in-exe vs external (recommend:
                      exe without paddleocr; Tesseract binary bundled or
                      documented install; paddle remains dev extra).
                      Keyring default-on when importable.
```

Event-truth discipline stays as-is and tightens: OCR-confirmed events
are the only announcement-grade facts; minimap/track/camera outputs are
`verification_status="inferred"` observations the LLM may reference
hedged ("minimap par movement dikh raha hai") but never as positions/
names it cannot verify.

## 6. Ordered implementation plan (after review approval)

| Step | Scope | Needs Windows/OBS? |
|---|---|---|
| S1 | HUD profiles + minimap ROI wiring (detector consumes profiles); adaptive sampling in worker | Profiles structure: no. **ROI values: yes (§7 assets)** |
| S2 | MatchState lanes + GameEvent verification fields + DB migration + structured Groq context packet + **real name-guard** | No (fakes/keyless tests) |
| S3 | ElevenLabs credit control (tracker, budget, cache, fallback chain, per-caster settings) + output-device selection | Code/tests: no. **Live quota/voice behaviour: yes** |
| S4 | Minimap module (observations only) + camera-cut handling in tracking | Code: no. **Thresholds/validity: recorded footage needed** |
| S5 | Roster OCR + team identity (evidence-only) | **Blocked on HUD assets** — unknown if spectator UI exposes roster |
| S6 | Recorded-footage evaluation harness (ground-truth labelled recording → precision/recall/delay metrics) | **Needs 1 recorded match from user** |
| S7 | Packaging pass (keyring default, paddle decision, first-launch diagnostics) + build smoke | **Exe build: Windows only** |

Each step: small commits, tests first/alongside, existing 128 stay green.

## 7. Sample assets needed from the owner's PC (for calibration)

Screenshots (full-frame, OBS source as-is, game running):
1. In-game spectator view, no fight — whole HUD visible.
2. Kill feed moment (enemy elimination banner visible).
3. Knock + elimination banner moments.
4. Alive-count / zone-timer area legible (plus a close crop if small).
5. Minimap close crop + full frame showing it.
6. Lobby/roster or team list screen if spectator UI has one.
7. Spectator camera just after a switch (focus indicator visible?).
8. Booyah / match-end screen.
Plus: **one full recorded match** (the OBS recording itself) with rough
timestamps of key moments (first knock, first elimination, zone 1, final
zone, Booyah) — this becomes the S6 ground truth. Note phone cast
method (scrcpy/USB/wireless) + cast resolution for profile keying.

## 8. What can realistically complete without the Windows/OBS environment

S1 structure, S2 (state lanes, name-guard, structured packet), S3
(credit tracker/budget/cache/fallback logic + device enumeration code),
S4 code with `available=False` honesty until footage arrives, S6 harness
code, chat placeholder, docs. **Cannot** complete: ROI values, minimap
thresholds, roster feasibility, Groq-vision compatibility, ElevenLabs
live quota behaviour, exe build, and every "real accuracy" claim.
Those stay explicitly pending the §7 assets — same honesty rule as
every previous milestone.
