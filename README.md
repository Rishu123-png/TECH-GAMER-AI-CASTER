# TECH GAMER AI CASTER

**Free Fire ke liye dual-AI Hinglish commentary assistant** — Windows desktop application jo live gameplay observe karta hai, verified events detect karta hai, match memory maintain karta hai, aur do AI commentators (play-by-play + analyst) ki natural Hinglish baatcheet OBS → Kick stream mein bhejta hai.

> **Status (honest): v0.1 core build.** Vision/match-memory/dual-caster brain/audio-queue/SQLite engine implemented hai aur 53 unit tests pass hote hain (stdlib-only core, kisi machine par bhi chalega). Desktop UI compile-checked hai lekin GUI/Windows par abhi launch-verify baaki hai. Groq, live TTS voices aur OBS routing ko real credentials + OBS recording se verify karna hoga — neeche checklist mein har item ka status diya hai. Koi feature "complete" isliye nahi mana gaya kyunki code likh diya; jo sandbox mein verify hua wahi pass mark hai.

---

## Quick start

### 1) Web rehearsal dashboard (koi install nahi, sirf Python 3.10+)
```bash
PYTHONPATH=src python3 -m tech_gamer_caster web --port 8080
# browser mein http://localhost:8080 kholo → SIMULATE EVENT buttons dabao,
# Caster A/B ki Hinglish commentary, event confidence rules aur
# orchestrator decisions live dekho.
```

### 2) Offline simulation (CLI)
```bash
PYTHONPATH=src python3 -m tech_gamer_caster simulate
```
Synthetic frames → kill-feed detection → dual commentary print hoga. Ye **simulation** hai, real gameplay nahi — har jagah labelled hai.

### 3) Recorded match replay (rehearsal ka asli tareeka)
```bash
pip install -e ".[vision]"
PYTHONPATH=src python3 -m tech_gamer_caster replay --file C:\path\to\match.mp4
```
Tournament se pehle recorded match par thresholds fix karo (blueprint M8 / §20).

### 4) Windows desktop app (primary product)
```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[desktop,vision,obs,tts,audio]"
tgac-desktop
# ya: python -m tech_gamer_caster desktop
```

### 4b) Windows one-shot setup (double-click)
`scripts\setup_windows.bat` double-click karo — venv banega, saare extras install honge,
`config\local.toml` defaults se banegi, aur `doctor` check chalega. Phir `scripts\run_desktop.py`
se app kholo. (Manual setup upar §4 mein hai; dono kaam same karte hain.)

### 4c) Windows .exe banana (PyInstaller)
```powershell
pip install -e ".[desktop,vision,obs,tts,audio,packaging]"
python scripts\build_exe.py            # → dist\TECH-GAMER-AI-CASTER\TECH-GAMER-AI-CASTER.exe
python scripts\build_exe.py --dry-run  # bina build kiye command check
```
Poora `dist\TECH-GAMER-AI-CASTER\` folder zip karke kisi bhi Windows PC par chalega (folder mode = Qt plugins reliable). PyInstaller cross-compile nahi karta — .exe Windows par hi banta hai.

### 4d) HUD calibration (kill-feed detection tune karna)
```bash
python -m tech_gamer_caster roi-map                       # current ROI layout
python -m tech_gamer_caster calibrate --file match.mp4 --out config/local.toml
```
Poori guide: [docs/CALIBRATION_GUIDE.md](docs/CALIBRATION_GUIDE.md). Desktop app ke
Input Manager page aur web dashboard mein bhi live ROI sliders hain (restart nahi chahiye).

### 4e) Voice nahi aa raha? (Test button dabaya, awaaz nahi)
Sabse common wajah: TTS provider default **`null` (simulated)** hai — ye jaan-bujh kar
sound nahi bajata, sirf log/feed mein line dikhata hai. Dashboard Audio card mein
`voice_hint` exactly batayega kya karna hai:
- **Windows desktop:** Audio Studio → TTS provider `windows` (offline SAPI, bina internet awaaz)
  ya `edge` + `pip install -e ".[tts,audio]"` (Edge neural voice + sounddevice playback).
- **Sabse realistic voice chahiye?** `elevenlabs` provider — AI Engine page se **ElevenLabs key paste karo**
  (secure store mein save hogi, har caster ki alag `voice_id`), Audio Studio mein provider `elevenlabs`.
  Bina internet/key ke realistic voice chahiye toh **Piper**: `scripts\download_piper_voice.bat` chalao
  (Hindi/English neural voice download), Audio Studio mein `.onnx` path set karke provider `piper`.
  Comparison table: [docs/AI_PROVIDERS_GUIDE.md](docs/AI_PROVIDERS_GUIDE.md).
- **Web preview:** **Browser Voice ON** rakho — browser ki hi-IN speechSynthesis awaaz degi
  (server TTS simulated hai, isliye awaaz tumhare browser se aayegi; pehla click audio prime karta hai).
- Test Voice dabane par line feed mein **aur** sunai dena chahiye — dono na ho toh upar wali hint dekho.

### 4f) Live capture preview + Groq compare
```bash
python -m tech_gamer_caster capture --source synthetic --seconds 10   # worker rehearsal
python -m tech_gamer_caster groq-test --dry-run                       # template baseline score
GROQ_API_KEY=... python -m tech_gamer_caster groq-test --models llama-3.3-70b-versatile,llama-3.1-8b-instant --out compare.json
```
OBS routing ke liye: [docs/OBS_ROUTING_RUNBOOK.md](docs/OBS_ROUTING_RUNBOOK.md) ·
Groq ke liye: [docs/GROQ_GUIDE.md](docs/GROQ_GUIDE.md) ·
**Koi bhi AI key paste karna (Groq/OpenAI/OpenRouter/Gemini/Claude/Ollama/Custom):**
[docs/AI_PROVIDERS_GUIDE.md](docs/AI_PROVIDERS_GUIDE.md) — Settings (desktop AI Engine page ya web
AI card) mein key paste karo, app provider khud recognize karke secure save karega.

### 5) Environment check
```bash
python -m tech_gamer_caster doctor
```

---

## Architecture (ek hi engine, teen surfaces)

```
Gameplay (screen capture / OBS PC / recorded replay)
        │
        ▼
  CAPTURE ──► VISION (frame sampler · ROI diff · OCR hook)
        │            └─ candidate events + confidence + evidence
        ▼
  VALIDATOR + MATCH MEMORY (per-match isolated timeline, dedup)
        │            └─ unverified events kabhi announce nahi hote
        ▼
  ORCHESTRATOR (speak/silence? · kaun bolega? · duplicate? · cooldown? queue?)
        │
        ├── TemplateBrain (offline default, zero cost)
        └── GroqProvider (env-key only, failure par template fallback)
        ▼
  AUDIO QUEUE (strictly sequential — NO overlapping commentary,
               per-caster mute/volume, master volume, emergency stop)
        ▼
  TTS: Null(simulated) | Windows SAPI(offline) | Edge neural voices
        ▼
  OBS (WebSocket v5 control/status) ──► OBS audio routing ──► Kick live
