# Kokoro-82M Setup (local offline neural TTS)

Status: **provider implemented + mocked tests pass; real inference and
voice quality UNVERIFIED until run on the user's Windows PC** (the
sandbox cannot reach HuggingFace or run torch). Kokoro is an *additional*
provider — ElevenLabs, Piper, Edge and Windows SAPI are untouched, and
Kokoro is **not** the default.

## ⚠️ Python version requirement (read first)

Verified against PyPI metadata (Dec 2026): `kokoro 0.9.4` and
`misaki 0.9.4` declare **Python >=3.10,<3.13**. On Python 3.14.10,
`pip install kokoro` fails with a requires-python error (torch itself
has cp314 wheels, but kokoro/misaki block installation).

**Supported path: Python 3.12.** `scripts\install_kokoro.bat` picks
`py -3.12` when available, creates `.venv`, installs, and downloads the
model. Do not use `--ignore-requires-python`.

## Install (Windows, one script)

```bat
scripts\install_kokoro.bat
```

That runs: Python-version check → venv → `pip install -e ".[kokoro,audio]"`
→ `scripts\download_kokoro.py` (downloads `hexgrad/Kokoro-82M` ≈330MB
into `models\kokoro\` — gitignored — and verifies the published v1.0
SHA256 `496dba11…` + default voice packs).

Also install **espeak-ng** (misaki fallback; `.msi` from
https://github.com/espeak-ng/espeak-ng/releases).

Manual equivalent:

```bat
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -e ".[kokoro,audio]"
python scripts\download_kokoro.py
```

## Configure the app

In Settings → Audio Studio choose **kokoro**, and in config `[audio]`:

```toml
kokoro_model_path = "models/kokoro"   # local copy (offline) — or "hexgrad/Kokoro-82M" (HF cache)
kokoro_voices_path = ""               # optional dir of <voice>.pt packs
kokoro_device = "auto"                # auto = CUDA if available else CPU; or cpu/cuda
kokoro_roman_hinglish_normalize = false
```

Per-caster voices: set `kokoro_voice_id` on Caster A/B
(defaults: A=`af_heart`, B=`am_michael`; Hindi defaults `hf_alpha` /
`hm_omega`).

## Generate + measure the demo samples

```bat
.venv\Scripts\python scripts\kokoro_demo.py
rem add --normalize to test Roman Hinglish via the Hindi pipeline
```

Writes `data\kokoro_demo\` (gitignored): `caster_a.wav`, `caster_b.wav`,
`hindi.wav`, `english.wav`, `hinglish.wav` + `kokoro_demo_report.json`
with init/first-audio/generation times, duration, real-time factor,
CPU RAM and GPU memory. **Listen and judge quality yourself** — numbers
measure speed only.

## Hindi / Hinglish honesty box

- Hindi = Kokoro lang `'h'`, Devanagari-oriented. Voices `hf_alpha`,
  `hf_beta`, `hm_omega`, `hm_psi` are grade C with minutes-level
  training data (official VOICES.md) — expect limitations.
- Roman-script Hinglish is **not** native Kokoro input support. The
  optional normalization (`kokoro_roman_hinglish_normalize`) converts
  common Roman-Hindi words to Devanagari while preserving verified
  player/team names, English words and gaming terms exactly. It is a
  dictionary assist, not transliteration, and its quality is
  **unverified until the listening test above**.
- If Hinglish sounds unnatural, the honest options are: English
  pipeline for Roman text, normalization on, or stay on
  ElevenLabs/Piper for Hinglish lines. The app will not pretend otherwise.

## Licences

| Component | Licence |
|---|---|
| `kokoro` package | Apache-2.0 |
| Kokoro-82M weights | Apache-2.0 |
| `misaki` (G2P, by hexgrad) | Apache-2.0 |
| PyTorch / transformers | BSD-3 / Apache-2.0 |
| espeak-ng (system tool, not bundled) | GPL-3.0 |

Model weights, voice packs and generated demo audio stay local
(gitignored: `models/kokoro/`, `data/kokoro_demo/`, `*.pth`).

## Packaging note

The PyInstaller spec does not bundle torch/kokoro by default (huge).
A frozen exe built without `.[kokoro]` in the build env will route
Kokoro failures to the Piper fallback with a logged reason — same
honest-degradation pattern as the screenshot/OCR extras.
