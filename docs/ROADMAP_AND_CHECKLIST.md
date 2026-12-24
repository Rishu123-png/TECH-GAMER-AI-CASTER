# Roadmap & Release Checklist — TECH GAMER AI CASTER

Blueprint (§17 milestones, §20 checklist) ke against current honest status.
**Pass** ka matlab hai: is machine/turn mein actual test se verify hua.
Sandbox Linux hai (koi Windows GUI, OBS, Free Fire ya API key nahi), isliye live items pending hain — ye chhupaya nahi gaya.

## Milestones

| Milestone | Status | Evidence / baaki kaam |
|---|---|---|
| M0 Project Foundation | ✅ Done | pyproject, config (TOML+env secrets), redacting logging, SQLite schema, CLI skeleton |
| M1 Desktop UI | ✅ Code complete, ⚠️ GUI-verify pending | 11 pages PySide6 mein, sab controls `CasterEngine` se wired; `py_compile` pass. Dashboard polished (state pill, timer, latency graph, confidence ticker, colour feed, state-aware buttons). Windows par launch + screenshot baaki |
| M2 Gameplay Input | ✅ Worker done, window-picker pending | ReplaySource, ScreenSource (MSS/Pillow), SyntheticSource + CaptureWorker (live pump, FPS/stats, preview frame for desktop pixmap + web /preview.png). Specific game-window selection UI baaki |
| M3 Vision Engine | 🟡 Core + calibration done | ROI-diff kill-feed/zone detection (configurable ROIs) + OCR provider interface (Null/Tesseract/Paddle) + confidence + `calibrate` CLI/UI sliders se threshold tuning. Real Free Fire footage par calibration baaki |
| M4 Validation + Memory | ✅ Done (unit-tested) | Confidence gate, per-match isolated memory, dedup/cooldown, audit log |
| M5 AI Commentary Brain | ✅ Multi-provider | Offline Hinglish template brain (tested) + any-key paste/recognize (Groq/OpenAI/OpenRouter/Gemini/Anthropic/Ollama/Custom presets, secure store, masked status) + model-compare harness. Real key se Hinglish quality test tumhare account par baaki |
| M6 Dual TTS | 🟡 Realistic voice providers added, audition pending | Sequential no-overlap queue + playback chain (sounddevice+soundfile → Windows player). Providers: simulated, Windows SAPI, Edge neural, **ElevenLabs** (key paste, multilingual Hindi) aur **Piper offline neural** (download script). Voice diagnostics hint har dashboard par. Asli voice audition (ElevenLabs/Piper/Edge compare) tumhare PC par baaki — browser voice robotic fallback hai |
| M7 OBS Integration | 🟡 Client done, routing test pending | WebSocket v5 auth (hash unit-tested), connect/status. OBS mein audio routing + private recording review baaki |
| M8 Reliability + Rehearsal | 🟡 Packaging ready, rehearsal tumhare PC par | PyInstaller spec + `scripts/build_exe.py/.bat` + Windows setup script (`setup_windows.ps1/.bat`) taiyar — .exe Windows par build hona baaki. Recorded match replay test, latency benchmark tumhare PC par |

## Release checklist (§20) — 0/20 se aage, imaandari ke saath

| # | Item | Status |
|---|---|---|
| 1 | Application launches without errors | 🟡 CLI/web/CLI-simulate launches verified; desktop needs Windows |
| 2 | Dashboard controls work correctly | ✅ Engine logic tested (web API + unit); desktop buttons same engine |
| 3 | Direct screen capture works | 🟡 ScreenSource implemented (MSS path); live Windows test pending |
| 4 | OBS input works | 🟡 OBS client + ScreenSource-combo design; live OBS test pending |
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
