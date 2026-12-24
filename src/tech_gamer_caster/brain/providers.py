"""Dialogue providers behind one replaceable interface.

* ``TemplateBrainProvider`` — offline, deterministic Hinglish templates.
  Works with zero API keys/cost; this is the rehearsal + fallback brain.
* ``GroqProvider`` — OpenAI-compatible Groq chat completions via stdlib
  urllib. Key from ``GROQ_API_KEY`` env only. Any failure (network,
  quota, timeout, malformed output) falls back to the template brain
  for that event — the commentators never go silent because of the LLM.

Both providers receive only *verified* context (MatchMemory summary).
Player names exist in context only when OCR actually read them.
"""
from __future__ import annotations

import json
import random
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod

from ..logging_setup import get_logger
from ..memory import MatchMemory
from ..models import (CasterProfile, CommentaryLine, CommentarySettings,
                      EventType, GameEvent)

log = get_logger(__name__)


def _est_duration(text: str, speed: float = 1.0) -> float:
    words = max(1, len(text.split()))
    return round(max(1.2, (words / 2.6) / max(0.5, speed)), 2)


def _trim(text: str, length: str) -> str:
    if length in ("short",) and len(text.split()) > 14:
        return " ".join(text.split()[:14]).rstrip(",;:") + "!"
    if length == "short_medium" and len(text.split()) > 26:
        return " ".join(text.split()[:26]).rstrip(",;:") + "!"
    return text


class LLMProvider(ABC):
    name = "base"

    @abstractmethod
    def generate(self, event: GameEvent, memory: MatchMemory,
                 casters: dict[str, CasterProfile],
                 settings: CommentarySettings) -> list[CommentaryLine]:
        raise NotImplementedError


# --------------------------------------------------------------------------
# Template brain (offline default)
# --------------------------------------------------------------------------

_HARYANVI_OPENERS = ["Bhai, ", "Arre bhai, ", "Sun bhai, "]
_HARYANVI_PHRASES = ["positioning hi game hai!", "galat rush padega toh team gayi samjho!",
                     "cover lena padega, seedhi baat hai!", "dimaag thanda rakho, game lambi hai!"]


