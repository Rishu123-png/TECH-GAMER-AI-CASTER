"""Secure-ish local secret store for pasted API keys.

Priority when resolving a key for a provider:
  1. Environment variable (per-provider names in presets, e.g. GROQ_API_KEY)
  2. OS credential store via `keyring` — only when TECH_GAMER_USE_KEYRING=1
  3. Local secrets file `config/secrets.local.json` (GITIGNORED, created
     with owner-only permissions where the OS allows)

File backend is the pragmatic default: it makes "paste key in Settings"
work on any machine with zero extra installs, while .gitignore guarantees
it can never be committed (test-covered: with a fake key in a temp file,
git status stays clean because the path is ignored). For shared machines
prefer env vars or keyring. Keys are never written to TOML/SQLite/logs,
and status APIs only ever expose mask_key() output.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from .brain.presets import PRESETS, mask_key
from .logging_setup import get_logger

log = get_logger(__name__)
SERVICE = "tech-gamer-ai-caster"


def secrets_file() -> Path:
    override = os.environ.get("TECH_GAMER_SECRETS_FILE")
    if override:
        return Path(override)
    return Path("config") / "secrets.local.json"


def _env_names(provider_id: str) -> tuple[str, ...]:
    preset = PRESETS.get(provider_id)
    return preset.key_env if preset else ()


def _read_file_store() -> dict:
    path = secrets_file()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        log.warning("secrets file unreadable (%s); treating as empty", type(exc).__name__)
        return {}


def _write_file_store(data: dict) -> None:
    path = secrets_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)  # owner-only where supported
    except Exception:
        pass
    tmp.replace(path)  # atomic-ish


def get_key(provider_id: str) -> tuple[str | None, str]:
    """Resolve (key, source) where source ∈ env | keyring | file | none."""
    for env_name in _env_names(provider_id):
        val = os.environ.get(env_name)
        if val:
            return val, f"env:{env_name}"
    if os.environ.get("TECH_GAMER_USE_KEYRING") == "1":
        try:
            import keyring  # optional extra: .[security]
            val = keyring.get_password(SERVICE, provider_id)
            if val:
                return val, "keyring"
        except Exception as exc:
            log.warning("keyring lookup failed: %s", type(exc).__name__)
    stored = _read_file_store().get(provider_id)
    if stored:
        return stored, "settings-file"
    return None, "none"


def set_key(provider_id: str, key: str) -> str:
    """Save a pasted key. Returns the masked form (safe to display/log)."""
    key = (key or "").strip()
    if not key:
        raise ValueError("empty key")
    if provider_id not in PRESETS:
        raise ValueError(f"unknown provider {provider_id!r}")
    if os.environ.get("TECH_GAMER_USE_KEYRING") == "1":
        try:
            import keyring
            keyring.set_password(SERVICE, provider_id, key)
            log.info("API key saved to OS keyring for %s (%s)", provider_id, mask_key(key))
            return mask_key(key)
        except Exception as exc:
            log.warning("keyring save failed (%s); falling back to secrets file", type(exc).__name__)
    data = _read_file_store()
    data[provider_id] = key
    _write_file_store(data)
    log.info("API key saved via Settings for %s (%s) -> %s", provider_id, mask_key(key), secrets_file())
    return mask_key(key)


def delete_key(provider_id: str) -> bool:
    data = _read_file_store()
    existed = provider_id in data
    if existed:
        data.pop(provider_id, None)
        _write_file_store(data)
    return existed


def key_status(provider_id: str) -> dict:
    """Masked status for UIs — safe to send to browsers/logs."""
    key, source = get_key(provider_id)
    preset = PRESETS.get(provider_id)
    return {
        "provider_id": provider_id,
        "configured": bool(key),
        "source": source,
        "masked": mask_key(key) if key else "(not set)",
        "requires_key": preset.requires_key if preset else True,
        "label": preset.label if preset else provider_id,
    }
