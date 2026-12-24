"""SQLite storage: sessions, game events, commentary, caster profiles,
performance logs and (non-secret) provider references.

Rule: no API keys or passwords are ever written here — the
``provider_settings`` table intentionally has no secret columns.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from .logging_setup import get_logger
from .models import CasterProfile, CommentaryLine, GameEvent

log = get_logger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tournament_name TEXT, match_name TEXT, match_number INTEGER,
    game_mode TEXT DEFAULT 'Free Fire',
    started_at REAL, ended_at REAL,
    total_events INTEGER DEFAULT 0, total_commentary INTEGER DEFAULT 0,
    caster_a_lines INTEGER DEFAULT 0, caster_b_lines INTEGER DEFAULT 0,
    uncertain_events INTEGER DEFAULT 0, avg_latency_ms REAL DEFAULT 0,
    status TEXT DEFAULT 'open'
);
CREATE TABLE IF NOT EXISTS game_events (
    id TEXT PRIMARY KEY, session_id INTEGER, event_type TEXT,
    confidence REAL, evidence TEXT, player_name TEXT, team_name TEXT,
    player_count INTEGER, source TEXT, created_at REAL,
    metadata TEXT DEFAULT '',
    verification_status TEXT DEFAULT 'verified',
    vision_confidence REAL, player_id TEXT, team_id TEXT
);
CREATE TABLE IF NOT EXISTS commentary_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER,
    speaker TEXT, text TEXT, event_type TEXT, duration_sec REAL, created_at REAL
);
CREATE TABLE IF NOT EXISTS voice_profiles (
    caster_id TEXT PRIMARY KEY, payload TEXT
);
CREATE TABLE IF NOT EXISTS performance_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER,
    kind TEXT, detail TEXT, latency_ms REAL, created_at REAL
);
CREATE TABLE IF NOT EXISTS provider_settings (
    key TEXT PRIMARY KEY, value TEXT
);
CREATE TABLE IF NOT EXISTS credit_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER, ts REAL,
    caster_id TEXT, chars_est INTEGER, chars_actual INTEGER,
    kind TEXT, detail TEXT
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER,
    action TEXT, detail TEXT, created_at REAL
);
"""


