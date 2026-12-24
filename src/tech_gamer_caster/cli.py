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


def cmd_calibrate(args) -> int:
    """Analyse recorded/synthetic frames → per-ROI stats + suggested threshold."""
    from .vision.calibration import analyze_frames, evaluate_frames
    from .vision.roi import roi_map_ascii

    cfg = AppConfig.load(getattr(args, "config", None))
    if args.synthetic:
        source = SyntheticSource(frames_total=args.frames, killfeed_every=6, sample_interval_sec=0.0)
        label = "synthetic rehearsal frames (SIMULATION)"
    else:
        if not args.file:
            print("calibrate needs --file <match.mp4> or --synthetic", file=sys.stderr)
            return 2
        source = ReplaySource(args.file, sample_interval_sec=args.interval,
                              max_frames=args.frames or None)
        label = f"replay file {args.file}"
    try:
        frames = list(source.frames())
    except CaptureError as exc:
        print(f"capture error: {exc}", file=sys.stderr)
        return 2
    if len(frames) < 3:
        print(f"only {len(frames)} frame(s) sampled — recording too short or interval too large",
              file=sys.stderr)
        return 2
    profile = analyze_frames(frames, rois=cfg.vision.rois, source=label)
    print(f"CALIBRATION — {label}")
    print(f"frames analyzed: {profile.frames_analyzed}")
    print(roi_map_ascii(profile.rois))
    print(f"{'ROI':<14} {'median':>8} {'p95':>8} {'max':>8}  (mean abs diff per consecutive frame)")
    for name, st in profile.stats.items():
        print(f"{name:<14} {st['median_diff']:>8.4f} {st['p95_diff']:>8.4f} {st['max_diff']:>8.4f}")
    print(f"\nsuggested killfeed_diff_threshold = {profile.threshold:.4f}  (current {cfg.vision.killfeed_diff_threshold:.4f})")
    print("rule: threshold must sit above idle noise (median) and below real popups (p95).")
    ev = evaluate_frames(frames, rois=profile.rois, threshold=profile.threshold)
    print(f"\ndetector timeline with suggested threshold: {ev['total']} event(s)")
    for e in ev["events"][:20]:
        print(f"  frame {e['frame']:>4}  {e['type']:<28} conf={e['confidence']}")
    snippet = profile.to_toml_snippet()
    print("\n--- paste into config/local.toml ---")
    print(snippet)
    if args.out:
        from pathlib import Path
        Path(args.out).write_text(snippet, encoding="utf-8")
        print(f"wrote {args.out}")
    return 0


def cmd_roi_map(args) -> int:
    from .vision.roi import roi_map_ascii
    cfg = AppConfig.load(getattr(args, "config", None))
    print(roi_map_ascii(cfg.vision.rois))
    for name, roi in cfg.vision.rois.items():
        print(f"{name:<14} x0={roi[0]:.2f} y0={roi[1]:.2f} x1={roi[2]:.2f} y1={roi[3]:.2f}")
    print("Tune in config/local.toml [vision.rois] or via dashboards, then re-run `calibrate`.")
    return 0


