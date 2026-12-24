"""Configuration: TOML file + dataclass defaults + environment secrets.

Usage:
  * Shared, non-secret settings live in a TOML file
    (``config/default.toml`` in the repo is the shipped example; a copy
    in the user data dir / ``TECH_GAMER_CONFIG`` env path overrides it).
  * Secrets NEVER come from the TOML file. ``GROQ_API_KEY`` and
    ``OBS_PASSWORD`` are read from the environment (or OS keyring) only.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .logging_setup import get_logger
from .models import (AudioSettings, CommentarySettings, ProviderSettings,
                     VisionSettings, default_casters)

log = get_logger(__name__)

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore


@dataclass
class AppConfig:
    commentary: CommentarySettings = field(default_factory=CommentarySettings)
    vision: VisionSettings = field(default_factory=VisionSettings)
    audio: AudioSettings = field(default_factory=AudioSettings)
    providers: ProviderSettings = field(default_factory=ProviderSettings)
    casters: dict = field(default_factory=default_casters)
    input_mode: str = "obs"            # obs (primary) | screen | replay | synthetic
    replay_path: str = ""
    db_path: str = "data/tech_gamer_caster.db"
    sample_interval_sec: float = 0.5

    # --- secrets: env / secure store only, never in TOML ------------------
    def api_key_for(self, provider_id: str) -> str | None:
        """Resolve a pasted/env key for any provider (env > keyring > settings file)."""
        try:
            from .secrets_store import get_key
            key, _source = get_key(provider_id)
            return key
        except Exception:
            return os.environ.get("GROQ_API_KEY") or None

    @property
    def groq_api_key(self) -> str | None:
        return self.api_key_for("groq")

    @property
    def obs_password(self) -> str | None:
        return os.environ.get("OBS_PASSWORD") or None

    # --- loading ---------------------------------------------------------
    @classmethod
    def load(cls, path: str | Path | None = None) -> "AppConfig":
        cfg = cls()
        candidates: list[Path] = []
        if path:
            candidates.append(Path(path))
        elif os.environ.get("TECH_GAMER_CONFIG"):
            candidates.append(Path(os.environ["TECH_GAMER_CONFIG"]))
        if getattr(sys, "frozen", False):
            # PyInstaller onedir: bundled config lives under the exe dir
            # (or _internal/); CWD is wherever the user launched from.
            exe_dir = Path(sys.executable).resolve().parent
            candidates += [exe_dir / "config" / "local.toml",
                           exe_dir / "config" / "default.toml",
                           exe_dir / "_internal" / "config" / "default.toml"]
            meipass = getattr(sys, "_MEIPASS", None)
            if meipass:
                candidates.append(Path(meipass) / "config" / "default.toml")
        candidates += [Path("config/local.toml"), Path("config/default.toml")]
        for cand in candidates:
            if cand.is_file():
                try:
                    data = tomllib.loads(cand.read_text(encoding="utf-8"))
                    cfg._apply(data)
                    log.info("config loaded from %s", cand)
                except Exception as exc:  # bad TOML must not crash the app
                    log.warning("could not parse %s (%s); using defaults", cand, exc)
                break
        return cfg

    def _apply(self, data: dict) -> None:
        def section(name, obj):
            for key, val in (data.get(name) or {}).items():
                if hasattr(obj, key):
                    setattr(obj, key, val)
        section("commentary", self.commentary)
        section("vision", self.vision)
        section("audio", self.audio)
        section("providers", self.providers)
        top = data.get("app") or {}
        for key in ("input_mode", "replay_path", "db_path", "sample_interval_sec"):
            if key in top:
                setattr(self, key, top[key])
        # [vision.rois] — calibration profiles land here (see `calibrate` CLI)
        rois = (data.get("vision") or {}).get("rois")
        if isinstance(rois, dict) and rois:
            try:
                from .vision.roi import validate_rois
                self.vision.rois = validate_rois(rois)
            except Exception as exc:
                from .models import DEFAULT_ROIS
                self.vision.rois = dict(DEFAULT_ROIS)  # section() may have set raw invalid values
                log.warning("invalid [vision.rois] in config (%s); keeping default ROIs", exc)
        # [[vision.profiles]] — resolution-keyed HUD ROI profiles (S3).
        # Raw dicts are stored; HudProfileStore validates them at engine
        # build (one bad profile is skipped with a warning, never fatal).
        profiles = (data.get("vision") or {}).get("profiles")
        if isinstance(profiles, list):
            self.vision.hud_profiles = profiles
        for cid, vals in ((data.get("casters") or {}).items()):
            if cid in self.casters:
                for key, val in (vals or {}).items():
                    if hasattr(self.casters[cid], key):
                        setattr(self.casters[cid], key, val)

    def save_local(self, path: str | Path = "config/local.toml") -> Path:
        """Persist NON-SECRET settings to a local TOML (Settings → Save).

        Writes providers/commentary/vision(+ROIs)/audio/casters/input only.
        API keys can never appear here — they live in secrets_store/env.
        """
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        c, v, a, pr = self.commentary, self.vision, self.audio, self.providers
        lines = [
            "# TECH GAMER AI CASTER — local settings (auto-saved from app Settings).",
            "# API keys yahan NAHI aati — wo env var / secure store mein rehti hain.",
            "", "[app]",
            f'input_mode = "{self.input_mode}"',
            f'replay_path = "{self.replay_path}"',
            f'db_path = "{self.db_path}"',
            f"sample_interval_sec = {self.sample_interval_sec}",
            "", "[commentary]",
            f'language = "{c.language}"', f'style = "{c.style}"',
            f'dialogue_length = "{c.dialogue_length}"',
            f"cooldown_sec = {c.cooldown_sec}", f"silence_tolerance_sec = {c.silence_tolerance_sec}",
            f"repetition_guard = {str(c.repetition_guard).lower()}",
            f"max_queue = {c.max_queue}",
            f"unverified_announcements = {str(c.unverified_announcements).lower()}",
            "", "[vision]",
            f"confidence_threshold = {v.confidence_threshold}",
            f'ocr_provider = "{v.ocr_provider}"',
            f"ocr_name_min_confidence = {v.ocr_name_min_confidence}",
            f"name_single_frame_confidence = {v.name_single_frame_confidence}",
            f"name_confirmations = {v.name_confirmations}",
            f"name_confirm_window_sec = {v.name_confirm_window_sec}",
            f"feed_repeat_suppress_sec = {v.feed_repeat_suppress_sec}",
            f"ocr_every_n_frames = {v.ocr_every_n_frames}",
            f"kill_elimination_threshold = {v.kill_elimination_threshold}",
            f"killfeed_diff_threshold = {v.killfeed_diff_threshold}",
            f"event_cooldown_sec = {v.event_cooldown_sec}",
            "[vision.rois]",
        ]
        for name, roi in v.rois.items():
            lines.append(f"{name} = [{roi[0]}, {roi[1]}, {roi[2]}, {roi[3]}]")
        lines += [
            "", "[audio]",
            f"master_volume = {a.master_volume}",
            f'tts_provider = "{a.tts_provider}"',
            *( [f'output_device = {a.output_device}'] if isinstance(a.output_device, int)
               else [f'output_device = "{a.output_device}"'] if a.output_device is not None else []),
            f'piper_voice_path = "{a.piper_voice_path}"',
            f'piper_bin = "{a.piper_bin}"',
            f'elevenlabs_model = "{a.elevenlabs_model}"',
            f"elevenlabs_session_budget = {a.elevenlabs_session_budget}",
            f"elevenlabs_warn_fraction = {a.elevenlabs_warn_fraction}",
            f"elevenlabs_cache_enabled = {str(a.elevenlabs_cache_enabled).lower()}",
            f'kokoro_model_path = "{a.kokoro_model_path}"',
            f'kokoro_voices_path = "{a.kokoro_voices_path}"',
            f'kokoro_device = "{a.kokoro_device}"',
            f"kokoro_roman_hinglish_normalize = {str(a.kokoro_roman_hinglish_normalize).lower()}",
            "", "[providers]",
            f'llm_provider = "{pr.llm_provider}"',
            f'llm_model = "{pr.llm_model}"',
            f'llm_base_url = "{pr.llm_base_url}"',
            f"llm_timeout_sec = {pr.llm_timeout_sec}",
            f"llm_max_retries = {pr.llm_max_retries}",
            f'obs_host = "{pr.obs_host}"',
            f"obs_port = {pr.obs_port}",
            f'obs_scene = "{pr.obs_scene}"',
            f'obs_source = "{pr.obs_source}"',
        ]
        for cid, prof in self.casters.items():
            lines += ["", f"[casters.{cid}]",
                      f'display_name = "{prof.display_name}"', f'voice_id = "{prof.voice_id}"',
                      f"speed = {prof.speed}", f"pitch = {prof.pitch}", f"volume = {prof.volume}",
                      f"energy = {prof.energy}", f"humour = {prof.humour}",
                      f"haryanvi_intensity = {prof.haryanvi_intensity}",
                      f"enabled = {str(prof.enabled).lower()}", f"muted = {str(prof.muted).lower()}"]
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        log.info("settings saved to %s (no secrets included)", p)
        return p
