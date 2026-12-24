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
from .brain.broadcast import BroadcastDirector
from .brain.orchestrator import CommentaryOrchestrator
from .brain.providers import GroqProvider, TemplateBrainProvider
from .config import AppConfig
from .db import Database
from .logging_setup import get_logger
from .memory import EventValidator, MatchMemory
from .models import CasterProfile, EventType, GameEvent
from .obs_client import OBSClient
from .vision.detector import EventDetector, Frame
from .vision.ocr import build_ocr_provider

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
        from .vision.ocr import build_ocr_provider
        self.detector = EventDetector(self.config.vision,
                                      ocr=build_ocr_provider(self.config.vision.ocr_provider))
        self.template_brain = TemplateBrainProvider()
        self.orchestrator = CommentaryOrchestrator(
            self._build_provider(), self.validator, self.config.commentary)
        self.broadcast = BroadcastDirector(self.config.commentary)
        from .audio.credits import CreditTracker
        self.credit_tracker = CreditTracker(
            session_budget=self.config.audio.elevenlabs_session_budget,
            warn_fraction=self.config.audio.elevenlabs_warn_fraction,
            on_log=lambda caster_id, est, actual, kind, detail: self._log_credit(
                caster_id, est, actual, kind, detail))
        self.mixer = AudioMixer(build_tts_provider(self.config.audio.tts_provider),
                                self.config.audio, self.config.casters,
                                on_spoken=self._on_spoken_line)
        self.rebuild_tts()  # apply piper/elevenlabs params resolved from settings/secrets
        # S4: honour a configured commentary output device from startup
        # (settings value also persisted via set_audio_output_device).
        _od = self.config.audio.output_device
        if _od is not None:
            from .audio.devices import set_output_device as _set_dev
            if isinstance(_od, int):
                _set_dev(_od)
            else:
                _set_dev(None, str(_od))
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
        self._stage_samples: dict[str, list[float]] = {"detect": [], "handle": []}
        self._last_stages: dict = {}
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
        from .brain.presets import PRESETS
        p = self.config.providers
        pid = (p.llm_provider or "template").lower()
        if pid == "template" or pid not in PRESETS:
            return self.template_brain
        preset = PRESETS[pid]
        key = self.config.api_key_for(pid)
        if preset.requires_key and not key:
            log.warning("%s selected but no API key configured (Settings/env); template brain active",
                        preset.label)
            return self.template_brain
        return GroqProvider(
            key or "ollama", model=p.llm_model or preset.default_model,
            timeout_sec=p.llm_timeout_sec, max_retries=p.llm_max_retries,
            fallback=self.template_brain,
            base_url=p.llm_base_url or preset.base_url, provider_name=pid)

    def rebuild_provider(self) -> None:
        self.orchestrator.provider = self._build_provider()

    # -- AI provider + pasted keys (Settings) ----------------------------------
    def set_ai_provider(self, provider_id: str, model: str | None = None,
                        base_url: str | None = None) -> dict:
        """Switch LLM provider/model/endpoint live (Settings UI). Non-secret."""
        from .brain.presets import PRESETS
        pid = (provider_id or "template").lower()
        if pid != "template" and pid not in PRESETS:
            return {**self.snapshot(), "ai_error": f"unknown provider {provider_id!r}"}
        p = self.config.providers
        p.llm_provider = pid
        preset = PRESETS.get(pid)
        if model is not None:
            p.llm_model = model
        elif preset and preset.default_model:
            p.llm_model = preset.default_model
        p.llm_base_url = (base_url or "").strip()
        self.rebuild_provider()
        try:
            self.db.set_provider_setting("llm_provider", pid)
            self.db.set_provider_setting("llm_model", p.llm_model)
            self.db.set_provider_setting("llm_base_url", p.llm_base_url)
        except Exception:
            pass
        log.info("AI provider set: %s model=%s base=%s", pid, p.llm_model,
                 p.llm_base_url or (preset.base_url if preset else ""))
        return {**self.snapshot(), "ai_error": None}

    def paste_and_recognize_key(self, key: str, provider_id: str | None = None) -> dict:
        """User pastes a key in Settings → auto-detect provider → secure-save.

        Recognition only fills sensible defaults; a manually chosen provider
        always wins over detection. Full key is never returned/logged.
        """
        from .brain.presets import PRESETS, detect_provider_from_key
        from .secrets_store import set_key as store_set_key
        detection = detect_provider_from_key(key)
        pid = (provider_id or detection["provider_id"]).lower()
        if pid not in PRESETS:
            pid = "custom"
        masked = store_set_key(pid, key)
        preset = PRESETS[pid]
        result = {**self.set_ai_provider(
            pid,
            model=self.config.providers.llm_model if self.config.providers.llm_provider == pid
            else preset.default_model,
            base_url=self.config.providers.llm_base_url if self.config.providers.llm_provider == pid else ""),
            "ai_error": None}
        result["key_recognition"] = {**detection, "provider_id": pid, "masked": masked,
                                    "saved_to": "secure-store (env/keyring/settings-file)"}
        return result

    def ai_status(self) -> dict:
        from .brain.presets import PRESETS
        from .secrets_store import key_status
        p = self.config.providers
        pid = (p.llm_provider or "template").lower()
        preset = PRESETS.get(pid)
        return {
            "provider_id": pid,
            "label": preset.label if preset else pid,
            "model": p.llm_model,
            "base_url": p.llm_base_url or (preset.base_url if preset else ""),
            "active_provider": self.orchestrator.provider.name,
            "key": key_status(pid) if pid != "template" else {"configured": False, "masked": "(no key needed)"},
            "elevenlabs_key": key_status("elevenlabs") if "elevenlabs" in PRESETS else self._elevenlabs_status(),
            "presets": {k: {"label": v.label, "base_url": v.base_url, "default_model": v.default_model,
                            "requires_key": v.requires_key, "models": list(v.suggested_models)}
                        for k, v in PRESETS.items()},
        }

    def _elevenlabs_status(self) -> dict:
        # ElevenLabs is a TTS provider (not an LLM preset): env or secrets file.
        import os as _os
        from .brain.presets import mask_key
        from .secrets_store import _read_file_store
        if _os.environ.get("ELEVENLABS_API_KEY"):
            key, source = _os.environ["ELEVENLABS_API_KEY"], "env:ELEVENLABS_API_KEY"
        else:
            key, source = _read_file_store().get("elevenlabs"), "settings-file"
            if not key:
                source = "none"
        return {"provider_id": "elevenlabs", "configured": bool(key), "source": source,
                "masked": mask_key(key) if key else "(not set)"}

    def save_elevenlabs_key(self, key: str) -> dict:
        from .secrets_store import _read_file_store, _write_file_store
        from .brain.presets import mask_key
        data = _read_file_store()
        data["elevenlabs"] = (key or "").strip()
        _write_file_store(data)
        self.rebuild_tts()
        return {**self.snapshot(), "ai_error": None, "elevenlabs_masked": mask_key(key)}

    def _resolve_elevenlabs_key(self) -> str | None:
        import os as _os
        from .secrets_store import _read_file_store
        return _os.environ.get("ELEVENLABS_API_KEY") or _read_file_store().get("elevenlabs")

    def test_ai_connection(self) -> dict:
        """Lightweight live check: GET {base}/models with the resolved key."""
        import json as _json
        import urllib.request as _url
        from .brain.presets import PRESETS
        p = self.config.providers
        pid = (p.llm_provider or "template").lower()
        if pid == "template" or pid not in PRESETS:
            return {"ok": True, "detail": "template brain (offline, no connection needed)"}
        preset = PRESETS[pid]
        base = (p.llm_base_url or preset.base_url).rstrip("/")
        key = self.config.api_key_for(pid)
        if preset.requires_key and not key:
            return {"ok": False, "detail": f"no key configured for {preset.label} — paste it in Settings"}
        req = _url.Request(f"{base}/models", headers={
            "Authorization": f"Bearer {key or 'ollama'}", "Accept": "application/json"})
        try:
            with _url.urlopen(req, timeout=8) as resp:
                body = _json.loads(resp.read().decode("utf-8") or "{}")
            count = len(body.get("data") or body.get("models") or [])
            return {"ok": True, "detail": f"connected to {base} ({count} models listed)"}
        except Exception as exc:
            return {"ok": False, "detail": f"{preset.label} unreachable: {type(exc).__name__} (check key/base URL/network)"}

    # -- TTS provider switching -----------------------------------------------------
    def set_tts_provider(self, name: str) -> dict:
        with self._lock:
            self.config.audio.tts_provider = (name or "null").lower()
            self.rebuild_tts()
            try:
                self.db.set_provider_setting("tts_provider", self.config.audio.tts_provider)
            except Exception:
                pass
            return self.snapshot()

    def rebuild_tts(self) -> None:
        from .audio.tts import build_tts_provider
        a = self.config.audio
        # Keep the tracker (session spend survives provider rebuilds);
        # refresh budget from settings in case they changed.
        self.credit_tracker.session_budget = int(a.elevenlabs_session_budget)
        self.credit_tracker.warn_fraction = float(a.elevenlabs_warn_fraction)
        self.mixer.tts = build_tts_provider(
            a.tts_provider, voice_path=a.piper_voice_path, piper_bin=a.piper_bin,
            elevenlabs_model=a.elevenlabs_model, elevenlabs_key=self._resolve_elevenlabs_key(),
            credit_tracker=self.credit_tracker,
            cache_enabled=bool(a.elevenlabs_cache_enabled),
            kokoro_model_path=a.kokoro_model_path,
            kokoro_voices_path=a.kokoro_voices_path,
            kokoro_device=a.kokoro_device,
            kokoro_normalize=bool(a.kokoro_roman_hinglish_normalize))

    # -- audio output device (S4) ---------------------------------------------
    def list_audio_output_devices(self) -> dict:
        from .audio.devices import list_output_devices, output_device_status
        return {**list_output_devices(), "status": output_device_status(),
                "setting": self.config.audio.output_device}

    def set_audio_output_device(self, index=None, name: str | None = None) -> dict:
        """Select the dedicated commentary output device (OBS routing).
        Persisted to settings + DB provider settings like other live
        switches; playback honours it immediately for subsequent lines."""
        from .audio.devices import set_output_device
        value = index if index is not None else name
        self.config.audio.output_device = value
        try:
            self.db.set_provider_setting(
                "output_device", "" if value is None else str(value))
        except Exception:
            pass
        return {**set_output_device(index, name),
                "setting": value}

    def _log_credit(self, caster_id: str, est: int, actual, kind: str, detail: str) -> None:
        try:
            self.db.log_credit(self.session_id, caster_id, est, actual, kind, detail)
        except Exception:
            pass

    def refresh_elevenlabs_usage(self) -> dict:
        """Pull provider-reported actual usage (account character_count /
        character_limit) from ElevenLabs' subscription endpoint.

        Honest failure: returns the tracker status plus ``error`` — the
        estimated session numbers remain valid without it.
        """
        import json as _json
        import urllib.request as _url
        key = self._resolve_elevenlabs_key()
        if not key:
            return {**self.credit_tracker.status(), "error": "no ElevenLabs key configured"}
        req = _url.Request("https://api.elevenlabs.io/v1/users/subscription",
                           headers={"xi-api-key": key, "Accept": "application/json"})
        try:
            with _url.urlopen(req, timeout=10) as resp:
                data = _json.loads(resp.read().decode("utf-8") or "{}")
            self.credit_tracker.set_provider_reported(
                data.get("character_count"), data.get("character_limit"))
            log.info("ElevenLabs usage refreshed: %s / %s",
                     data.get("character_count"), data.get("character_limit"))
            return {**self.credit_tracker.status(), "error": None}
        except Exception as exc:
            return {**self.credit_tracker.status(),
                    "error": f"usage refresh failed: {type(exc).__name__}"}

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
            try:
                self.detector.profile_store.set_fallback_rois(merged)
            except Exception:
                pass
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

    def set_ocr_provider(self, name: str) -> dict:
        """Switch OCR engine live (auto/paddle/tesseract/none)."""
        with self._lock:
            self.config.vision.ocr_provider = (name or "auto").lower()
            self.detector.ocr = build_ocr_provider(self.config.vision.ocr_provider)
            log.info("OCR provider set: %s (resolved: %s)", self.config.vision.ocr_provider,
                     self.detector.ocr_name)
            return self.snapshot()

    def vision_readout(self) -> dict:
        """What the screen last said — proof of real reading for dashboards.

        Includes the OCR-confidence layer: last words with confidences,
        names pending multi-frame confirmation, names rejected by the
        confidence gate, and a short raw-evidence ring (text + timestamp
        + latency per read)."""
        d = self.detector
        return {
            "ocr_provider": d.ocr_name,
            "ocr_requested": self.config.vision.ocr_provider,
            "last_ocr_text": (d.last_ocr_text or "")[-600:],
            "last_ocr_at": d.last_ocr_at,
            "player_count_read": d.last_player_count_read,
            "zone_timer_sec": d.last_zone_timer,
            "feed_entries": d.last_feed_entries,
            "frames_seen": d._frames_seen,
            "ocr_latency_ms": d.last_ocr_latency_ms,
            "ocr_latency_avg_ms": d.ocr_latency_avg_ms,
            "last_ocr_words": d.last_ocr_words,
            "pending_names": d.pending_names,
            "rejected_names": d.rejected_names,
            "recent_ocr_reads": d._recent_ocr_reads[-5:],
            "name_gate": {
                "min_confidence": self.config.vision.ocr_name_min_confidence,
                "single_frame_confidence": self.config.vision.name_single_frame_confidence,
                "confirmations": self.config.vision.name_confirmations,
            },
            "hud_profile": d.active_profile_name,
            "hud_profiles_count": len(d.profile_store.profiles) + 1,
            "last_activity": round(getattr(d, "last_activity", 0.0), 4),
            "spectator": getattr(d, "last_spectator", {}),
        }

    # -- match lifecycle ---------------------------------------------------------
    def start_match(self, tournament_name="", match_name="", match_number=None) -> dict:
        with self._lock:
            self.session_id = self.db.create_session(
                tournament_name, match_name, match_number)
            self.memory.start_match(self.session_id, tournament_name, match_name, match_number)
            self.credit_tracker.reset_session()   # per-session ElevenLabs budget restart (S2)
            self.detector.reset()
            self.orchestrator.reset()
            self.broadcast.reset()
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
            # S3: attach adaptive sampler to sources that pace themselves
            # (OBS). Bounds come from vision settings; base = source interval.
            if hasattr(source, "set_sampler") and self.config.vision.adaptive_sampling:
                from .capture.adaptive import AdaptiveSampler
                source.set_sampler(AdaptiveSampler(
                    base_interval=float(getattr(source, "sample_interval_sec", 0.5)),
                    min_interval=self.config.vision.adaptive_min_interval_sec,
                    max_interval=self.config.vision.adaptive_max_interval_sec,
                    enabled=True))
            self.capture_worker = CaptureWorker(self, source)
            status = self.capture_worker.start()
            self._input_status = {"name": f"{source.name} (worker)", "connected": True}
            try:    # rich per-source facts (OBS scene/source/res/last-frame…)
                self._input_status["source_status"] = source.status()
            except Exception:
                pass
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
            t_det = time.time()
            try:
                # detector measures its own OCR time; total detect time here
                candidates = self.detector.detect(frame, now=frame.timestamp or t0)
            except Exception as exc:
                self.last_error = f"vision failed: {type(exc).__name__}"
                log.warning("%s", self.last_error)
                candidates = []
            detect_ms = (time.time() - t_det) * 1000.0
            t_hand = time.time()
            for ev in candidates:
                self._handle_event(ev)
            handle_ms = (time.time() - t_hand) * 1000.0
            self._stage_samples["detect"] = (self._stage_samples["detect"] + [detect_ms])[-30:]
            self._stage_samples["handle"] = (self._stage_samples["handle"] + [handle_ms])[-30:]
            self._last_stages = {"detect_ms": round(detect_ms, 1),
                                 "handle_ms": round(handle_ms, 1)}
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
                        timestamp=now, source="vision", verification_status="inferred"))
            # Continuous broadcast heartbeat: background beats during quiet
            # play (director self-throttles; guards applied before enqueue).
            if self.config.commentary.broadcast_enabled and self.memory.started_at:
                try:
                    beats = self.broadcast.maybe_beat(
                        self.memory, self.config.casters, now,
                        queue_depth=self.mixer.depth)
                except Exception:
                    beats = []
                if beats:
                    beats, _decision = self.orchestrator.guard_lines(beats, self.memory)
                    for ln in beats:
                        if self.mixer.enqueue(ln):
                            self.memory.add_commentary(ln)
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
                       "display_name", "energy", "humour", "haryanvi_intensity",
                       "kokoro_voice_id", "elevenlabs_voice_id"}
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

    # -- OBS-first video input -----------------------------------------------------
    def obs_listing(self) -> dict:
        """Real OBS scenes/inputs for UI dropdowns (honest when disconnected)."""
        with self._lock:
            self.obs.password = self.config.obs_password
            if not self.obs.connected:
                return {"connected": False, "scenes": [], "inputs": [],
                        "error": self.obs.last_error or "not connected — dabao Connect OBS test pehle"}
            scenes = self.obs.list_scenes()
            inputs = self.obs.list_inputs()
            return {"connected": True, "scenes": scenes, "inputs": inputs,
                    "current_scene": self.obs.current_scene, "error": None}

    def obs_input_status(self) -> dict:
        """Configured OBS input + live source stats when the worker runs it."""
        configured = {"scene": self.config.providers.obs_scene,
                      "source": self.config.providers.obs_source,
                      "input_mode": self.config.input_mode}
        cap = self.capture_status()
        src_st = cap.get("source_status") or {}
        if cap.get("source") == "obs":
            return {"configured": configured, "live": src_st,
                    "running": bool(cap.get("running"))}
        return {"configured": configured, "live": src_st or None,
                "running": False}

    def start_obs_capture(self, scene: str = "", source: str = "",
                          sample_interval_sec: float | None = None,
                          image_format: str = "png", width: int = 0) -> dict:
        """Start the OBS screenshot source (primary gameplay input).

        Verifies connection + exact source before starting; failures return
        a snapshot with ``obs_input_error`` and start nothing — the worker
        never runs on an unverified source. Direct Capture and Replay stay
        separate modes and are never relabelled.
        """
        from .capture.obs_source import OBSFrameSource
        with self._lock:
            scene = (scene or self.config.providers.obs_scene or "").strip()
            source = (source or self.config.providers.obs_source or "").strip()
            self.config.providers.obs_scene = scene
            self.config.providers.obs_source = source
            self.config.input_mode = "obs"
            self.obs.password = self.config.obs_password
            if not self.obs.connected:
                self.obs.connect()
            if not self.obs.connected:
                msg = (f"OBS not connected ({self.obs.last_error or 'unreachable'}) — "
                       "OBS kholo, WebSocket enable karo, phir Connect dabao")
                self.last_error = msg
                log.warning("OBS capture not started: %s", msg)
                return {**self.snapshot(), "obs_input_error": msg}
            if self.state != STATE_RUNNING:
                self.start()
            interval = (sample_interval_sec if sample_interval_sec is not None
                        else self.config.vision.sample_interval_sec)
            src = OBSFrameSource(self.obs, scene_name=scene, source_name=source,
                                 sample_interval_sec=interval,
                                 image_format=image_format, width=int(width or 0))
            try:
                src._verify()
            except Exception as exc:
                msg = f"OBS source not verified: {exc}"
                self.last_error = msg
                log.warning("%s", msg)
                return {**self.snapshot(), "obs_input_error": msg}
            result = self.start_capture(src)
            result["obs_input_error"] = None
            log.info("OBS capture started: scene=%r source=%r interval=%.2fs fmt=%s",
                     scene, source, interval, src.image_format)
            return result

    def _performance(self) -> dict:
        """Per-stage latency budget (event→audio), honestly partial.

        Measured stages: OBS acquisition (source stats, when OBS is the
        input), OCR (detector), detect+handle (engine), LLM generate
        (last orchestrator decision), TTS speak (audio queue). The sum
        labelled ``measurable_total_approx_ms`` excludes queue-wait and
        actual playback duration, which only the target machine's audio
        path can measure — it is an approximation, never presented as an
        end-to-end guarantee.
        """
        def avg(samples):
            return round(sum(samples) / len(samples), 1) if samples else None

        audio_st = self.mixer.status()
        cap_st = self.capture_status()
        src_st = (cap_st.get("source_status") or {}) if isinstance(cap_st, dict) else {}
        stages = {
            "obs_acquire_ms": src_st.get("avg_acquire_ms") if src_st.get("name") == "obs" else None,
            "ocr_ms": (self.detector.ocr_latency_avg_ms
                       if self.detector.last_ocr_latency_ms is not None else None),
            "detect_ms": avg(self._stage_samples["detect"]),
            "handle_ms": avg(self._stage_samples["handle"]),
            "llm_generate_ms": self.orchestrator._last_generate_ms,
            "tts_speak_ms": audio_st.get("avg_tts_ms"),
            "queue_wait_ms": audio_st.get("queue_wait_avg_ms"),
            "event_to_audio_ms": audio_st.get("event_to_audio_avg_ms"),
            "pipeline_total_ms": round((sum(self._latencies) / len(self._latencies)), 1)
                                 if self._latencies else None,
        }
        parts = [v for v in (stages["detect_ms"], stages["tts_speak_ms"]) if v]
        stages["measurable_approx_ms"] = round(sum(parts), 1) if parts else None
        stages["last"] = dict(self._last_stages)
        stages["note"] = ("acquire+ocr+detect+handle+generate+tts measured where available; "
                          "queue wait + playback excluded (target-machine audio path)")
        return stages

    # -- snapshot for every dashboard ------------------------------------------------------
    def snapshot(self) -> dict:
        from .audio.devices import output_device_status
        audio_output = {**output_device_status(), "setting": self.config.audio.output_device}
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
            "obs_input": self.obs_input_status(),
            "llm_provider": self.orchestrator.provider.name,
            "groq_key_configured": bool(self.config.groq_api_key),
            "ai": self.ai_status(),
            "casters": casters,
            "audio": self.mixer.status(),
            "memory": self.memory.stats(),
            "uncertain_events": self._uncertain_count,
            "avg_latency_ms": round(avg_lat, 1),
            "timeline": self.memory.timeline(20),
            "match_state": self.memory.match_state(),
            "elevenlabs_credits": self.credit_tracker.status(),
            "broadcast": self.broadcast.status(),
            "audio_output": audio_output,
            "spectator_vision": (self.detector.spectator.status()
                                 if hasattr(self.detector, "spectator") else {"available": False}),
            "performance": self._performance(),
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
                "name_guard_enabled": self.config.commentary.name_guard_enabled,
            },
            "vision": self.vision_readout(),
            "vision_settings": {
                "ocr_provider": self.config.vision.ocr_provider,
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
