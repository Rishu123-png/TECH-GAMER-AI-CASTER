"""Polished broadcast Dashboard page (PySide6).

Design: status-card grid with live sublabels, state pill, session timer,
latency graph, confidence ticker for the last event, colour-coded
commentary feed (A cyan / B orange), state-aware transport buttons and
a clearly-labelled rehearsal row. Every control calls CasterEngine.
"""
from __future__ import annotations

import importlib.util

from ..app import CasterEngine

if importlib.util.find_spec("PySide6") is None:  # pragma: no cover
    raise ImportError("PySide6 required: pip install -e .[desktop]")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QPainter  # noqa: E402
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QListWidget,  # noqa: E402
                               QListWidgetItem, QProgressBar, QPushButton,
                               QVBoxLayout, QWidget)

from .widgets import _card

_SPEAKER_COLORS = {"A": QColor("#00d4ff"), "B": QColor("#ff8a00")}


class LatencyGraph(QWidget):
    """Tiny dependency-free latency sparkline (last ~30 pipeline runs, ms)."""

    def __init__(self):
        super().__init__()
        self._values: list[float] = []
        self.setMinimumHeight(58)

    def set_values(self, values: list[float]) -> None:
        self._values = [float(v) for v in values][-30:]
        self.update()

    def paintEvent(self, event):  # noqa: N802 - Qt naming
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#0a1222"))
        if not self._values:
            p.setPen(QColor("#8fa3c8"))
            p.drawText(8, h // 2, "latency samples appear while commentary is RUNNING")
            p.end()
            return
        vmax = max(max(self._values) * 1.15, 5.0)
        bar_w = max(3, w // max(1, len(self._values)))
        for i, v in enumerate(self._values):
            bh = max(2, int((v / vmax) * (h - 8)))
            color = QColor("#2ee59d") if v < 80 else (QColor("#ffb020") if v < 200 else QColor("#ff4d6d"))
            p.fillRect(i * bar_w + 1, h - bh - 2, bar_w - 2, bh, color)
        p.setPen(QColor("#8fa3c8"))
        p.drawText(6, 12, f"max {max(self._values):.0f} ms")
        p.end()


def _pill_style(state: str, muted: bool) -> str:
    base = "QLabel{border-radius:10px;padding:6px 14px;font-weight:bold;font-size:13px;"
    if muted or state == "ERROR":
        return base + "background:#3a0d1c;color:#ffb9c8;border:1px solid #ff4d6d;}"
    if state == "RUNNING":
        return base + "background:#2ee59d;color:#06281a;border:1px solid #2ee59d;}"
    if state == "PAUSED":
        return base + "background:#2b1f00;color:#ffb020;border:1px solid #ffb020;}"
    return base + "background:#16233f;color:#8fa3c8;border:1px solid #2b3d63;}"


class DashboardPage(QWidget):
    def __init__(self, engine: CasterEngine):
        super().__init__()
        self.engine = engine
        root = QVBoxLayout(self)
        root.setSpacing(12)

        # ---- header: title + state pill + timer -------------------------
        header = QHBoxLayout()
        title = QLabel("BROADCAST DASHBOARD")
        title.setStyleSheet("font-size:19px;font-weight:bold;letter-spacing:1px;")
        header.addWidget(title)
        self.pill = QLabel("READY")
        header.addWidget(self.pill)
        header.addStretch(1)
        self.timer_label = QLabel("00:00")
        mono = QFont("Consolas", 20, QFont.Bold)
        self.timer_label.setFont(mono)
        header.addWidget(self.timer_label)
        root.addLayout(header)

        # ---- status cards ------------------------------------------------
        from PySide6.QtWidgets import QGridLayout
        self.labels: dict[str, QLabel] = {}
        self.subs: dict[str, QLabel] = {}
        grid_keys = ["SYSTEM", "GAME INPUT", "OBS", "AI BRAIN",
                     "CASTER A", "CASTER B", "AUDIO OUTPUT", "MATCH"]
        grid = QGridLayout()
        for i, key in enumerate(grid_keys):
            frame, lay = _card(key)
            val = QLabel("—"); val.setObjectName("big"); val.setWordWrap(True)
            sub = QLabel(""); sub.setObjectName("mut"); sub.setWordWrap(True)
            lay.addWidget(val); lay.addWidget(sub)
            self.labels[key] = val; self.subs[key] = sub
            grid.addWidget(frame, i // 4, i % 4)
        root.addLayout(grid)

        # ---- commentary feed + right column (ticker/latency) ------------
        middle = QHBoxLayout()
        frame, lay = _card("Live Commentary — Caster A (cyan) · Caster B (orange)")
        self.feed = QListWidget()
        self.feed.setAlternatingRowColors(True)
        placeholder = QListWidgetItem("STANDBY — match start hone par commentary yahan aayegi.")
        placeholder.setForeground(QColor("#8fa3c8"))
        self.feed.addItem(placeholder)
        lay.addWidget(self.feed)
        middle.addWidget(frame, 2)

        side = QVBoxLayout()
        tframe, tlay = _card("Last Event")
        self.last_event_label = QLabel("no event yet"); self.last_event_label.setWordWrap(True)
        tlay.addWidget(self.last_event_label)
        self.conf_bar = QProgressBar(); self.conf_bar.setRange(0, 100); self.conf_bar.setValue(0)
        self.conf_bar.setFormat("confidence %p%")
        tlay.addWidget(self.conf_bar)
        side.addWidget(tframe)

        lframe, llay = _card("Pipeline Latency (ms)")
        self.graph = LatencyGraph(); llay.addWidget(self.graph)
        self.latency_label = QLabel("avg — ms"); llay.addWidget(self.latency_label)
        side.addWidget(lframe)
        middle.addLayout(side, 1)
        root.addLayout(middle, 1)

        # ---- transport controls ------------------------------------------
        row = QHBoxLayout()
        self.btn_start = QPushButton("▶  START"); self.btn_start.setObjectName("primary")
        self.btn_pause = QPushButton("⏸  PAUSE")
        self.btn_resume = QPushButton("⏵  RESUME")
        self.btn_stop = QPushButton("⏹  STOP")
        self.btn_emerg = QPushButton("🚨  EMERGENCY MUTE"); self.btn_emerg.setObjectName("danger")
        self.btn_test = QPushButton("🔊  TEST AUDIO")
        for b in (self.btn_start, self.btn_pause, self.btn_resume,
                  self.btn_stop, self.btn_emerg, self.btn_test):
            b.setMinimumHeight(42)
            row.addWidget(b)
        root.addLayout(row)
        self.btn_start.clicked.connect(lambda: (engine.start(), self.refresh()))
        self.btn_pause.clicked.connect(lambda: (engine.pause(), self.refresh()))
        self.btn_resume.clicked.connect(lambda: (engine.resume(), self.refresh()))
        self.btn_stop.clicked.connect(lambda: (engine.stop(), self.refresh()))
        self.btn_emerg.clicked.connect(lambda: (engine.emergency_stop(), self.refresh()))
        self.btn_test.clicked.connect(lambda: (engine.test_audio("A"), self.refresh()))

        # ---- rehearsal row (simulation only, labelled) --------------------
        sim_row = QHBoxLayout()
        sim_label = QLabel("REHEARSAL · SIMULATION (koi real gameplay nahi):")
        sim_label.setStyleSheet("color:#ffb020;font-weight:bold;")
        sim_row.addWidget(sim_label)
        for text, etype in (("Kill", "confirmed_elimination"), ("Zone", "safe_zone_change"),
                            ("Final Zone", "final_zone"), ("BOOYAH", "booyah")):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, t=etype: (engine.simulate_event(t), self.refresh()))
            sim_row.addWidget(b)
        sim_row.addStretch(1)
        root.addLayout(sim_row)

        self.stats = QLabel("events 0 · commentary 0 · latency —")
        root.addWidget(self.stats)
        self._shown = 0

    # ---------------------------------------------------------------------
    def refresh(self):
        s = self.engine.snapshot()
        state = s["state"]
        muted = bool(s["audio"]["emergency_muted"])
        self.pill.setText(state + (" · EMERGENCY MUTED" if muted else ""))
        self.pill.setStyleSheet(_pill_style(state, muted))
        elapsed = s.get("elapsed_sec") or 0
        self.timer_label.setText(f"{int(elapsed // 60):02d}:{int(elapsed % 60):02d}")

        self.labels["SYSTEM"].setText(state)
        self.subs["SYSTEM"].setText(f"brain: {s['llm_provider']}" + (" · key set" if s["groq_key_configured"] else " · template (offline)"))
        self.labels["GAME INPUT"].setText("Connected" if s["input"].get("connected") else "Not Connected")
        self.subs["GAME INPUT"].setText(str(s["input"].get("name", "")))
        self.labels["OBS"].setText("Connected" if s["obs"]["connected"] else "Disconnected")
        self.subs["OBS"].setText(str(s["obs"].get("current_scene") or s["obs"].get("last_error") or ""))
        self.labels["AI BRAIN"].setText(s["llm_provider"])
        self.subs["AI BRAIN"].setText(f"thr {s['vision_settings']['confidence_threshold']:.2f} · killfeed {s['vision_settings']['killfeed_diff_threshold']:.3f}")
        for cid, key in (("A", "CASTER A"), ("B", "CASTER B")):
            c = s["casters"][cid]
            self.labels[key].setText("Muted" if c["muted"] else ("Ready" if c["enabled"] else "Disabled"))
            self.subs[key].setText(f"{c['display_name']} · vol {int(c['volume'] * 100)}%")
        self.labels["AUDIO OUTPUT"].setText("SIMULATED" if s["audio"]["tts_simulated"] else s["audio"]["tts_provider"])
        self.subs["AUDIO OUTPUT"].setText(
            "koi sound nahi (Null TTS)" if s["audio"]["tts_simulated"]
            else f"queue {s['audio']['queue_depth']} · spoken {s['audio']['spoken_count']}")
        self.labels["MATCH"].setText(str(s["memory"]["phase"]).upper())
        pc = s["memory"]["player_count"]
        self.subs["MATCH"].setText(f"{pc} players alive" if pc else "player count unknown (OCR off)")

        # feed appends only new lines
        lines = s["recent_commentary"]
        if len(lines) < self._shown:  # deque wrapped/restarted
            self.feed.clear(); self._shown = 0
        if len(lines) != self._shown:
            if self._shown == 0 and self.feed.count() == 1 and self.feed.item(0).text().startswith("STANDBY"):
                self.feed.clear()
            for ln in lines[self._shown:]:
                item = QListWidgetItem(f"Caster {ln['speaker']}:  {ln['text']}")
                item.setForeground(_SPEAKER_COLORS.get(ln["speaker"], QColor("#e8eefc")))
                self.feed.addItem(item)
            self._shown = len(lines)
            self.feed.scrollToBottom()

        # last event ticker
        if s["recent_events"]:
            ev = s["recent_events"][-1]
            self.last_event_label.setText(
                f"{ev['type']} · {'ACCEPTED' if ev['accepted'] else 'SUPPRESSED'}\n{ev['evidence']} ({ev['source']})")
            self.conf_bar.setValue(int(float(ev["confidence"]) * 100))
        self.graph.set_values(s.get("latencies_ms", []))
        lat = s.get("latencies_ms", [])
        self.latency_label.setText(f"avg {s['avg_latency_ms']} ms · max {(max(lat) if lat else 0):.0f} ms")
        self.stats.setText(
            f"events {s['memory']['events']} (uncertain suppressed {s['uncertain_events']}) · "
            f"commentary {s['memory']['commentary']} (A {s['memory']['a_lines']} · B {s['memory']['b_lines']}) · "
            f"queue {s['audio']['queue_depth']} · spoken {s['audio']['spoken_count']}")

        # state-aware transport buttons
        running = state == "RUNNING"
        paused = state == "PAUSED"
        self.btn_start.setEnabled(not running)
        self.btn_pause.setEnabled(running)
        self.btn_resume.setEnabled(paused)
        self.btn_stop.setEnabled(running or paused)
