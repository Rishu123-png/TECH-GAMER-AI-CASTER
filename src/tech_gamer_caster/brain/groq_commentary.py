"""Structured commentary context + verified-name safety guard (S1).

Two responsibilities:

1. **Context packet** — the LLM receives a compact JSON snapshot of the
   structured MatchState with truth lanes kept separate (facts /
   confirmed events / inferences / unknown), instead of a free-text dump.
   Inferences are labelled as inferences; unknowns are listed explicitly
   as things that must NOT be invented.

2. **Name guard** — post-generation validation. Every player/team name
   token in a generated line must match the verified identity set
   (names the OCR/vision pipeline actually read this match, plus the
   current event's verified names). A line containing ANY unverified
   name-like token is rejected wholesale. Rejected lines never reach
   the audio queue, so they can never reach ElevenLabs. This replaces
   the previous no-op ``_strip_unverified_names``.

Known limitation (documented, deliberate): the guard inspects
name-*like* tokens (capitalised, digit-bearing, underscored). A fully
lowercase invented name inside ordinary words cannot be distinguished
from vocabulary by token shape alone; the strict prompt + the
verified-names-only packet are the controls for that case. The guard
fails closed on everything it can identify as a name.
"""
from __future__ import annotations

import json
import re

from ..logging_setup import get_logger
from ..vision.killfeed import is_plausible_tag

log = get_logger(__name__)

# Ordinary English/Hinglish/esports vocabulary that may legitimately be
# capitalised (sentence starts, acronyms, broadcast terms). Anything
# capitalised/tag-like outside this set and outside the verified set is
# treated as an invented name and the line is rejected.
COMMON_WORDS = {
    "a", "aa", "aage", "aaj", "aakhiri", "aakhri", "aane", "ab", "abhi", "ace", "achhi",
    "advantage", "agar", "agla", "agle", "agli", "aise", "aisi", "aksar", "an", "andar", "apne",
    "apni", "are", "arre", "aur", "baat", "bachna", "badal", "badalta", "badalti", "badh",
    "badhega", "badhegi", "badi", "badlega", "badlegi", "badlenge", "bahar", "bahut", "baki",
    "balance", "bana", "banta", "bante", "banti", "begin", "bhai", "bhi", "bilkul", "booyah",
    "bore", "bottom", "broadcast", "calm", "camera", "caster", "casters", "center", "chahiye",
    "chahta", "chahte", "chahti", "chal", "chale", "chalo", "champion", "championship", "chance",
    "change", "circle", "close", "closed", "clutch", "comeback", "commentary", "complete",
    "composure", "confirm", "confirmation", "corner", "count", "cricket", "danger", "dangerous",
    "dekh", "dekha", "dekhna", "dekhne", "dekho", "dekhte", "deti", "development", "dhundhne",
    "dikh", "dimaag", "disadvantage", "diya", "dobara", "door", "down", "dusra", "early", "edge",
    "ek", "eliminate", "eliminated", "elimination", "end", "endgame", "engagement", "engagements",
    "expose", "far", "feed", "fight", "fighting", "fights", "final", "first", "focus", "fourth",
    "fresh", "galat", "galti", "game", "gameplay", "gaya", "gaye", "gayi", "greedy", "haan",
    "haath", "hai", "hain", "hamesha", "har", "hi", "ho", "hoga", "hogi", "hone", "honge", "hongi",
    "hota", "hote", "hoti", "hua", "hud", "hui", "hum", "humara", "humare", "humari", "humein",
    "humko", "humse", "important", "intense", "is", "ise", "isi", "isiliye", "iska", "isko", "iss",
    "isse", "itna", "itni", "ja", "jab", "jahan", "jaise", "jaldbazi", "jaldi", "jata", "jate",
    "jati", "jeet", "jeeta", "jeeti", "jis", "jiska", "jo", "ka", "kaam", "kab", "kabhi", "kahan",
    "kahin", "kai", "kaisa", "kaise", "kal", "kam", "kamaal", "kar", "kara", "karegi", "karke",
    "karna", "karne", "karni", "karo", "karta", "karte", "karti", "kaun", "ke", "keh", "kehna",
    "kehta", "kehte", "khatam", "khel", "khela", "kheli", "ki", "kill", "kills", "kitni", "knock",
    "knocked", "ko", "koi", "kuch", "kya", "kyun", "ladna", "ladta", "ladti", "lag", "laga",
    "lagi", "lagta", "lagte", "lagti", "lambi", "last", "late", "layi", "le", "left", "legi",
    "lekin", "lena", "lene", "live", "liya", "liye", "lo", "log", "main", "map", "match", "matlab",
    "matter", "matters", "mehnat", "mehngi", "mein", "mera", "mere", "meri", "mid", "middle",
    "mil", "mila", "milega", "milegi", "milta", "milti", "minimap", "mistake", "mistakes",
    "moment", "moments", "momentum", "move", "mujhe", "multiple", "mushkil", "mvp", "na", "naam",
    "nahi", "nahin", "narrow", "naya", "naye", "nayi", "nazar", "ne", "near", "neeche", "next",
    "open", "or", "out", "paas", "pad", "padega", "padegi", "padna", "padta", "padti", "par",
    "party", "pata", "pati", "payega", "payegi", "payenge", "peeche", "peek", "peeking", "pehla",
    "pehle", "pehli", "phase", "phir", "pichla", "pichli", "player", "players", "points", "poora",
    "poori", "position", "positioning", "pressure", "previous", "push", "race", "raha", "rahe",
    "rahi", "rakha", "rakhe", "rakhna", "rakhta", "rakhti", "rang", "rank", "rankings",
    "relatively", "result", "reverse", "revive", "right", "risk", "risky", "rotate", "rotation",
    "round", "rounds", "rukh", "rush", "saaf", "saamne", "saath", "sabhi", "sabse", "safe", "sahi",
    "sake", "sakta", "sakte", "sakti", "samajh", "samajhna", "samay", "samjhe", "samjho", "score",
    "scoreboard", "screen", "se", "second", "seconds", "seedha", "seedhi", "set", "settle",
    "shaant", "shaanti", "shandaar", "shanti", "shayad", "sher", "shift", "shuru", "shuruaat",
    "sirf", "situation", "soch", "spectator", "stage", "standing", "standings", "start", "started",
    "starts", "stats", "sun", "suna", "suno", "swing", "swings", "tab", "table", "taiyar", "tak",
    "team", "teams", "tha", "the", "thi", "third", "threat", "tight", "to", "toh", "top",
    "tournament", "trophy", "tum", "tumhara", "tumhare", "tumhari", "tumhe", "tumko", "tumne",
    "tumse", "unsafe", "upar", "update", "usko", "victory", "waale", "wahan", "wahi", "wahin",
    "waqt", "wide", "winner", "wo", "woh", "ya", "yaani", "yahan", "yahi", "ye", "yeh", "yehi",
    "zone", "zyaada", "zyada",
}

