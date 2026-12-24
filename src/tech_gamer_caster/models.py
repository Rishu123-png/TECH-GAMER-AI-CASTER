"""Domain models: events, commentary lines, caster profiles, settings.

Design rule from the blueprint: a player/team name may only ever be
announced when it was actually read from the game (``player_name`` set
by OCR with evidence). Everything else stays generic — the system
must never invent a name, kill or event.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum


class EventType(str, Enum):
    MATCH_START = "match_start"
    KILL_FEED_CHANGE = "kill_feed_change"
    KNOCK_DOWN = "knock_down"
    CONFIRMED_ELIMINATION = "confirmed_elimination"
    MULTIPLE_ENGAGEMENTS = "multiple_engagements"
    SAFE_ZONE_CHANGE = "safe_zone_change"
    PLAYER_COUNT_CHANGE = "player_count_change"
    FINAL_ZONE = "final_zone"
    BOOYAH = "booyah"
    MATCH_END = "match_end"
    INACTIVITY = "inactivity"


# Events that are allowed to bypass cooldowns / silence rules.
EMERGENCY_EVENT_TYPES = {EventType.BOOYAH, EventType.MATCH_END, EventType.MATCH_START}


@dataclass
class GameEvent:
    type: EventType
    confidence: float = 0.0            # 0.0 - 1.0
    evidence: str = ""                 # human-readable visual evidence
    player_name: str | None = None     # ONLY if OCR-read with confidence
    team_name: str | None = None
    player_count: int | None = None
    timestamp: float = field(default_factory=time.time)
    metadata: dict = field(default_factory=dict)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    source: str = "vision"             # vision | simulation | manual
    # Truth lanes (S1 spectator upgrade): "verified" = directly observed /
    # OCR-confirmed; "inferred" = derived from verified evidence (heuristic
    # match-start, booyah→match-end, multi-engagement counting);
    # "uncertain" = something changed but semantics unconfirmed (generic
    # ROI-diff). The LLM must never upgrade inferred/uncertain into facts.
    verification_status: str = "verified"
    # Raw visual-change strength (ROI diff magnitude) when applicable —
    # kept distinct from both OCR confidence and event confidence.
    vision_confidence: float | None = None
    # Roster-verified identity links only. None unless a verified roster
    # or HUD identity mapping actually established them — never guessed.
    player_id: str | None = None
    team_id: str | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id, "type": self.type.value, "confidence": round(self.confidence, 3),
            "evidence": self.evidence, "player_name": self.player_name,
            "team_name": self.team_name, "player_count": self.player_count,
            "timestamp": self.timestamp, "source": self.source, "metadata": self.metadata,
            "verification_status": self.verification_status,
            "vision_confidence": self.vision_confidence,
            "player_id": self.player_id, "team_id": self.team_id,
        }


@dataclass
class CommentaryLine:
    speaker: str                       # "A" or "B"
    text: str
    event_type: EventType | None = None
    timestamp: float = field(default_factory=time.time)
    est_duration_sec: float = 2.5
    # Broadcast priority (continuous-engine milestone): critical|high|
    # normal|background. Stamped by the orchestrator from the source
    # event; the audio queue orders/evicts by it (never overlaps).
    priority: str = "normal"
    source_event_ts: float | None = None   # originating event timestamp (latency)
    queued_at: float | None = None         # stamped by AudioMixer.enqueue

    def to_dict(self) -> dict:
        return {"speaker": self.speaker, "text": self.text,
                "event_type": self.event_type.value if self.event_type else None,
                "timestamp": self.timestamp, "est_duration_sec": round(self.est_duration_sec, 2),
                "priority": self.priority}


# Spec priority classes for continuous broadcast:
# Critical = Booyah, confirmed elimination, match end
# High = knock, multi-player engagement, final zone
# Normal = zone/count/feed changes, match start
# Background = inactivity beats, audience engagement/discussion
_PRIORITY_BY_EVENT: dict[EventType, str] = {
    EventType.BOOYAH: "critical",
    EventType.MATCH_END: "critical",
    EventType.CONFIRMED_ELIMINATION: "critical",
    EventType.KNOCK_DOWN: "high",
    EventType.MULTIPLE_ENGAGEMENTS: "high",
    EventType.FINAL_ZONE: "high",
    EventType.SAFE_ZONE_CHANGE: "normal",
    EventType.PLAYER_COUNT_CHANGE: "normal",
    EventType.KILL_FEED_CHANGE: "normal",
    EventType.MATCH_START: "normal",
    EventType.INACTIVITY: "background",
}


def priority_for_event(event_type: EventType | None) -> str:
    return _PRIORITY_BY_EVENT.get(event_type, "normal") if event_type else "normal"


@dataclass
class CasterProfile:
    """One commentator. A = play-by-play, B = analyst + humour."""
    caster_id: str                     # "A" | "B"
    display_name: str
    role: str
    enabled: bool = True
    muted: bool = False
    volume: float = 0.9                # 0.0 - 1.0
    speed: float = 1.0
    pitch: float = 1.0
    voice_id: str = ""                 # provider-specific voice name
    # ElevenLabs-specific voice + tuning (separate from Edge voice_id) (S2)
    elevenlabs_voice_id: str = ""
    elevenlabs_stability: float = 0.5
    elevenlabs_similarity: float = 0.75
    # Kokoro-82M voice name (e.g. "af_heart", "hm_omega"). Empty = provider
    # default for this caster + detected language. Separate from Edge/ElevenLabs IDs.
    kokoro_voice_id: str = ""
    energy: int = 7                    # 0-10
    humour: int = 3                    # 0-10 (mostly B)
    haryanvi_intensity: int = 1        # 0 off, 1 occasional, 2 frequent (mostly B)

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in
                ("caster_id", "display_name", "role", "enabled", "muted", "volume",
                 "speed", "pitch", "voice_id", "elevenlabs_voice_id",
                 "elevenlabs_stability", "elevenlabs_similarity", "kokoro_voice_id",
                 "energy", "humour", "haryanvi_intensity")}


def default_casters() -> dict[str, CasterProfile]:
    return {
        "A": CasterProfile(caster_id="A", display_name="Caster A", role="Play-by-Play",
                           voice_id="hi-IN-MadhuNeural", energy=8, humour=3, haryanvi_intensity=0),
        "B": CasterProfile(caster_id="B", display_name="Caster B", role="Analyst + Entertainer",
                           voice_id="hi-IN-SwaraNeural", energy=6, humour=7, haryanvi_intensity=1),
    }


@dataclass
class CommentarySettings:
    language: str = "hinglish"         # hinglish | hindi | english
    style: str = "professional_energetic"
    dialogue_length: str = "short_medium"   # short | short_medium | medium | long
    cooldown_sec: float = 6.0          # min gap between commentaries on same event type
    silence_tolerance_sec: float = 45.0     # idle this long before an inactivity line is allowed
    repetition_guard: bool = True
    max_queue: int = 6                 # drop low-priority speech beyond this backlog
    unverified_announcements: bool = False  # blueprint default: OFF, never announce shaky events
    name_guard_enabled: bool = True  # S1: reject any line naming unverified players/teams (never reaches TTS)
    # Continuous broadcast engine: periodic background beats (strategy /
    # performance discussion, audience prompts) during quiet play, built
    # only from verified MatchState. OFF restores legacy behaviour exactly.
    broadcast_enabled: bool = True
    background_interval_sec: float = 30.0   # min gap between background beats


# Default HUD regions as (x0, y0, x1, y1) fractions of frame width/height.
# These are STARTING guesses for a typical Free Fire HUD layout — every
# streamer's resolution/HUD-edit differs, which is exactly why the
# calibration tooling (vision/calibration.py, `calibrate` CLI) exists.
DEFAULT_ROIS: dict[str, tuple[float, float, float, float]] = {
    "killfeed": (0.62, 0.02, 0.99, 0.30),
    "player_count": (0.01, 0.02, 0.20, 0.14),
    "zone": (0.35, 0.02, 0.62, 0.16),
}


@dataclass
class VisionSettings:
    confidence_threshold: float = 0.70  # min confidence to announce
    kill_elimination_threshold: float = 0.80
    sample_interval_sec: float = 0.5
    killfeed_diff_threshold: float = 0.06   # ROI mean-diff ratio that counts as a change
    event_cooldown_sec: float = 4.0         # duplicate-event suppression window
    multi_engagement_window_sec: float = 20.0
    multi_engagement_count: int = 3
    # Tunable HUD regions {(name): (x0,y0,x1,y1) fractions}. Editable via
    # calibration CLI / dashboards / config [vision.rois]. Detector uses
    # "killfeed", "player_count" (OCR), "zone" keys.
    rois: dict = field(default_factory=lambda: dict(DEFAULT_ROIS))
    # OCR engine for reading HUD text (names/counts/timers):
    #   "auto"     -> PaddleOCR if installed, else Tesseract if present, else none
    #   "paddle" | "tesseract" | "none"
    ocr_provider: str = "auto"
    # OCR-confidence gates for PLAYER NAMES (distinct from event confidence):
    # below min -> name rejected outright; at/above single-frame -> one read
    # is enough; in between -> must be read in `name_confirmations` frames
    # within the window before it may be announced. Engines that report no
    # confidence (legacy text path) fall back to the parser prior.
    ocr_name_min_confidence: float = 0.50
    name_single_frame_confidence: float = 0.90
    name_confirmations: int = 2
    name_confirm_window_sec: float = 4.0
    # A confirmed feed entry fires once; suppress repeats of the same
    # (killer, victim, action) for this long (feed lines persist seconds).
    feed_repeat_suppress_sec: float = 12.0
    # Run OCR every Nth sampled frame (ROI-diffs still run every frame).
    ocr_every_n_frames: int = 1
    # Resolution-keyed HUD profiles (S3): list of dicts
    # {name, width, height, rois:{killfeed, player_count, zone, minimap,
    # spectator_info}} from [[vision.profiles]] config tables. Empty =
    # shipped default profile only (minimap/spectator_info unavailable
    # until calibrated from real spectator footage — never invented).
    hud_profiles: list = field(default_factory=list)
    # Adaptive sampling (S3): bounds for activity-driven interval control.
    adaptive_sampling: bool = True
    adaptive_min_interval_sec: float = 0.25
    adaptive_max_interval_sec: float = 2.0
    # S5 spectator signals: enabled framework, but minimap analysis stays
    # unavailable until a profile calibrates the minimap ROI from real
    # spectator footage. Camera-switch is a candidate flag only.
    spectator_vision_enabled: bool = True
    camera_switch_threshold: float = 0.35

    def roi(self, name: str) -> tuple[float, float, float, float]:
        raw = self.rois.get(name) or DEFAULT_ROIS.get(name) or (0.0, 0.0, 1.0, 1.0)
        vals = tuple(float(v) for v in raw)
        if len(vals) != 4:
            return DEFAULT_ROIS.get(name, (0.0, 0.0, 1.0, 1.0))
        return vals  # type: ignore[return-value]


@dataclass
class AudioSettings:
    master_volume: float = 0.9
    emergency_muted: bool = False
    # null (simulated) | windows (offline SAPI) | edge (neural, needs .[tts,audio])
    # | elevenlabs (realistic cloud, needs key) | piper (offline neural, local voice file)
    tts_provider: str = "null"
    # S4: commentary output device — int index | name substring | None (default).
    output_device: object = None
    piper_voice_path: str = ""         # .onnx voice model (tools/piper or voices/)
    piper_bin: str = ""                # optional piper executable path (auto-detect if empty)
    elevenlabs_model: str = "eleven_multilingual_v2"  # supports Hindi + English
    # ElevenLabs credit budget (S2): characters ≈ credits on standard
    # voices. Default 8000 leaves headroom under the ~10k free tier.
    # Exhaustion NEVER silently overflows: hard stop → Piper fallback.
    elevenlabs_session_budget: int = 8000
    elevenlabs_warn_fraction: float = 0.8
    elevenlabs_cache_enabled: bool = True
    # Kokoro-82M local neural TTS (optional extra .[kokoro]; lazy-loaded,
    # never at startup; NOT the default). Model path = HF repo id or a
    # local snapshot dir (models/kokoro). Voices path = dir with <voice>.pt
    # packs (empty = pipeline-managed download/cache).
    kokoro_model_path: str = "hexgrad/Kokoro-82M"
    kokoro_voices_path: str = ""
    kokoro_device: str = "auto"        # auto (cuda if available else cpu) | cpu | cuda
    # Optional Roman-Hinglish → Devanagari normalization before the Hindi
    # pipeline. OFF by default: Kokoro Hindi is Devanagari-oriented, but
    # romanized input quality is unverified until a listening test.
    kokoro_roman_hinglish_normalize: bool = False
    # Bounded priority audio queue (continuous broadcast milestone).
    queue_max_depth: int = 8           # pending lines cap; lowest priority evicted first
    stale_after_sec: float = 20.0      # queued normal/background older than this is dropped, never spoken late
    allow_overlap: bool = False        # blueprint: NO overlapping commentary by default


@dataclass
class ProviderSettings:
    # template (offline) | groq | openai | openrouter | gemini | anthropic | ollama | custom
    llm_provider: str = "template"
    llm_model: str = "llama-3.3-70b-versatile"
    llm_base_url: str = ""             # custom/Ollama endpoint; empty = preset default
    llm_timeout_sec: float = 8.0
    llm_max_retries: int = 1
    obs_host: str = "127.0.0.1"
    obs_port: int = 4455
    # OBS-first video input: exact scene + source to screenshot. Empty =
    # user picks in the UI (dropdowns list real OBS scenes/inputs).
    obs_scene: str = ""
    obs_source: str = ""
    # Secrets (Groq API key, OBS password) are NEVER stored in config/DB/logs.
    # They come from environment variables GROQ_API_KEY / OBS_PASSWORD or the
    # OS credential store (keyring) at runtime only.
