"""ElevenLabs credit manager (S2) — budget, estimates, actuals, per-caster.

The free allowance is ~10,000 credits; on standard ElevenLabs voices
1 character ≈ 1 credit, so a chatty commentary day can burn the tier in
roughly one match. This tracker makes spend *visible and bounded*:

* **Estimated** usage = characters we asked to synthesise this session
  (counted before the HTTP call, so the budget gate works offline).
* **Provider-reported actual** = account totals from ElevenLabs'
  subscription endpoint (`character_count` / `character_limit`) when a
  refresh succeeds. Kept separate — never conflated with estimates.
* Per-caster split (A/B) for the dashboard.
* Warning at ``warn_fraction`` (default 80%) of the session budget;
  **hard stop** at exhaustion — the provider must not call the API,
  it falls back instead. The budget can never be silently exceeded:
  `can_afford` is checked BEFORE every synthesis.

The tracker is transport-agnostic: the engine persists rows via the
``on_log`` callback (DB), dashboards read ``status()``.
"""
from __future__ import annotations

import threading

from ..logging_setup import get_logger

log = get_logger(__name__)


class CreditTracker:
    def __init__(self, session_budget: int = 8000, warn_fraction: float = 0.8,
                 on_log=None):
        self.session_budget = max(0, int(session_budget))
        self.warn_fraction = min(0.99, max(0.01, float(warn_fraction)))
        self.on_log = on_log            # cb(caster_id, est, actual_or_None, kind, detail)
        self._lock = threading.Lock()
        self._estimated = 0
        self._actual_known = 0          # sum of provider-reported per-call actuals (if any)
        self._provider_total: int | None = None     # account character_count
        self._provider_limit: int | None = None     # account character_limit
        self._per_caster: dict[str, dict] = {}
        self._warned = False
        self._exhausted_warned = False

    # -- estimation ------------------------------------------------------------
    @staticmethod
    def estimate(text: str) -> int:
        """Estimated credits for one synthesis (≈ characters sent)."""
        return len(text or "")

    def _governing_used(self) -> int:
        """The number compared against the session budget: our estimate,
        or the provider-reported account total if larger (both tracked,
        the budget protects against whichever is worse)."""
        return max(self._estimated,
                   self._provider_total or 0,
                   self._actual_known)

    def can_afford(self, caster_id: str, text: str) -> tuple[bool, int]:
        """(ok, estimate). False once the session budget would be exceeded."""
        est = self.estimate(text)
        with self._lock:
            if self.session_budget <= 0:
                return False, est
            return (self._governing_used() + est) <= self.session_budget, est

    def exhausted(self) -> bool:
        with self._lock:
            return self.session_budget > 0 and self._governing_used() >= self.session_budget

    # -- recording ---------------------------------------------------------------
    def record(self, caster_id: str, text: str, actual_chars: int | None = None,
               cache_hit: bool = False) -> dict:
        est = 0 if cache_hit else self.estimate(text)
        with self._lock:
            row = self._per_caster.setdefault(
                caster_id, {"estimated": 0, "actual_known": 0, "calls": 0, "cache_hits": 0})
            row["calls"] += 1
            if cache_hit:
                row["cache_hits"] += 1
            else:
                row["estimated"] += est
                self._estimated += est
                if actual_chars is not None:
                    row["actual_known"] += int(actual_chars)
                    self._actual_known += int(actual_chars)
            governing = self._governing_used()
            warn_at = self.session_budget * self.warn_fraction
            status = self.status_locked(governing)
            kind = "cache_hit" if cache_hit else "synthesis"
            if self.on_log is not None:
                try:
                    self.on_log(caster_id, est, actual_chars, kind,
                                f"session_est={self._estimated} governing={governing}")
                except Exception:
                    pass
            if not cache_hit and not self._warned and governing >= warn_at and self.session_budget:
                self._warned = True
                log.warning("ElevenLabs budget warning: %d/%d estimated credits used (%.0f%%) — "
                            "fallback voices will take over at exhaustion",
                            governing, self.session_budget, 100.0 * governing / self.session_budget)
            if not cache_hit and not self._exhausted_warned and governing >= self.session_budget and self.session_budget:
                self._exhausted_warned = True
                log.warning("ElevenLabs session budget EXHAUSTED (%d) — hard stop, fallback voice active",
                            self.session_budget)
            return status

    def set_provider_reported(self, total_chars: int | None, limit_chars: int | None) -> None:
        """Store account-level actuals from the subscription endpoint."""
        with self._lock:
            if total_chars is not None:
                self._provider_total = int(total_chars)
            if limit_chars is not None:
                self._provider_limit = int(limit_chars)

    def reset_session(self) -> None:
        """New match/session: session estimates restart; account-level
        provider totals are kept (they are account facts, not session)."""
        with self._lock:
            self._estimated = 0
            self._actual_known = 0
            self._per_caster.clear()
            self._warned = False
            self._exhausted_warned = False

    # -- status ---------------------------------------------------------------------
    def status_locked(self, governing: int | None = None) -> dict:
        governing = self._governing_used() if governing is None else governing
        budget = self.session_budget
        return {
            "budget": budget,
            "estimated_used": self._estimated,
            "actual_used_known": self._actual_known,
            "provider_reported_total": self._provider_total,
            "provider_reported_limit": self._provider_limit,
            "governing_used": governing,
            "remaining_estimated": max(0, budget - governing) if budget else 0,
            "warning": bool(budget and governing >= budget * self.warn_fraction),
            "exhausted": bool(budget and governing >= budget),
            "warn_fraction": self.warn_fraction,
            "per_caster": {k: dict(v) for k, v in self._per_caster.items()},
            "note": ("estimated = chars synthesised this session; provider_reported = "
                     "account character_count from ElevenLabs subscription endpoint "
                     "(actual). Budget governs on the larger of the two."),
        }

    def status(self) -> dict:
        with self._lock:
            return self.status_locked()