def cmd_capture(args) -> int:
    """Live capture worker rehearsal: pump a source into the engine for N seconds."""
    from .capture.replay import ReplaySource
    from .capture.screen import ScreenSource, SyntheticSource

    engine = _engine(args)
    engine.start_match(args.tournament if hasattr(args, "tournament") else "TECH GAMER",
                       "Capture rehearsal", 1)
    engine.start()
    if args.source == "synthetic":
        source = SyntheticSource(frames_total=args.frames, killfeed_every=6, sample_interval_sec=0.1)
    elif args.source == "replay":
        if not args.file:
            print("--source replay needs --file <match.mp4>", file=sys.stderr)
            engine.close()
            return 2
        source = ReplaySource(args.file, sample_interval_sec=0.5)
    elif args.source == "screen":
        source = ScreenSource(sample_interval_sec=0.5)
    else:  # obs — primary input; verified inside start_obs_capture
        source = None
    print(f"CAPTURE WORKER — source={args.source} for ~{args.seconds}s (engine RUNNING)")
    try:
        if args.source == "obs":
            result = engine.start_obs_capture(
                scene=getattr(args, "obs_scene", ""), source=getattr(args, "obs_source", ""),
                image_format=getattr(args, "obs_format", "png"),
                width=getattr(args, "obs_width", 0))
            if result.get("obs_input_error"):
                print(f"OBS capture start failed: {result['obs_input_error']}", file=sys.stderr)
                print("Hint: `obs-list` se exact scene/source dekho.", file=sys.stderr)
                engine.close()
                return 2
            oi = (result.get("obs_input") or {}).get("configured") or {}
            print(f"OBS INPUT verified — scene={oi.get('scene')!r} source={oi.get('source')!r}")
        else:
            engine.start_capture(source)
        deadline = time.time() + args.seconds
        shown = 0
        seen_feed: set[str] = set()
        while time.time() < deadline:
            snap = engine.snapshot()
            lines = snap["recent_commentary"]
            while shown < len(lines):
                print(f"[{lines[shown]['speaker']}] {lines[shown]['text']}")
                shown += 1
            vr = snap.get("vision") or {}
            if vr.get("ocr_provider") not in (None, "none"):
                for e in vr.get("feed_entries") or []:
                    key = f"{e.get('killer')}->{e.get('victim')}:{e.get('action')}:{vr.get('last_ocr_at')}"
                    if key not in seen_feed:
                        seen_feed.add(key)
                        ocr_bit = (f" ocr={e['ocr_confidence']:.2f}"
                                   if isinstance(e.get("ocr_confidence"), (int, float)) else "")
                        print(f"[READ] {e.get('killer') or '?'} -> {e.get('victim') or '?'} "
                              f"({e.get('action')}, conf {e.get('confidence')}{ocr_bit})  raw: {e.get('raw', '')[:70]}")
            if not engine.capture_status().get("running"):
                break
            time.sleep(0.2)
    except CaptureError as exc:
        print(f"capture error: {exc}", file=sys.stderr)
        engine.close()
        return 2
    finally:
        status = engine.stop_capture()
        print(f"capture stats: {status.get('capture') or status}")
        print(f"memory: {engine.snapshot()['memory']}")
        engine.end_match()
        engine.close()
    return 0


def cmd_obs_list(args) -> int:
    """Connect to OBS, print real scenes/inputs (the OBS-first pick-list)."""
    engine = _engine(args)
    try:
        engine.test_obs_connection()
        listing = engine.obs_listing()
        if not listing.get("connected"):
            print(f"OBS NOT connected — {listing.get('error')}")
            print("Check: OBS running? Tools → WebSocket Server Settings → Enable (port 4455).")
            return 2
        print(f"OBS connected. Current program scene: {listing.get('current_scene')}")
        print("Scenes:")
        for s in listing.get("scenes") or []:
            print(f"  - {s.get('name')}")
        print("Inputs (exact source names for OBS capture):")
        for i in listing.get("inputs") or []:
            print(f"  - {i.get('name')}  [{i.get('kind')}]")
        scene = getattr(args, "scene", "") or (listing.get("current_scene") or "")
        if scene:
            items = engine.obs.list_scene_items(scene)
            print(f"Items on scene {scene!r}:")
            for it in items:
                print(f"  - {it.get('source_name')}  [{it.get('kind')}]"
                      + ("" if it.get("visible") else "  (hidden/disabled)"))
        return 0
    finally:
        engine.close()


