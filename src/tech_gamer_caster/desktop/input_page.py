"""Input Manager page with HUD ROI calibration (PySide6).

The ROI sliders here are the tuning surface for the vision engine:
each ROI is (x0, y0, x1, y1) frame fractions for killfeed / player
count / zone. "Analyze synthetic frames" runs the real calibration
analysis on rehearsal frames; for a real match use the CLI:
    python -m tech_gamer_caster calibrate --file match.mp4 --out config/local.toml
"""
from __future__ import annotations

import importlib.util
import os

from ..app import CasterEngine

if importlib.util.find_spec("PySide6") is None:  # pragma: no cover
    raise ImportError("PySide6 required: pip install -e .[desktop]")

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtGui import QImage, QPixmap  # noqa: E402
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFormLayout,  # noqa: E402
                               QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from .widgets import _card


def _roi_row(parent_layout, label_text: str, values) -> dict[str, QDoubleSpinBox]:
    row = QHBoxLayout()
    row.addWidget(QLabel(label_text))
    spins: dict[str, QDoubleSpinBox] = {}
    for axis, val in zip(("x0", "y0", "x1", "y1"), values):
        spin = QDoubleSpinBox()
        spin.setRange(0.0, 1.0); spin.setDecimals(2); spin.setSingleStep(0.01)
        spin.setValue(float(val)); spin.setMaximumWidth(78)
        row.addWidget(QLabel(axis)); row.addWidget(spin)
        spins[axis] = spin
    row.addStretch(1)
    parent_layout.addLayout(row)
    return spins


