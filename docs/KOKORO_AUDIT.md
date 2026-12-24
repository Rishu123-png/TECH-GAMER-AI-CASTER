# Kokoro-82M Integration — Phase 0 Audit

Date: 2026-12-24 · Baseline: `056ba70` (199 tests) · Branch: `arena/0aebae33-tech-gamer-ai-caster`
Sources: official repo `hexgrad/kokoro`, model card `hexgrad/Kokoro-82M`, PyPI metadata (checked live).

## Existing architecture (audit findings)

| Area | Finding |
|---|---|
| `audio/tts.py` | `TTSProvider` ABC: `speak(text, profile, master_volume) -> bool`, blocks until done. Providers: Null, WindowsSAPI, Edge, ElevenLabs, Piper. `build_tts_provider(name, …)` factory + `tts_diagnostics(name)` hints. ElevenLabs→Piper fallback chain already exists. |
| `audio/queue.py` | `AudioMixer` speaks on a dedicated `tts-queue` worker thread, strictly sequential (no overlap), emergency stop clears queue. **UI thread never speaks** — a new provider only implements `speak()`. |
| `audio/devices.py` + `play_audio_file` | Playback resolves the S4 output device (settings > env > UI > default) and passes `device=` to sounddevice. Any provider that writes a wav/mp3 and calls `play_audio_file` inherits device routing for free. |
| `models.py` | `AudioSettings.tts_provider` string + per-provider fields (`piper_voice_path`, `elevenlabs_model`, credit budget…); `CasterProfile` has per-caster `voice_id` (Edge), `elevenlabs_voice_id/stability/similarity`. **No `kokoro_*` fields yet.** |
| `config.py` / `default.toml` | `[audio]` section applied generically (`section("audio", …)`); `save_local` writes non-secret audio fields explicitly — new fields must be added there + in `default.toml` comments. |
| `app.py` | `rebuild_tts()` constructs provider via factory (must stay cheap/lazy — no model load at startup); `set_tts_provider()` persists live switch; snapshot exposes `tts_provider`/`tts_simulated`; `test_audio(caster)` speaks a demo line. |
| UI | Web: `dashboard.html` `#ttsProvider` select (null/windows/edge/elevenlabs/piper) → `POST /api/tts/provider`. Desktop: Audio Studio page (`main_window.py`) mirrors with `tts_combo`. Adding `kokoro` = one option in each + diagnostics hint. |
| Packaging | `tech_gamer_caster.spec` hiddenimports only `main_window` + `web.server`; lazy provider imports are found by PyInstaller analysis, but a `kokoro` entry must be added carefully (heavy deps — see Phase 3 note: keep optional, document). |
| Tests | `test_ai_providers_voice2` (ElevenLabs/Piper fake transports), `test_credits` (budget/fallback), `test_audio_devices` (playback routing), `test_voice_capture_groq_obs`. Pattern: injectable transport/factory, no real network/GPU. Kokoro tests will follow the fake-pipeline pattern. |

## Kokoro facts (verified, not assumed)

- Package `kokoro 0.9.4` (Apache-2.0); weights `hexgrad/Kokoro-82M` v1.0 (Apache-2.0;
  model SHA256 `496dba118d1a58f5f3db2efc88dbdc216e0483fc89fe6e47ee1f2c53f18ad1e4`).
- Main deps: `huggingface-hub, loguru, misaki[en]>=0.9.4, numpy, torch, transformers`.
  Plus system **espeak-ng** (misaki English OOD fallback; Windows `.msi` from espeak-ng releases).
- API: `KPipeline(lang_code='a'|'b'|'e'|'f'|'h'|'i'|'j'|'p'|'z', repo_id=…, device=…)`,
  `pipeline(text, voice='af_heart'|tensor, speed=1.0)` yields `(graphemes, phonemes, audio_chunk)`,
  audio at **24000 Hz**. Voice `.pt` packs can be loaded directly (`torch.load(..., weights_only=True)`).
