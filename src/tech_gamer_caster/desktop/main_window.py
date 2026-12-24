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
    import PySide6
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
    QProgressBar { background:#0a1222; border:1px solid #1e2b47; border-radius:6px; text-align:center; color:#e8eefc; }
    QProgressBar::chunk { background:#00d4ff; border-radius:5px; }
    QSlider::groove:horizontal { height:6px; background:#1e2b47; border-radius:3px; }
    QSlider::handle:horizontal { width:16px; margin:-5px 0; background:#ff8a00; border-radius:8px; }
    QScrollBar:vertical { background:#0a101d; width:12px; margin:0; }
    QScrollBar::handle:vertical { background:#2b3d63; border-radius:6px; min-height:24px; }
    QScrollBar::handle:vertical:hover { background:#ff8a00; }
    QListWidget#feedList { font-size:14px; }
    """


if PySide6 is not None:  # page modules need Qt; launcher checks before importing us
    from .widgets import _card  # noqa: F401  (shared card factory)
    from .dashboard_page import DashboardPage  # noqa: F401
    from .input_page import InputPage  # noqa: F401
    from .ai_engine_page import AIEnginePage  # noqa: F401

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
            voice = QLineEdit(profile.voice_id)
            voice.setPlaceholderText("Edge: hi-IN-MadhuNeural · ElevenLabs: 21m00Tcm4TlvDq8ikWAM (Rachel) / pNInz6obpgDQGcFmaJgB (Adam)")
            lay.addWidget(voice); widgets["voice"] = voice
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
        self.tts_combo = QComboBox(); self.tts_combo.addItems(["null", "windows", "edge", "elevenlabs", "piper", "kokoro"])
        self.tts_combo.setCurrentText(engine.config.audio.tts_provider)
        lay.addWidget(QLabel("Voice provider — null=simulated (no sound) · windows=offline SAPI · "
                             "edge=Microsoft neural · elevenlabs=sabse realistic (key chahiye, AI Engine page) · "
                             "piper=offline neural (voice file chahiye) · "
                             "kokoro=offline neural 82M (Python 3.12 + scripts\\install_kokoro.bat)"))
        lay.addWidget(self.tts_combo)
        lay.addWidget(QLabel("Piper voice model (.onnx path) — scripts\\download_piper_voice.bat se milega"))
        self.piper_voice = QLineEdit(engine.config.audio.piper_voice_path)
        self.piper_voice.setPlaceholderText(r"C:\path\to\voice.onnx")
        lay.addWidget(self.piper_voice)
        self.el_model = QLineEdit(engine.config.audio.elevenlabs_model)
        lay.addWidget(QLabel("ElevenLabs model"))
        lay.addWidget(self.el_model)
        lay.addWidget(QLabel("Kokoro model path / HF repo (models\\kokoro = offline local copy)"))
        self.kokoro_model = QLineEdit(engine.config.audio.kokoro_model_path)
        lay.addWidget(self.kokoro_model)
        lay.addWidget(QLabel("Kokoro device (auto = CUDA if available else CPU)"))
        self.kokoro_device = QComboBox(); self.kokoro_device.addItems(["auto", "cpu", "cuda"])
        self.kokoro_device.setCurrentText(engine.config.audio.kokoro_device)
        lay.addWidget(self.kokoro_device)
        lay.addWidget(QLabel("Kokoro voices — A (e.g. af_heart / hf_alpha) · B (e.g. am_michael / hm_omega); blank = provider default"))
        self.kokoro_voice_a = QLineEdit(engine.config.casters["A"].kokoro_voice_id)
        self.kokoro_voice_a.setPlaceholderText("Caster A kokoro voice (blank = default)")
        lay.addWidget(self.kokoro_voice_a)
        self.kokoro_voice_b = QLineEdit(engine.config.casters["B"].kokoro_voice_id)
        self.kokoro_voice_b.setPlaceholderText("Caster B kokoro voice (blank = default)")
        lay.addWidget(self.kokoro_voice_b)
        self.kokoro_normalize = QCheckBox("Roman Hinglish → Devanagari normalize (Kokoro; quality listening-test pending)")
        self.kokoro_normalize.setChecked(bool(engine.config.audio.kokoro_roman_hinglish_normalize))
        lay.addWidget(self.kokoro_normalize)
        b = QPushButton("Apply Audio Settings")
        b.clicked.connect(self._apply); lay.addWidget(b)
        self.status_label = QLabel("queue: —")
        lay.addWidget(self.status_label)
        root.addWidget(frame)

    def _apply(self):
        self.engine.set_caster("A", volume=self.vol_a.value() / 100)
        self.engine.set_caster("B", volume=self.vol_b.value() / 100)
        self.engine.set_master_volume(self.vol_m.value() / 100)
        audio = self.engine.config.audio
        audio.piper_voice_path = self.piper_voice.text().strip()
        audio.elevenlabs_model = self.el_model.text().strip() or audio.elevenlabs_model
        audio.kokoro_model_path = self.kokoro_model.text().strip() or audio.kokoro_model_path
        audio.kokoro_device = self.kokoro_device.currentText()
        audio.kokoro_roman_hinglish_normalize = self.kokoro_normalize.isChecked()
        self.engine.set_caster("A", kokoro_voice_id=self.kokoro_voice_a.text().strip())
        self.engine.set_caster("B", kokoro_voice_id=self.kokoro_voice_b.text().strip())
        self.engine.set_tts_provider(self.tts_combo.currentText())
        self.refresh()

    def refresh(self):
        st = self.engine.mixer.status()
        self.status_label.setText(
            f"provider={st['tts_provider']} simulated={st['tts_simulated']} queue={st['queue_depth']} "
            f"speaking={st['speaking']} emergency_muted={st['emergency_muted']} spoken={st['spoken_count']}\n"
            f"{st.get('voice_hint', '')}")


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
        self.steps_view = QPlainTextEdit(); self.steps_view.setReadOnly(True)
        self.steps_view.setPlaceholderText("Routing checklist — Connect ke baad 'Refresh Checklist' dabao. "
                                           "Full runbook: docs/OBS_ROUTING_RUNBOOK.md")
        lay.addWidget(self.steps_view)
        b2 = QPushButton("Refresh Routing Checklist")
        b2.clicked.connect(self._refresh_checklist); lay.addWidget(b2)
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
        self._refresh_checklist()

    def _refresh_checklist(self):
        try:
            chk = self.engine.obs_checklist()
        except Exception as exc:
            self.steps_view.setPlainText(f"checklist failed: {exc}")
            return
        lines = [f"auto-checks passed: {chk['passed_auto']}/{chk['total_auto']}"]
        if chk["audio_inputs"]:
            lines.append("audio inputs: " + ", ".join(i["name"] for i in chk["audio_inputs"]))
        lines.append("")
        for s in chk["steps"]:
            lines.append(f"{'✔' if s['done'] else '○'} {s['step']}\n    {s['detail']}")
        self.steps_view.setPlainText("\n".join(lines))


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
