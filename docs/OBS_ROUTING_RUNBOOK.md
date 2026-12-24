# OBS Routing Runbook — AI commentary ko OBS recording mein proof karna

> Video input (gameplay frames OBS se lena) is runbook ka hissa nahi hai —
> uske liye dekho **OBS_INTEGRATION_TEST.md** (`obs-list`, exact
> scene/source screenshot capture, reconnect, non-interference proof).
> Ye runbook sirf **audio routing** (commentary voices OBS recording mein)
> ka proof hai. Architecture/audit: **OBS_FIRST_AUDIT.md**.

**Golden rule:** App mein awaaz sunna proof *nahi* hai. Proof hai — **private OBS recording**
playback karne par **dono caster voices** gameplay ke saath clear sunai dena, bina double-echo,
clipping ya overlap ke. Ye runbook wahi test ke liye hai (blueprint §11H, §20 items 15/20).

---

## 1. OBS WebSocket चालू karo (control/status ke liye)
1. OBS → **Tools → WebSocket Server Settings**
2. `Enable WebSocket server` ON, port `4455` (default), **password set karo** (20+ chars, random).
3. App (desktop OBS Integration page, ya web dashboard) mein wahi host/port daalo;
   password **config/SQLite mein save nahi hota** — sirf `OBS_PASSWORD` environment variable se aata hai:
   ```powershell
   $env:OBS_PASSWORD = "tumhara-obs-password"
   ```
4. **Connect / Test OBS** dabao → status mein scene name aana chahiye. Na aaye toh:
   firewall popup allow karo, OBS chal raha hai ya nahi check karo, port galat toh theek karo.

Status live values (scene, streaming?, recording?) app ke OBS checklist mein dikhte hain —
web dashboard: **📡 OBS Routing Checklist → Refresh**, desktop: OBS page → **Refresh Routing Checklist**.

## 2. Audio routing — awaaz OBS tak kaise pahunchegi (3 options, ek choose karo)

Caster voices ko ek **audio output device** par bhejna hai jise OBS capture kare.

### Option A — Desktop/System audio (sabse simple, default)
App ka output = Windows default speakers/headphones. OBS mein **Desktop Audio** source ON rakho.
Sab kuch (game + commentary) stream mein jayega. **Drawback:** agar tumhe khud monitor karna hai
toh game ki awaaz bhi sunegi (normal hai live mein), aur system sounds bhi capture honge.
Caster volumes ko game se alag balance karna mushkil hai, lekin shuruaat ke liye OK.

### Option B — Application Audio (OBS 30+, per-app capture) ⭐ recommended jab available ho
OBS source: **Application Audio** → app/category select karke sirf TECH GAMER app capture karo.
Plus ek alag Desktop Audio game ke liye. Fayda: dono alag faders, game muted bhi commentary capture hoti hai.

### Option C — Virtual Cable (sabse clean control)
1. **VB-Audio Virtual Cable** install karo (free): ye ek virtual playback device banata hai.
2. TECH GAMER app ka output device = `CABLE Input`.
3. OBS mein naya source: **Audio Output Capture** → `CABLE Output` select karo.
4. Is fader ko **Application/Audio** naam do — ab commentary ka volume OBS mein alag se control hoga,
   aur tumhare headphones par game sunai dega bina commentary double hue.
   (Headphone par commentary monitor karni ho toh CABLE Output ko Desktop Audio mein bhi sun sakte ho —
   lekin dhyaan: recording mein sirf ek baar capture ho, loop na bane.)

> **Triple-check:** Ek hi device ko do jagah capture mat karo (double echo). Ek source, ek baar.

## 3. Private recording test (Kick par live jaane se PEHLE — mandatory)
1. App: match start karo, commentary **START**, voices test karo (app mein sunai dena chahiye —
   na sunai de toh pehle §5 troubleshooting).
2. OBS: **Start Recording** (stream *nahi*), 60–90 second record karo
   (ek kill event, ek zone change zaroor aaye — synthetic rehearsal events bhi chal sakte hain).
