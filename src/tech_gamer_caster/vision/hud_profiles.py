"""Resolution-keyed HUD ROI profiles (S3).

Different cast resolutions / phone models / HUD edits put the spectator
HUD in different places. A profile binds one frame size (or aspect) to
a full ROI set::

    {killfeed, player_count, zone, minimap, spectator_info}

Rules baked in here:

* **Fractional coordinates** (0..1 of frame width/height), validated by
  the same validator calibration uses.
* **No invented coordinates.** The shipped default profile reuses the
  existing calibration-default ROIs for killfeed/player_count/zone and
  leaves ``minimap`` / ``spectator_info`` as ``None`` (unavailable) until
  real spectator footage is calibrated. A `None` ROI means "not
  calibrated" — consumers must report unavailable, never guess pixels.
* **Selection**: exact resolution match wins; otherwise same-aspect
  nearest size; otherwise the default profile. The detector asks per
  frame size, so mixed-resolution inputs can't silently reuse wrong ROIs.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..logging_setup import get_logger
from .roi import validate_roi

log = get_logger(__name__)

PROFILE_ROI_NAMES = ("killfeed", "player_count", "zone", "minimap", "spectator_info")


@dataclass
class HudProfile:
    name: str
    width: int = 0                 # 0 = any (default/fallback profile)
    height: int = 0
    rois: dict = field(default_factory=dict)   # name -> tuple|None

    def roi(self, name: str):
        return self.rois.get(name)

    def to_dict(self) -> dict:
        return {"name": self.name, "width": self.width, "height": self.height,
                "rois": {k: (list(v) if v else None) for k, v in self.rois.items()}}


def _validated_rois(raw: dict | None) -> dict:
    out: dict = {name: None for name in PROFILE_ROI_NAMES}
    for name, roi in (raw or {}).items():
        if name not in PROFILE_ROI_NAMES:
            raise ValueError(f"unknown profile ROI {name!r} (known: {PROFILE_ROI_NAMES})")
        out[name] = None if roi is None else validate_roi(name, roi)
    return out


def profile_from_dict(cfg: dict) -> HudProfile:
    """Config dict → validated HudProfile. Raises ValueError on bad ROIs
    (callers skip-and-warn so one bad profile can't kill the app)."""
    if not isinstance(cfg, dict):
        raise ValueError("HUD profile must be a table")
    return HudProfile(
        name=str(cfg.get("name") or "unnamed profile"),
        width=int(cfg.get("width") or 0),
        height=int(cfg.get("height") or 0),
        rois=_validated_rois(cfg.get("rois") or {}))


def default_profile(fallback_rois: dict | None) -> HudProfile:
    """The always-present fallback: existing calibration defaults for the
    three known ROIs; minimap/spectator_info stay None (unavailable)
    until real spectator footage provides coordinates."""
    rois = {name: None for name in PROFILE_ROI_NAMES}
    for name in ("killfeed", "player_count", "zone"):
        raw = (fallback_rois or {}).get(name)
        if raw is not None:
            rois[name] = validate_roi(name, raw)
    return HudProfile(name="default (calibration pending)", width=0, height=0, rois=rois)


class HudProfileStore:
    def __init__(self, profiles: list[HudProfile] | None = None,
                 fallback_rois: dict | None = None):
        self.fallback = default_profile(fallback_rois)
        self.profiles: list[HudProfile] = []
        for p in profiles or []:
            if isinstance(p, HudProfile):
                self.profiles.append(p)
            elif isinstance(p, dict):
                try:
                    self.profiles.append(profile_from_dict(p))
                except Exception as exc:
                    log.warning("skipping invalid HUD profile %r: %s", p, exc)
        self.active_name: str | None = None
        self.active_size: tuple[int, int] | None = None

    # -- selection ------------------------------------------------------------
    @staticmethod
    def _aspect(w: int, h: int) -> float:
        return (w / h) if h else 0.0

    def select(self, width: int, height: int) -> HudProfile:
        """Best profile for this frame size; always returns a profile."""
        chosen: HudProfile | None = None
        sized = [p for p in self.profiles if p.width > 0 and p.height > 0]
        for p in sized:                                    # 1) exact resolution
            if p.width == width and p.height == height:
                chosen = p
                break
        if chosen is None and sized and width and height:  # 2) same aspect, nearest size
            # Aspect gates selection: a landscape-tuned profile applied to a
            # portrait frame would put ROIs on entirely wrong content, so
            # no aspect match → default profile below.
            target = self._aspect(width, height)
            same = [p for p in sized if abs(self._aspect(p.width, p.height) - target) < 0.02]
            if same:
                chosen = min(same, key=lambda p: abs(p.width * p.height - width * height)
                             + abs(p.width - width) + abs(p.height - height))
        if chosen is None:                                 # 3) default fallback
            chosen = self.fallback
        self.active_name = chosen.name
        self.active_size = (width, height)
        return chosen

    def merged_rois(self, profile: HudProfile, base_rois: dict) -> dict:
        """Profile ROIs over the detector's base set (profile wins where
        calibrated; None profile ROIs never erase calibrated fallbacks
        for the three core regions)."""
        merged = dict(base_rois)
        for name in PROFILE_ROI_NAMES:
            val = profile.rois.get(name)
            if val is not None:
                merged[name] = val
        return merged

    def set_fallback_rois(self, rois: dict) -> None:
        """Calibration updates the default profile (engine.recalibrate)."""
        self.fallback = default_profile(rois)

    def describe(self) -> list[dict]:
        return [self.fallback.to_dict()] + [p.to_dict() for p in self.profiles]
