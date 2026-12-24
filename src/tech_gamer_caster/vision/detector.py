"""Lightweight, dependency-free event detector.

Frames are plain grayscale ``bytes`` (width x height). OpenCV / MSS /
Pillow adapters convert real captures into this shape, so the detector
itself is unit-testable with synthetic frames on any machine.

Honesty note: ROI-diff detection can reliably say *"the kill-feed area
changed"*; it cannot by itself read names. Names/counts only arrive
through the OCR provider, and only then are they attached to events.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from typing import TYPE_CHECKING

from ..models import EventType, GameEvent, VisionSettings

if TYPE_CHECKING:
    from .ocr import OCRProvider


@dataclass
class Frame:
    width: int
    height: int
    gray: bytes                      # row-major, len == width*height
    timestamp: float = 0.0

    @staticmethod
    def solid(width: int, height: int, value: int, timestamp: float = 0.0) -> "Frame":
        return Frame(width, height, bytes([value]) * (width * height), timestamp or time.time())

    def with_roi_filled(self, x0f, y0f, x1f, y1f, value: int) -> "Frame":
        """Return a copy with a fractional ROI painted (synthetic tests/demo)."""
        data = bytearray(self.gray)
        x0, x1 = int(x0f * self.width), int(x1f * self.width)
        y0, y1 = int(y0f * self.height), int(y1f * self.height)
        for y in range(max(0, y0), min(self.height, y1)):
            base = y * self.width
            for x in range(max(0, x0), min(self.width, x1)):
                data[base + x] = value
        return Frame(self.width, self.height, bytes(data), self.timestamp)


def roi_bytes(frame: Frame, x0f: float, y0f: float, x1f: float, y1f: float) -> bytes:
    x0, x1 = int(x0f * frame.width), int(x1f * frame.width)
    y0, y1 = int(y0f * frame.height), int(y1f * frame.height)
    out = bytearray()
    for y in range(max(0, y0), min(frame.height, y1)):
        base = y * frame.width
        out += frame.gray[base + max(0, x0): base + max(0, x1)]
    return bytes(out)


def roi_mean(frame: Frame, x0f: float, y0f: float, x1f: float, y1f: float) -> float:
    data = roi_bytes(frame, x0f, y0f, x1f, y1f)
    return (sum(data) / len(data)) if data else 0.0


def mean_abs_diff(a: bytes, b: bytes) -> float:
    """Mean per-byte difference normalised to 0..1 (same-length ROIs only)."""
    if not a or len(a) != len(b):
        return 0.0
    return sum(abs(x - y) for x, y in zip(a, b)) / (len(a) * 255.0)


# HUD regions (fractions of frame). Kill feed top-right, player count
# top-left, zone banner centre-top in typical Free Fire HUD layouts.
KILLFEED_ROI = (0.62, 0.02, 0.99, 0.30)
PLAYERCOUNT_ROI = (0.01, 0.02, 0.20, 0.14)
ZONE_ROI = (0.35, 0.02, 0.65, 0.16)


class EventDetector:
    def __init__(self, settings: VisionSettings | None = None, ocr: OCRProvider | None = None,
                 rois: dict | None = None):
        from .roi import validate_rois
        self.s = settings or VisionSettings()
        self.ocr = ocr
        # Tunable HUD regions (calibration). Falls back to shipped defaults,
        # and to the module constants if a profile is somehow partial.
        self.rois = validate_rois(rois if rois is not None else getattr(self.s, "rois", None))
        # S3: resolution-keyed HUD profiles (default profile = current ROIs;
        # minimap/spectator_info stay unavailable until calibrated).
        from .hud_profiles import HudProfileStore
        self.profile_store = HudProfileStore(
            getattr(self.s, "hud_profiles", None), fallback_rois=self.rois)
        self.active_profile_name: str | None = None
        self.last_activity: float = 0.0     # last HUD-change magnitude (adaptive sampling signal)
        # S5: spectator signals (minimap/camera). Lazy import: spectator.py
        # imports roi helpers from this module.
        from .spectator import SpectatorVision
        self.spectator = SpectatorVision(
            enabled=bool(getattr(self.s, "spectator_vision_enabled", True)),
            camera_switch_threshold=float(getattr(self.s, "camera_switch_threshold", 0.35)))
        self.last_spectator: dict = {"available": False, "reason": "not analyzed yet"}
        self._prev_killfeed: bytes | None = None
        self._prev_zone: bytes | None = None
        self._last_player_count: int | None = None
        self._killfeed_times: list[float] = []
        self._last_event_at: float | None = None
        self._frames_seen = 0
        # Live readout surface (what the screen actually said — dashboards show this)
        self.last_ocr_text: str = ""
        self.last_ocr_at: float | None = None
        self.last_player_count_read: int | None = None
        self.last_zone_timer: int | None = None
        self._last_zone_timer: int | None = None
        self.last_feed_entries: list[dict] = []
        self._booyah_seen = False
        # OCR-confidence layer state
        self.last_ocr_words: list[dict] = []        # diagnostics (capped)
        self.last_ocr_latency_ms: float | None = None
        self._ocr_latency_samples: list[float] = []
        self.pending_names: list[dict] = []         # mid-confidence names awaiting confirmation
        self.rejected_names: list[dict] = []        # names refused by the confidence gate
        self._pending: dict[str, dict] = {}         # key -> sighting tracker
        self._announced_feed: dict[str, float] = {} # key -> last fired-at (repeat suppression)
        self._ocr_frame_counter = 0
        self._match_start_emitted = False
        self._recent_ocr_reads: list[dict] = []     # raw evidence ring (text + ts + latency)

    def reset(self) -> None:
        self._prev_killfeed = None
        self._prev_zone = None
        self._last_player_count = None
        self._killfeed_times.clear()
        self._last_event_at = None
        self._frames_seen = 0
        self.last_ocr_text = ""
        self.last_ocr_at = None
        self.last_player_count_read = None
        self.last_zone_timer = None
        self._last_zone_timer = None
        self.last_feed_entries = []
        self._booyah_seen = False
        self.last_ocr_words = []
        self.last_ocr_latency_ms = None
        self._ocr_latency_samples.clear()
        self.pending_names = []
        self.rejected_names = []
        self._pending.clear()
        self._announced_feed.clear()
        self._ocr_frame_counter = 0
        self._match_start_emitted = False
        self._recent_ocr_reads.clear()
        self.last_activity = 0.0
        try:
            self.spectator.reset()
        except Exception:
            pass
        self.last_spectator = {"available": False, "reason": "reset"}

    @property
    def ocr_latency_avg_ms(self) -> float:
        s = self._ocr_latency_samples
        return round(sum(s) / len(s), 1) if s else 0.0

    @property
    def ocr_name(self) -> str:
        return getattr(self.ocr, "name", "none") if self.ocr is not None else "none"

    # -- OCR plumbing ---------------------------------------------------------
    def _run_ocr(self, frame: Frame):
        """Run OCR once, returning (text, count, words_or_None).

        Word-aware providers (read_hud_words) give per-word confidences;
        legacy providers (read_hud only, e.g. test doubles) return
        words=None meaning "confidence unknown". Latency is measured here
        around the actual call.
        """
        t0 = time.time()
        words_fn = getattr(self.ocr, "read_hud_words", None)
        if callable(words_fn):
            try:
                result = words_fn(frame)
                self.last_ocr_latency_ms = round((time.time() - t0) * 1000, 1)
                self._ocr_latency_samples.append(self.last_ocr_latency_ms)
                self._ocr_latency_samples = self._ocr_latency_samples[-30:]
                return (getattr(result, "text", "") or "",
                        getattr(result, "player_count", None),
                        getattr(result, "words", None))
            except Exception:
                pass  # fall through to legacy/empty below
        try:
            text, count = self.ocr.read_hud(frame)
        except Exception:
            text, count = "", None
        self.last_ocr_latency_ms = round((time.time() - t0) * 1000, 1)
        self._ocr_latency_samples.append(self.last_ocr_latency_ms)
        self._ocr_latency_samples = self._ocr_latency_samples[-30:]
        return text or "", count, None

    @staticmethod
    def _feed_key(killer, victim, action) -> str:
        return f"{(killer or '').lower()}->{(victim or '').lower()}:{action}"

    def _reject_name(self, entry, now: float, reason: str) -> None:
        self.rejected_names.append({
            "killer": entry.killer, "victim": entry.victim, "action": entry.action,
            "ocr_confidence": entry.ocr_confidence, "reason": reason,
            "raw": entry.raw_line[:120], "at": now})
        self.rejected_names = self.rejected_names[-10:]

    def _name_gate(self, entry, now: float) -> tuple[bool, str, int]:
        """Decide whether a parsed feed entry may become a named event.

        Returns (fire, reason, sightings). Confidence-less entries
        (parser prior) keep the legacy single-frame behaviour. Entries
        WITH OCR confidence must clear the min-confidence floor and either
        a single high-confidence read or repeated sightings in the window.
        Repeat suppression applies to every path: a confirmed entry fires
        once, not on every frame its feed line persists.
        """
        key = self._feed_key(entry.killer, entry.victim, entry.action)
        last_fired = self._announced_feed.get(key)
        if last_fired is not None and now - last_fired < self.s.feed_repeat_suppress_sec:
            return False, "repeat_suppressed", 0
        if entry.ocr_confidence is None:
            return True, "parser_prior_single_frame", 1
        if entry.ocr_confidence < self.s.ocr_name_min_confidence:
            self._reject_name(entry, now,
                              f"ocr_confidence {entry.ocr_confidence:.2f} < "
                              f"min {self.s.ocr_name_min_confidence:.2f}")
            return False, "rejected_low_ocr_confidence", 0
        # expire stale pending sightings outside the confirm window
        pend = self._pending.get(key)
        if pend is None or now - pend["first_seen_at"] > self.s.name_confirm_window_sec:
            pend = {"count": 0, "first_seen_at": now, "conf_sum": 0.0, "entry": entry}
            self._pending[key] = pend
        pend["count"] += 1
        pend["conf_sum"] += entry.ocr_confidence
        pend["entry"] = entry
        if entry.ocr_confidence >= self.s.name_single_frame_confidence:
            return True, "single_high_confidence_read", pend["count"]
        if pend["count"] >= max(1, self.s.name_confirmations):
            return True, f"confirmed_over_{pend['count']}_frames", pend["count"]
        return False, f"pending_confirmation_{pend['count']}/{self.s.name_confirmations}", pend["count"]

    def _refresh_pending_readout(self, now: float) -> None:
        out = []
        for key, pend in list(self._pending.items()):
            if now - pend["first_seen_at"] > self.s.name_confirm_window_sec:
                del self._pending[key]
                continue
            e = pend["entry"]
            out.append({"killer": e.killer, "victim": e.victim, "action": e.action,
                        "sightings": pend["count"],
                        "avg_ocr_confidence": round(pend["conf_sum"] / max(1, pend["count"]), 3),
                        "first_seen_at": pend["first_seen_at"]})
        self.pending_names = out

    def detect(self, frame: Frame, now: float | None = None) -> list[GameEvent]:
        from .killfeed import (parse_killfeed_text, parse_killfeed_words,
                               parse_zone_timer)
        now = frame.timestamp or (now if now is not None else time.time())
        self._frames_seen += 1
        events: list[GameEvent] = []

        profile = self.profile_store.select(frame.width, frame.height)
        self.active_profile_name = profile.name
        rois = self.profile_store.merged_rois(profile, self.rois)
        killfeed = roi_bytes(frame, *rois["killfeed"])
        zone = roi_bytes(frame, *rois["zone"])
        diff = mean_abs_diff(self._prev_killfeed, killfeed) if self._prev_killfeed is not None else 0.0
        self.last_activity = diff
        # S5 spectator signals (status-only; no commentary events from
        # minimap/camera until evaluated on real footage in S6).
        try:
            self.last_spectator = self.spectator.analyze(frame, rois, killfeed_diff=diff)
            mm = self.last_spectator.get("minimap_activity")
            if mm:
                self.last_activity = max(self.last_activity, float(mm))
        except Exception:
            pass
        diff_fired = diff >= self.s.killfeed_diff_threshold

        # --- OCR: read the actual HUD text (names / count / timer / booyah) ---
        # Words carry engine confidences when available; the kill-feed
        # parser attaches them per name (see vision/killfeed.py). When
        # ocr_every_n_frames > 1, skipped frames keep the last readout
        # values untouched (staleness stays visible via last_ocr_at).
        ocr_text, count, ocr_words = "", None, None
        run_ocr = self.ocr is not None
        if run_ocr and self.s.ocr_every_n_frames > 1:
            self._ocr_frame_counter += 1
            run_ocr = (self._ocr_frame_counter % self.s.ocr_every_n_frames == 0)
        if run_ocr:
            ocr_text, count, ocr_words = self._run_ocr(frame)
            self.last_ocr_text = ocr_text
            self.last_ocr_at = now
            self.last_player_count_read = count
            self.last_ocr_words = [w.to_dict() for w in (ocr_words or [])][:40]
            self._recent_ocr_reads.append({
                "at": now, "text_tail": ocr_text[-160:], "words": len(ocr_words or []),
                "latency_ms": self.last_ocr_latency_ms})
            self._recent_ocr_reads = self._recent_ocr_reads[-10:]
        feed_entries = []
        if ocr_words:
            # Word-aware engines: the kill-feed ROI is the evidence region.
            # Words outside it never form feed entries, and there is no
            # raw-text fallback (bbox-less engines use the legacy path).
            feed_entries = parse_killfeed_words(ocr_words, frame.width, frame.height,
                                                rois["killfeed"], "killfeed")
        elif ocr_text:
            feed_entries = parse_killfeed_text(ocr_text)
        self.last_feed_entries = [
            {"killer": e.killer, "victim": e.victim, "action": e.action,
             "confidence": e.confidence, "ocr_confidence": e.ocr_confidence,
             "confidence_source": e.confidence_source, "raw": e.raw_line}
            for e in feed_entries]
        zone_timer = parse_zone_timer(ocr_text) if ocr_text else None
        if run_ocr:
            self.last_zone_timer = zone_timer

        count_ocr_conf = None
        if ocr_words and count is not None:
            for w in ocr_words:
                if w.confidence is not None and any(c.isdigit() for c in w.text):
                    count_ocr_conf = w.confidence
                    break

        if count is not None and count != self._last_player_count:
            # Match-start heuristic: the FIRST plausible alive-count read of
            # a session. Labelled as inference from evidence, never as a
            # read start-screen banner (we have no verified start cue yet).
            if (self._last_player_count is None and count >= 40
                    and not self._match_start_emitted):
                self._match_start_emitted = True
                hs_meta = {"heuristic": "first_player_count_read"}
                if count_ocr_conf is not None:
                    hs_meta["ocr_confidence"] = count_ocr_conf
                events.append(GameEvent(
                    type=EventType.MATCH_START, confidence=0.72,
                    evidence=f"first HUD player-count read ({count} alive) — "
                             "match appears started (heuristic)",
                    player_count=count, timestamp=now, source="vision",
                    metadata=hs_meta, verification_status="inferred"))
            pc_meta = {"ocr_text_tail": ocr_text[-80:]}
            if count_ocr_conf is not None:
                pc_meta["ocr_confidence"] = count_ocr_conf
            events.append(GameEvent(
                type=EventType.PLAYER_COUNT_CHANGE, confidence=0.9,
                evidence=f"HUD player count changed to {count} (OCR)",
                player_count=count, timestamp=now, source="vision",
                metadata=pc_meta))
            if count <= 10 and (self._last_player_count is None or self._last_player_count > 10):
                events.append(GameEvent(
                    type=EventType.FINAL_ZONE, confidence=0.9,
                    evidence=f"only {count} players remain - late zone situation (OCR count)",
                    player_count=count, timestamp=now, source="vision"))
            self._last_player_count = count

        if "booyah" in ocr_text.lower() and not self._booyah_seen:
            booyah_conf = None
            if ocr_words:
                for w in ocr_words:
                    if "booyah" in (w.text or "").lower():
                        booyah_conf = w.confidence
                        break
            if booyah_conf is not None and booyah_conf < self.s.ocr_name_min_confidence:
                self.rejected_names.append({
                    "killer": None, "victim": None, "action": "booyah",
                    "ocr_confidence": booyah_conf,
                    "reason": f"booyah word ocr_confidence {booyah_conf:.2f} too low",
                    "raw": "BOOYAH", "at": now})
                self.rejected_names = self.rejected_names[-10:]
            else:
                self._booyah_seen = True
                b_meta = {}
                b_conf = 0.95
                if booyah_conf is not None:
                    from .killfeed import ocr_event_confidence
                    b_meta["ocr_confidence"] = booyah_conf
                    b_conf = max(0.85, ocr_event_confidence(booyah_conf))
                events.append(GameEvent(
                    type=EventType.BOOYAH, confidence=b_conf,
                    evidence="Booyah victory text read by OCR", timestamp=now,
                    source="vision", metadata=b_meta))
                # A Booyah screen implies the match is over — labelled
                # inference chained from the verified Booyah read above.
                events.append(GameEvent(
                    type=EventType.MATCH_END, confidence=0.9,
                    evidence="Booyah screen implies match end (inference from verified Booyah text)",
                    timestamp=now, source="vision", verification_status="inferred",
                    metadata={"inferred_from": "booyah", **b_meta}))

        # --- Named feed events from OCR (real player names, when read) ----------
        # Every entry first passes the name gate: OCR-confidence floor,
        # single-frame high-confidence shortcut OR multi-frame confirmation,
        # and once-only firing per feed line (see _name_gate).
        named_fired = False
        for entry in feed_entries:
            fire, gate_reason, sightings = self._name_gate(entry, now)
            if not fire:
                continue
            conf = entry.confidence
            combined_ocr = None
            if entry.ocr_confidence is not None and sightings > 1:
                # Independent repeated reads of the same name are stronger
                # evidence than one read: combine as 1-(1-p)^n. The raw
                # per-read ocr_confidence stays in metadata untouched.
                from .killfeed import ocr_event_confidence
                combined_ocr = round(1 - (1 - entry.ocr_confidence) ** sightings, 3)
                conf = ocr_event_confidence(combined_ocr)
            if diff_fired:
                if entry.ocr_confidence is None:
                    conf = max(conf, 0.88)  # legacy: visual change + names agree
                else:
                    conf = min(0.97, conf + 0.04)  # small corroboration bonus
            if entry.killer and entry.victim:
                evidence = f"kill feed: {entry.killer} -> {entry.victim} ({entry.action}, OCR)"
            elif entry.victim:
                evidence = f"kill feed: {entry.victim} {entry.action} (OCR)"
            else:
                evidence = f"kill feed: {entry.killer} {entry.action} (OCR)"
            if entry.ocr_confidence is not None:
                evidence += f" ocr_conf={entry.ocr_confidence:.2f}"
            meta = {"killer": entry.killer, "action": entry.action,
                    "ocr_line": entry.raw_line[:120],
                    "ocr_confidence": entry.ocr_confidence,
                    "ocr_confidence_combined": combined_ocr,
                    "confirmations": sightings,
                    "confidence_source": entry.confidence_source,
                    "killer_confidence": entry.killer_confidence,
                    "victim_confidence": entry.victim_confidence,
                    "gate": gate_reason, "killfeed_diff": round(diff, 4)}
            events.append(GameEvent(
                type=EventType.KNOCK_DOWN if entry.action == "knock" else EventType.CONFIRMED_ELIMINATION,
                confidence=round(min(conf, 0.97), 3), evidence=evidence,
                player_name=entry.victim, timestamp=now, source="vision",
                verification_status="verified",
                vision_confidence=round(diff, 3) if diff_fired else None,
                metadata=meta))
            key = self._feed_key(entry.killer, entry.victim, entry.action)
            self._announced_feed[key] = now
            self._pending.pop(key, None)
            named_fired = True
            self._killfeed_times.append(now)
        self._refresh_pending_readout(now)

        # --- Generic kill-feed change (ROI diff) when OCR gave no names ---------
        if diff_fired and not named_fired:
            events.append(GameEvent(
                type=EventType.KILL_FEED_CHANGE,
                confidence=round(min(0.95, 0.55 + diff * 2.0), 3),
                evidence="kill feed area changed on screen (no readable name)",
                timestamp=now, source="vision", verification_status="uncertain",
                vision_confidence=round(diff, 3), metadata={"diff": round(diff, 4)}))
            self._killfeed_times.append(now)

        if diff_fired or named_fired:
            recent = [t for t in self._killfeed_times if now - t <= self.s.multi_engagement_window_sec]
            if len(recent) >= self.s.multi_engagement_count:
                events.append(GameEvent(
                    type=EventType.MULTIPLE_ENGAGEMENTS, confidence=0.85,
                    evidence=f"{len(recent)} kill-feed events within "
                             f"{int(self.s.multi_engagement_window_sec)}s",
                    timestamp=now, source="vision", verification_status="inferred"))

        # --- Zone timer from OCR ---------------------------------------------------
        if zone_timer is not None and (self._last_zone_timer is None
                                       or abs(zone_timer - self._last_zone_timer) >= 5):
            zt_meta = {"zone_timer_sec": zone_timer}
            if ocr_words:
                for w in ocr_words:
                    if w.confidence is not None and ":" in (w.text or ""):
                        zt_meta["ocr_confidence"] = w.confidence
                        break
            events.append(GameEvent(
                type=EventType.SAFE_ZONE_CHANGE, confidence=0.85,
                evidence=f"zone shrinking in {zone_timer // 60}:{zone_timer % 60:02d} (OCR timer)",
                timestamp=now, source="vision", metadata=zt_meta))
        if zone_timer is not None:
            self._last_zone_timer = zone_timer

        self._prev_killfeed = killfeed

        # --- Zone banner ROI change (fallback when OCR read nothing) ------------
        if self._prev_zone is not None and not events:
            zdiff = mean_abs_diff(self._prev_zone, zone)
            self.last_activity = max(self.last_activity, zdiff)
            if zdiff >= self.s.killfeed_diff_threshold * 1.5:
                events.append(GameEvent(
                    type=EventType.SAFE_ZONE_CHANGE, confidence=round(min(0.9, 0.5 + zdiff * 2), 3),
                    evidence="zone indicator area changed on screen",
                    timestamp=now, source="vision", verification_status="inferred",
                    vision_confidence=round(zdiff, 3), metadata={"diff": round(zdiff, 4)}))
        self._prev_zone = zone

        if events:
            self._last_event_at = now
        return events