3. **Test Voice A aur B** dono recording ke dauraan dabao, aur beech mein ek event commentary aane do.
4. Recording **stop karke file play karo** headphones par. Checklist:
   - [ ] Caster A saaf sunai diya? **Caster B alag voice mein** saaf sunai diya?
   - [ ] Koi overlap (dono ek saath) nahi? Koi line Beech mein kati nahi?
   - [ ] Clipping/distortion nahi? (bahut tez awaz = master/A/B volume kam karo)
   - [ ] Delay kitna hai? (event screen par → awaaz tak) — ~2–3 sec tak acceptable, usse zyada ho toh
         LLM/TTS latency dekho (Groq guide) ya template brain try karo (fast, offline).
   - [ ] Hinglish pronunciation samajh aata hai? (Windows SAPI vs Edge compare karo)
5. Koi item fail → volume/routing fix karke **dobara recording**. Sab pass = tab Kick live.

## 4. Live stream ke dauraan
- OBS mein recording/stream indicator + audio meter har waqt dekho — commentary bol rahi ho toh
  us fader ka meter hilna chahiye. Meter na hile = routing/problem, turant check.
- App dashboard par **queue depth** dekho: hamesha bhara queue = commentary pile-up ho raha hai
  (GUI mein frequency/cooldown badhao).
- Problem ho toh **Emergency Mute** (app) turant dabao — stream (OBS) band nahi hoga, sirf AI voices rukengi.
- OBS disconnect ho toh app reconnect option deta hai; AI commentary app mein chalti rahegi,
  OBS wapas connect hote hi routing dobara verify karna.

## 5. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| App mein awaaz hai, recording mein nahi | Routing: app ka output woh device nahi jo OBS capture kar raha | §2 ke hisaab se output device match karo; OBS checklist mein audio input hai ya nahi dekho |
| Recording mein awaaz hai, app mein nahi | App output kisi aur device par hai (headphones unplugged etc.) | Windows Sound settings → default output check; app Audio Studio provider dekho |
| Test button dabाया, bilkul awaaz nahi | TTS provider `null` (simulated) hai — ye default hai! | Audio Studio → provider `windows` (Windows PC) ya `edge` + `.[tts,audio]`; web preview mein Browser Voice toggle ON karo |
| Sirf A sunai deta hai, B nahi (ya vice versa) | Us caster ka mute/volume 0, ya ek hi audio input capture ho raha hai | Commentators page par dono enabled/unmuted check; volumes badhao |
| Double echo / awaaz do baar | Ek hi device do sources mein capture, ya virtual cable loop | Duplicate source hatao; cable output sirf ek jagah |
| Awaaz phat-ti hai (clipping) | Master/caster volume 100% + OBS fader bhi max | App master ~80%, caster ~80–90%, OBS fader peak -12dB ke neeche rakho |
| Bahut delay (5 sec+) | Cloud LLM/TTS latency, ya queue pile-up | Template brain try karo, queue dekho, Groq timeout/model (8B instant fast hota hai) |
| OBS connect nahi hota | WebSocket off / galat password / firewall | Tools→WebSocket settings; `OBS_PASSWORD` env match; pehle localhost test |
| Recording mein commentary peeche hai (lip-sync off) | OBS audio offset | OBS source properties → Audio Offset ms adjust (delay measure karke) |

## 6. Recording test ka record rakho
Har test ke baad `docs/` mein ek note banao (date, provider, volumes, delay measured, pass/fail).
Tournament se pehle wali final recording hi go/no-go decision hai — blueprint §20 item 20.

## Commentary output device (S4)

Commentary audio must reach OBS **without the app UI ever being a stream
source**:

1. In the app (Settings → Audio, or `POST /api/audio/output-device`
   `{action:"select", name:"<device substring>"}`), pick the dedicated
   output device — e.g. a virtual cable (VB-Audio/VoiceMeeter) or the
   device OBS's Application Audio Capture points at.
2. Playback honours the selection (settings > `TGAC_AUDIO_DEVICE` env >
   UI selection > system default); no match = system default + warning,
   never a guessed device.
3. In OBS add Application Audio Capture for this app (or the virtual
   cable input) as an audio source — video stays only your phone-cast
   source. The app window must never be captured as video.
4. No-overlap queue + Emergency Stop are unchanged: emergency clears
   queued lines and mutes immediately, regardless of device.
5. If no audio backend is installed, device listing says so honestly
   (`pip install -e ".[audio]"`) instead of showing an empty list.
