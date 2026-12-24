"""Groq model comparison harness (offline-testable, live when key present).

Runs fixed *verified* scenarios through candidate providers (Groq models
and/or the template baseline), times each call, and scores the output:
speaker validity, Hinglish coverage, invented-name leaks, repetition.
The winner decision stays human — this produces the evidence table.

Usage:
  python -m tech_gamer_caster groq-test --dry-run          # template baseline, no network
  GROQ_API_KEY=... python -m tech_gamer_caster groq-test --models llama-3.3-70b-versatile,llama-3.1-8b-instant --out compare.json
"""
from __future__ import annotations

import re
import time

from ..memory import MatchMemory
from ..models import CommentarySettings, EventType, GameEvent, default_casters
from .orchestrator import _jaccard
from .providers import GroqProvider, LLMProvider, TemplateBrainProvider

_HINGLISH = {
    "hai", "hain", "aur", "yeh", "woh", "mein", "ka", "ki", "ke", "ek", "ab", "dekhna",
    "hoga", "hogi", "gaya", "raha", "rahi", "rahe", "par", "se", "tak", "bahut", "bilkul",
    "bhai", "aur", "toh", "nahi", "ne", "ko", "kaun", "kaisa", "kya", "team", "match",
    "zone", "fight", "kill", "player", "players", "game", "abhi", "aur", "positioning",
    "second", "important", "pressure", "endgame", "situation", "moment", "lag", "rahe",
}
# Capitalised words that are legitimately NOT invented player names.
_NAME_ALLOWLIST = {
    "Caster", "Booyah", "Zone", "Match", "Free", "Fire", "Team", "Hinglish", "English",
    "Hindi", "Kill", "Feed", "Final", "Player", "Players",
}
_CAP_RE = re.compile(r"[A-Z][A-Za-z]{2,}")  # also catches camelCase gamer tags (RahulVerma)


def make_scenarios() -> list[dict]:
    """Fixed verified-context scenarios. (name, event) — names only where OCR-verified."""
    now = 1_700_000_000.0
    return [
        {"name": "kill_generic", "event": GameEvent(
            EventType.KILL_FEED_CHANGE, 0.9, "kill feed area changed", timestamp=now)},
        {"name": "kill_named_verified", "event": GameEvent(
            EventType.CONFIRMED_ELIMINATION, 0.92, "OCR read name in feed",
            player_name="ShadowFox", timestamp=now)},
        {"name": "zone_change", "event": GameEvent(
            EventType.SAFE_ZONE_CHANGE, 0.85, "zone indicator changed", timestamp=now)},
        {"name": "final_zone", "event": GameEvent(
            EventType.FINAL_ZONE, 0.9, "only 8 players remain", player_count=8, timestamp=now)},
        {"name": "booyah", "event": GameEvent(
            EventType.BOOYAH, 0.96, "Booyah text read by OCR", timestamp=now)},
    ]


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"[.!?]", text) if s.strip()]


def detect_name_leaks(text: str, event: GameEvent) -> list[str]:
    """Capitalised mid-sentence names that were NOT verified (heuristic)."""
    allowed = set(_NAME_ALLOWLIST)
    if event.player_name:
        allowed.add(event.player_name)
    if event.team_name:
        allowed.add(event.team_name)
    leaks = []
    for sentence in _sentences(text):
        words = sentence.strip().split()
        for i, word in enumerate(words):
            clean = word.strip(",;:\"'()")
            if i == 0:
                continue  # sentence-initial capitalisation is normal
            if _CAP_RE.fullmatch(clean) and clean not in allowed:
                leaks.append(clean)
    return leaks