- Languages: a=American, b=British, e=Spanish, f=French, **h=Hindi**, i=Italian,
  j=Japanese (`misaki[ja]`), p=Brazilian Portuguese, z=Mandarin (`misaki[zh]`).
- Hindi voices (all grade C, only minutes of training data — thin):
  `hf_alpha` (F), `hf_beta` (F), `hm_omega` (M), `hm_psi` (M).
  Hindi pipeline is Devanagari-oriented (misaki `en` G2P + espeak `hi` fallback).
- Known quality caveats from VOICES.md: voices degrade on very short utterances
  (<10–20 tokens) and rush on very long ones (>400 tokens). Our commentary lines
  are short — listening evaluation required, claims withheld until then.

## ⚠️ Python compatibility verdict (the 3.14 question)

- `kokoro 0.9.4`: **requires_python `>=3.10,<3.13`** → pip **refuses** on Python 3.14.10.
- `misaki 0.9.4`: `>=3.8,<3.13` → same block.
- `torch 2.16.0`: `>=3.11`, cp314 wheels exist — irrelevant while kokoro/misaki metadata block.
- `transformers` (5.x line): `>=3.11` fine.
- **Conclusion:** on the user's Python 3.14.10, `pip install kokoro` will fail with a
  `requires-python` error. Supported path today: **Python 3.12 venv** for Kokoro
  (install script detects ≥3.13 and explains, offers to create/use a 3.12 venv).
  Do NOT use `--ignore-requires-python` as the documented path (misaki/torch ABI risk).
  Revisit when kokoro ships a release allowing ≥3.13.

## GPU verdict

Nothing assumed from the RTX 3050's mere existence: provider resolves
`auto → cuda if torch.cuda.is_available() else cpu`, catches CUDA init failures and
retries on CPU with a logged reason. Real GPU inference on the user's Windows is
**unverified** until the demo script runs there (Phase 5).

## Sandbox limits (honest constraints for this session)

- Sandbox Python 3.11.2, no torch/numpy/PySide6, and outbound network cannot reach
  huggingface.co → **real Kokoro weights cannot be downloaded or run here**.
  Phase 5 samples therefore cannot be generated in this environment; instead a
  deterministic demo script (`scripts/kokoro_demo.py`) generates the exact five
  samples + measurements on the user's Windows with one command.
- CI tests use a mocked KPipeline (same injectable-factory pattern as ElevenLabs).

## Integration plan (extend-only, per constraints)

1. `audio/kokoro_tts.py`: `KokoroTTSProvider` — lazy per-language pipeline cache,
   per-caster voice (`CasterProfile.kokoro_voice_id`), device auto/CPU fallback,
   stdlib WAV writer (no soundfile dependency needed for playback path),
   `last_stats` for demo measurements, Piper fallback via factory wiring.
2. `audio/hinglish_text.py`: optional Roman-Hinglish → Devanagari dictionary
   normalization (off by default; only exact common-word tokens replaced;
   names/gaming terms/Devanagari untouched). Quality unverified until listening.
3. Settings: `AudioSettings.kokoro_model_path/voices_path/device/roman_hinglish_normalize`;
   `CasterProfile.kokoro_voice_id`; `default.toml` + `save_local`.
4. Factory + diagnostics in `tts.py`; snapshot untouched contract (provider name flows through).
5. pyproject extra `kokoro = ["kokoro>=0.9.4", "soundfile"]` (optional),
   `scripts/install_kokoro.bat`, `scripts/download_kokoro.py` (integrity vs published SHA),
   `models/kokoro/` + demo dir gitignored.
6. UI: `kokoro` option in web select + desktop Audio Studio combo; diagnostics hint.
7. Tests: `tests/test_kokoro.py` mocked-pipeline suite + full regression.
   ElevenLabs/Piper/S1 name-safety paths untouched.
