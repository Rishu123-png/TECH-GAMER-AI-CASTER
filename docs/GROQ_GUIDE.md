# Groq Guide — model compare, key setup, fallback samajhna

Template brain (offline) hamesha kaam karta hai. Groq live mode uska *upgrade* hai —
better Hinglish variety ke liye. Ye guide usi ko safely on aur compare karne ke liye hai.

## 1. API key banao aur set karo (code mein KABHI nahi)
1. https://console.groq.com → API Keys → create key.
2. Windows (PowerShell, sirf is session ke liye):
   ```powershell
   $env:GROQ_API_KEY = "gsk_..."   # apni key
   ```
   Permanent rakhna ho toh Windows Settings → System → Environment Variables mein user variable banao.
   **Key ko `.toml`, `.py`, SQLite ya git mein kabhi mat likho** — repo mein sirf env var ka *naam* aata hai.
   Galti se commit ho gayi toh key turant rotate (nayi banao, purani delete) karo.
3. `config/local.toml` mein provider on karo:
   ```toml
   [providers]
   llm_provider = "groq"
   llm_model = "llama-3.3-70b-versatile"
   ```

## 2. Pehle dry-run, phir live compare
```bash
# Bina network/key — template baseline scoring samjho:
python -m tech_gamer_caster groq-test --dry-run

# Live: do models compare karo (key env mein honi chahiye)
python -m tech_gamer_caster groq-test --models llama-3.3-70b-versatile,llama-3.1-8b-instant --out compare.json
```
Harness 5 fixed *verified* scenarios chalata hai (generic kill, naam-wala verified kill, zone,
final zone, booyah) aur har model ke liye deta hai: **latency (ms), Hinglish coverage, invented-name
leaks, speakers valid?**, aur har scenario ki asli lines. JSON report save hota hai review ke liye.

**Decision rule:** (1) **Zero name leaks** — model jo naam invent kare use mat choose karo,
chahe kitna fast ho. (2) Speakers valid (A play-by-play, B reaction). (3) Phir latency:
live commentary mein 8B-class model aksar 70B se tezi se jawab deta hai; Hinglish quality
kaano se compare karo (numbers se nahi).

## 3. Output quality checks (harness kya pakadta hai)
- **Name leak:** agar event mein koi verified naam nahi, toh line mein Capitalised proper-name
  (sentence ke beech mein) = leak count. Verified-naam wale scenario mein wahi naam allowed hai.
- **Hinglish coverage:** Roman-Hindi words ka ratio — pure English technical jawab score nahi karega.
- **Repetition:** recent line se >75% similar = duplicate flag.
- **Fallback note:** network/quota/timeout/malformed JSON par GroqProvider **us event ke liye
  template brain** par gir jata hai (log mein warning). Harness mein ye lines template-quality
  dikhengi — latency spike + warning log dekho toh samajh jao fallback hua.

## 4. Limits & latency samajhna
- Groq free tier par **requests/minute aur tokens/day ki limits** hoti hain. Tournament ke dauraan
  quota khatam = template fallback (commentary rukegi nahi, style simple ho jayegi). Log monitor karo.
- End-to-end delay = capture (0.5s) + vision + LLM (model/network) + TTS. Recorded rehearsal mein
  measure karo; 2–6 sec design target hai, guarantee nahi (blueprint §14).
- `llm_timeout_sec` (default 8) aur `llm_max_retries` (1) config se tune hote hain. Timeout zyada
  rakha toh purani commentary late aayegi — behtar hai chhota timeout + template fallback.

## 5. Troubleshooting
| Symptom | Check |
|---|---|
| "GROQ_API_KEY set nahi hai" | Env var usi terminal/session mein set kiya jahan app chal raha hai? Desktop app GUI se khola hai toh system env var banao (session var GUI ko nahi milta) |
| Hamesha template jaisi lines | `llm_provider` config mein `groq` hai? Log mein "Groq call failed" dekho (quota/model naam galat?) |
| 401/403 error | Key galat/rotate hui hai — nayi key env mein daalo |
| 429 / quota | Free-tier limit — kuch der ruko, ya chhota model (8B instant) use karo (kam tokens) |
| Model not found | Model id spellings Groq console se copy karo; `--models` se apni list do |
| Lines mein fake naam | Us model ko reject karo (harness leak count) — prompt already strict hai, model phir bhi invent kare toh template safer hai us event type ke liye |

## 6. Suggested tournament config
- Rehearsal: template brain (deterministic, free).
- Live (decide harness ke baad): fast model + timeout 6s + retries 1.
- Internet/groq down ho jaye toh bhi show chalega: template brain + Windows SAPI TTS = fully offline path.