class InputPage(QWidget):
    def __init__(self, engine: CasterEngine):
        super().__init__()
        self.engine = engine
        root = QVBoxLayout(self)

        frame, lay = _card("Gameplay Input — Direct Capture / OBS / Replay")
        form = QFormLayout()
        self.mode = QComboBox(); self.mode.addItems(["obs", "screen", "replay", "synthetic"])
        self.mode.setCurrentText(engine.config.input_mode)
        self.replay_path = QLineEdit(engine.config.replay_path)
        self.interval = QSpinBox(); self.interval.setRange(1, 20); self.interval.setSuffix(" ×0.1s")
        self.interval.setValue(max(1, int(engine.config.sample_interval_sec * 10)))
        form.addRow("Input mode", self.mode)
        form.addRow("Replay file (recorded match)", self.replay_path)
        form.addRow("Frame sampling interval", self.interval)
        self.monitor_spin = QSpinBox(); self.monitor_spin.setRange(0, 9); self.monitor_spin.setValue(1)
        form.addRow("Monitor (screen mode)", self.monitor_spin)
        self.window_edit = QLineEdit()
        self.window_edit.setPlaceholderText("game window title contains… (khali = poori screen/monitor)")
        form.addRow("Game window title (screen mode)", self.window_edit)
        # OBS-first input: exact scene + source (editable combos filled from real OBS)
        self.obs_scene = QComboBox(); self.obs_scene.setEditable(True)
        self.obs_scene.setCurrentText(engine.config.providers.obs_scene)
        form.addRow("OBS scene (obs mode)", self.obs_scene)
        self.obs_source = QComboBox(); self.obs_source.setEditable(True)
        self.obs_source.setCurrentText(engine.config.providers.obs_source)
        form.addRow("OBS source — exact name (obs mode)", self.obs_source)
        self.obs_format = QComboBox(); self.obs_format.addItems(["png", "jpg"])
        form.addRow("OBS screenshot format", self.obs_format)
        # S3: resolution-keyed HUD profiles (auto-selected per frame size).
        # Minimap/spectator ROIs show as unavailable until calibrated from
        # real spectator footage — coords are never invented.
        self.hud_profile_label = QLabel("HUD profile: auto (by frame resolution)")
        try:
            profs = engine.detector.profile_store.describe()
            names = ", ".join(p.get("name", "?") for p in profs)
        except Exception:
            names = "default"
        form.addRow("HUD profiles", QLabel(names))
        form.addRow("Active profile", self.hud_profile_label)
        lay.addLayout(form)
        obs_btns = QHBoxLayout()
        self.btn_obs_list = QPushButton("List OBS scenes / sources")
        self.btn_obs_list.clicked.connect(self._list_obs)
        obs_btns.addWidget(self.btn_obs_list)
        self.obs_live_label = QLabel("OBS live stats: —")
        obs_btns.addWidget(self.obs_live_label)
        lay.addLayout(obs_btns)
        self.preview = QLabel("Preview: no source connected.\nRehearsal path: Replay mode with a recorded match video (.vision extra), "
                              "ya CLI: python -m tech_gamer_caster replay --file match.mp4")
        self.preview.setMinimumHeight(90)
        self.preview.setWordWrap(True)
        lay.addWidget(self.preview)
        self.preview_img = QLabel("capture preview — Start Capture dabao")
        self.preview_img.setAlignment(Qt.AlignCenter)
        self.preview_img.setMinimumHeight(200)
        self.preview_img.setStyleSheet("background:#05070d;border:1px solid #1e2b47;border-radius:10px;")
        lay.addWidget(self.preview_img)
        self.cap_stats = QLabel("worker: idle")
        lay.addWidget(self.cap_stats)
        self.status_label = QLabel("status: idle"); self.status_label.setWordWrap(True)
        lay.addWidget(self.status_label)
        btn_row = QHBoxLayout()
        for text, fn in (("Connect / Verify Source", self._connect),
                         ("▶ Start Capture (live preview)", self._start_capture),
                         ("⏹ Stop Capture", self._stop_capture),
                         ("Run Synthetic Rehearsal Frames", self._synthetic)):
            b = QPushButton(text); b.clicked.connect(fn); btn_row.addWidget(b)
        lay.addLayout(btn_row)
        # preview polling: worker thread frame -> pixmap (UI thread only)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll_preview)
        self._timer.start(250)
        root.addWidget(frame, 1)

        # ---- HUD ROI calibration ------------------------------------------
        cal_frame, cal = _card("HUD ROI Calibration — killfeed / player count / zone (frame fractions)")
        rois = engine.config.vision.rois
        self.roi_spins: dict[str, dict[str, QDoubleSpinBox]] = {}
        for name, label in (("killfeed", "Kill-feed (top-right popup)"),
                            ("player_count", "Player count (HUD)"),
                            ("zone", "Zone banner")):
            self.roi_spins[name] = _roi_row(cal, label, rois[name])
        thr_row = QHBoxLayout()
        thr_row.addWidget(QLabel("Kill-feed diff threshold"))
        self.threshold_spin = QDoubleSpinBox()
        self.threshold_spin.setRange(0.005, 0.5); self.threshold_spin.setDecimals(3)
        self.threshold_spin.setSingleStep(0.01)
        self.threshold_spin.setValue(float(engine.config.vision.killfeed_diff_threshold))
        thr_row.addWidget(self.threshold_spin)
        thr_row.addWidget(QLabel("(idle noise se upar, real popup se neeche)"))
        thr_row.addStretch(1)
        cal.addLayout(thr_row)

        self.roi_status = QLabel("calibration: defaults active"); self.roi_status.setWordWrap(True)
        cal.addWidget(self.roi_status)
        cal_btns = QHBoxLayout()
        for text, fn in (("Apply ROI Calibration", self._apply_roi),
                         ("Analyze Synthetic Frames & Apply", self._analyze_synthetic),
                         ("Show ROI Map", self._show_map)):
            b = QPushButton(text); b.clicked.connect(fn); cal_btns.addWidget(b)
        cal.addLayout(cal_btns)
        self.roi_map = QPlainTextEdit(); self.roi_map.setReadOnly(True)
        self.roi_map.setMaximumHeight(190)
        cal.addWidget(self.roi_map)
        root.addWidget(cal_frame, 1)

    # -- input ---------------------------------------------------------------
    def _connect(self):
        mode = self.mode.currentText()
        path = self.replay_path.text().strip()
        self.engine.config.input_mode = mode
        self.engine.config.replay_path = path
        if mode == "replay":
            ok = bool(path) and os.path.isfile(path)
            self.engine.set_input_status({"name": f"replay: {path or '(none)'}", "connected": ok})
            self.status_label.setText(f"replay file {'found' if ok else 'NOT FOUND — recorded match ka path set karo'}")
        elif mode == "screen":
            self.engine.set_input_status({"name": "screen (Direct Capture)", "connected": False})
            self.status_label.setText("Direct Capture uses MSS/Pillow (.vision extra) on Windows. "
                                      "Window/display selection + live preview arrive with the capture worker (M2).")
        elif mode == "obs":
            self.engine.set_input_status({"name": "obs", "connected": self.engine.obs.connected})
            self._list_obs()   # connects + fills scene/source combos from real OBS
        else:
            self.engine.set_input_status({"name": "synthetic (SIMULATION)", "connected": True})
            self.status_label.setText("Synthetic rehearsal feed connected (labelled simulation).")

    def _list_obs(self):
        """Connect to OBS and fill scene/source combos with REAL names."""
        self.engine.test_obs_connection()
        listing = self.engine.obs_listing()
        if not listing.get("connected"):
            self.status_label.setText(
                f"OBS connected nahi ({listing.get('error')}) — OBS kholo, "
                "Tools → WebSocket Server Settings on karo, phir dobara Connect dabao.")
            return
        cur_scene = self.obs_scene.currentText()
        self.obs_scene.clear()
        for s in listing.get("scenes") or []:
            self.obs_scene.addItem(s.get("name", ""))
        self.obs_scene.setCurrentText(cur_scene or (listing.get("current_scene") or ""))
        cur_src = self.obs_source.currentText()
        self.obs_source.clear()
        for i in listing.get("inputs") or []:
            self.obs_source.addItem(i.get("name", ""))
        self.obs_source.setCurrentText(cur_src)
        self.status_label.setText(
            f"OBS mila: {len(listing.get('scenes') or [])} scenes, "
            f"{len(listing.get('inputs') or [])} sources. Exact source chuno, phir Start Capture.")

    def _synthetic(self):
        from ..capture.screen import SyntheticSource
        if self.engine.state != "RUNNING":
            self.engine.start()
        self.engine.set_input_status({"name": "synthetic (SIMULATION)", "connected": True})
        src = SyntheticSource(frames_total=30, killfeed_every=6, sample_interval_sec=0.0)
        for frame in src.frames():
            self.engine.process_frame(frame)
        self.preview.setText("Synthetic rehearsal complete — Dashboard commentary feed dekho. (Simulated frames/TTS; real gameplay nahi.)")

    # -- live capture worker ---------------------------------------------------
    def _start_capture(self):
        from ..capture.replay import ReplaySource
        from ..capture.screen import ScreenSource, SyntheticSource
        mode = self.mode.currentText()
        path = self.replay_path.text().strip()
        if self.engine.state != "RUNNING":
            self.engine.start()  # worker sirf RUNNING mein frames process karta hai
        if mode == "replay":
            if not path or not os.path.isfile(path):
                self.status_label.setText("replay capture ke liye pehle sahi file path set karo")
                return
            source = ReplaySource(path, sample_interval_sec=self.interval.value() / 10)
        elif mode == "screen":
            source = ScreenSource(monitor=self.monitor_spin.value(),
                                  window_title=self.window_edit.text().strip() or None,
                                  sample_interval_sec=self.interval.value() / 10)
        elif mode == "obs":
            result = self.engine.start_obs_capture(
                scene=self.obs_scene.currentText().strip(),
                source=self.obs_source.currentText().strip(),
                sample_interval_sec=self.interval.value() / 10,
                image_format=self.obs_format.currentText())
            err = result.get("obs_input_error")
            if err:
                self.status_label.setText(f"OBS capture nahi shuru hua: {err}")
            else:
                self.status_label.setText("OBS capture chal raha hai — preview + Vision Readout dekho")
            return
        else:
            source = SyntheticSource(frames_total=100000, killfeed_every=10, sample_interval_sec=0.2)
        self.engine.start_capture(source)
        self.status_label.setText(f"capture worker started ({source.name}) — Dashboard par commentary dekho")

    def _stop_capture(self):
        status = self.engine.stop_capture()
        cap = status.get("capture") or {}
        self.status_label.setText(
            f"capture stopped · seen={cap.get('frames_seen')} processed={cap.get('frames_processed')}")

    def _poll_preview(self):
        frame = self.engine.preview_frame()
        if frame is not None:
            img = QImage(frame.gray, frame.width, frame.height, frame.width,
                         QImage.Format_Grayscale8).copy()
            pix = QPixmap.fromImage(img).scaled(
                self.preview_img.width(), self.preview_img.height(),
                Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.preview_img.setPixmap(pix)
        cap = self.engine.capture_status()
        active_profile = getattr(self.engine.detector, "active_profile_name", None)
        if active_profile:
            self.hud_profile_label.setText(f"HUD profile: {active_profile} (auto-selected)")
        oi = self.engine.obs_input_status()
        live = oi.get("live") or {}
        if oi.get("running") and live.get("source"):
            self.obs_live_label.setText(
                f"OBS live: {live.get('scene') or '—'} / {live.get('source')} · "
                f"{live.get('width')}×{live.get('height')} · {live.get('fps_estimate')} fps · "
                f"last frame {live.get('last_frame_at')} · acquire {live.get('avg_acquire_ms')}ms")
        if cap.get("running") or cap.get("frames_seen"):
            self.cap_stats.setText(
                f"worker: {cap.get('state')} · {cap.get('source')} · {cap.get('fps')} fps · "
                f"seen {cap.get('frames_seen')} · processed {cap.get('frames_processed')} · "
                f"errors {cap.get('errors') or 'none'}")

    # -- ROI calibration --------------------------------------------------------
    def _collect_rois(self) -> dict:
        return {name: tuple(spins[axis].value() for axis in ("x0", "y0", "x1", "y1"))
                for name, spins in self.roi_spins.items()}

    def _apply_roi(self):
        result = self.engine.recalibrate(self._collect_rois(), self.threshold_spin.value())
        err = result.get("calibration_error")
        if err:
            self.roi_status.setText(f"calibration REJECTED: {err}")
        else:
            self.roi_status.setText(
                f"calibration applied · killfeed thr={self.threshold_spin.value():.3f} · "
                "detector reset — naye frames par asar dikhega. Real match ke liye CLI calibrate chalao.")
            self._show_map()

    def _analyze_synthetic(self):
        from ..capture.screen import SyntheticSource
        from ..vision.calibration import analyze_frames
        frames = list(SyntheticSource(frames_total=60, killfeed_every=6, sample_interval_sec=0.0).frames())
        profile = analyze_frames(frames, rois=self._collect_rois(), source="synthetic (desktop)")
        self.threshold_spin.setValue(profile.threshold)
        st = profile.stats["killfeed"]
        self._apply_roi()
        self.roi_status.setText(
            f"synthetic analysis: killfeed median={st['median_diff']:.4f} p95={st['p95_diff']:.4f} "
            f"max={st['max_diff']:.4f} → suggested thr={profile.threshold:.4f} applied. "
            "Real recording ke liye CLI `calibrate --file match.mp4` use karo.")

    def _show_map(self):
        from ..vision.roi import roi_map_ascii
        try:
            self.roi_map.setPlainText(roi_map_ascii(self._collect_rois()))
        except ValueError as exc:
            self.roi_map.setPlainText(f"invalid ROI: {exc}")