def cmd_groq_test(args) -> int:
    """Compare LLM providers/models on fixed verified scenarios (harness)."""
    import json as _json
    from .brain.harness import build_groq_providers, format_report, run_comparison
    from .brain.providers import TemplateBrainProvider

    cfg = AppConfig.load(getattr(args, "config", None))
    providers: dict = {"template (baseline)": TemplateBrainProvider()}
    if not args.dry_run:
        key = cfg.groq_api_key
        if not key:
            print("GROQ_API_KEY set nahi hai (environment variable). Dry-run baseline ke liye:\n"
                  "  python -m tech_gamer_caster groq-test --dry-run", file=sys.stderr)
            return 2
        models = [m.strip() for m in args.models.split(",") if m.strip()]
        providers.update(build_groq_providers(key, models))
        print(f"Live Groq comparison: {', '.join(models)}")
    else:
        print("DRY RUN — sirf template baseline (koi network/API call nahi).")
    results = run_comparison(providers)
    print(format_report(results))
    if args.out:
        from pathlib import Path
        Path(args.out).write_text(_json.dumps(results, indent=2), encoding="utf-8")
        print(f"\nJSON report written: {args.out}")
    return 0


def cmd_ai_providers(args) -> int:
    """List AI presets + (optionally) recognise a pasted sample key prefix."""
    from .brain.presets import PRESETS, detect_provider_from_key, mask_key
    from .secrets_store import key_status
    print("AI PROVIDER PRESETS — Settings mein koi bhi key paste karo, app recognize kar lega:")
    print(f"{'provider':<12} {'base URL':<52} {'default model':<28} key configured?")
    for pid, preset in PRESETS.items():
        if pid == "template":
            status = "— (offline)"
        elif pid == "ollama":
            status = "— (local)"
        else:
            st = key_status(pid)
            status = f"{st['source']} {st['masked']}" if st["configured"] else "no"
        print(f"{pid:<12} {preset.base_url:<52} {preset.default_model:<28} {status}")
    if getattr(args, "sample_key", None):
        det = detect_provider_from_key(args.sample_key)
        print(f"\nsample key {mask_key(args.sample_key)} -> {det['provider_id']} "
              f"(confidence {det['confidence']:.2f}): {det['note']}")
        print("(yeh sirf prefix recognition demo hai — asli key Settings se save karo)")
    print("\nKey save karna: desktop AI Engine page ya web dashboard AI card se paste karo,")
    print("ya env var set karo (GROQ_API_KEY / OPENAI_API_KEY / ...). Keys config/SQLite/git mein nahi jati.")
    return 0


