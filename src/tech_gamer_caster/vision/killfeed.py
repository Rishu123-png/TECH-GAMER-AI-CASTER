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
    confidence: float      # EVENT confidence (see confidence_source)
    raw_line: str
    # OCR layer: the engine's own confidence for the name token(s) involved
    # (min of killer/victim word confidences), None when the engine/path
    # reported none. `confidence_source` says which one produced
    # `confidence`: "ocr" (derived from real OCR confidence) or
    # "parser_prior" (legacy fixed prior for confidence-less text).
    ocr_confidence: float | None = None
    confidence_source: str = "parser_prior"
    killer_confidence: float | None = None
    victim_confidence: float | None = None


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


def ocr_event_confidence(ocr_confidence: float) -> float:
    """Map an OCR word confidence to an EVENT confidence (0.20 + 0.75×ocr).

    Deliberately conservative: ocr 0.50 → 0.575 (below the 0.80
    elimination announcement threshold), ocr 0.80 → 0.80, ocr 0.95 → 0.91.
    OCR confidence stays visible separately on the entry/event metadata —
    the two numbers are never conflated.
    """
    return round(min(0.97, 0.20 + 0.75 * max(0.0, min(1.0, ocr_confidence))), 3)


def _token_conf(token: str | None, token_conf: dict | None) -> float | None:
    if not token or not token_conf:
        return None
    return token_conf.get(clean_tag(token).lower())


def _entry(killer, victim, action, confidence, line,
           token_conf: dict | None = None) -> FeedEntry | None:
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
    k_conf = _token_conf(killer, token_conf)
    v_conf = _token_conf(victim, token_conf)
    involved = [c for c in (k_conf, v_conf) if c is not None]
    if involved:
        ocr_conf = min(involved)
        return FeedEntry(killer, victim, action, ocr_event_confidence(ocr_conf),
                         line.strip(), ocr_confidence=ocr_conf,
                         confidence_source="ocr",
                         killer_confidence=k_conf, victim_confidence=v_conf)
    return FeedEntry(killer, victim, action, confidence, line.strip(),
                     ocr_confidence=None, confidence_source="parser_prior",
                     killer_confidence=k_conf, victim_confidence=v_conf)


def parse_feed_line(line: str, token_conf: dict | None = None) -> FeedEntry | None:
    """Parse one OCR line. ``token_conf`` maps lower-cased token → OCR
    confidence (0..1) when the engine reported per-word confidences; when
    present for a name token, the entry's confidence derives from it."""
    line = (line or "").strip()
    if len(line) < 4:
        return None
    for pat in _KNOCK_PATTERNS:
        m = pat.search(line)
        if m:
            gd = m.groupdict()
            return _entry(gd.get("k"), gd.get("v"), "knock", 0.9, line, token_conf)
    for pat in _ELIM_PATTERNS:
        m = pat.search(line)
        if m:
            gd = m.groupdict()
            return _entry(gd.get("k"), gd.get("v"), "elimination", 0.9, line, token_conf)
    # Separator form: Killer <icon garbage> Victim
    tokens = [t for t in _SEP_SPLIT.split(line) if t]
    tags = [t for t in tokens if is_plausible_tag(t)]
    if len(tags) == 2 and len(tokens) <= 5:
        return _entry(tags[0], tags[1], "elimination", 0.82, line, token_conf)
    return None


def parse_killfeed_text(text: str, token_conf: dict | None = None) -> list[FeedEntry]:
    """Parse multi-line OCR output into feed entries (dedupe per call)."""
    out: list[FeedEntry] = []
    seen: set[tuple[str | None, str | None, str]] = set()
    for line in (text or "").splitlines():
        entry = parse_feed_line(line, token_conf)
        if entry is None:
            continue
        key = (entry.killer.lower() if entry.killer else None,
               entry.victim.lower() if entry.victim else None, entry.action)
        if key in seen:
            continue
        seen.add(key)
        out.append(entry)
    return out


def words_in_roi(words, frame_w: int, frame_h: int, roi, roi_name: str = ""):
    """Words belonging to an ROI: bbox-centre inside the ROI rect, or an
    explicit roi tag match (tesseract path tags words with their region)."""
    x0, y0, x1, y1 = roi[0] * frame_w, roi[1] * frame_h, roi[2] * frame_w, roi[3] * frame_h
    out = []
    for w in words or []:
        if getattr(w, "roi", "") and roi_name and w.roi == roi_name:
            out.append(w)
        elif w.bbox:
            cx, cy = (w.bbox[0] + w.bbox[2]) / 2, (w.bbox[1] + w.bbox[3]) / 2
            if x0 <= cx <= x1 and y0 <= cy <= y1:
                out.append(w)
    return out


def group_words_into_lines(words) -> list[tuple[str, dict]]:
    """Cluster OCR words into reading lines by vertical position.

    Returns [(line_text, {lower_token: confidence}), ...] in reading
    order. Words without boxes cannot be clustered and are skipped —
    callers keep the raw-text fallback for those engines.
    """
    boxed = [w for w in (words or []) if w.bbox and (w.text or "").strip()]
    if not boxed:
        return []
    def _yc(w):
        return (w.bbox[1] + w.bbox[3]) / 2
    def _h(w):
        return max(1.0, w.bbox[3] - w.bbox[1])
    boxed.sort(key=lambda w: (_yc(w), w.bbox[0]))
    lines: list[list] = [[boxed[0]]]
    for w in boxed[1:]:
        cur = lines[-1]
        cur_y = sum(_yc(x) for x in cur) / len(cur)
        tol = max(8.0, 0.7 * max(_h(x) for x in cur))
        if abs(_yc(w) - cur_y) <= tol:
            cur.append(w)
        else:
            lines.append([w])
    out: list[tuple[str, dict]] = []
    for line_words in lines:
        line_words.sort(key=lambda w: w.bbox[0])
        text = " ".join(w.text.strip() for w in line_words)
        conf: dict[str, float] = {}
        for w in line_words:
            if w.confidence is not None:
                conf[clean_tag(w.text).lower()] = w.confidence
                conf[w.text.strip().lower()] = w.confidence
        out.append((text, conf))
    return out


def parse_killfeed_words(words, frame_w: int, frame_h: int, killfeed_roi,
                         roi_name: str = "killfeed") -> list[FeedEntry]:
    """Words (with confidences/boxes) → feed entries inside the kill-feed ROI."""
    roi_words = words_in_roi(words, frame_w, frame_h, killfeed_roi, roi_name)
    out: list[FeedEntry] = []
    seen: set[tuple[str | None, str | None, str]] = set()
    for text, conf in group_words_into_lines(roi_words):
        entry = parse_feed_line(text, conf)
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
