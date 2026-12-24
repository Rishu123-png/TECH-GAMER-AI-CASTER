"""Kill-feed OCR text → structured (killer, victim, action) parsing.

Free Fire screen text comes in a few shapes (top-right kill feed and
centre knock/elimination banners), e.g.::

    "ShadowFox [gun-icon] RahulVerma"        killer [weapon] victim
    "ShadowFox knocked down RahulVerma"
    "RahulVerma eliminated by ShadowFox"
    "RahulVerma knocked down"                 victim only
    "RahulVerma eliminated"

The parser ONLY returns names that literally appear in the OCR text and
pass gamer-tag validation (charset/length/stoplist). OCR garbage tokens
(weapon-icon misreads, HUD words, pure symbols/numbers) are rejected —
a garbled read degrades to the generic ROI-diff event, never to an
invented name. This is the blueprint's core safety rule, enforced here.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# OCR words that are never player names (verbs, HUD labels, weapons, UI).
STOPLIST = {
    "knocked", "knock", "down", "eliminated", "eliminate", "killed", "kill",
    "by", "was", "were", "has", "have", "the", "a", "an", "zone", "shrinking",
    "alive", "players", "player", "match", "booyah", "headshot", "weapon",
    "rifle", "pistol", "shotgun", "sniper", "smg", "ar", "mp5", "ak", "m4a1",
    "awm", "kar98", "vector", "ump", "groza", "famas", "scar", "mp40",
    "revived", "revive", "rescued", "team", "squad", "victory", "winner",
    "damage", "hit", "miss", "final", "circle", "safe", "watch", "live",
    "killer", "victim", "enemy", "teammate", "you", "your",
}

# Valid gamer-tag token after stripping OCR noise characters at the edges.
_EDGE_NOISE = re.compile(r"^[^A-Za-z0-9]+|[^A-Za-z0-9]+$")
_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{1,23}$")


def is_plausible_tag(token: str) -> bool:
    t = _EDGE_NOISE.sub("", token or "")
    if len(t) < 2 or len(t) > 24:
        return False
    if not _TAG_RE.match(t):
        return False
    if t.lower() in STOPLIST:
        return False
    if t.isdigit():  # pure numbers are timers/scores, not names
        return False
    if not any(c.isalpha() for c in t):
        return False
    # All-caps 2-3 letter tokens are usually misread icons/UI (AK, MP…) — but
    # long all-caps tags (e.g. SHADOW) are fine.
    if t.isupper() and len(t) <= 3:
        return False
    return True


def clean_tag(token: str) -> str:
    return _EDGE_NOISE.sub("", token or "")


@dataclass
class FeedEntry:
    killer: str | None
    victim: str | None
    action: str            # "elimination" | "knock" | "unknown"
    confidence: float
    raw_line: str


_KNOCK_PATTERNS = [
    re.compile(r"(?P<k>\S+)\s+(?:knocked(?:\s+down)?|knock)\s+(?P<v>\S+)", re.I),
    re.compile(r"(?P<v>\S+)\s+(?:was\s+)?knocked(?:\s+down)?\b", re.I),
]
_ELIM_PATTERNS = [
    re.compile(r"(?P<v>\S+)\s+(?:was\s+)?(?:eliminated|killed)\s+by\s+(?P<k>\S+)", re.I),
    re.compile(r"(?P<k>\S+)\s+(?:eliminated|killed)\s+(?P<v>\S+)", re.I),
    re.compile(r"(?P<v>\S+)\s+(?:was\s+)?(?:eliminated|killed)\b", re.I),
]
# "Killer <garbage/icon tokens> Victim": exactly two plausible tags on a line,
# separated by 1-3 non-tag tokens (weapon icon OCRs like "|||", "—", "AK").
_SEP_SPLIT = re.compile(r"[\s\-—–>|/\\\\:;•·]+")


def _entry(killer, victim, action, confidence, line) -> FeedEntry | None:
    killer = clean_tag(killer) if killer else None
    victim = clean_tag(victim) if victim else None
    if killer and not is_plausible_tag(killer):
        killer = None
    if victim and not is_plausible_tag(victim):
        victim = None
    if not killer and not victim:
        return None
    if killer and victim and killer.lower() == victim.lower():
        return None  # same name twice = OCR echo, not a feed entry
    return FeedEntry(killer, victim, action, confidence, line.strip())


def parse_feed_line(line: str) -> FeedEntry | None:
    line = (line or "").strip()
    if len(line) < 4:
        return None
    for pat in _KNOCK_PATTERNS:
        m = pat.search(line)
        if m:
            gd = m.groupdict()
            return _entry(gd.get("k"), gd.get("v"), "knock", 0.9, line)
    for pat in _ELIM_PATTERNS:
        m = pat.search(line)
        if m:
            gd = m.groupdict()
            return _entry(gd.get("k"), gd.get("v"), "elimination", 0.9, line)
    # Separator form: Killer <icon garbage> Victim
    tokens = [t for t in _SEP_SPLIT.split(line) if t]
    tags = [t for t in tokens if is_plausible_tag(t)]
    if len(tags) == 2 and len(tokens) <= 5:
        return _entry(tags[0], tags[1], "elimination", 0.82, line)
    return None


def parse_killfeed_text(text: str) -> list[FeedEntry]:
    """Parse multi-line OCR output into feed entries (dedupe per call)."""
    out: list[FeedEntry] = []
    seen: set[tuple[str | None, str | None, str]] = set()
    for line in (text or "").splitlines():
        entry = parse_feed_line(line)
        if entry is None:
            continue
        key = (entry.killer.lower() if entry.killer else None,
               entry.victim.lower() if entry.victim else None, entry.action)
        if key in seen:
            continue
        seen.add(key)
        out.append(entry)
    return out


_ZONE_TIMER_RE = re.compile(r"(?:shrinking|zone|smaller)\D{0,12}?(\d{1,2}):(\d{2})", re.I)


def parse_zone_timer(text: str) -> int | None:
    """Seconds until zone shrinks, if the HUD timer text was read."""
    m = _ZONE_TIMER_RE.search(text or "")
    if not m:
        return None
    try:
        return int(m.group(1)) * 60 + int(m.group(2))
    except ValueError:
        return None
