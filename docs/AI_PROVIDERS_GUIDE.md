# AI Providers Guide — koi bhi AI key paste karo, app khud recognize karega

Sirf Groq nahi. Settings mein **koi bhi AI provider ki key paste karo** — app prefix se
provider pehchanta hai, sahi endpoint + model bhar deta hai, key ko secure store mein
rakhta hai, aur wahi provider commentary brain ban jata hai. Template brain hamesha
fallback hai, isliye galat/band provider par bhi commentary rukti nahi.

## Key paste karke recognize karwana (2 tareeke)

**Desktop app:** AI Engine page → provider dropdown (ya Auto) → key field mein paste →
**🔑 Paste, Recognize & Save Key**. App batayega: recognized provider, masked key (`gsk_••••1234`),
active brain. Phir **Test Connection** se live check.

**Web dashboard:** 🤖 AI Provider Settings card → key paste → **Paste, Recognize & Save Key**.

**CLI demo (sirf recognition check, key save nahi hoti):**
```bash
python -m tech_gamer_caster ai-providers --sample-key "sk-or-v1-...."
```

## Kaunsi key kis provider ki pehchani jati hai

| Key prefix | Recognized provider | Endpoint (preset) |
|---|---|---|
| `gsk_…` | Groq | `api.groq.com/openai/v1` |
| `sk-…`, `sk-proj-…` | OpenAI | `api.openai.com/v1` |
| `sk-or-v1-…` | OpenRouter | `openrouter.ai/api/v1` |
| `AIza…` | Google Gemini | `generativelanguage.googleapis.com/v1beta/openai` |
| `sk-ant-…` | Anthropic Claude | `api.anthropic.com/v1` (OpenAI-compat) |
| koi aur `sk-…`/random | Custom (OpenAI-compatible) | tumhara Base URL daalna hoga |

Sab providers ek hi OpenAI-compatible chat-completions client par chalte hain —
isliye **DeepSeek, Together, LM Studio, llama.cpp server, ya koi bhi `…/v1/chat/completions`
wala endpoint** Custom preset + apna Base URL + model daalkar chal jayega.

**Ollama (local, bina key):** provider `ollama` choose karo, Base URL default
`http://localhost:11434/v1`, model jaise `llama3.1` / `qwen2.5:7b`.
Pehle Ollama app install karke model pull karo (`ollama pull llama3.1`), phir app mein
provider ollama set karo — internet/key ki zaroorat nahi, commentary tumhare laptop par hi banti hai.

## Key kahan save hoti hai (security)
1. **Environment variable** sabse pehle (e.g. `GROQ_API_KEY`, `OPENAI_API_KEY`…) — developer-friendly.
2. **OS keyring** — `TECH_GAMER_USE_KEYRING=1` + `pip install -e ".[security]"` (Windows Credential Manager).
3. **Settings file** `config/secrets.local.json` — **.gitignore mein hai, repo mein kabhi nahi jayegi**
   (test se verify: file mein key daalne ke baad bhi `git status` clean rehta hai).

Key **kabhi** inme nahi jati: TOML config, SQLite, logs (redactor masked karta hai), UI status
(sirf `gsk_••••1234` dikhta hai), ya is repo mein. Galti se key kahin paste ho gayi ho toh
provider console se **rotate** (nayi banao) karna hi sahi tareeka hai.

Non-secret settings (provider, model, base URL) desktop AI Engine page ke
**Save Settings** se `config/local.toml` mein save hoti hain — wo file share karna safe hai.

## Model compare karna (kaunsa provider/model best hai?)
```bash
python -m tech_gamer_caster groq-test --dry-run   # pehle template baseline (bina key)
GROQ_API_KEY=... python -m tech_gamer_caster groq-test --models llama-3.3-70b-versatile,llama-3.1-8b-instant --out compare.json
```
Poori details: [GROQ_GUIDE.md](GROQ_GUIDE.md) (harness ka scorecard, name-leak checks, decision rule).

---

# Realistic Voice Guide — robotic awaaz se aage

Browser ki built-in awaaz (speechSynthesis) robotic lagti hai — wo sirf **web preview fallback** hai.
Asli human-jaisi awaaz ke liye 3 raste hain, teenon app mein built-in:

| Provider | Quality | Internet | Key/Cost | Setup |
|---|---|---|---|---|
| **ElevenLabs** (cloud) | Sabse realistic, Hinglish natural | Haan | API key (Settings se paste), usage-based paid/free credits | AI Engine page → ElevenLabs key paste; Commentators page par har caster ki `voice_id` (e.g. Rachel `21m00Tcm4TlvDq8ikWAM`, Adam `pNInz6obpgDQGcFmaJgB`); Audio Studio → provider `elevenlabs`; multilingual model Hindi bhi saaf bolta hai |
| **Piper** (offline neural) | Bahut natural, Edge jaisi | Nahi (ek baar download) | Free, koi key nahi | `scripts\download_piper_voice.bat` — binary + Hindi/English voice `.onnx` download karega; Audio Studio mein voice path set karke provider `piper` |
| **Edge Neural** (Microsoft) | Natural neural voices (hi-IN Madhu/Swara) | Haan (free) | Key nahi | `pip install -e ".[tts,audio]"` → provider `edge` |
| Windows SAPI | Robotic-ish | Nahi | Free | Provider `windows` (baseline) |

**Tournament recommendation:** Internet stable hai toh **ElevenLabs** (test karke voice choose karo —
ek hi voice dono casters par mat rakho, A/B alag voice IDs do). Internet ka risk hai toh **Piper offline**
backup ready rakho (ek click provider change). Dono test karke private OBS recording mein sunna hi final proof hai
([OBS_ROUTING_RUNBOOK.md](OBS_ROUTING_RUNBOOK.md)).

**Voice test checklist:** Test Voice A/B dabao → awaaz aani chahiye. Na aaye toh dashboard ki
`voice_hint` padho — wo exactly batati hai kya missing hai (key nahi, voice file nahi, playback backend nahi).
