"""Roman-Hinglish → Devanagari normalization for Kokoro Hindi (optional).

Context (Phase 2 finding): Kokoro's Hindi pipeline (lang_code ``'h'``) is
oriented to **Devanagari** input. Our commentary is mostly Roman-script
Hinglish ("ShadowFox ne RahulVerma ko zone mein gira diya!"). Feeding
that verbatim to *any* native pipeline — English or Hindi — is a
pronunciation compromise, and Hindi being listed as a supported language
does **not** imply Roman Hinglish works.

This module is the safe middle path, used only when
``kokoro_roman_hinglish_normalize`` is enabled:

* A small, conservative dictionary maps **exact common Hinglish tokens**
  (function words + everyday verbs) to Devanagari.
* Everything else is preserved **byte-for-byte**: English words, gaming
  terminology (zone, knock, Booyah…), numbers, punctuation, spacing —
  and crucially **verified player/team names**, which are never in the
  dictionary and (being usually mixed-case tags) don't match the
  replacement shape rule anyway.
* English homographs are deliberately **excluded** (``to``, ``is``,
  ``us``, ``hi``, ``par``…) so English sentences are not corrupted.
* Devanagari input passes through untouched.

Limitation (honest): dictionary substitution is not transliteration.
Unlisted Roman-Hindi words remain Roman inside Devanagari text and may
be mispronounced. Quality is **unverified** until a listening test on
the user's Windows PC; the feature ships OFF by default.
"""
from __future__ import annotations

import re

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_LATIN_WORD = re.compile(r"[A-Za-z]+")

# Conservative common-word map (lowercase roman → Devanagari). Only
# whole-token, lowercase-or-Titlecase matches are replaced.
ROMAN_HINGLISH_TO_DEVANAGARI: dict[str, str] = {
    # function words / pronouns / postpositions
    "hai": "है", "hain": "हैं", "tha": "था", "thi": "थी",
    # NOTE: "the" (थे) deliberately excluded — it's the English article.
    "mein": "में", "ne": "ने", "ko": "को", "ka": "का", "ki": "की",
    "ke": "के", "se": "से", "aur": "और", "bhi": "भी", "ab": "अब",
    "abhi": "अभी", "yeh": "यह", "woh": "वह", "kya": "क्या",
    "kyun": "क्यों", "kaise": "कैसे", "kab": "कब", "kahan": "कहाँ",
    "lekin": "लेकिन", "isliye": "इसलिए", "kyunki": "क्योंकि",
    # adverbs / quantifiers
    "bahut": "बहुत", "bohot": "बहुत", "zyada": "ज़्यादा",
    "thoda": "थोड़ा", "phir": "फिर", "fir": "फिर", "jaldi": "जल्दी",
    "wapas": "वापस", "andar": "अंदर", "bahar": "बाहर", "upar": "ऊपर",
    "neeche": "नीचे", "peeche": "पीछे", "aage": "आगे",
    # everyday verbs common in commentary templates
    "dekho": "देखो", "dekha": "देखा", "dekhi": "देखी", "dekh": "देख",
    "kar": "कर", "karke": "करके", "kiya": "किया", "diya": "दिया",
    "liya": "लिया", "gaya": "गया", "gayi": "गयी", "gaye": "गए",
    "hua": "हुआ", "hui": "हुई", "hue": "हुए", "ho": "हो",
    "raha": "रहा", "rahi": "रही", "rahe": "रहे",
    "khel": "खेल", "khela": "खेला", "maar": "मार", "maara": "मारा",
    "gira": "गिरा", "giri": "गिरी", "bacha": "बचा", "bach": "बच",
    "aaya": "आया", "aayi": "आयी", "aaye": "आए", "chal": "चल",
    "chala": "चला", "chali": "चली", "aa": "आ", "raha": "रहा",
}


def contains_devanagari(text: str) -> bool:
    return bool(_DEVANAGARI.search(text or ""))


def detect_script(text: str) -> str:
    """'devanagari' | 'mixed' | 'roman' | 'other' for routing/logging."""
    text = text or ""
    has_dev = contains_devanagari(text)
    has_lat = bool(_LATIN_WORD.search(text))
    if has_dev and has_lat:
        return "mixed"
    if has_dev:
        return "devanagari"
    if has_lat:
        return "roman"
    return "other"


def _replaceable(token: str) -> bool:
    """Only plain lowercase or Titlecase words are candidates.

    MixedCase tags (ShadowFox, GhostX), ALL-CAPS acronyms and names with
    internal capitals never match the dictionary lookup shape, so
    verified identities are preserved exactly.
    """
    return token.islower() or (token[:1].isupper() and token[1:].islower())


def normalize_roman_hinglish(text: str,
                             mapping: dict[str, str] | None = None) -> str:
    """Replace dictionary Hinglish tokens with Devanagari; keep the rest
    byte-for-byte. Devanagari text is returned unchanged."""
    if not text or contains_devanagari(text):
        return text
    table = mapping if mapping is not None else ROMAN_HINGLISH_TO_DEVANAGARI

    def _sub(m: re.Match) -> str:
        token = m.group(0)
        if _replaceable(token):
            dev = table.get(token.lower())
            if dev:
                return dev
        return token

    return _LATIN_WORD.sub(_sub, text)
