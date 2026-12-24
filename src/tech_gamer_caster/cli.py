"""CLI entry point.

  python -m tech_gamer_caster simulate          # offline rehearsal, template brain
  python -m tech_gamer_caster replay --file match.mp4
  python -m tech_gamer_caster web --port 8080   # rehearsal dashboard (preview)
  python -m tech_gamer_caster desktop           # PySide6 Windows app
  python -m tech_gamer_caster doctor            # environment/provider checks
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time

from .app import CasterEngine
from .capture.base import CaptureError
from .capture.replay import ReplaySource
from .capture.screen import SyntheticSource
from .config import AppConfig
from .logging_setup import get_logger

log = get_logger(__name__)


def _engine(args) -> CasterEngine:
    cfg = AppConfig.load(getattr(args, "config", None))
    return CasterEngine(cfg, db_path=args.db or cfg.db_path)


def cmd_simulate(args) -> int:
    engine = _engine(args)
    engine.start_match(args.tournament, "Simulation rehearsal", 1)
    engine.start()
    engine.set_input_status({"name": "synthetic (SIMULATION)", "connected": True})
    print("SIMULATION MODE — synthetic frames, template brain, simulated voice. No real gameplay/audio.")
    src = SyntheticSource(frames_total=args.frames, killfeed_every=args.killfeed_every,
                          sample_interval_sec=args.interval)
    shown = 0
    try:
        for frame in src.frames():
            engine.process_frame(frame)
            lines = engine.snapshot()["recent_commentary"]
            while shown < len(lines):
                ln = lines[shown]
                print(f"[{ln['speaker']}] {ln['text']}")
                shown += 1
            time.sleep(0.01)
    except CaptureError as exc:
        print(f"capture error: {exc}", file=sys.stderr)
        return 2
    finally:
        time.sleep(0.5)
        print(json.dumps(engine.snapshot()["memory"], indent=2))
        engine.end_match()
        engine.close()
    return 0


def cmd_replay(args) -> int:
    engine = _engine(args)
    engine.start_match(args.tournament, args.match_name, args.match_number)
    engine.start()
    src = ReplaySource(args.file, sample_interval_sec=args.interval)
    engine.set_input_status(src.status())
    print(f"REPLAY MODE — processing {args.file} (events are detected, names only if OCR reads them)")
    try:
        for frame in src.frames():
            engine.process_frame(frame)
    except CaptureError as exc:
        print(f"capture error: {exc}", file=sys.stderr)
        engine.close()
        return 2
    snap = engine.snapshot()
    print(json.dumps(snap["memory"], indent=2))
    engine.end_match()
    engine.close()
    return 0


def cmd_web(args) -> int:
    from .web.server import serve
    engine = _engine(args)
    serve(engine, host=args.host, port=args.port)
    return 0


def cmd_desktop(args) -> int:
    if importlib.util.find_spec("PySide6") is None:
        print("PySide6 is not installed. Install the desktop extra:\n  pip install -e .[desktop]\n"
              "On Windows this launches the TECH GAMER AI CASTER desktop app.", file=sys.stderr)
        return 2
    from .desktop.main_window import main as desktop_main
    engine = _engine(args)
    return desktop_main(engine)


def cmd_doctor(args) -> int:
    checks = {}
    for mod, label in [("PySide6", "desktop UI"), ("cv2", "OpenCV vision"),
                       ("mss", "screen capture"), ("PIL", "Pillow"),
                       ("websockets", "OBS websocket"), ("edge_tts", "Edge TTS"),
                       ("sounddevice", "audio playback"), ("paddleocr", "PaddleOCR")]:
        checks[label] = importlib.util.find_spec(mod) is not None
    cfg = AppConfig.load(getattr(args, "config", None))
    print("TECH GAMER AI CASTER — doctor")
    print(f"  python            : {sys.version.split()[0]}")
    print(f"  platform          : {sys.platform}")
    print(f"  llm_provider      : {cfg.providers.llm_provider} (model {cfg.providers.llm_model})")
    print(f"  GROQ_API_KEY set  : {bool(cfg.groq_api_key)} (from environment only, never logged)")
    print(f"  OBS_PASSWORD set  : {bool(cfg.obs_password)}")
    print(f"  tts_provider      : {cfg.audio.tts_provider}")
    print(f"  db_path           : {cfg.db_path}")
    for label, ok in checks.items():
        print(f"  {'OK ' if ok else 'MISSING'} {label} ({'installed' if ok else 'optional extra not installed'})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tech-gamer-caster")
    p.add_argument("--config", default=None)
    p.add_argument("--db", default=None, help="SQLite path (default from config)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("simulate", help="offline synthetic rehearsal")
    s.add_argument("--frames", type=int, default=40)
    s.add_argument("--killfeed-every", type=int, default=8)
    s.add_argument("--interval", type=float, default=0.05)
    s.add_argument("--tournament", default="TECH GAMER")
    s.set_defaults(func=cmd_simulate)

    r = sub.add_parser("replay", help="process a recorded match video (needs .[vision])")
    r.add_argument("--file", required=True)
    r.add_argument("--interval", type=float, default=0.5)
    r.add_argument("--tournament", default="TECH GAMER")
    r.add_argument("--match-name", default="Replay rehearsal")
    r.add_argument("--match-number", type=int, default=1)
    r.set_defaults(func=cmd_replay)

    w = sub.add_parser("web", help="web rehearsal dashboard (also used for live preview)")
    w.add_argument("--host", default="0.0.0.0")
    w.add_argument("--port", type=int, default=8080)
    w.set_defaults(func=cmd_web)

    d = sub.add_parser("desktop", help="PySide6 desktop app (needs .[desktop])")
    d.set_defaults(func=cmd_desktop)

    doc = sub.add_parser("doctor", help="environment checks")
    doc.set_defaults(func=cmd_doctor)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
