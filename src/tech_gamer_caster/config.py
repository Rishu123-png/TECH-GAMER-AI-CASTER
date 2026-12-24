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
    input_mode: str = "replay"         # screen | obs | replay | synthetic
    replay_path: str = ""
    db_path: str = "data/tech_gamer_caster.db"
    sample_interval_sec: float = 0.5

    # --- secrets: runtime only, never persisted -------------------------
    @property
    def groq_api_key(self) -> str | None:
        return os.environ.get("GROQ_API_KEY") or None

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
        for cid, vals in ((data.get("casters") or {}).items()):
            if cid in self.casters:
                for key, val in (vals or {}).items():
                    if hasattr(self.casters[cid], key):
                        setattr(self.casters[cid], key, val)