class TemplateBrainProvider(LLMProvider):
    name = "template"

    def __init__(self, seed: int | None = None):
        self._rng = random.Random(seed)
        self._rotation: dict[str, int] = {}

    def _pick(self, key: str, options: list[str]) -> str:
        idx = self._rotation.get(key, 0)
        self._rotation[key] = idx + 1
        # Deterministic rotation instead of pure random: varied but stable in tests/rehearsals.
        return options[idx % len(options)]

    def _who(self, event: GameEvent) -> str:
        return event.player_name or "ek player"

    def generate(self, event, memory, casters, settings):
        profile_b = casters.get("B")
        lines: list[CommentaryLine] = []
        a_on = casters.get("A") and casters["A"].enabled and not casters["A"].muted
        b_on = profile_b and profile_b.enabled and not profile_b.muted
        who = self._who(event)
        et = event.type
        count = event.player_count if event.player_count is not None else memory.current_player_count

        a_text = b_text = None
        if et == EventType.MATCH_START:
            a_text = self._pick(str(et), [
                "Match shuru ho gaya hai! Sabhi teams apni position dhundhne mein lag gayi hain.",
                "Aur match live hai! Pehla zone aane se pehle hi teams settle hone lagi hain.",
            ])
            b_text = "Shuruaat mein sabse important hai safe positioning — dekhte hain kaun kitni jaldi set hota hai."
        elif et == EventType.KNOCK_DOWN:
            killer = (event.metadata or {}).get("killer")
            if event.player_name and killer:
                a_text = self._pick(str(et), [
                    f"{killer} ne {who} ko knock kar diya hai! Feed par saaf dikh raha hai — abhi revive ka chance baki hai!",
                    f"Knock down! {who} gir gaya hai {killer} ki fight mein — team ko turant revive par nazar rakhni hogi.",
                ])
            elif event.player_name:
                a_text = f"{who} knock ho gaya hai! Ab dekhna hoga team revive kar pati hai ya nahi."
            else:
                a_text = "Ek player knock ho gaya hai! Revive race shuru ho gayi hai."
            b_text = "Knock ka matlab fight abhi khatam nahi — jo team pehle revive karegi, wahi advantage legi."
        elif et in (EventType.KILL_FEED_CHANGE, EventType.CONFIRMED_ELIMINATION):
            killer = (event.metadata or {}).get("killer")
            if event.player_name and killer and killer != event.player_name:
                a_text = self._pick(str(et), [
                    f"{killer} ne {who} ko eliminate kar diya hai! Kill feed par bilkul saaf dikh raha hai.",
                    f"Confirmation mil gaya — {killer} ke haathon {who} match se bahar! Kya fight thi.",
                    f"{who} out! {killer} ne is engagement ko apne naam kar liya hai.",
                ])
            elif event.player_name:
                a_text = self._pick(str(et), [
                    f"Confirmation mil gaya hai — {who} eliminate ho gaya hai! Feed par saaf dikh raha hai.",
                    f"{who} ka elimination confirm! Isse match ka balance badal sakta hai.",
                ])
            else:
                a_text = self._pick(str(et), [
                    "Kill feed par naya elimination dikh raha hai! Ek player aur match se bahar ho gaya hai.",
                    "Aur ek elimination confirm ho gaya — feed update ho gaya hai, pressure badh raha hai!",
                    "Fight ka result saamne aa gaya hai — ek player eliminate, ab baaki teams ka plan badlega.",
                ])
            b_text = self._pick("elim_b", [
                "Bilkul, aur aise moments par rotation bahut matter karta hai. Zone door hai toh jaldi move karna hoga.",
                "Haan, lekin ek elimination ka matlab position bhi expose hoti hai. Agla move soch samajh ke lena padega.",
            ]) if (profile_b and profile_b.humour >= 3) else "Positioning ab aur bhi important ho gayi hai."
        elif et == EventType.MULTIPLE_ENGAGEMENTS:
            a_text = self._pick(str(et), [
                "Ek saath kai jagah fights chal rahi hain! Multiple engagements ke beech kaun survive karta hai, yahi dekhna hai.",
                "Chaaron taraf fight chal rahi hai — screen par ek ke baad ek engagement! Kaun is chaos se nikalta hai?",
                "Back-to-back engagements ho rahe hain! Isi liye kehte hain, aisi situation mein patience hi sabse bada weapon hai.",
            ])
            b_text = self._pick("multi_b", [
                "Aisi situation mein greedy fight lena sabse badi galti hoti hai. Third-party se bachna hoga.",
                "Bilkul, aur jo team pehle se achhi position par hai, usi ko yahan advantage milega.",
                "Haan bhai, yahi woh moment hai jahan ek galat peek poora match khatam kar sakta hai.",
            ])
        elif et == EventType.SAFE_ZONE_CHANGE:
            a_text = self._pick(str(et), [
                "Zone change ho raha hai! Ab teams ko rotation decide karna hoga — galat direction matlab mushkil.",
                "Naya zone set ho raha hai! Ab har team ka next move hi match ka rukh tay karega.",
                "Zone shift aa gaya hai — teams ko abhi se apni jagah pakki karni hogi, warna endgame mein jagah nahi milegi.",
            ])
            b_text = self._pick("zone_b", [
                "Early rotation lene wali team ko aksar endgame mein advantage milta hai.",
                "Aur jo late rotate karegi, usko zone ke edge par ladna padega — mushkil hoga.",
                "Bilkul, zone rotation phase mein hi asli tournament jeeta jata hai aksar.",
            ])
        elif et == EventType.PLAYER_COUNT_CHANGE:
            a_text = f"Live count update: ab {count} players bache hain. Match aur tight hota ja raha hai!" if count else \
                "Player count update ho gaya hai — match aur tight hota ja raha hai!"
            b_text = "Count jaise-jaise kam hoga, fights aur intense hongi. Har mistake mehngi padegi."
        elif et == EventType.FINAL_ZONE:
            a_text = f"Final zone stage aa gaya hai! Sirf {count} players bache hain — ab har second important hai!" if count else \
                "Final zone stage aa gaya hai — ab har second important hai!"
            b_text = "Endgame mein patience aur positioning hi sab kuch hai. Jaldbazi yahan sabse mehngi padti hai."
        elif et == EventType.BOOYAH:
            a_text = self._pick(str(et), [
                "BOOYAH! Match khatam — winner screen par saaf dikh raha hai! Kya finish hua hai!",
                "Aur BOOYAH ke saath match ka end! Victory screen bilkul clear hai — champion ka celebration shuru!",
                "Match decide ho gaya — BOOYAH! Aakhiri fight ne poora result badal diya, kamaal ka endgame tha!",
            ])
            b_text = self._pick("booyah_b", [
                "Bilkul! Poori team ki mehnat rang layi. Aisi jeet tournament mein momentum bana deti hai.",
                "Kya baat hai! Pressure waale endgame mein bhi composure rakha — isiliye trophy haath lagi.",
                "Aur yehi toh tournament cricket... matlab tournament gameplay hai — last zone tak fight, phir BOOYAH!",
            ])
        elif et == EventType.MATCH_END:
            a_text = "Match khatam ho gaya hai. Stats aur points jald hi saamne aayenge."
            b_text = "Ek aur match complete. Agle match mein fresh shuruaat hogi — tab tak points table dekhte hain."
        elif et == EventType.INACTIVITY:
            a_text = "Gameplay abhi relatively calm hai — teams positioning aur rotation par focus kar rahi hain."
            b_text = "Shanti ka matlab bore nahi — yahi woh phase hota hai jahan endgame taiyar hota hai."
        else:
            a_text = "Game mein ek important development dekhne ko mil raha hai!"

        # Haryanvi flavour is a controlled setting, never forced (blueprint §7).
        if b_text and b_on and profile_b:
            if profile_b.haryanvi_intensity >= 2:
                b_text = self._pick("haryanvi", _HARYANVI_OPENERS) + b_text[0].lower() + b_text[1:] \
                    + " " + self._pick("haryanvi2", _HARYANVI_PHRASES)
            elif profile_b.haryanvi_intensity == 1 and self._rotation.get("haryanvi_occ", 0) % 3 == 0:
                b_text = self._pick("haryanvi", _HARYANVI_OPENERS) + b_text[0].lower() + b_text[1:]
            self._rotation["haryanvi_occ"] = self._rotation.get("haryanvi_occ", 0) + 1

        speed_a = casters["A"].speed if "A" in casters else 1.0
        speed_b = profile_b.speed if profile_b else 1.0
        if a_text and a_on:
            text = _trim(a_text, settings.dialogue_length)
            lines.append(CommentaryLine("A", text, et, est_duration_sec=_est_duration(text, speed_a)))
        if b_text and b_on:
            text = _trim(b_text, settings.dialogue_length)
            lines.append(CommentaryLine("B", text, et, est_duration_sec=_est_duration(text, speed_b)))
        # If the primary caster is off, the other still carries the event.
        if not lines and (a_text or b_text):
            fallback_speaker = "A" if a_text else "B"
            fallback_text = a_text or b_text
            lines.append(CommentaryLine(fallback_speaker, _trim(fallback_text, settings.dialogue_length),
                                        et, est_duration_sec=_est_duration(fallback_text, 1.0)))
        return lines


