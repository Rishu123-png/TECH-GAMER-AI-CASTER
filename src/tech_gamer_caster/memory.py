"""Match Memory + Event Validator.

Memory keeps one isolated timeline per match session (a new match must
never inherit the previous match's commentary context). The validator
decides whether a detected event is solid enough to be announced.
"""
from __future__ import annotations

import time

from .models import CommentaryLine, EventType, GameEvent, VisionSettings


class MatchMemory:
    def __init__(self, cooldown_sec: float = 4.0):
        self.session_id: int | None = None
        self.tournament_name = ""
        self.match_name = ""
        self.match_number: int | None = None
        self.started_at: float | None = None
        self.phase: str = "lobby"          # lobby | early | mid | final_zone | finished
        self.events: list[GameEvent] = []
        self.commentary: list[CommentaryLine] = []
        self.player_count_history: list[tuple[float, int]] = []
        self.last_speaker: str | None = None
        self.last_commentary_at: float | None = None
        self.last_event_at: float | None = None
        self._cooldown_sec = cooldown_sec
        self._last_by_key: dict[str, float] = {}

    # -- lifecycle ----------------------------------------------------------
    def start_match(self, session_id, tournament_name, match_name, match_number) -> None:
        """Fresh, isolated memory for a new match (blueprint §6/§11C)."""
        self.session_id = session_id
        self.tournament_name = tournament_name or ""
        self.match_name = match_name or ""
        self.match_number = match_number
        self.started_at = time.time()
        self.phase = "early"
        self.events.clear()
        self.commentary.clear()
        self.player_count_history.clear()
        self.last_speaker = None
        self.last_commentary_at = None
        self.last_event_at = None
        self._last_by_key.clear()

    def reset(self) -> None:
        self.start_match(None, "", "", None)
        self.phase = "lobby"

    # -- events ---------------------------------------------------------------
    def _key(self, event: GameEvent) -> str:
        return f"{event.type.value}:{event.evidence[:40]}"

    def is_duplicate(self, event: GameEvent, now: float | None = None) -> bool:
        now = event.timestamp if now is None else now
        last = self._last_by_key.get(self._key(event))
        return last is not None and (now - last) < self._cooldown_sec

    def add_event(self, event: GameEvent) -> bool:
        """Store event. Returns False if suppressed as an exact duplicate."""
        if self.is_duplicate(event):
            return False
        self._last_by_key[self._key(event)] = event.timestamp
        self.events.append(event)
        self.last_event_at = event.timestamp
        if event.player_count is not None:
            self.player_count_history.append((event.timestamp, event.player_count))
        if event.type == EventType.FINAL_ZONE:
            self.phase = "final_zone"
        elif event.type == EventType.BOOYAH:
            self.phase = "finished"
        elif event.type == EventType.MATCH_END:
            self.phase = "finished"
        elif event.type == EventType.MATCH_START:
            self.phase = "early"
        return True

    def add_commentary(self, line: CommentaryLine) -> None:
        self.commentary.append(line)
        self.last_speaker = line.speaker
        self.last_commentary_at = line.timestamp

    # -- context for the brain -------------------------------------------
    @property
    def current_player_count(self) -> int | None:
        return self.player_count_history[-1][1] if self.player_count_history else None

    def recent_events(self, n: int = 8) -> list[GameEvent]:
        return self.events[-n:]

    def timeline(self, limit: int = 50) -> list[dict]:
        """The ONE structured match timeline both casters share.

        Per verified/stored event: timestamp, type, evidence, EVENT
        confidence, OCR confidence (when the engine reported one — kept
        distinct), player/killer names only when verified on screen,
        player count, and provenance (source + gate). This is the same
        surface the DB persists, so live context and history agree.
        """
        out = []
        for ev in self.events[-limit:]:
            meta = ev.metadata or {}
            out.append({
                "timestamp": ev.timestamp,
                "type": ev.type.value,
                "evidence": ev.evidence,
                "confidence": round(ev.confidence, 3),
                "ocr_confidence": meta.get("ocr_confidence"),
                "confidence_source": meta.get("confidence_source"),
                "player_name": ev.player_name,
                "killer": meta.get("killer"),
                "team_name": ev.team_name,
                "player_count": ev.player_count,
                "source": ev.source,
                "gate": meta.get("gate"),
                "event_id": ev.id,
            })
        return out

    def confirmed_names(self) -> list[str]:
        """Player names verified on screen so far this match (chronological,
        unique) — the only names commentary may ever use."""
        seen: list[str] = []
        for ev in self.events:
            for name in (ev.player_name, (ev.metadata or {}).get("killer")):
                if name and name not in seen:
                    seen.append(name)
        return seen

    def recent_commentary_texts(self, n: int = 6) -> list[str]:
        return [c.text for c in self.commentary[-n:]]

    def context_summary(self) -> str:
        lines = [
            f"Match: {self.tournament_name or 'TECH GAMER'} {self.match_name or ''}".strip(),
            f"Phase: {self.phase}",
        ]
        if self.current_player_count is not None:
            lines.append(f"Players remaining (last confirmed): {self.current_player_count}")
        for ev in self.recent_events(5):
            meta = ev.metadata or {}
            ocr = (f" ocr_conf={meta['ocr_confidence']:.2f}"
                   if isinstance(meta.get("ocr_confidence"), (int, float)) else "")
            lines.append(f"- [{ev.type.value} conf={ev.confidence:.2f}{ocr}] {ev.evidence}")
        return "\n".join(lines)

    def stats(self) -> dict:
        return {
            "events": len(self.events),
            "commentary": len(self.commentary),
            "a_lines": sum(1 for c in self.commentary if c.speaker == "A"),
            "b_lines": sum(1 for c in self.commentary if c.speaker == "B"),
            "phase": self.phase,
            "player_count": self.current_player_count,
            "last_speaker": self.last_speaker,
        }


class EventValidator:
    """Confidence gate. Low-confidence events are stored as *uncertain*
    and, per blueprint default, never announced automatically."""

    def __init__(self, settings: VisionSettings, commentary_settings):
        self.v = settings
        self.c = commentary_settings

    def validate(self, event: GameEvent) -> tuple[bool, str]:
        threshold = self.v.kill_elimination_threshold \
            if event.type == EventType.CONFIRMED_ELIMINATION \
            else self.v.confidence_threshold
        if event.confidence >= threshold:
            return True, "accepted"
        if self.c.unverified_announcements and event.confidence >= 0.5:
            return True, "accepted_unverified_opt_in"
        return False, f"confidence {event.confidence:.2f} below threshold {threshold:.2f}"

    def events_within(self, memory: MatchMemory, event_type: EventType,
                      window_sec: float, now: float) -> int:
        return sum(1 for e in memory.events
                   if e.type == event_type and (now - e.timestamp) <= window_sec)
