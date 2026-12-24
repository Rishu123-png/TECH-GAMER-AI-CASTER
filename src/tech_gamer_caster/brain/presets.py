"""AI provider presets + pasted-key auto-recognition.

User pastes ANY AI key in Settings → ``detect_provider_from_key`` works
out which provider it belongs to (by well-known prefix) → the matching
preset supplies the OpenAI-compatible base URL + starter models. One
generic chat-completions client then serves Groq / OpenAI / OpenRouter /
Gemini / Anthropic / Ollama / any custom endpoint (LM Studio, DeepSeek,
Together, local servers…) — no app rewrite per provider.

Keys themselves are NEVER stored here; see secrets_store.py.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderPreset:
    provider_id: str
    label: str
    base_url: str
    default_model: str
    suggested_models: tuple[str, ...]
    key_env: tuple[str, ...]        # env vars checked first (in order)
    requires_key: bool = True
    key_hint_url: str = ""


PRESETS: dict[str, ProviderPreset] = {
    "template": ProviderPreset(
        "template", "Template Brain (offline, no key)", "", "template",
        ("template",), (), requires_key=False),
    "groq": ProviderPreset(
        "groq", "Groq", "https://api.groq.com/openai/v1", "llama-3.3-70b-versatile",
        ("llama-3.3-70b-versatile", "llama-3.1-8b-instant", "gemma2-9b-it"),
        ("GROQ_API_KEY",), key_hint_url="https://console.groq.com/keys"),
    "openai": ProviderPreset(
        "openai", "OpenAI", "https://api.openai.com/v1", "gpt-4o-mini",
        ("gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"),
        ("OPENAI_API_KEY",), key_hint_url="https://platform.openai.com/api-keys"),
    "openrouter": ProviderPreset(
        "openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "openai/gpt-4o-mini",
        ("openai/gpt-4o-mini", "anthropic/claude-sonnet-4", "meta-llama/llama-3.3-70b-instruct"),
        ("OPENROUTER_API_KEY",), key_hint_url="https://openrouter.ai/keys"),
    "gemini": ProviderPreset(
        "gemini", "Google Gemini (OpenAI-compat)", "https://generativelanguage.googleapis.com/v1beta/openai",
        "gemini-2.0-flash", ("gemini-2.0-flash", "gemini-2.5-flash"),
        ("GEMINI_API_KEY", "GOOGLE_API_KEY"), key_hint_url="https://aistudio.google.com/apikey"),
    "anthropic": ProviderPreset(
        "anthropic", "Anthropic Claude (OpenAI-compat)", "https://api.anthropic.com/v1",
        "claude-sonnet-4-5", ("claude-sonnet-4-5", "claude-3-5-haiku-latest"),
        ("ANTHROPIC_API_KEY",), key_hint_url="https://console.anthropic.com/settings/keys"),
    "ollama": ProviderPreset(
        "ollama", "Ollama (local, no key)", "http://localhost:11434/v1", "llama3.1",
        ("llama3.1", "qwen2.5:7b", "mistral"),
        (), requires_key=False),
    "custom": ProviderPreset(
        "custom", "Custom OpenAI-compatible", "", "",
        (), ("CUSTOM_AI_API_KEY", "OPENAI_API_KEY")),
}


def _clean(key: str) -> str:
    return (key or "").strip().strip('"').strip("'")


def detect_provider_from_key(key: str) -> dict:
    """Recognise a pasted key by prefix. Returns provider_id or 'custom'.

    This is a convenience matcher, not proof of validity — a wrong/old key
    still fails at the API (and the engine falls back to templates).
    """
    k = _clean(key)
    if not k:
        return {"provider_id": "custom", "confidence": 0.0, "note": "empty key"}
    rules = [
        ("groq", "gsk_", 0.98, "Groq keys start with gsk_"),
        ("openrouter", "sk-or-v1-", 0.98, "OpenRouter keys start with sk-or-v1-"),
        ("anthropic", "sk-ant-", 0.98, "Anthropic keys start with sk-ant-"),
        ("gemini", "AIza", 0.9, "Google AI keys start with AIza"),
        ("openai", "sk-proj-", 0.9, "OpenAI project keys start with sk-proj-"),
        ("openai", "sk-", 0.65, "OpenAI-style sk- key (could also be a compatible provider)"),
    ]
    for pid, prefix, conf, note in rules:
        if k.startswith(prefix):
            return {"provider_id": pid, "confidence": conf, "note": note}
    return {"provider_id": "custom", "confidence": 0.3,
            "note": "unknown prefix — treated as Custom OpenAI-compatible; set base URL + model"}


def mask_key(key: str | None) -> str:
    """Masked display: first 4 + last 4 chars only. Never log/display full keys."""
    if not key:
        return "(not set)"
    k = _clean(key)
    if len(k) <= 8:
        return "••••"
    return f"{k[:4]}••••{k[-4:]}"