# --------------------------------------------------------------------------
# Groq provider (optional, env-key only)
# --------------------------------------------------------------------------

_SYSTEM_PROMPT = """You are the commentary orchestrator for TECH GAMER AI CASTER, a Free Fire broadcast assistant.
Two Hinglish commentators: A = energetic professional play-by-play, B = analyst with light humour (occasional Haryanvi flavour allowed).
Rules you MUST follow:
- Reply with ONLY a JSON object: {"lines":[{"speaker":"A","text":"..."},{"speaker":"B","text":"..."}]}
- Speak Hinglish (Hindi in Roman script + English esports words). Short, natural sentences.
- ONLY use facts given in the context. NEVER invent player names, team names, kills or events.
  If a name is not given, say "ek player" / "ek team".
- Do not repeat lines from Recent commentary.
- 1-2 lines total. B reacts to A, adds analysis. No jokes every line."""


class GroqProvider(LLMProvider):
    name = "groq"
    API_URL = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(self, api_key: str | None, model: str = "llama-3.3-70b-versatile",
                 timeout_sec: float = 8.0, max_retries: int = 1, fallback: LLMProvider | None = None,
                 transport=None, base_url: str | None = None, provider_name: str | None = None):
        self.api_key = api_key
        self.model = model
        # OpenAI-compatible endpoint root (no trailing /chat/completions).
        # Groq default; presets override for OpenAI/OpenRouter/Gemini/…
        self.base_url = (base_url or "https://api.groq.com/openai/v1").rstrip("/")
        if provider_name:
            self.name = provider_name
        self.timeout_sec = timeout_sec
        self.max_retries = max(0, max_retries)
        self.fallback = fallback or TemplateBrainProvider()
        # transport(payload, timeout) -> parsed response dict. Injectable so
        # the comparison harness/tests run without network or a real key.
        self.transport = transport

    def generate(self, event, memory, casters, settings):
        if not self.api_key:
            log.warning("Groq provider selected but GROQ_API_KEY is not set; using template brain")
            return self.fallback.generate(event, memory, casters, settings)
        from .groq_commentary import build_context_packet, packet_to_prompt
        packet = build_context_packet(event, memory, casters, settings)
        user_prompt = packet_to_prompt(packet)
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                lines = self._call(user_prompt, event, casters, settings)
                if lines:
                    # S1 name safety: a line naming anyone outside the
                    # verified identity set is rejected wholesale and
                    # never reaches the audio queue / ElevenLabs.
                    from .groq_commentary import filter_lines
                    verified = set(memory.verified_identity_set())
                    if event.player_name:
                        verified.add(event.player_name)
                    if (event.metadata or {}).get("killer"):
                        verified.add(event.metadata["killer"])
                    lines, rejected = filter_lines(lines, verified)
                    for _ln, bad in rejected:
                        log.warning("name guard rejected line (unverified %s): %r",
                                    bad, _ln.text[:80])
                    if lines:
                        return lines
                    log.warning("Groq lines all rejected by name guard (attempt %d)", attempt + 1)
            except Exception as exc:  # network/quota/timeout — never crash the caster
                last_exc = exc
                log.warning("Groq call failed (attempt %d): %s", attempt + 1, type(exc).__name__)
        log.warning("Groq unavailable (%s); falling back to template brain", type(last_exc).__name__ if last_exc else "empty")
        return self.fallback.generate(event, memory, casters, settings)

    def _call(self, user_prompt, event, casters, settings) -> list[CommentaryLine]:
        from .groq_commentary import GROQ_SYSTEM_PROMPT
        payload = {
            "model": self.model,
            "temperature": 0.7,
            "max_tokens": 320,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": GROQ_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        if self.transport is not None:
            body = self.transport(payload, self.timeout_sec)
        else:
            req = urllib.request.Request(
                f"{self.base_url}/chat/completions", data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {self.api_key}"}, method="POST")
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        content = body["choices"][0]["message"]["content"]
        data = json.loads(content)
        out: list[CommentaryLine] = []
        seen_speakers: set[str] = set()
        for item in (data.get("lines") or [])[:2]:
            speaker = str(item.get("speaker", "")).upper()
            text = str(item.get("text", "")).strip()
            if speaker not in ("A", "B") or not text or speaker in seen_speakers:
                continue
            profile = casters.get(speaker)
            if profile and (not profile.enabled or profile.muted):
                continue
            # Name safety is enforced in generate() via filter_lines
            # against the verified identity set (S1) — see
            # brain/groq_commentary.py. Nothing unverified reaches TTS.
            seen_speakers.add(speaker)
            out.append(CommentaryLine(speaker, _trim(text, settings.dialogue_length), event.type,
                                      est_duration_sec=_est_duration(text, profile.speed if profile else 1.0)))
        return out

    # (S1: the former no-op _strip_unverified_names is gone. Name safety
    # now lives in brain/groq_commentary.filter_lines and is applied in
    # generate() above AND again in the orchestrator as a second wall.)


# Any OpenAI-compatible endpoint (OpenAI/OpenRouter/Gemini/Anthropic/Ollama/
# custom) is served by this same client — presets only change base_url+model.
OpenAICompatibleProvider = GroqProvider
