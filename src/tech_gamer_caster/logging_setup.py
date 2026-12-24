"""Logging with mandatory secret redaction.

API keys / passwords must never reach log files, the database or the UI.
A filter scrubs anything that looks like a credential before a record
leaves the app.
"""
from __future__ import annotations

import logging
import re
import sys

_SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|password|passwd|secret|token|authorization)\s*[:=]\s*\S+"),
    re.compile(r"\bgsk_[A-Za-z0-9_\-]{8,}\b"),          # Groq-style keys
    re.compile(r"\bBearer\s+\S+"),
]


def redact(text: str) -> str:
    out = text
    for pat in _SECRET_PATTERNS:
        out = pat.sub(lambda m: (m.group(0).split("=")[0].split(":")[0] + "=***REDACTED***")
                      if ("=" in m.group(0) or ":" in m.group(0)) else "***REDACTED***", out)
    return out


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True
        clean = redact(msg)
        if clean != msg:
            record.msg = clean
            record.args = ()
        return True


def get_logger(name: str = "tech_gamer_caster") -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"))
    handler.addFilter(RedactingFilter())
    logger.addHandler(handler)
    logger.propagate = False
    return logger
