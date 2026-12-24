"""TECH GAMER AI CASTER — PySide6 desktop application (Windows 11 target).

Broadcast control panel per blueprint §10/§11. Every control drives the
shared CasterEngine (same engine as CLI + web rehearsal dashboard), so
there is exactly one real backend behaviour per button.

Layout: left sidebar (11 sections) + stacked pages:
Dashboard · Input Manager · Match Control · Commentators ·
Commentary Studio · Audio Studio · AI Engine · OBS Integration ·
Match History · Logs & Diagnostics · Settings.

Run:  pip install -e .[desktop,vision,obs,tts,audio]
      tgac-desktop        (or: python -m tech_gamer_caster desktop)
"""
from __future__ import annotations

import importlib.util
import sys
import time

from ..app import CasterEngine
from ..audio.tts import build_tts_provider
from ..config import AppConfig
from ..logging_setup import get_logger

log = get_logger(__name__)

if importlib.util.find_spec("PySide6") is None:  # pragma: no cover - exercised on Windows
    PySide6 = None
else:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFormLayout,
                                   QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                                   QListWidget, QMainWindow, QPlainTextEdit, QPushButton,
                                   QSlider, QSpinBox, QStackedWidget, QTableWidget,
                                   QTableWidgetItem, QVBoxLayout, QWidget)

    DARK_QSS = """
    QMainWindow, QWidget { background:#0a101d; color:#e8eefc; font-family:'Segoe UI',Arial; }
    QListWidget { background:#0d1424; border-right:1px solid #1e2b47; font-size:14px; }
    QListWidget::item { padding:12px 14px; }
    QListWidget::item:selected { background:#ff8a00; color:#180b00; font-weight:bold; }
    QPushButton { background:#16233f; border:1px solid #2b3d63; border-radius:8px; padding:9px 14px; font-weight:bold; }
    QPushButton:hover { border-color:#00d4ff; }
    QPushButton#danger { background:#3a0d1c; border-color:#7a1230; color:#ffb9c8; }
    QPushButton#primary { background:#ff8a00; color:#180b00; border-color:#ff8a00; }
    QLineEdit, QComboBox, QSpinBox { background:#0d1424; border:1px solid #2b3d63; border-radius:6px; padding:6px; }
    QFrame#card { background:#0d1424; border:1px solid #1e2b47; border-radius:12px; }
    QLabel#big { font-size:17px; font-weight:bold; }
    QLabel#mut { color:#8fa3c8; }
    """


def _card(title: str) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    label = QLabel(title.upper())
    label.setStyleSheet("color:#8fa3c8; font-weight:bold; font-size:12px; letter-spacing:1px;")
    layout.addWidget(label)
    return frame, layout


