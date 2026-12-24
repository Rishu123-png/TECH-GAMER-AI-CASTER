# HUD ROI Calibration Guide — kill-feed detection ko apni screen par tune karo

**Problem:** Har streamer ka resolution aur Free Fire HUD-edit alag hota hai. Default ROIs
(killfeed top-right, player-count top-left, zone top-centre) sirf *starting guess* hain.
Agar kill-feed ROI galat jagah hai, toh AI asal popups miss karega ya camera movement par
galat events fire karega. Calibration = recorded match par measure karke sahi ROI + threshold nikaalna.

---

## Concepts (30 second mein)

- **ROI** = `(x0, y0, x1, y1)` frame ke fractions (0..1). `0.62, 0.02, 0.99, 0.30` matlab
  frame ke right side top area. Fractions hain, isliye 1080p par tune kiya profile 720p par bhi chalega.
- **Diff** = do consecutive frames mein ROI ka mean pixel change (0..1).
- **Threshold** = diff isse zyada hua toh "kill-feed badla" event. Idle gameplay (camera sway,
  particles) ka diff chhota hota hai; asli popup ka bada. Threshold inke *beech* hona chahiye.

## Step 1 — Current layout dekho (bina deps ke)

```bash
python -m tech_gamer_caster roi-map
```
ASCII map mein `K`=killfeed, `P`=player_count, `Z`=zone dikhega. Apne HUD se compare karo:
kill-feed popups asal mein kahan aate hain? (Spectrum/observer view mein position badal sakti hai —
jis view mein stream karoge, usi par tune karo.)

## Step 2 — Recording par calibration chalao

```bash
pip install -e ".[vision]"
python -m tech_gamer_caster calibrate --file match.mp4
# zyada lambi recording ho toh: --frames 600  (sampled frames ki limit)
```

Output example (synthetic):
```
ROI              median      p95      max
killfeed         0.0000     0.4591   0.4591
player_count     0.0000     0.0000   0.0000
zone             0.0000     0.1961   0.1961
suggested killfeed_diff_threshold = 0.0200
detector timeline with suggested threshold: 16 event(s)
  frame    6  kill_feed_change  conf=0.95
  ...
```

**Padhna kaise hai:**
- `median` = idle noise level (zyadaatar frames "kuch nahi hua")
- `p95/max` = busy moments (asli popups/fights)
- Suggested threshold = `median × 2.5 + 0.02`, clamp 0.02..0.25.

**Red flags:**
- Timeline har kuch frames par fire ho raha hai → threshold bahut kam hai *ya* ROI
  camera-movement wali jagah (centre/minimap) pakad raha hai. Threshold badhao, ROI chhota/kinare par karo.
- Timeline khaali hai jabki recording mein kills dikhe → ROI galat jagah hai (popup kahin aur aata hai)
  ya threshold zyada hai. ROI ko asli popup position par lao.
- `player_count` ROI ka median zyada hai → wahan animation/minimap hai; ROI sirf number wale hisse par shrink karo (OCR isi par chalega).

## Step 3 — Profile save karo

```bash
python -m tech_gamer_caster calibrate --file match.mp4 --out config/local.toml
```
Ye ready-to-paste TOML likhta hai:
```toml
[vision]
killfeed_diff_threshold = 0.0850
[vision.rois]
killfeed = [0.6200, 0.0200, 0.9900, 0.3000]
player_count = [0.0100, 0.0200, 0.2000, 0.1400]
zone = [0.3500, 0.0200, 0.6200, 0.1600]
```
App start par `config/local.toml` auto-load hota hai. Galat profile ho toh file delete kar do — defaults par wapas.

## Step 4 — Verify karo (acceptance)

```bash
python -m tech_gamer_caster replay --file match.mp4
```
Checklist: events sirf fights/kills par fire hue? False positives (camera pan par kill) hain toh
threshold +0.02 badhao aur dobara chalao. **2–3 iterations normal hain** — ek baar mein perfect nahi aata.

## Dashboards se live tuning (restart nahi chahiye)

- **Desktop app → Input Manager → HUD ROI Calibration:** killfeed/player_count/zone ke
  x0/y0/x1/y1 sliders + threshold, "Apply" dabate hi detector reset ke saath live apply.
  Galat value daali toh engine reject karke purani working profile rakhta hai.
- **Web rehearsal dashboard → 🎯 HUD ROI Calibration:** killfeed ROI + threshold slider,
  "Analyze Synthetic Frames" rehearsal stats dikhata hai.
- Har calibration change SQLite audit log mein save hota hai (`roi_recalibrated`).

## Synthetic rehearsal (koi recording nahi hai abhi?)

```bash
python -m tech_gamer_caster calibrate --synthetic --frames 60
```
Ye built-in synthetic frames par pipeline samjhane ke liye hai — **asli setting isse nahi banti**,
kyunki synthetic HUD asal game jaisa nahi. Final tuning hamesha real recording par hi karo.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Bahut zyada false kill events | Threshold kam / ROI centre mein | Threshold badhao; ROI ko screen kinare (kill-feed actual jagah) par shrink karo |
| Kills miss ho rahe hain | ROI galat jagah / threshold zyada | Recording mein popup position dekho, ROI wahan lao; threshold p95-based rakho |
| Zone events galat time par | Zone banner ROI galat | Banner asal mein jahan dikhta hai wahi ROI rakho, ya zone diff zyada sensitive hai toh threshold badhao |
| Player count kabhi nahi aata | OCR band hai (default NullOCR) | Tesseract/PaddleOCR install karo — ROI diff se count *nahi* padha ja sakta, ye OCR ka kaam hai |
| 4K par sab bigda hua | ROI pixels mein socha tha | Nahi — fractions use hote hain; phir bhi 4K HUD layout alag ho sakta hai, recalibrate karo |