```

**Ek `CasterEngine`** (capture → vision → memory → brain → audio → SQLite) desktop UI, web dashboard aur CLI — teeno chalata hai. Har button/sliders ka real backend behaviour hai, koi dummy control nahi.

### Design rules (blueprint se, code mein enforced)
- **Player/team name sirf tab** jab OCR ne actually padha ho. Warna "ek player / ek team" — naam, kill ya event **invent nahi** hota.
- **Low-confidence events suppressed** (default threshold 0.70, elimination 0.80). Dashboard mein "uncertain suppressed" counter dikhta hai.
- **Silence professional hai** — inactivity par silence-tolerance window ke andar casters chup rehte hain.
- **Duplicate guard** — near-identical lines (token Jaccard > 0.75) recent commentary se match par drop.
- **No overlapping speech** — audio queue ek line finish hone ke baad hi agli play karta hai.
- **Emergency stop** — turant mute + queued lines drop.
- **Fresh match = fresh memory** — purani match ka context nayi match mein mix nahi hota; manual corrections audit-logged.

---

## Project structure

```
src/tech_gamer_caster/
  app.py            CasterEngine facade (sab surfaces yahi chalate hain)
  models.py         events, commentary, caster profiles, settings
  config.py         TOML defaults + env-only secrets
  db.py             SQLite: sessions/events/commentary/profiles/logs/audit
  memory.py         MatchMemory + EventValidator
  vision/           Frame, ROI-diff detector, OCR providers (Null/Tesseract/Paddle)
  capture/          ReplaySource (recorded video), ScreenSource (MSS), SyntheticSource
  brain/            Orchestrator + TemplateBrain (Hinglish) + GroqProvider
  audio/            TTS providers (Null/Windows SAPI/Edge) + sequential AudioMixer
  obs_client.py     OBS WebSocket v5 (auth handshake, status, connect test)
  desktop/          PySide6 app — 11 pages (Dashboard … Settings)
  web/              Rehearsal dashboard (stdlib HTTP, engine-backed)
  cli.py            simulate | replay | web | desktop | doctor
