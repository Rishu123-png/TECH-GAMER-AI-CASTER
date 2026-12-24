"""BroadcastDirector — continuous-conversation beats for quiet phases.

Generates background commentary (strategy/performance discussion,
verified-fact recaps, audience prompts) from shared MatchState ONLY:

* numbers come from recorded facts (last OCR player count, lifetime
  confirmed-elimination counter) — never estimated or invented;
* names come only from feed-confirmed identities;
* positions/teams/stats are never claimed (those lanes stay unknown);
* audience lines are verbal prompts/questions — the casters never
  pretend viewers replied and never fabricate audience statistics.

Turn-taking mirrors the template provider (A statement → B reaction),
respecting caster enabled/muted state and B's humour/Haryanvi settings.
Every line still passes the orchestrator's name-safety + repetition
guards in the engine before it can reach TTS. Silence remains valid:
the director self-throttles by interval and stays quiet while the
audio queue is busy or commentary is recent.
"""
from __future__ import annotations

import time

from ..logging_setup import get_logger
from ..models import CommentaryLine, CommentarySettings, EventType
from ..memory import MatchMemory

log = get_logger(__name__)

_HARYANVI_OPENERS = ["Arre bhai, ", "Sun bhai, ", "Haan toh bhai, "]


def _est_duration(text: str) -> float:
    return max(1.2, min(8.0, len(text) / 13.0))