_EDGE_PUNCT = ".,!?;:\"'()[]{}<>«»“”‘’—–-•·|/\\"
_TOKEN_SPLIT = re.compile(r"[\s]+")


def _clean_token(tok: str) -> str:
    return (tok or "").strip(_EDGE_PUNCT)


def _looks_like_name(token: str) -> bool:
    """Heuristic: could this (unverified) token be an invented identity?"""
    t = _clean_token(token)
    if len(t) < 3:
        return False
    low = t.lower()
    if low in COMMON_WORDS:
        return False
    has_alpha = any(c.isalpha() for c in t)
    has_digit = any(c.isdigit() for c in t)
    if not has_alpha:
        return False                      # pure numbers/timers are not names
    if "_" in t:
        return True                       # gamer-tag separator
    if "-" in t and all(part.lower() in COMMON_WORDS or part.islower()
                        for part in t.split("-") if part):
        return False                      # ordinary hyphenated phrase (third-party…)
    if has_digit:
        return True                       # ShadowF0x, Rahul07, xXShadow…
    if t.islower():
        return False                      # ordinary lowercase vocabulary
    if t.isupper() and len(t) <= 4:
        return False                      # acronyms: MVP, GG, HUD…
    if t[0].isupper():
        return True                       # Capitalised or ALL-CAPS long tag
    return False