class DashboardPage(QWidget):
    def __init__(self, engine: CasterEngine):
        super().__init__()
        self.engine = engine
        root = QVBoxLayout(self)
        grid = QGridLayout()
        self.labels: dict[str, QLabel] = {}
        for i, key in enumerate(["SYSTEM", "GAME INPUT", "OBS", "AI BRAIN", "CASTER A", "CASTER B", "AUDIO OUTPUT", "MATCH"]):
            frame, lay = _card(key)
            val = QLabel("—")
            val.setObjectName("big")
            lay.addWidget(val)
            self.labels[key] = val
            grid.addWidget(frame, i // 4, i % 4)
        root.addLayout(grid)

        frame, lay = _card("Live Commentary")
        self.feed_state = QLabel("STANDBY — Commentary will appear here after the match starts.")
        lay.addWidget(self.feed_state)
        self.feed = QPlainTextEdit()
        self.feed.setReadOnly(True)
        self.feed.setPlaceholderText("Caster A / Caster B Hinglish commentary…")
        lay.addWidget(self.feed)
        root.addWidget(frame, 1)

        row = QHBoxLayout()
        self.btn_start = QPushButton("▶ START"); self.btn_start.setObjectName("primary")
        self.btn_pause = QPushButton("⏸ PAUSE")
        self.btn_resume = QPushButton("⏵ RESUME")
        self.btn_stop = QPushButton("⏹ STOP")
        self.btn_emerg = QPushButton("🚨 EMERGENCY MUTE"); self.btn_emerg.setObjectName("danger")
        self.btn_test = QPushButton("🔊 TEST AUDIO")
        for b in (self.btn_start, self.btn_pause, self.btn_resume, self.btn_stop, self.btn_emerg, self.btn_test):
            row.addWidget(b)
        root.addLayout(row)
        self.stats = QLabel("events 0 · commentary 0 · latency —")
        root.addWidget(self.stats)

        self.btn_start.clicked.connect(lambda: (engine.start(), self.refresh()))
        self.btn_pause.clicked.connect(lambda: (engine.pause(), self.refresh()))
        self.btn_resume.clicked.connect(lambda: (engine.resume(), self.refresh()))
        self.btn_stop.clicked.connect(lambda: (engine.stop(), self.refresh()))
        self.btn_emerg.clicked.connect(lambda: (engine.emergency_stop(), self.refresh()))
        self.btn_test.clicked.connect(lambda: (engine.test_audio("A"), self.refresh()))
        self._shown = 0

    def refresh(self):
        s = self.engine.snapshot()
        self.labels["SYSTEM"].setText(s["state"] + (" · MUTED" if s["audio"]["emergency_muted"] else ""))
        self.labels["GAME INPUT"].setText("Connected" if s["input"].get("connected") else "Not Connected")
        self.labels["OBS"].setText("Connected" if s["obs"]["connected"] else "Disconnected")
        self.labels["AI BRAIN"].setText(s["llm_provider"])
        for cid, key in (("A", "CASTER A"), ("B", "CASTER B")):
            c = s["casters"][cid]
            self.labels[key].setText("Muted" if c["muted"] else ("Ready" if c["enabled"] else "Disabled"))
        self.labels["AUDIO OUTPUT"].setText("SIMULATED" if s["audio"]["tts_simulated"] else s["audio"]["tts_provider"])
        self.labels["MATCH"].setText(s["memory"]["phase"])
        self.feed_state.setText(s["state"])
        lines = s["recent_commentary"]
        if len(lines) != self._shown:
            self._shown = len(lines)
            self.feed.setPlainText("\n\n".join(
                f'CASTER {ln["speaker"]}\n{ln["text"]}' for ln in reversed(lines[-12:])))
        self.stats.setText(
            f"events {s['memory']['events']} (uncertain suppressed {s['uncertain_events']}) · "
            f"commentary {s['memory']['commentary']} · avg latency {s['avg_latency_ms']} ms · "
            f"queue {s['audio']['queue_depth']} · elapsed {s['elapsed_sec']}s")


class InputPage(QWidget):
    def __init__(self, engine: CasterEngine):
        super().__init__()
        self.engine = engine
        root = QVBoxLayout(self)
        frame, lay = _card("Gameplay Input — Direct Capture / OBS / Replay")
        form = QFormLayout()
        self.mode = QComboBox(); self.mode.addItems(["replay", "screen", "obs", "synthetic"])
        self.mode.setCurrentText(engine.config.input_mode)
        self.replay_path = QLineEdit(engine.config.replay_path)
        self.interval = QSpinBox(); self.interval.setRange(1, 20); self.interval.setSuffix(" ×0.1s")
        self.interval.setValue(max(1, int(engine.config.sample_interval_sec * 10)))
        form.addRow("Input mode", self.mode)
        form.addRow("Replay file (recorded match)", self.replay_path)
        form.addRow("Frame sampling interval", self.interval)
        lay.addLayout(form)
        self.preview = QLabel("Preview: no source connected.\nRehearsal path: Replay mode with a recorded match video (.vision extra).")
        self.preview.setMinimumHeight(180)
        lay.addWidget(self.preview)
        self.status_label = QLabel("status: idle")
        lay.addWidget(self.status_label)
        lay.addWidget(self._btn("Connect / Verify Source", self._connect))
        lay.addWidget(self._btn("Run Synthetic Rehearsal Frames (10s)", self._synthetic))
        root.addWidget(frame)

    def _btn(self, text, fn):
        b = QPushButton(text); b.clicked.connect(fn); return b

    def _connect(self):
        mode = self.mode.currentText()
        path = self.replay_path.text().strip()
        self.engine.config.input_mode = mode
        self.engine.config.replay_path = path
        if mode == "replay":
            import os
            ok = bool(path) and os.path.isfile(path)
            self.engine.set_input_status({"name": f"replay: {path or '(none)'}", "connected": ok})
            self.status_label.setText(f"replay file {'found' if ok else 'NOT FOUND — set a recorded match path'}")
            self.preview.setText("Replay source ready. Press START on Dashboard, then use CLI/desktop replay processing.\n"
                                 "Tip: `python -m tech_gamer_caster replay --file <match.mp4>` processes a full recording.")
        elif mode == "screen":
            self.engine.set_input_status({"name": "screen (Direct Capture)", "connected": False})
            self.status_label.setText("Direct Capture uses MSS/Pillow (.vision extra) on Windows. "
                                      "Window/display selection + live preview arrive with the capture worker (M2).")
        elif mode == "obs":
            self.engine.set_input_status({"name": "obs", "connected": self.engine.obs.connected})
            self.status_label.setText("OBS mode: capture the game/OBS preview window via Direct Capture; "
                                      "control + audio routing via OBS Integration page.")
        else:
            self.engine.set_input_status({"name": "synthetic (SIMULATION)", "connected": True})
            self.status_label.setText("Synthetic rehearsal feed connected (labelled simulation).")

    def _synthetic(self):
        from ..capture.screen import SyntheticSource
        if self.engine.state != "RUNNING":
            self.engine.start()
        self.engine.set_input_status({"name": "synthetic (SIMULATION)", "connected": True})
        src = SyntheticSource(frames_total=30, killfeed_every=6, sample_interval_sec=0.0)
        for frame in src.frames():
            self.engine.process_frame(frame)
        self.preview.setText("Synthetic rehearsal complete — see Dashboard commentary feed. "
                             "(Simulated frames/TTS; not real gameplay.)")


class MatchControlPage(QWidget):
    def __init__(self, engine: CasterEngine):
        super().__init__()
        self.engine = engine
        root = QVBoxLayout(self)
        frame, lay = _card("Match Control")
        form = QFormLayout()
        self.tournament = QLineEdit("TECH GAMER Tournament")
        self.match_name = QLineEdit("Match 1")
        self.number = QSpinBox(); self.number.setRange(1, 99); self.number.setValue(1)
        form.addRow("Tournament name", self.tournament)
        form.addRow("Match name", self.match_name)
        form.addRow("Match number", self.number)
        lay.addLayout(form)
        for text, fn in [
            ("Start New Match (fresh memory)", lambda: engine.start_match(
                self.tournament.text(), self.match_name.text(), self.number.value())),
            ("End Match & Save to History", lambda: engine.end_match()),
            ("Reset Match Memory", lambda: (engine.memory.reset(), engine.detector.reset())),
        ]:
            b = QPushButton(text); b.clicked.connect(fn); lay.addWidget(b)
        manual = QHBoxLayout()
        self.ev_combo = QComboBox()
        self.ev_combo.addItems(["confirmed_elimination", "safe_zone_change", "final_zone", "booyah", "match_start"])
        b = QPushButton("Inject Manual Event (audit-logged)")
        b.clicked.connect(lambda: engine.manual_event_correction(self.ev_combo.currentText(), "operator injection"))
        manual.addWidget(self.ev_combo); manual.addWidget(b)
        lay.addLayout(manual)
        lay.addWidget(QLabel("Manual corrections are written to the audit log. A new match never inherits old commentary context."))
        root.addWidget(frame)


class CommentatorsPage(QWidget):
    def __init__(self, engine: CasterEngine):
        super().__init__()
        self.engine = engine
        root = QVBoxLayout(self)
        self.rows: dict[str, dict] = {}
        for cid in ("A", "B"):
            profile = engine.config.casters[cid]
            frame, lay = _card(f"Caster {cid} — {profile.role}")
            role_note = QLabel("Play-by-play: energetic, professional, announces verified events."
                               if cid == "A" else "Analyst + entertainer: reactions, analysis, controlled humour/Haryanvi.")
            lay.addWidget(role_note)
            widgets = {}
            name = QLineEdit(profile.display_name); lay.addWidget(name); widgets["name"] = name
            voice = QLineEdit(profile.voice_id); lay.addWidget(voice); widgets["voice"] = voice
            for label, key, lo, hi, val in [
                ("Volume", "volume", 0, 100, int(profile.volume * 100)),
                ("Speed", "speed", 50, 180, int(profile.speed * 100)),
                ("Energy", "energy", 0, 10, profile.energy),
                ("Humour", "humour", 0, 10, profile.humour),
                ("Haryanvi intensity (0 off · 1 occasional · 2 frequent)", "haryanvi_intensity", 0, 2, profile.haryanvi_intensity),
            ]:
                slider = QSlider(Qt.Horizontal); slider.setRange(lo, hi); slider.setValue(val)
                lay.addWidget(QLabel(label)); lay.addWidget(slider); widgets[key] = slider
            chk_on = QCheckBox("Enabled"); chk_on.setChecked(profile.enabled); lay.addWidget(chk_on); widgets["enabled"] = chk_on
            chk_mute = QCheckBox("Muted"); chk_mute.setChecked(profile.muted); lay.addWidget(chk_mute); widgets["muted"] = chk_mute
            apply_btn = QPushButton(f"Apply Caster {cid} Settings + Test Voice ({cid})")
            apply_btn.clicked.connect(lambda _=False, c=cid, w=widgets: self._apply(c, w))
            lay.addWidget(apply_btn)
            self.rows[cid] = widgets
            root.addWidget(frame)

    def _apply(self, cid, w):
        self.engine.set_caster(
            cid, display_name=w["name"].text(), voice_id=w["voice"].text(),
            volume=w["volume"].value() / 100, speed=w["speed"].value() / 100,
            energy=w["energy"].value(), humour=w["humour"].value(),
            haryanvi_intensity=w["haryanvi_intensity"].value(),
            enabled=w["enabled"].isChecked(), muted=w["muted"].isChecked())
        self.engine.test_audio(cid)


class CommentaryStudioPage(QWidget):
    def __init__(self, engine: CasterEngine):
        super().__init__()
        self.engine = engine
        s = engine.config.commentary
        root = QVBoxLayout(self)
        frame, lay = _card("Commentary Studio — Language, Frequency, Style")
        form = QFormLayout()
        self.language = QComboBox(); self.language.addItems(["hinglish", "hindi", "english"]); self.language.setCurrentText(s.language)
        self.style = QComboBox(); self.style.addItems(["professional_energetic", "professional", "energetic", "balanced"]); self.style.setCurrentText(s.style)
        self.length = QComboBox(); self.length.addItems(["short", "short_medium", "medium", "long"]); self.length.setCurrentText(s.dialogue_length)
        self.cooldown = QSpinBox(); self.cooldown.setRange(0, 120); self.cooldown.setSuffix(" s"); self.cooldown.setValue(int(s.cooldown_sec))
        self.silence = QSpinBox(); self.silence.setRange(5, 600); self.silence.setSuffix(" s"); self.silence.setValue(int(s.silence_tolerance_sec))
        form.addRow("Language", self.language); form.addRow("Style", self.style); form.addRow("Dialogue length", self.length)
        form.addRow("Commentary frequency (cooldown)", self.cooldown); form.addRow("Silence tolerance", self.silence)
        lay.addLayout(form)
        self.rep_guard = QCheckBox("Repetition guard (block near-duplicate lines)"); self.rep_guard.setChecked(s.repetition_guard); lay.addWidget(self.rep_guard)
        self.unverified = QCheckBox("Announce unverified/low-confidence events (NOT recommended)")
        self.unverified.setChecked(s.unverified_announcements); lay.addWidget(self.unverified)
        lay.addWidget(QLabel("Recommended preset: Hinglish · Professional+Energetic · A=play-by-play · B=analyst+humour · "
                             "Haryanvi occasional · short-medium · repetition guard ON · unverified announcements OFF."))
        b = QPushButton("Apply Commentary Settings")
        b.clicked.connect(self._apply); lay.addWidget(b)
        root.addWidget(frame)

    def _apply(self):
        s = self.engine.config.commentary
        s.language, s.style, s.dialogue_length = self.language.currentText(), self.style.currentText(), self.length.currentText()
        s.cooldown_sec, s.silence_tolerance_sec = float(self.cooldown.value()), float(self.silence.value())
        s.repetition_guard = self.rep_guard.isChecked()
        s.unverified_announcements = self.unverified.isChecked()


class AudioStudioPage(QWidget):
    def __init__(self, engine: CasterEngine):
        super().__init__()
        self.engine = engine
        root = QVBoxLayout(self)
        frame, lay = _card("Audio Studio — Voices, Volume, Queue (no overlap by design)")
        lay.addWidget(QLabel("Caster A volume"))
        self.vol_a = QSlider(Qt.Horizontal); self.vol_a.setRange(0, 100)
        self.vol_a.setValue(int(engine.config.casters["A"].volume * 100)); lay.addWidget(self.vol_a)
        lay.addWidget(QLabel("Caster B volume"))
        self.vol_b = QSlider(Qt.Horizontal); self.vol_b.setRange(0, 100)
        self.vol_b.setValue(int(engine.config.casters["B"].volume * 100)); lay.addWidget(self.vol_b)
        lay.addWidget(QLabel("Master volume"))
        self.vol_m = QSlider(Qt.Horizontal); self.vol_m.setRange(0, 100)
        self.vol_m.setValue(int(engine.config.audio.master_volume * 100)); lay.addWidget(self.vol_m)
        self.tts_combo = QComboBox(); self.tts_combo.addItems(["null", "windows", "edge"])
        self.tts_combo.setCurrentText(engine.config.audio.tts_provider)
        lay.addWidget(QLabel("TTS provider (null = simulated, windows = offline SAPI, edge = neural voices)"))
        lay.addWidget(self.tts_combo)
        b = QPushButton("Apply Audio Settings")
        b.clicked.connect(self._apply); lay.addWidget(b)
        self.status_label = QLabel("queue: —")
        lay.addWidget(self.status_label)
        root.addWidget(frame)

    def _apply(self):
        self.engine.set_caster("A", volume=self.vol_a.value() / 100)
        self.engine.set_caster("B", volume=self.vol_b.value() / 100)
        self.engine.set_master_volume(self.vol_m.value() / 100)
        name = self.tts_combo.currentText()
        self.engine.config.audio.tts_provider = name
        self.engine.mixer.tts = build_tts_provider(name)

    def refresh(self):
        st = self.engine.mixer.status()
        self.status_label.setText(
            f"provider={st['tts_provider']} simulated={st['tts_simulated']} queue={st['queue_depth']} "
            f"speaking={st['speaking']} emergency_muted={st['emergency_muted']} spoken={st['spoken_count']}")


class AIEnginePage(QWidget):
    def __init__(self, engine: CasterEngine):
        super().__init__()
        self.engine = engine
        p = engine.config.providers
        root = QVBoxLayout(self)
        frame, lay = _card("AI Engine — LLM & Vision Configuration")
        form = QFormLayout()
        self.provider = QComboBox(); self.provider.addItems(["template", "groq"]); self.provider.setCurrentText(p.llm_provider)
        self.model = QLineEdit(p.llm_model)
        self.timeout = QSpinBox(); self.timeout.setRange(2, 60); self.timeout.setSuffix(" s"); self.timeout.setValue(int(p.llm_timeout_sec))
        self.threshold = QSlider(Qt.Horizontal); self.threshold.setRange(50, 95)
        self.threshold.setValue(int(engine.config.vision.confidence_threshold * 100))
        form.addRow("LLM provider (template=offline, groq=cloud)", self.provider)
        form.addRow("Model", self.model); form.addRow("Request timeout", self.timeout)
        form.addRow("Event confidence threshold (%)", self.threshold)
        lay.addLayout(form)
        self.key_label = QLabel("GROQ_API_KEY: " + ("configured (env)" if engine.config.groq_api_key else "not set — template brain stays active"))
        lay.addWidget(self.key_label)
        lay.addWidget(QLabel("Secrets come from environment variables only and are never saved to config/SQLite/logs. "
                             "Groq failures automatically fall back to the template brain for that event."))
        b = QPushButton("Apply AI Settings")
        b.clicked.connect(self._apply); lay.addWidget(b)
        root.addWidget(frame)

    def _apply(self):
        p = self.engine.config.providers
        p.llm_provider, p.llm_model = self.provider.currentText(), self.model.text().strip() or p.llm_model
        p.llm_timeout_sec = float(self.timeout.value())
        self.engine.config.vision.confidence_threshold = self.threshold.value() / 100
        self.engine.validator.v = self.engine.config.vision
        self.engine.rebuild_provider()


class OBSPage(QWidget):
    def __init__(self, engine: CasterEngine):
        super().__init__()
        self.engine = engine
        p = engine.config.providers
        root = QVBoxLayout(self)
        frame, lay = _card("OBS Integration — WebSocket Connection & Audio Routing")
        form = QFormLayout()
        self.host = QLineEdit(p.obs_host); self.port = QSpinBox()
        self.port.setRange(1, 65535); self.port.setValue(p.obs_port)
        self.password = QLineEdit(); self.password.setEchoMode(QLineEdit.Password)
        form.addRow("Server address", self.host); form.addRow("Port", self.port)
        form.addRow("Password (runtime only — prefer OBS_PASSWORD env)", self.password)
        lay.addLayout(form)
        self.status_label = QLabel("OBS: disconnected")
        lay.addWidget(self.status_label)
        b = QPushButton("Connect / Test OBS")
        b.clicked.connect(self._connect); lay.addWidget(b)
        lay.addWidget(QLabel("Audio routing checklist: app → Windows output device that OBS captures (e.g. system/desktop audio or virtual cable) "
                             "→ private OBS recording must contain BOTH caster voices clearly, no clipping/overlap. "
                             "Voice audible in this app alone is NOT proof of OBS routing."))
        root.addWidget(frame)

    def _connect(self):
        p = self.engine.config.providers
        p.obs_host, p.obs_port = self.host.text().strip() or p.obs_host, self.port.value()
        self.engine.obs.host, self.engine.obs.port = p.obs_host, p.obs_port
        self.engine.obs.password = self.password.text() or self.engine.config.obs_password
        st = self.engine.obs.connect()
        self.status_label.setText(f"OBS: {'connected, scene=' + str(st.get('current_scene')) if st['connected'] else 'FAILED — ' + str(st.get('last_error'))}")


class HistoryPage(QWidget):
    def __init__(self, engine: CasterEngine):
        super().__init__()
        self.engine = engine
        root = QVBoxLayout(self)
        frame, lay = _card("Match History")
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Tournament", "Match #", "Status", "Events", "Lines A/B", "Uncertain", "Avg latency ms"])
        lay.addWidget(self.table)
        b = QPushButton("Refresh History"); b.clicked.connect(self.refresh); lay.addWidget(b)
        root.addWidget(frame)

    def refresh(self):
        rows = self.engine.history(50)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [r["tournament_name"] or "", r["match_number"] or "", r["status"],
                    r["total_events"], f"{r['caster_a_lines']}/{r['caster_b_lines']}",
                    r["uncertain_events"], round(r["avg_latency_ms"] or 0, 1)]
            for j, v in enumerate(vals):
                self.table.setItem(i, j, QTableWidgetItem(str(v)))


class LogsPage(QWidget):
    def __init__(self, engine: CasterEngine):
        super().__init__()
        self.engine = engine
        root = QVBoxLayout(self)
        frame, lay = _card("Logs & Diagnostics (credentials are always redacted)")
        self.view = QPlainTextEdit(); self.view.setReadOnly(True)
        lay.addWidget(self.view)
        root.addWidget(frame)

    def refresh(self):
        s = self.engine.snapshot()
        lines = [f"state={s['state']} llm={s['llm_provider']} audio={s['audio']}",
                 f"avg_latency_ms={s['avg_latency_ms']} uncertain={s['uncertain_events']}"]
        lines.append("-- orchestrator decisions --")
        lines += [f"{d['event_type']} -> {d['decision']} ({len(d['lines'])} lines)" for d in s["decisions"]]
        lines.append("-- recent events --")
        lines += [f"{e['type']} conf={e['confidence']} accepted={e['accepted']} {e['evidence']}" for e in s["recent_events"][-10:]]
        self.view.setPlainText("\n".join(lines))


class SettingsPage(QWidget):
    def __init__(self, engine: CasterEngine):
        super().__init__()
        self.engine = engine
        root = QVBoxLayout(self)
        frame, lay = _card("Settings")
        lay.addWidget(QLabel("Theme: Broadcast Dark (v0.1)"))
        lay.addWidget(QLabel(f"Database: {engine.db.path}"))
        lay.addWidget(QLabel("Secrets: environment variables only (GROQ_API_KEY / OBS_PASSWORD) — never in config, SQLite or logs."))
        lay.addWidget(QLabel("Version: TECH GAMER AI CASTER 0.1.0"))
        lay.addWidget(QLabel("Default input: Replay rehearsal → Direct Capture / OBS on the Windows PC."))
        b = QPushButton("Reset In-Memory Configuration to Defaults")
        b.clicked.connect(self._reset); lay.addWidget(b)
        root.addWidget(frame)

    def _reset(self):
        fresh = AppConfig()
        self.engine.config.commentary = fresh.commentary
        self.engine.config.vision = fresh.vision
        self.engine.config.audio = fresh.audio
        self.engine.config.providers = fresh.providers
        self.engine.config.casters = fresh.casters
        self.engine.orchestrator.settings = fresh.commentary
        self.engine.validator.v, self.engine.validator.c = fresh.vision, fresh.commentary
        self.engine.mixer.settings = fresh.audio
        self.engine.mixer.casters = fresh.casters
        self.engine.rebuild_provider()


class MainWindow(QMainWindow):
    def __init__(self, engine: CasterEngine):
        super().__init__()
        self.engine = engine
        self.setWindowTitle("TECH GAMER AI CASTER — Broadcast Control Panel")
        self.resize(1280, 800)
        central = QWidget()
        layout = QHBoxLayout(central)
        self.sidebar = QListWidget()
        self.sidebar.setMaximumWidth(220)
        titles = ["Dashboard", "Input Manager", "Match Control", "Commentators", "Commentary Studio",
                  "Audio Studio", "AI Engine", "OBS Integration", "Match History", "Logs & Diagnostics", "Settings"]
        self.sidebar.addItems(titles)
        layout.addWidget(self.sidebar)

        self.pages = {
            "Dashboard": DashboardPage(engine),
            "Input Manager": InputPage(engine),
            "Match Control": MatchControlPage(engine),
            "Commentators": CommentatorsPage(engine),
            "Commentary Studio": CommentaryStudioPage(engine),
            "Audio Studio": AudioStudioPage(engine),
            "AI Engine": AIEnginePage(engine),
            "OBS Integration": OBSPage(engine),
            "Match History": HistoryPage(engine),
            "Logs & Diagnostics": LogsPage(engine),
            "Settings": SettingsPage(engine),
        }
        self.stack = QStackedWidget()
        for title in titles:
            self.stack.addWidget(self.pages[title])
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.sidebar.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.sidebar.setCurrentRow(0)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000)

    def _tick(self):
        self.pages["Dashboard"].refresh()
        self.pages["Audio Studio"].refresh()
        self.pages["Logs & Diagnostics"].refresh()

    def closeEvent(self, event):  # noqa: N802 (Qt naming)
        self.engine.close()
        super().closeEvent(event)


def main(engine: CasterEngine | None = None) -> int:  # pragma: no cover - needs display
    if PySide6 is None:
        print("PySide6 is not installed. Run: pip install -e .[desktop]", file=sys.stderr)
        return 2
    app = QApplication(sys.argv)
    app.setStyleSheet(DARK_QSS)
    engine = engine or CasterEngine(AppConfig.load())
    window = MainWindow(engine)
    window.show()
    return app.exec()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
