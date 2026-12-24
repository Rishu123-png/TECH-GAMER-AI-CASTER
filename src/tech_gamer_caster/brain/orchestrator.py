"""Commentary orchestrator — the single brain coordinating both casters.

Decides, per verified event: speak or stay silent, who speaks, and
whether a line is a duplicate. Silence is a valid professional choice:
inactivity events stay quiet inside the silence-tolerance window.
"""
from __future__ import annotations

import logging
import time

from ..logging_setup import get_logger
from ..memory import EventValidator, MatchMemory
from ..models import (EMERGENCY_EVENT_TYPES, CommentaryLine, CommentarySettings,
                      EventType, GameEvent, priority_for_event)
from .providers import LLMProvider

log = get_logger(__name__)


def _jaccard(a: str, b: str) -> float:
    ta, tb = set(a.lower().split()), set(b.lower().split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


class CommentaryOrchestrator:
    def __init__(self, provider: LLMProvider, validator: EventValidator,
                 settings: CommentarySettings, audio_busy: bool = False):
        self.provider = provider
        self.validator = validator
        self.settings = settings
        self._last_by_type: dict[str, float] = {}
        self.decisions: list[dict] = []   # audit-friendly decision log for the UI
        self._last_generate_ms: float | None = None

    def reset(self) -> None:
        self._last_by_type.clear()
        self.decisions.clear()

    def decide(self, event: GameEvent, memory: MatchMemory, casters: dict,
               audio_queue_depth: int = 0, now: float | None = None) -> tuple[list[CommentaryLine], str]:
        now = event.timestamp if now is None else now
        et = event.type
        self._last_generate_ms = None
        emergency = et in EMERGENCY_EVENT_TYPES

        # 1) Verified? (validator already applied by engine for storage,
        #    but orchestrator re-checks so unverified never reaches the mic)
        accepted, reason = self.validator.validate(event)
        if not accepted and not emergency:
            self._record(event, [], f"suppressed_unverified: {reason}")
            return [], f"suppressed_unverified: {reason}"

        # 2) Silence tolerance: calm gameplay deserves calm casters.
        if et == EventType.INACTIVITY and not emergency:
            last = memory.last_event_at or memory.started_at or now
            if (now - last) < self.settings.silence_tolerance_sec:
                self._record(event, [], "silence_tolerance")
                return [], "silence_tolerance: still inside calm window"

        # 3) Per-type cooldown (emergencies bypass)
        if not emergency:
            last_at = self._last_by_type.get(et.value)
            if last_at is not None and (now - last_at) < self.settings.cooldown_sec:
                self._record(event, [], "cooldown")
                return [], "cooldown: same event type commented too recently"

        # 4) Backlog guard: don't pile speech up when the queue is full.
        if audio_queue_depth >= self.settings.max_queue and not emergency:
            self._record(event, [], "queue_full")
            return [], "queue_full: dropping low-priority commentary"

        # 5) Generate dialogue (timed: LLM/template latency is a named
        #    stage in the event→audio budget)
        t_gen = time.time()
        lines = self.provider.generate(event, memory, casters, self.settings)
        gen_ms = round((time.time() - t_gen) * 1000, 1)
        self._last_generate_ms = gen_ms
        lines = [ln for ln in lines if ln.text.strip()]

        # 5b+6) Name-safety (S1 second wall) + repetition guards — shared
        # with the broadcast director via guard_lines().
        extra = {n for n in (event.player_name, (event.metadata or {}).get("killer")) if n}
        lines, guard_decision = self.guard_lines(lines, memory, extra_verified=extra)
        if guard_decision and not lines:
            self._record(event, [], guard_decision.split(":")[0])
            return [], guard_decision

        if lines:
            prio = priority_for_event(et)
            for ln in lines:
                ln.priority = prio
                ln.source_event_ts = event.timestamp
            self._last_by_type[et.value] = now
            for ln in lines:
                memory.add_commentary(ln)
        self._record(event, lines, "speaking" if lines else "no_lines_generated")
        return lines, ("speaking" if lines else "no_lines_generated")

    def guard_lines(self, lines: list[CommentaryLine], memory: MatchMemory,
                    extra_verified=()) -> tuple[list[CommentaryLine], str | None]:
        """Name-safety (S1 second wall) + repetition guard, shared by
        event commentary and broadcast-director beats.

        Returns (kept_lines, decision_string_or_None). A non-None second
        value with empty kept means every line was dropped by that guard
        (decision strings match decide()'s historical return values).
        """
        lines = [ln for ln in lines if ln.text.strip()]
        if getattr(self.settings, "name_guard_enabled", True) and lines:
            from .groq_commentary import filter_lines
            verified = set(memory.verified_identity_set()) | set(extra_verified)
            lines, rejected = filter_lines(lines, verified)
            for _ln, bad in rejected:
                log.warning("orchestrator name guard dropped line (unverified %s): %r",
                            bad, _ln.text[:80])
            if not lines:
                return [], "name_guard_rejected: unverified name in generated line"
        if self.settings.repetition_guard and lines:
            recent = memory.recent_commentary_texts(6)
            kept = []
            for ln in lines:
                if any(_jaccard(ln.text, r) > 0.75 for r in recent):
                    log.info("repetition guard dropped similar line: %r", ln.text[:60])
                    continue
                kept.append(ln)
            lines = kept
            if not lines:
                return [], "duplicate_suppressed"
        return lines, None

    def _record(self, event: GameEvent, lines: list[CommentaryLine], decision: str) -> None:
        self.decisions.append({
            "event_type": event.type.value, "decision": decision,
            "lines": [ln.to_dict() for ln in lines], "at": time.time(),
            "generate_ms": self._last_generate_ms,
            "event_confidence": round(event.confidence, 3),
            "ocr_confidence": (event.metadata or {}).get("ocr_confidence"),
        })
        self.decisions = self.decisions[-100:]
        log.info("orchestrator: %s -> %s (%d line(s))", event.type.value, decision, len(lines))