class Database:
    def __init__(self, path: str = ":memory:"):
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        """Additive migrations for DBs created by older builds (called
        under the init lock). Currently: game_events.metadata (JSON —
        OCR confidence, killer, gate, diff evidence per event)."""
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(game_events)")}
        if cols and "metadata" not in cols:
            self._conn.execute("ALTER TABLE game_events ADD COLUMN metadata TEXT DEFAULT ''")
            log.info("db migrated: game_events.metadata added")
        # S1 spectator upgrade: truth-lane columns (additive, older DBs keep working)
        for col, decl in (("verification_status", "TEXT DEFAULT 'verified'"),
                          ("vision_confidence", "REAL"),
                          ("player_id", "TEXT"), ("team_id", "TEXT")):
            if cols and col not in cols:
                self._conn.execute(f"ALTER TABLE game_events ADD COLUMN {col} {decl}")
                log.info("db migrated: game_events.%s added", col)

    # -- sessions ----------------------------------------------------------
    def create_session(self, tournament_name, match_name, match_number, game_mode="Free Fire") -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO sessions (tournament_name, match_name, match_number, game_mode, started_at) "
                "VALUES (?,?,?,?,?)",
                (tournament_name, match_name, match_number, game_mode, time.time()))
            self._conn.commit()
            return int(cur.lastrowid)

    def end_session(self, session_id: int | None) -> None:
        if not session_id:
            return
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET ended_at=?, status='closed' WHERE id=?", (time.time(), session_id))
            self._conn.commit()

    def bump_session_counters(self, session_id, events=0, uncertain=0, a_lines=0, b_lines=0):
        if not session_id:
            return
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET total_events=total_events+?, uncertain_events=uncertain_events+?,"
                " total_commentary=total_commentary+?+?, caster_a_lines=caster_a_lines+?,"
                " caster_b_lines=caster_b_lines+? WHERE id=?",
                (events, uncertain, a_lines, b_lines, a_lines, b_lines, session_id))
            self._conn.commit()

    def record_latency(self, session_id, latency_ms: float) -> None:
        if not session_id:
            return
        with self._lock:
            self._conn.execute(
                "INSERT INTO performance_logs (session_id, kind, detail, latency_ms, created_at) "
                "VALUES (?,?,?,?,?)", (session_id, "pipeline", "", latency_ms, time.time()))
            row = self._conn.execute(
                "SELECT AVG(latency_ms) AS a FROM performance_logs WHERE session_id=? AND kind='pipeline'",
                (session_id,)).fetchone()
            self._conn.execute("UPDATE sessions SET avg_latency_ms=? WHERE id=?",
                               (row["a"] or 0, session_id))
            self._conn.commit()

    def list_sessions(self, limit=50) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM sessions ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]

    # -- events / commentary ----------------------------------------------
    def save_event(self, session_id: int | None, event: GameEvent) -> None:
        """Persist one event INCLUDING its metadata JSON (OCR confidence,
        killer, gate reason, diffs) — the timeline evidence must survive
        the session. Metadata is truncated defensively; it must never
        carry secrets (detector metadata is evidence-only by construction).
        """
        try:
            meta_json = json.dumps(event.metadata or {}, default=str)[:2000]
        except Exception:
            meta_json = ""
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO game_events"
                " (id, session_id, event_type, confidence, evidence, player_name,"
                "  team_name, player_count, source, created_at, metadata,"
                "  verification_status, vision_confidence, player_id, team_id)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (event.id, session_id, event.type.value, event.confidence, event.evidence,
                 event.player_name, event.team_name, event.player_count, event.source,
                 event.timestamp, meta_json, event.verification_status,
                 event.vision_confidence, event.player_id, event.team_id))
            self._conn.commit()

    def save_commentary(self, session_id: int | None, line: CommentaryLine) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO commentary_logs (session_id, speaker, text, event_type, duration_sec, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (session_id, line.speaker, line.text,
                 line.event_type.value if line.event_type else None,
                 line.est_duration_sec, line.timestamp))
            self._conn.commit()

    def save_caster(self, profile: CasterProfile) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO voice_profiles VALUES (?,?)",
                (profile.caster_id, json.dumps(profile.to_dict())))
            self._conn.commit()

    def audit(self, session_id: int | None, action: str, detail: str = "") -> None:
        """Manual corrections etc. — audit trail required by the blueprint."""
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit_log (session_id, action, detail, created_at) VALUES (?,?,?,?)",
                (session_id, action, detail, time.time()))
            self._conn.commit()

    def set_provider_setting(self, key: str, value: str) -> None:
        if any(s in key.lower() for s in ("key", "password", "secret", "token")):
            raise ValueError("refusing to persist a secret in provider_settings")
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO provider_settings VALUES (?,?)", (key, value))
            self._conn.commit()

    # -- reads --------------------------------------------------------------
    def events_for_session(self, session_id: int) -> list[dict]:
        with self._lock:
            rows = [dict(r) for r in self._conn.execute(
                "SELECT * FROM game_events WHERE session_id=? ORDER BY created_at", (session_id,))]
        for row in rows:      # metadata JSON string → dict for timeline consumers
            raw = row.get("metadata") or ""
            try:
                row["metadata"] = json.loads(raw) if raw else {}
            except Exception:
                row["metadata"] = {}
        return rows

    def commentary_for_session(self, session_id: int) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(
                "SELECT * FROM commentary_logs WHERE session_id=? ORDER BY created_at", (session_id,))]

    # -- ElevenLabs credit usage (S2) -----------------------------------------
    def log_credit(self, session_id: int | None, caster_id: str, chars_est: int,
                   chars_actual: int | None, kind: str, detail: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO credit_usage (session_id, ts, caster_id, chars_est,"
                " chars_actual, kind, detail) VALUES (?,?,?,?,?,?,?)",
                (session_id, time.time(), caster_id, int(chars_est),
                 None if chars_actual is None else int(chars_actual), kind, detail[:200]))
            self._conn.commit()

    def credit_rows(self, session_id: int | None = None, limit: int = 100) -> list[dict]:
        with self._lock:
            if session_id is None:
                rows = self._conn.execute(
                    "SELECT * FROM credit_usage ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM credit_usage WHERE session_id=? ORDER BY id DESC LIMIT ?",
                    (session_id, limit)).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
