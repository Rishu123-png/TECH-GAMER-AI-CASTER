"""CasterEngine — facade tying capture → vision → memory → brain → audio → DB.

Desktop UI, web rehearsal dashboard and CLI all drive this one class,
so every button/slider behaves identically everywhere.
"""
from __future__ import annotations

import threading
import time
from collections import deque

from .audio.queue import AudioMixer
from .audio.tts import build_tts_provider
from .brain.orchestrator import CommentaryOrchestrator
from .brain.providers import GroqProvider, TemplateBrainProvider
from .config import AppConfig
from .db import Database
from .logging_setup import get_logger
from .memory import EventValidator, MatchMemory
from .models import CasterProfile, EventType, GameEvent
from .obs_client import OBSClient
from .vision.detector import EventDetector, Frame
from .vision.ocr import NullOCR

log = get_logger(__name__)

STATE_READY, STATE_RUNNING, STATE_PAUSED, STATE_STOPPED, STATE_ERROR = (
    "READY", "RUNNING", "PAUSED", "STOPPED", "ERROR")


class CasterEngine:
    def __init__(self, config: AppConfig | None = None, db_path: str | None = None):
        self.config = config or AppConfig.load()
        self.db = Database(db_path or self.config.db_path)
        self.memory = MatchMemory(self.config.vision.event_cooldown_sec)
        self.memory.reset()
        self.validator = EventValidator(self.config.vision, self.config.commentary)
        self.detector = EventDetector(self.config.vision, ocr=NullOCR())
        self.template_brain = TemplateBrainProvider()
        self.orchestrator = CommentaryOrchestrator(
            self._build_provider(), self.validator, self.config.commentary)
        self.mixer = AudioMixer(build_tts_provider(self.config.audio.tts_provider),
                                self.config.audio, self.config.casters,
                                on_spoken=self._on_spoken_line)
        self.obs = OBSClient(self.config.providers.obs_host,
                             self.config.providers.obs_port,
                             self.config.obs_password)
        self.state = STATE_READY
        self.last_error: str | None = None
        self.session_id: int | None = None
        self.started_at: float | None = None
        self.paused_at: float | None = None
        self._lock = threading.RLock()
        self._recent_lines: deque[dict] = deque(maxlen=50)
        self._recent_events: deque[dict] = deque(maxlen=50)
        self._uncertain_count = 0
        self._latencies: deque[float] = deque(maxlen=100)
        self._last_inactivity_check = time.time()
        self._input_status = {"name": self.config.input_mode, "connected": False}
        self.capture_worker = None  # CaptureWorker | None (live preview pump)
        try:
            self.db.set_provider_setting("llm_provider", self.config.providers.llm_provider)
            self.db.set_provider_setting("llm_model", self.config.providers.llm_model)
            self.db.set_provider_setting("tts_provider", self.config.audio.tts_provider)
        except Exception as exc:
            log.warning("could not persist provider settings: %s", exc)

    # -- providers -------------------------------------------------------------
    def _build_provider(self):
        p = self.config.providers
        if (p.llm_provider or "").lower() == "groq":
            return GroqProvider(self.config.groq_api_key, model=p.llm_model,
                                timeout_sec=p.llm_timeout_sec, max_retries=p.llm_max_retries,
                                fallback=self.template_brain)
        return self.template_brain

    def rebuild_provider(self) -> None:
        self.orchestrator.provider = self._build_provider()

    # -- HUD ROI calibration -------------------------------------------------
    def recalibrate(self, rois: dict | None = None, threshold: float | None = None) -> dict:
        """Apply tuned HUD ROIs / kill-feed threshold live (no restart).

        Invalid ROIs are rejected with an error snapshot field instead of
        crashing the engine — tuning sliders must never kill a broadcast.
        """
        with self._lock:
            from .vision.roi import validate_rois
            merged = dict(self.config.vision.rois)
            try:
                if rois:
                    merged.update(rois)
                    merged = validate_rois(merged)
                if threshold is not None:
                    if not (0.005 <= float(threshold) <= 0.5):
                        raise ValueError("killfeed_diff_threshold must be within 0.005..0.5")
            except (ValueError, TypeError) as exc:
                self.last_error = f"calibration rejected: {exc}"
                log.warning("%s", self.last_error)
                return {**self.snapshot(), "calibration_error": str(exc)}
            self.config.vision.rois = merged
            self.detector.rois = merged
            if threshold is not None:
                self.config.vision.killfeed_diff_threshold = float(threshold)
                self.detector.s.killfeed_diff_threshold = float(threshold)
            self.detector.reset()
            self.last_error = None
            self.db.audit(self.session_id, "roi_recalibrated",
                          f"rois={merged} threshold={self.config.vision.killfeed_diff_threshold}")
            log.info("ROI calibration applied: %s thr=%.4f", merged,
                     self.config.vision.killfeed_diff_threshold)
            return {**self.snapshot(), "calibration_error": None}

    # -- match lifecycle ---------------------------------------------------------
    def start_match(self, tournament_name="", match_name="", match_number=None) -> dict:
        with self._lock:
            self.session_id = self.db.create_session(
                tournament_name, match_name, match_number)
            self.memory.start_match(self.session_id, tournament_name, match_name, match_number)
            self.detector.reset()
            self.orchestrator.reset()
            self._uncertain_count = 0
            ev = GameEvent(EventType.MATCH_START, confidence=0.99,
                           evidence="match session started by operator", source="manual")
            self._handle_event(ev, store_only=True)
            self.db.audit(self.session_id, "match_started",
                          f"{tournament_name} / {match_name} #{match_number}")
            log.info("match started: session=%s %s %s", self.session_id, tournament_name, match_name)
            return self.snapshot()

    def end_match(self) -> dict:
        with self._lock:
            ev = GameEvent(EventType.MATCH_END, confidence=0.99,
                           evidence="match ended by operator", source="manual")
            self._handle_event(ev, store_only=True)
            self.memory.phase = "finished"
            self.db.end_session(self.session_id)
            self.db.audit(self.session_id, "match_ended", "")
            self.session_id = None
            return self.snapshot()

    def manual_event_correction(self, event_type: str, note: str = "") -> dict:
        """Operator correction of a missed/wrong detection — always audit-logged."""
        with self._lock:
            self.db.audit(self.session_id, "manual_event_correction", f"{event_type}: {note}")
            return self.simulate_event(event_type, source="manual", note=note)

    # -- run control ---------------------------------------------------------------
    def start(self) -> dict:
        with self._lock:
            if self.state == STATE_RUNNING:
                return self.snapshot()
            self.mixer.start()
            self.state = STATE_RUNNING
            self.started_at = self.started_at or time.time()
            self.last_error = None
            log.info("commentary engine STARTED")
            return self.snapshot()

    def pause(self) -> dict:
        with self._lock:
            if self.state == STATE_RUNNING:
                self.state = STATE_PAUSED
                self.paused_at = time.time()
                log.info("commentary engine PAUSED")
            return self.snapshot()

    def resume(self) -> dict:
        with self._lock:
            if self.state == STATE_PAUSED:
                self.state = STATE_RUNNING
                log.info("commentary engine RESUMED")
            return self.snapshot()

    def stop(self) -> dict:
        with self._lock:
            self.state = STATE_STOPPED
            self.mixer.stop()
            log.info("commentary engine STOPPED")
            return self.snapshot()

    def emergency_stop(self) -> dict:
        with self._lock:
            self.mixer.emergency_stop()
            log.warning("EMERGENCY STOP activated by operator")
            return self.snapshot()

    def clear_emergency(self) -> dict:
        with self._lock:
            self.mixer.clear_emergency()
            return self.snapshot()

    def set_input_status(self, status: dict) -> None:
        self._input_status = status

    # -- live capture worker ------------------------------------------------------
    def start_capture(self, source) -> dict:
        """Start pumping `source` frames into the pipeline (live preview)."""
        from .capture.worker import CaptureWorker
        with self._lock:
            if self.capture_worker and self.capture_worker.running:
                self.capture_worker.stop()
            self.capture_worker = CaptureWorker(self, source)
            status = self.capture_worker.start()
            self._input_status = {"name": f"{source.name} (worker)", "connected": True}
            log.info("live capture started: %s", source.name)
            return {**self.snapshot(), "capture": status}

    def stop_capture(self) -> dict:
        with self._lock:
            status = self.capture_worker.stop() if self.capture_worker else {"running": False}
            self._input_status = {"name": self.config.input_mode, "connected": False}
            return {**self.snapshot(), "capture": status}

    def capture_status(self) -> dict:
        if self.capture_worker is None:
            return {"running": False, "state": "idle", "source": None}
        return self.capture_worker.status()

    def preview_frame(self):
        return self.capture_worker.preview_frame() if self.capture_worker else None

    # -- core pipeline ---------------------------------------------------------------
    def process_frame(self, frame: Frame) -> dict:
        t0 = time.time()
        with self._lock:
            if self.state != STATE_RUNNING:
                return self.snapshot()
            try:
                candidates = self.detector.detect(frame, now=frame.timestamp or t0)
            except Exception as exc:
                self.last_error = f"vision failed: {type(exc).__name__}"
                log.warning("%s", self.last_error)
                candidates = []
            for ev in candidates:
                self._handle_event(ev)
            # Inactivity heartbeat (checked here so rehearsals stay deterministic)
            now = frame.timestamp or t0
            if (self.memory.events and now - self._last_inactivity_check
                    >= self.config.commentary.silence_tolerance_sec):
                self._last_inactivity_check = now
                last_ev = self.memory.last_event_at or now
                if now - last_ev >= self.config.commentary.silence_tolerance_sec:
                    self._handle_event(GameEvent(
                        EventType.INACTIVITY, confidence=0.8,
                        evidence=f"no confirmed event for {int(now-last_ev)}s",
                        timestamp=now, source="vision"))
            latency_ms = (time.time() - t0) * 1000
            self._latencies.append(latency_ms)
            if self.session_id:
                self.db.record_latency(self.session_id, latency_ms)
            return self.snapshot()

    def simulate_event(self, event_type: str, player_name: str | None = None,
                       confidence: float = 0.95, player_count: int | None = None,
                       source: str = "simulation", note: str = "") -> dict:
        """Rehearsal/manual injection. Clearly tagged source='simulation'."""
        with self._lock:
            try:
                et = EventType(event_type)
            except ValueError:
                return {"error": f"unknown event type {event_type!r}"}
            ev = GameEvent(et, confidence=confidence, source=source,
                           player_name=player_name, player_count=player_count,
                           evidence=note or f"{source} injected {et.value}")
            if self.state != STATE_RUNNING:
                # Rehearsal-friendly: auto-start mixer so demo buttons just work,
                # but the dashboard still shows the real RUNNING state honestly.
                self.start()
            self._handle_event(ev)
            return self.snapshot()

    def _handle_event(self, event: GameEvent, store_only: bool = False) -> None:
        accepted, reason = self.validator.validate(event)
        fresh = self.memory.add_event(event)
        self.db.save_event(self.session_id, event)
        if not accepted:
            self._uncertain_count += 1
            self.db.bump_session_counters(self.session_id, events=0, uncertain=1)
        elif fresh:
            self.db.bump_session_counters(self.session_id, events=1)
        self._recent_events.append({**event.to_dict(), "accepted": accepted, "reason": reason})
        if store_only:
            return
        lines, decision = self.orchestrator.decide(
            event, self.memory, self.config.casters,
            audio_queue_depth=self.mixer.depth, now=event.timestamp)
        a_lines = sum(1 for ln in lines if ln.speaker == "A")
        b_lines = sum(1 for ln in lines if ln.speaker == "B")
        for ln in lines:
            self.db.save_commentary(self.session_id, ln)
        if lines:
            self.mixer.enqueue_many(lines)
            self.db.bump_session_counters(self.session_id, a_lines=a_lines, b_lines=b_lines)

    def _on_spoken_line(self, line) -> None:
        self._recent_lines.append(line.to_dict())
        log.info("SPOKEN [%s] %s", line.speaker, line.text)

    # -- casters / audio controls ------------------------------------------------------
    def set_caster(self, caster_id: str, **changes) -> dict:
        with self._lock:
            profile: CasterProfile | None = self.config.casters.get(caster_id)
            if profile is None:
                return {"error": f"unknown caster {caster_id!r}"}
            allowed = {"enabled", "muted", "volume", "speed", "pitch", "voice_id",
                       "display_name", "energy", "humour", "haryanvi_intensity"}
            for key, val in changes.items():
                if key in allowed:
                    setattr(profile, key, val)
            if "volume" in changes:
                profile.volume = max(0.0, min(1.0, float(changes["volume"])))
            self.db.save_caster(profile)
            return self.snapshot()

    def set_master_volume(self, volume: float) -> dict:
        with self._lock:
            self.config.audio.master_volume = max(0.0, min(1.0, float(volume)))
            return self.snapshot()

    def test_audio(self, caster_id: str = "A") -> dict:
        with self._lock:
            profile = self.config.casters.get(caster_id)
            if profile is None:
                return {"error": f"unknown caster {caster_id!r}"}
            self.mixer.start()
            was_muted, was_emergency = profile.muted, self.config.audio.emergency_muted
            profile.muted, self.config.audio.emergency_muted = False, False
            from .models import CommentaryLine
            ok = self.mixer.enqueue(CommentaryLine(
                speaker=caster_id,
                text=f"Test audio. Main {profile.display_name} hoon, meri awaaz bilkul saaf aa rahi hai!",
                event_type=None, est_duration_sec=3.0))
            profile.muted, self.config.audio.emergency_muted = was_muted, was_emergency
            return {**self.snapshot(), "test_queued": bool(ok)}

    def test_obs_connection(self) -> dict:
        with self._lock:
            self.obs.password = self.config.obs_password
            return self.obs.connect()

    def maybe_refresh_obs(self) -> None:
        """Throttled OBS status refresh (called from fast status polls)."""
        now = time.time()
        if self.obs.connected and now - getattr(self, "_obs_refreshed_at", 0) > 5:
            self._obs_refreshed_at = now
            try:
                self.obs.refresh_status()
            except Exception:
                pass

    def obs_checklist(self) -> dict:
        """Private-recording routing checklist with LIVE values (runbook §).

        Each step: done=True only from real OBS state. Audio-inputs step
        stays 'unknown' until inputs are listed — checklist never fakes a pass.
        """
        st = self.obs.status()
        inputs = self.obs.list_audio_inputs() if st["connected"] else []
        steps = [
            {"step": "OBS WebSocket connected", "done": bool(st["connected"]),
             "detail": st.get("last_error") or f"{st['host']}:{st['port']}"},
            {"step": "Program scene detected", "done": bool(st.get("current_scene")),
             "detail": st.get("current_scene") or "connect OBS first"},
            {"step": "Audio input present in OBS", "done": len(inputs) > 0,
             "detail": (", ".join(i["name"] for i in inputs[:3]) if inputs else "unknown — connect & list inputs")},
            {"step": "Private recording/stream active for test", "done": bool(st["recording"] or st["streaming"]),
             "detail": "recording" if st["recording"] else ("streaming" if st["streaming"] else "start a PRIVATE recording in OBS")},
            {"step": "Listen back: BOTH caster voices clear, no overlap/clipping",
             "done": False, "detail": "manual playback review of the OBS recording (cannot be automated here)"},
            {"step": "Delay check (commentary vs gameplay lip/action sync)",
             "done": False, "detail": "manual: note event→voice delay in recording; target roughly <3s perceived"},
        ]
        return {"obs": st, "audio_inputs": inputs, "steps": steps,
                "passed_auto": sum(1 for s in steps if s["done"]), "total_auto": 4}

    # -- snapshot for every dashboard ------------------------------------------------------
    def snapshot(self) -> dict:
        casters = {cid: p.to_dict() for cid, p in self.config.casters.items()}
        avg_lat = (sum(self._latencies) / len(self._latencies)) if self._latencies else 0.0
        elapsed = None
        if self.started_at:
            end = self.paused_at if self.state == STATE_PAUSED else time.time()
            elapsed = round(max(0.0, end - self.started_at), 1)
        return {
            "app": "TECH GAMER AI CASTER", "version": "0.1.0",
            "state": self.state, "last_error": self.last_error,
            "session_id": self.session_id,
            "elapsed_sec": elapsed,
            "input": self._input_status,
            "capture": self.capture_status(),
            "obs": self.obs.status(),
            "llm_provider": self.orchestrator.provider.name,
            "groq_key_configured": bool(self.config.groq_api_key),
            "casters": casters,
            "audio": self.mixer.status(),
            "memory": self.memory.stats(),
            "uncertain_events": self._uncertain_count,
            "avg_latency_ms": round(avg_lat, 1),
            "recent_events": list(self._recent_events)[-12:],
            "recent_commentary": list(self._recent_lines)[-12:],
            "decisions": self.orchestrator.decisions[-8:],
            "commentary_settings": {
                "language": self.config.commentary.language,
                "style": self.config.commentary.style,
                "dialogue_length": self.config.commentary.dialogue_length,
                "cooldown_sec": self.config.commentary.cooldown_sec,
                "silence_tolerance_sec": self.config.commentary.silence_tolerance_sec,
                "repetition_guard": self.config.commentary.repetition_guard,
                "unverified_announcements": self.config.commentary.unverified_announcements,
            },
            "vision_settings": {
                "confidence_threshold": self.config.vision.confidence_threshold,
                "killfeed_diff_threshold": self.config.vision.killfeed_diff_threshold,
                "sample_interval_sec": self.config.vision.sample_interval_sec,
                "rois": {k: list(v) for k, v in self.config.vision.rois.items()},
            },
            "latencies_ms": [round(float(x), 1) for x in list(self._latencies)[-30:]],
            "history": self.db.list_sessions(5),
        }

    def history(self, limit: int = 20) -> list[dict]:
        return self.db.list_sessions(limit)

    def close(self) -> None:
        try:
            if self.capture_worker is not None:
                self.capture_worker.stop()
            self.mixer.stop()
            self.obs.disconnect()
            self.db.close()
        except Exception:
            pass
