"""Kokoro-82M demonstration: generate the five listening samples + measure.

  .venv\Scripts\python scripts\kokoro_demo.py [--device auto|cpu|cuda]
      [--normalize] [--out data/kokoro_demo] [--model-path models/kokoro]

Outputs (gitignored demo dir):
  caster_a.wav / caster_b.wav   — different voices per caster
  hindi.wav                     — Devanagari Hindi (Hindi pipeline/voices)
  english.wav                   — plain English
  hinglish.wav                  — Roman Hinglish commentary line
  kokoro_demo_report.json       — timings/RTF/memory per sample

Nothing is played automatically — listen to the WAVs yourself. Voice
quality (especially Roman Hinglish) must be judged by ear; this script
only measures speed/memory, it cannot certify naturalness.

Prereqs: scripts\\install_kokoro.bat (Python 3.12 venv + model download)
and espeak-ng installed. Exit 2 = environment not ready (see message).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tech_gamer_caster.audio.kokoro_tts import KokoroTTSProvider  # noqa: E402
from tech_gamer_caster.models import CasterProfile, default_casters  # noqa: E402

SAMPLES = [
    ("caster_a.wav", "A",
     "Welcome back to the arena! The zone is shrinking and forty-eight players remain."),
    ("caster_b.wav", "B",
     "And look at this rotation — ShadowFox is holding the compound edge perfectly."),
    ("hindi.wav", "A",
     "ज़ोन सिकुड़ रहा है और अब उनचालीस खिलाड़ी बचे हैं, जबरदस्त मुकाबला जारी है।"),
    ("english.wav", "B",
     "This is the grand final. One knock now could completely change the momentum of this lobby."),
    ("hinglish.wav", "A",
     "ShadowFox ne kamaal kar diya, RahulVerma ab knock ho gaya hai "
     "aur zone bhi chhota hota ja raha hai!"),
]


def _rss_mb() -> float | None:
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / 1e6, 1)
    except Exception:
        pass
    try:
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except Exception:
        return None


def _gpu_mem_mb() -> float | None:
    try:
        import torch
        if torch.cuda.is_available():
            return round(torch.cuda.max_memory_allocated() / 1e6, 1)
    except Exception:
        pass
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default="data/kokoro_demo")
    ap.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    ap.add_argument("--model-path", default="models/kokoro")
    ap.add_argument("--normalize", action="store_true",
                    help="route Roman Hinglish through the Hindi pipeline (Devanagari normalization)")
    args = ap.parse_args(argv)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    casters = default_casters()
    casters["A"].kokoro_voice_id = os.environ.get("TGAC_KOKORO_VOICE_A", "")
    casters["B"].kokoro_voice_id = os.environ.get("TGAC_KOKORO_VOICE_B", "")

    provider = KokoroTTSProvider(
        model_path=args.model_path, device=args.device,
        normalize_roman_hinglish_enabled=args.normalize,
        out_dir=str(out_dir))
    report = {"device_setting": args.device,
              "normalize_roman_hinglish": args.normalize,
              "model_path": args.model_path, "samples": []}
    print(f"Kokoro demo — device={args.device} normalize={args.normalize} "
          f"model={args.model_path}\n")

    ok_all = True
    for filename, caster_id, text in SAMPLES:
        profile = casters[caster_id]
        t0 = time.time()
        out = provider.synthesize(text, profile)
        wall = round((time.time() - t0) * 1000, 1)
        if out is None:
            ok_all = False
            print(f"[FAIL] {filename}: {provider.last_error}")
            report["samples"].append({"file": filename, "ok": False,
                                      "error": provider.last_error})
            continue
        # synthesize() writes a timestamped name; rename to the sample name.
        target = out_dir / filename
        if out != target:
            out.replace(target)
        st = dict(provider.last_stats)
        st.update({"file": filename, "caster": caster_id,
                   "wall_ms": wall, "rss_mb": _rss_mb(), "gpu_mem_mb": _gpu_mem_mb(),
                   "text": text, "ok": True})
        report["samples"].append(st)
        print(f"[OK]   {filename:<14} voice={st.get('voice'):<12} lang={st.get('lang_code')} "
              f"init={st.get('init_ms')}ms first={st.get('first_audio_ms')}ms "
              f"gen={st.get('generation_ms')}ms dur={st.get('duration_sec')}s "
              f"rtf={st.get('real_time_factor')} device={st.get('device')}")
        if st.get("normalized"):
            print("       (Roman Hinglish normalized to Devanagari for this line)")

    report_path = out_dir / "kokoro_demo_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nReport: {report_path}")
    print("Listen to the WAVs and judge: English / Hindi / Roman Hinglish separately.")
    if not ok_all:
        print("\nEnvironment not ready or synthesis failed — see docs/KOKORO_SETUP.md "
              "(Python 3.12 venv, model download, espeak-ng).", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