def cmd_doctor(args) -> int:
    checks = {}
    for mod, label in [("PySide6", "desktop UI"), ("cv2", "OpenCV vision"),
                       ("mss", "screen capture"), ("PIL", "Pillow"),
                       ("websockets", "OBS websocket"), ("edge_tts", "Edge TTS"),
                       ("sounddevice", "audio playback"), ("soundfile", "audio decode (mp3)"),
                       ("PyInstaller", "exe packaging"), ("paddleocr", "PaddleOCR")]:
        checks[label] = importlib.util.find_spec(mod) is not None
    cfg = AppConfig.load(getattr(args, "config", None))
    print("TECH GAMER AI CASTER — doctor")
    print(f"  python            : {sys.version.split()[0]}")
    print(f"  platform          : {sys.platform}")
    print(f"  llm_provider      : {cfg.providers.llm_provider} (model {cfg.providers.llm_model})")
    print(f"  GROQ_API_KEY set  : {bool(cfg.groq_api_key)} (from environment only, never logged)")
    print(f"  OBS_PASSWORD set  : {bool(cfg.obs_password)}")
    print(f"  tts_provider      : {cfg.audio.tts_provider}")
    print(f"  elevenlabs key    : {'configured' if __import__('os').environ.get('ELEVENLABS_API_KEY') else 'not set (Settings se paste karo)'}")
    print(f"  piper voice       : {cfg.audio.piper_voice_path or '(not set — scripts/download_piper_voice.bat)'}")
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

    cal = sub.add_parser("calibrate", help="tune HUD ROIs/threshold from a recording (or --synthetic)")
    cal.add_argument("--file", default=None, help="recorded match video (needs .[vision])")
    cal.add_argument("--synthetic", action="store_true", help="use built-in synthetic rehearsal frames")
    cal.add_argument("--frames", type=int, default=120)
    cal.add_argument("--interval", type=float, default=0.5)
    cal.add_argument("--out", default=None, help="also write TOML snippet to this path")
    cal.set_defaults(func=cmd_calibrate)

    rm = sub.add_parser("roi-map", help="print current HUD ROI layout as ASCII map")
    rm.set_defaults(func=cmd_roi_map)

    gt = sub.add_parser("groq-test", help="compare Groq models vs template baseline on fixed scenarios")
    gt.add_argument("--models", default="llama-3.3-70b-versatile,llama-3.1-8b-instant",
                    help="comma-separated Groq model ids")
    gt.add_argument("--dry-run", action="store_true", help="template baseline only (no network, no key)")
    gt.add_argument("--out", default=None, help="write JSON report to this path")
    gt.set_defaults(func=cmd_groq_test)

    cap = sub.add_parser("capture", help="run live capture worker on a source (obs/screen/replay/synthetic)")
    cap.add_argument("--source", default="obs", choices=["obs", "synthetic", "replay", "screen"])
    cap.add_argument("--file", default=None, help="replay video path (for --source replay)")
    cap.add_argument("--obs-scene", default="", help="OBS scene name (for --source obs; empty = config/current)")
    cap.add_argument("--obs-source", default="", help="exact OBS source name, e.g. 'Game Capture'")
    cap.add_argument("--obs-format", default="png", choices=["png", "jpg"])
    cap.add_argument("--obs-width", type=int, default=0, help="screenshot width cap (0 = native)")
    cap.add_argument("--seconds", type=float, default=10.0)
    cap.add_argument("--frames", type=int, default=200)
    cap.set_defaults(func=cmd_capture)

    ol = sub.add_parser("obs-list", help="connect to OBS and list scenes/inputs (+items of --scene)")
    ol.add_argument("--scene", default="", help="also list items on this scene")
    ol.set_defaults(func=cmd_obs_list)

    ap = sub.add_parser("ai-providers", help="list AI presets + test key recognition")
    ap.add_argument("--sample-key", default=None, help="demo: is key prefix ko recognize karke dikhao")
    ap.set_defaults(func=cmd_ai_providers)

    doc = sub.add_parser("doctor", help="environment checks")
    doc.set_defaults(func=cmd_doctor)
    ev = sub.add_parser("eval", help="score detector on a labelled manifest (scripted JSON; S6)")
    ev.add_argument("--manifest", required=True, help="evaluation manifest JSON path")
    ev.add_argument("--json-out", default="", help="optional: write full JSON report here")
    ev.set_defaults(func=cmd_eval)
    return p


def cmd_eval(args) -> int:
    """S6: evaluate detector against a labelled manifest.

    Exit 0 = passed (precision/recall gates + zero false-name
    violations), 1 = failed gates, 2 = manifest unreadable. Scripted
    manifests are deterministic; real-footage accuracy still requires
    labelled recordings on the user's PC.
    """
    import json as _json
    from pathlib import Path as _P
    from .evaluation import evaluate_manifest, format_report
    path = _P(args.manifest)
    if not path.is_file():
        print(f"eval manifest not found: {path}", file=sys.stderr)
        return 2
    try:
        manifest = _json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"eval manifest unreadable: {exc}", file=sys.stderr)
        return 2
    report = evaluate_manifest(manifest)
    print(format_report(report))
    if args.json_out:
        _P(args.json_out).write_text(_json.dumps(report, indent=2), encoding="utf-8")
        print(f"report written: {args.json_out}")
    return 0 if report["passed"] else 1


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