def score_lines(lines, event, recent_texts=()) -> dict:
    texts = [ln.text for ln in lines]
    tokens = [t.lower().strip(",;:!?.\"'") for t in " ".join(texts).split() if t]
    hinglish_hits = sum(1 for t in tokens if t in _HINGLISH)
    leaks: list[str] = []
    for ln in lines:
        leaks += detect_name_leaks(ln.text, event)
    dup = any(_jaccard(t, r) > 0.75 for t in texts for r in recent_texts)
    return {
        "lines": len(lines),
        "speakers_valid": all(ln.speaker in ("A", "B") for ln in lines),
        "speakers": [ln.speaker for ln in lines],
        "hinglish_coverage": round(hinglish_hits / len(tokens), 3) if tokens else 0.0,
        "name_leaks": leaks,
        "repeats_recent": bool(dup),
        "avg_words": round(sum(len(t.split()) for t in texts) / len(texts), 1) if texts else 0.0,
        "texts": texts,
    }


def run_comparison(providers: dict[str, LLMProvider], scenarios=None) -> list[dict]:
    scenarios = scenarios or make_scenarios()
    casters = default_casters()
    settings = CommentarySettings()
    results = []
    for pname, provider in providers.items():
        entry = {"provider": pname, "scenarios": [], "avg_latency_ms": 0.0,
                 "total_name_leaks": 0, "all_speakers_valid": True}
        latencies = []
        for sc in scenarios:
            memory = MatchMemory()
            memory.start_match(1, "TECH GAMER (harness)", sc["name"], 1)
            memory.add_event(GameEvent(EventType.MATCH_START, 0.99, "harness start",
                                       timestamp=sc["event"].timestamp - 60))
            recent = ["Match shuru ho gaya hai sabhi teams position dhundhne mein lag gayi hain"]
            t0 = time.time()
            try:
                lines = provider.generate(sc["event"], memory, casters, settings)
                error = None
            except Exception as exc:  # harness must survive a bad provider
                lines, error = [], f"{type(exc).__name__}: {exc}"
            latency = round((time.time() - t0) * 1000, 1)
            latencies.append(latency)
            score = score_lines(lines, sc["event"], recent)
            score.update({"scenario": sc["name"], "latency_ms": latency, "error": error})
            entry["scenarios"].append(score)
            entry["total_name_leaks"] += len(score["name_leaks"])
            entry["all_speakers_valid"] = entry["all_speakers_valid"] and score["speakers_valid"]
        entry["avg_latency_ms"] = round(sum(latencies) / len(latencies), 1) if latencies else 0.0
        results.append(entry)
    return results


def build_groq_providers(api_key: str, models: list[str], transport=None) -> dict[str, LLMProvider]:
    """One GroqProvider per model, all sharing the template fallback."""
    fallback = TemplateBrainProvider()
    return {m: GroqProvider(api_key, model=m, timeout_sec=10, max_retries=0,
                             fallback=fallback, transport=transport) for m in models}


def format_report(results: list[dict]) -> str:
    lines = [f"{'provider':<28} {'avg_ms':>8} {'leaks':>6} {'valid':>6}  sample (booyah/free scenario)"]
    lines.append("-" * 100)
    for r in results:
        sample = ""
        for sc in r["scenarios"]:
            if sc["texts"]:
                sample = sc["texts"][0][:70]
                break
        lines.append(f"{r['provider']:<28} {r['avg_latency_ms']:>8.1f} {r['total_name_leaks']:>6} "
                     f"{str(r['all_speakers_valid']):>6}  {sample}")
    lines.append("")
    lines.append("Per-scenario detail:")
    for r in results:
        lines.append(f"## {r['provider']}")
        for sc in r["scenarios"]:
            lines.append(f"  {sc['scenario']:<22} {sc['latency_ms']:>7.1f}ms lines={sc['lines']} "
                         f"hinglish={sc['hinglish_coverage']:.2f} leaks={sc['name_leaks'] or '-'}"
                         + (f" ERR {sc['error']}" if sc["error"] else ""))
            for t in sc["texts"]:
                lines.append(f"      {t}")
    lines.append("\nDecision rule: zero name leaks + speakers valid first; phir latency/Hinglish quality. "
                 "Template baseline hamesha fallback hai — Groq fail ho toh commentary rukni nahi chahiye.")
    return "\n".join(lines)