config/default.toml shipped defaults (secrets yahan KABHI nahi)
tests/test_core.py  24 unittest cases (stdlib: python -m unittest)
docs/ROADMAP_AND_CHECKLIST.md   milestone status + 20-point release checklist
```

Dependencies core ke liye **zero** hain (stdlib only). Heavy cheezein optional extras mein hain:
`.[desktop,vision,ocr,tts,audio,obs,packaging,dev]`

Windows helpers: `scripts/setup_windows.bat` (one-shot setup), `scripts/build_exe.bat`
(PyInstaller .exe), `scripts/run_desktop.py` / `run_web.py` (bina install ke launch).
PyInstaller spec: `packaging/tech_gamer_caster.spec`.

---

## Secrets & security

- API keys/passwords **source code, TOML, SQLite ya logs mein kabhi nahi**.
- Runtime secrets: environment variables (`GROQ_API_KEY`, `OPENAI_API_KEY`, `ELEVENLABS_API_KEY`, `OBS_PASSWORD`…)
  **ya Settings mein paste ki hui keys** — desktop AI Engine page / web AI card se koi bhi AI key paste karo,
  app provider recognize karke secure store (`config/secrets.local.json`, gitignored — ya OS keyring
  `TECH_GAMER_USE_KEYRING=1` ke saath) mein rakhega. Status mein sirf masked form (`gsk_••••1234`) dikhta hai.
  Details: [docs/AI_PROVIDERS_GUIDE.md](docs/AI_PROVIDERS_GUIDE.md).
  Windows par: System Properties → Environment Variables, ya terminal session mein `setx` (dhyaan: setx ke baad terminal restart).
- DB ki `provider_settings.set_provider_setting()` secret-like keys ko **write karne se mana** karti hai (test-covered).
- Saare logs ek redacting filter se guzarte hain (`gsk_…`, `password=…`, `Bearer …` mask hote hain).
- `config/local.toml`, `.env`, `*.db`, recordings `.gitignore` mein hain.

```powershell
# Windows (PowerShell, current session ke liye)
$env:GROQ_API_KEY = "tumhari-key"
$env:OBS_PASSWORD = "obs-websocket-password"
# phir config mein providers.llm_provider = "groq" (config/local.toml)
```

Groq fail/quota/timeout ho toh us event ke liye automatically **template brain** fallback karta hai — casters kabhi bina wajah chup nahi hote, aur app crash nahi hota.

---

## Tournament-day workflow (Kick stream)

1. Desktop app launch karo → Dashboard par system status check.
2. **Input Manager**: **OBS mode (primary)** — exact scene/source chuno (List OBS dabao, dropdowns real OBS se bharenge), phir Start Capture; Direct Capture (game window/display) aur Replay alag fallback modes hain. Pehle `python -m tech_gamer_caster obs-list` se exact source name confirm kar lo (guide: docs/OBS_INTEGRATION_TEST.md).
3. **OBS Integration**: WebSocket connect; **private OBS recording test** — dono voices recording mein saaf sunai deni chahiye (sirf app mein sun-na kaafi nahi). Audio ko us device par bhejo jo OBS capture karta hai (desktop audio / virtual cable).
4. **Commentators + Commentary Studio**: voices, volumes, Hinglish preset (A play-by-play, B analyst+humour, Haryanvi occasional, unverified OFF).
5. **Audio Studio**: test voice A/B, master volume, TTS provider (Windows offline ya Edge).
6. **Match Control**: tournament/match number set karke naya match start (fresh memory).
7. Dashboard se **START** → events detect → dual commentary OBS mein.
8. Stream ke dauraan Dashboard monitor; koi problem ho toh **Emergency Mute** turant kaam karega.
9. Match end → history auto-save (SQLite `Match History` page).

OBS setup: OBS → Tools → WebSocket Server Settings → enable, port 4455, password set karo → wahi password `OBS_PASSWORD` env mein.

---

## Testing

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v   # 53 tests, stdlib only
python -m tech_gamer_caster doctor                        # deps/provider status
```

Covered: HUD ROI calibration profiles + custom-ROI detection, packaging dry-run/spec, vision ROI-diff (identical frame = no event, kill-feed change = event, kabhi naam invent nahi), validator thresholds, match-memory isolation/dedup, template brain (generic vs verified name, Haryanvi off, muted caster silent), orchestrator (unverified suppress, silence window, cooldown, emergency bypass), audio queue (strict no-overlap ordering, emergency drop), DB round-trip + secret-write rejection, log redaction, OBS auth hash, engine end-to-end, web API.

---

## Honest limitations (blueprint §19)

1. ROI-diff sirf "kill-feed area badla" keh sakta hai; naam/count ke liye OCR (Tesseract/Paddle) chahiye aur uski accuracy game resolution/HUD par depend karti hai.
2. Hinglish pronunciation TTS provider par depend karegi — Windows SAPI ki Hinglish quality Edge/cloud voices se kam ho sakti hai; tournament se pehle test zaroor karo.
3. Cloud AI/TTS ke liye internet + provider quota chahiye (Groq free tier limits).
4. Commentary latency (capture → event → LLM → TTS) live benchmark baaki hai; design target ~2–6s hai, guaranteed nahi.
5. Desktop GUI aur OBS/Kick live routing Windows PC par verify hone baaki hain — checklist dekho: [docs/ROADMAP_AND_CHECKLIST.md](docs/ROADMAP_AND_CHECKLIST.md).

## Roadmap

M0 Foundation ✅ · M1 Desktop UI ✅ (compile-checked, Windows GUI-verify pending) · M2 Input (replay+screen+synthetic, live capture worker pending) · M3 Vision (ROI-diff+OCR hooks) · M4 Memory/Validator ✅ · M5 Brain (template+Groq interface) ✅ · M6 Audio queue+TTS providers ✅ (live voice quality pending) · M7 OBS client ✅ (live routing test pending) · M8 Reliability/rehearsal — recorded-match test aur private OBS recording tumhare PC par hoga.