def find_unverified_names(text: str, verified_names) -> list[str]:
    """Name-like tokens in ``text`` that are NOT in the verified set.

    Exact-token matching (case-insensitive) is required — partial
    matches ("ShadowFo") and look-alikes ("ShadowF0x" vs "ShadowFox")
    do NOT pass. Verified multi-word names match as adjacent pairs.
    """
    verified = {str(n).lower() for n in (verified_names or set())}
    tokens = [t for t in _TOKEN_SPLIT.split(text or "") if t]
    cleaned = [_clean_token(t) for t in tokens]
    bad: list[str] = []
    for i, tok in enumerate(cleaned):
        low = tok.lower()
        if low in verified:
            continue
        # adjacent-pair verified names ("Shadow Fox")
        if i + 1 < len(cleaned) and f"{low} {cleaned[i + 1].lower()}" in verified:
            continue
        if i > 0 and f"{cleaned[i - 1].lower()} {low}" in verified:
            continue
        if _looks_like_name(tok):
            # plausibility is a sanity cross-check when available; a
            # capitalised unknown is already enough to reject.
            if is_plausible_tag(tok) or tok[0].isupper() or any(c.isdigit() for c in tok):
                bad.append(tok)
    return bad


def line_is_safe(text: str, verified_names) -> bool:
    return not find_unverified_names(text, verified_names)


def filter_lines(lines, verified_names):
    """Split CommentaryLines into (kept, rejected[(line, bad_names)])."""
    kept, rejected = [], []
    for ln in lines:
        bad = find_unverified_names(ln.text, verified_names)
        if bad:
            rejected.append((ln, bad))
        else:
            kept.append(ln)
    return kept, rejected


def build_context_packet(event, memory, casters, settings) -> dict:
    """Compact structured JSON packet for the LLM (truth lanes separate)."""
    state = memory.match_state()
    meta = event.metadata or {}
    return {
        "event": {
            "type": event.type.value,
            "confidence": round(event.confidence, 3),
            "verification_status": event.verification_status,
            "evidence": event.evidence,
            "player_name": event.player_name,
            "killer": meta.get("killer"),
            "player_count": event.player_count
                            if event.player_count is not None else memory.current_player_count,
            "ocr_confidence": meta.get("ocr_confidence"),
        },
        "match_state": {
            "match": state["match"],
            "alive_player_count": state["alive_player_count"],
            "facts": state["facts"],
            "confirmed_events": [
                {"type": e["type"], "evidence": e["evidence"]} for e in state["confirmed_events"]],
            "inferences": [
                {"type": e["type"], "evidence": e["evidence"],
                 "note": "INFERENCE — hedge if mentioned, never state as fact"}
                for e in state["inferences"]],
            "unknown_do_not_invent": state["unknown"],
            "verified_names": state["verified_names"],
        },
        "recent_commentary_do_not_repeat": memory.recent_commentary_texts(4),
        "style": {"language": settings.language, "style": settings.style,
                  "dialogue_length": settings.dialogue_length},
    }


def packet_to_prompt(packet: dict) -> str:
    return json.dumps(packet, ensure_ascii=False, separators=(",", ":"))


GROQ_SYSTEM_PROMPT = """You are the commentary orchestrator for TECH GAMER AI CASTER, a Free Fire spectator broadcast.
Two commentators share ONE context packet:
- Caster A: professional play-by-play. Fast, exciting, precise. Immediate action only.
- Caster B: analyst + entertainer. Tactical read, reactions to A, natural humour rarely, occasional Haryanvi flavour. Never forced jokes.
Rules you MUST follow:
- Reply with ONLY a JSON object: {"lines":[{"speaker":"A","text":"..."},{"speaker":"B","text":"..."}]}
- Hinglish (Hindi in Roman script + English esports words). Short natural sentences. B reacts to A.
- Use ONLY names listed in match_state.verified_names or event.player_name/killer. NEVER invent a player name, team name, kill, position or event. If no verified name fits, say generic words ("ek player", "ek team").
- Facts in confirmed_events/facts may be stated directly. Items under inferences must be hedged ("lag raha hai", "shayad") or omitted. Items under unknown_do_not_invent must NOT be claimed.
- Do not repeat anything in recent_commentary_do_not_repeat. Silence is allowed: returning {"lines":[]} is acceptable when nothing meaningful is verified.
- 1-2 lines total."""
