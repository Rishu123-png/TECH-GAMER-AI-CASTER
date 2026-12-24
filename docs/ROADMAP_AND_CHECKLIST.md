# Roadmap & Release Checklist — TECH GAMER AI CASTER

Blueprint (§17 milestones, §20 checklist) ke against current honest status.
**Pass** ka matlab hai: is machine/turn mein actual test se verify hua.
Sandbox Linux hai (koi Windows GUI, OBS, Free Fire ya API key nahi), isliye live items pending hain — ye chhupaya nahi gaya.

## Milestones

| Milestone | Status | Evidence / baaki kaam |
|---|---|---|
| M0 Project Foundation | ✅ Done | pyproject, config (TOML+env secrets), redacting logging, SQLite schema, CLI skeleton |
| M1 Desktop UI | ✅ Code complete, ⚠️ GUI-verify pending | 11 pages PySide6 mein, sab controls `CasterEngine` se wired; `py_compile` pass. Dashboard polished (state pill, timer, latency graph, confidence ticker, colour feed, state-aware buttons). Windows par launch + screenshot baaki |
| M2 Gameplay Input | ✅ OBS-first implemented, Windows-verify pending | **OBSFrameSource** (GetSourceScreenshot, exact scene/source verify, reconnect+backoff, rich status: fps/res/last-frame/acquire-ms) is now the primary input; Direct Screen (MSS/window-title), Replay, Synthetic remain separate labelled fallbacks. CaptureWorker pumps all with live preview. Real OBS runbook: OBS_INTEGRATION_TEST.md |
| M3 Vision Engine | 🟡 Core + OCR confidence done | ROI-diff + OCR words with **engine confidences/boxes** (Paddle prob, Tesseract TSV); parser attaches per-name OCR confidence; detector name-gate (reject <0.50, single-frame ≥0.90, else 2-frame confirm, combined confidence, once-only firing); zone timer/Booyah gated; MATCH_START heuristic + Booyah→MATCH_END labelled. Real FF footage par accuracy/calibration baaki |
| M4 Validation + Memory | ✅ Done (unit-tested) | Confidence gate, per-match isolated memory, dedup/cooldown, audit log, **structured timeline** (evidence + event/OCR confidences + verified names) shared by both casters and persisted to DB `metadata` |
| M5 AI Commentary Brain | ✅ Multi-provider | Offline Hinglish template brain (tested) + any-key paste/recognize (Groq/OpenAI/OpenRouter/Gemini/Anthropic/Ollama/Custom presets, secure store, masked status) + model-compare harness. Real key se Hinglish quality test tumhare account par baaki |
| M6 Dual TTS | 🟡 Realistic voice providers added, audition pending | Sequential no-overlap queue + playback chain (sounddevice+soundfile → Windows player). Providers: simulated, Windows SAPI, Edge neural, **ElevenLabs** (key paste, multilingual Hindi) aur **Piper offline neural** (download script). Voice diagnostics hint har dashboard par. Asli voice audition (ElevenLabs/Piper/Edge compare) tumhare PC par baaki — browser voice robotic fallback hai |
| M7 OBS Integration | 🟡 Video input + routing code done, live test pending | WebSocket v5 auth/status + scene/input discovery + **GetSourceScreenshot video input** (read-only; streaming/recording untouched) + audio routing checklist. Real OBS par screenshot/reconnect/non-interference proof baaki — procedure: OBS_INTEGRATION_TEST.md |
| M8 Reliability + Rehearsal | 🟡 Packaging ready, rehearsal tumhare PC par | PyInstaller spec + `scripts/build_exe.py/.bat` + Windows setup script (`setup_windows.ps1/.bat`) taiyar — .exe Windows par build hona baaki. Recorded match replay test, latency benchmark tumhare PC par |

## Release checklist (§20) — 0/20 se aage, imaandari ke saath

| # | Item | Status |
|---|---|---|
| 1 | Application launches without errors | 🟡 CLI/web/CLI-simulate launches verified; desktop needs Windows |
| 2 | Dashboard controls work correctly | ✅ Engine logic tested (web API + unit); desktop buttons same engine |
| 3 | Direct screen capture works | 🟡 ScreenSource implemented (MSS path); live Windows test pending |
| 4 | OBS input works | 🟡 OBSFrameSource (screenshot of exact source, verified, reconnect) implemented + fake-protocol tests; live OBS test pending (`obs-list` + runbook) |
| 5 | Gameplay preview is correct | 🟡 Replay/synthetic frames flow through detector; live preview worker pending |
| 6 | Kill-feed detection is tested | ✅ Synthetic ROI-change tests (identical frame = no event) |
| 7 | Event confidence validation works | ✅ Validator tests: 0.40 suppressed, elimination needs 0.80 |
| 8 | Match memory separate between sessions | ✅ Isolation + reset tested |
| 9 | Caster A generates correct dialogue | ✅ Template tests (play-by-play, generic when unverified) |
| 10 | Caster B generates relevant responses | ✅ B reacts after A; humour/Haryanvi gated by settings |
| 11 | Hinglish pronunciation understandable | 🔜 Needs live TTS (Windows/Edge) on your PC |
| 12 | No repeated/overlapping commentary | ✅ Repetition guard + sequential queue tests |
| 13 | Both voices muted independently | ✅ Mixer/profile tests + UI toggles |
| 14 | Master volume & audio output work | 🟡 Volume logic tested; real device output pending |
| 15 | OBS receives both voices | 🔜 Private OBS recording review pending (your PC) |
| 16 | Emergency stop immediate | ✅ Queue-drop + mute tested |
| 17 | Network/provider failures handled | ✅ Groq fallback design + redaction/failure paths tested at unit level; live outage test pending |
| 18 | No API keys in logs/repo | ✅ Redaction tests, DB secret-write rejection, gitignore |
| 19 | Recorded match replay tests pass | 🔜 Run `replay` on a real match recording (your footage) |
| 20 | Private OBS recording reviewed | 🔜 Your PC, before Kick live |

## Next steps (priority order, blueprint §22)

1. **Windows par desktop launch** — `pip install -e ".[desktop,vision,obs,tts,audio]"` → `tgac-desktop`; screenshot + har page ke buttons click-test.
2. **Recorded match replay** — ek purani Free Fire recording par `replay` chalao, kill-feed/zone thresholds calibrate karo (HUD ROI game ke actual layout se match karo).
3. **OCR on karo** — Tesseract ya PaddleOCR install karke player-count/name accuracy measure karo; naam tabhi announce hoga jab OCR confident ho.
4. **TTS audition** — Windows SAPI vs Edge hi-IN voices suno, Hinglish pronunciation compare karo, per-caster voice/volume set karo.
5. **Groq key** — `GROQ_API_KEY` env set karke `llm_provider="groq"`; template vs Groq commentary quality compare, quota/latency note karo.
6. **OBS private recording** — dono voices recording mein verify, clipping/delay/overlap check, phir Kick.
7. **Packaging** — `scripts\setup_windows.bat` se setup, `scripts\build_exe.bat` se PyInstaller `.exe` (spec: `packaging/tech_gamer_caster.spec`); tournament-day runbook print karke rakho: Emergency Mute location, OBS reconnect, fallback = template brain + Windows TTS (internet down par bhi chalega).
8. **HUD calibration** — `calibrate --file match.mp4 --out config/local.toml` chalao, `replay` se timeline verify karo (guide: CALIBRATION_GUIDE.md). Desktop Input Manager / web dashboard se live ROI sliders bhi tune hote hain.