class BroadcastDirector:
    def __init__(self, settings: CommentarySettings):
        self.settings = settings
        self._last_beat_at: float | None = None
        self._rotation: dict[str, int] = {}
        self.beats_emitted = 0

    def reset(self) -> None:
        self._last_beat_at = None
        self._rotation.clear()
        self.beats_emitted = 0

    def status(self) -> dict:
        return {"enabled": bool(getattr(self.settings, "broadcast_enabled", True)),
                "interval_sec": getattr(self.settings, "background_interval_sec", 30.0),
                "beats_emitted": self.beats_emitted,
                "last_beat_at": self._last_beat_at}

    # -- helpers ---------------------------------------------------------------
    def _pick(self, key: str, options: list[tuple[str, str]]) -> tuple[str, str]:
        idx = self._rotation.get(key, 0)
        self._rotation[key] = idx + 1
        return options[idx % len(options)]

    def _topics(self, memory: MatchMemory) -> list[tuple[str, str]]:
        """Available (key, priority) topics given verified state only."""
        topics: list[tuple[str, str]] = []
        if memory.current_player_count is not None:
            topics.append(("count", "normal"))
        if memory.event_counts.get(EventType.CONFIRMED_ELIMINATION.value, 0) > 0:
            topics.append(("eliminations", "normal"))
        if memory.confirmed_names():
            topics.append(("spotlight", "normal"))
        if (memory.event_counts.get(EventType.SAFE_ZONE_CHANGE.value, 0) > 0
                or memory.event_counts.get(EventType.FINAL_ZONE.value, 0) > 0):
            topics.append(("zone", "normal"))
        topics.append(("strategy", "background"))
        topics.append(("audience", "background"))
        return topics

    def _topic_texts(self, key: str, memory: MatchMemory) -> tuple[str, str] | None:
        if key == "count":
            count = memory.current_player_count
            return self._pick(key, [
                (f"Ek chhota sa scoreboard update — abhi {count} players is match mein bache hain.",
                 "Count jaise-jaise ghatega, har galti aur mehngi padegi. Endgame ka pressure alag hota hai."),
                (f"Abhi tak {count} players alive hain. Match abhi kaafi lamba hai, lekin momentum kabhi bhi palat sakta hai.",
                 "Bilkul, aur aisi lambi race mein patience hi sabse bada skill hota hai."),
            ])
        if key == "eliminations":
            n = memory.event_counts.get(EventType.CONFIRMED_ELIMINATION.value, 0)
            return self._pick(key, [
                (f"Ab tak is match mein {n} confirmed eliminations hum dekh chuke hain — feed par saaf record hai.",
                 "Har elimination ke saath lobby aur chhota hota hai, aur bachi hui teams par pressure badhta hai."),
                (f"Confirm hue eliminations ki ginati ab {n} ho gayi hai. Kaafi fight hui hai is lobby mein.",
                 "Aur yehi intensity endgame tak bani rehni chahiye — yahi tournament ka maza hai."),
            ])
        if key == "spotlight":
            names = memory.confirmed_names()
            name = names[-1]        # most recently feed-verified name
            return self._pick(key, [
                (f"{name} ka naam is match mein feed par humne dekha hai — aise players par endgame mein khaas nazar rehti hai.",
                 "Feed par naam aana matlab fight mein active rehna. Dekhte hain ye momentum aage bhi banta hai ya nahi."),
                (f"Ek naam jo feed par dikha — {name}. Ab dekhna hoga ki is player ki team match ko kahan tak le jaati hai.",
                 "Jaise-jaise lobby chhoti hogi, yehi active players sabse zyada matter karenge."),
            ])
        if key == "zone":
            return self._pick(key, [
                ("Zone jaise-jaise sikudta hai, positioning aur patience — dono hi test hote hain.",
                 "Jo team pehle se achhi jagah par hai, usi ko aksar endgame mein advantage milta hai."),
                ("Rotation phase mein sabse badi galti hoti hai jaldbazi. Pehle jagah, phir fight — yehi order kaam karta hai.",
                 "Bilkul, late rotation matlab edge par ladna padega — mushkil hoga."),
            ])
        if key == "audience":
            return self._pick(key, [
                ("Chat, ek chhota prediction ho jaye — aapke hisaab se kaunsi team endgame mein sabse strong lagegi?",
                 "Apna prediction comment mein bata dijiye — endgame aate hi dekhte hain kiski soch sahi nikli."),
                ("Aap log bhi batao, is match mein aapka favourite moment ab tak ka kaunsa raha?",
                 "Comment mein zaroor likho — aapke replies padhna hamesha interesting hota hai."),
            ])
        # strategy (always available, no facts claimed)
        return self._pick(key, [
            ("Shant phase mein bhi teams ke liye kaam bohot hota hai — information gather karna, rotation plan karna.",
             "Tournament mein wahi jeet-ta hai jo shanti mein bhi discipline rakhe. Bilkul sahi phase hai analysis ka."),
            ("Aise calm moments mein sabse important hota hai sochna — matlab, third-party fights se bachna aur utility bachakar rakhna.",
             "Haan bhai, greedy fight shanti mein sabse badi galti hoti hai. Patience rakho."),
            ("Agar aap ghar se dekh rahe ho toh ek cheez note karo — jo team jaldi panic nahi karti, wahi endgame control karti hai.",
             "Bilkul sahi. Composure hi champion teams ki pehchan hoti hai."),
        ])

    # -- main entry --------------------------------------------------------------
    def maybe_beat(self, memory: MatchMemory, casters: dict,
                   now: float | None = None, queue_depth: int = 0) -> list[CommentaryLine]:
        """Return background lines when a beat is due, else [].

        Due = enabled, match started, queue idle, interval elapsed since
        last beat AND since last spoken commentary.
        """
        if not getattr(self.settings, "broadcast_enabled", True):
            return []
        if memory.started_at is None:
            return []
        now = time.time() if now is None else now
        if queue_depth > 0:
            return []
        interval = max(1.0, float(getattr(self.settings, "background_interval_sec", 30.0)))
        anchor = self._last_beat_at or memory.started_at
        if now - anchor < interval:
            return []
        last_spoken = memory.last_commentary_at
        if last_spoken is not None and now - last_spoken < interval * 0.75:
            return []

        topics = self._topics(memory)
        idx = self._rotation.get("_topic_cursor", 0)
        self._rotation["_topic_cursor"] = idx + 1
        key, priority = topics[idx % len(topics)]
        pair = self._topic_texts(key, memory)
        if pair is None:
            return []
        a_text, b_text = pair

        b_profile = casters.get("B")
        b_on = b_profile is not None and b_profile.enabled and not b_profile.muted
        a_profile = casters.get("A")
        a_on = a_profile is not None and a_profile.enabled and not a_profile.muted
        # Light Haryanvi flavour for B, mirroring the template provider's
        # controlled cadence (never forced).
        if b_on and b_profile is not None and b_text:
            beats = self.beats_emitted
            if b_profile.haryanvi_intensity >= 2 or (b_profile.haryanvi_intensity == 1 and beats % 3 == 2):
                opener = _HARYANVI_OPENERS[beats % len(_HARYANVI_OPENERS)]
                b_text = opener + b_text[0].lower() + b_text[1:]

        lines: list[CommentaryLine] = []
        if a_on:
            lines.append(CommentaryLine("A", a_text, EventType.INACTIVITY,
                                        timestamp=now, est_duration_sec=_est_duration(a_text),
                                        priority=priority))
        if b_on:
            lines.append(CommentaryLine("B", b_text, EventType.INACTIVITY,
                                        timestamp=now, est_duration_sec=_est_duration(b_text),
                                        priority=priority))
        if not lines:
            return []
        self._last_beat_at = now
        self.beats_emitted += 1
        log.info("broadcast beat [%s] (%s): %r", key, priority, lines[0].text[:60])
        return lines
