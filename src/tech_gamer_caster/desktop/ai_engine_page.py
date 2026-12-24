"""AI Engine settings page: any-provider key paste + recognition (PySide6).

User pastes ANY AI key → app recognises the provider by prefix, saves the
key in the secure store (env/keyring/settings-file — never TOML/SQLite/log),
fills the right endpoint + starter models, and the engine falls back to
the template brain if the live provider ever fails. Full keys are never
displayed back; only masked forms (••••1234).
"""
from __future__ import annotations

import importlib.util

from ..app import CasterEngine
from ..brain.presets import PRESETS

if importlib.util.find_spec("PySide6") is None:  # pragma: no cover
    raise ImportError("PySide6 required: pip install -e .[desktop]")

from PySide6.QtWidgets import (QComboBox, QFormLayout, QHBoxLayout, QLabel,  # noqa: E402
                               QLineEdit, QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget)

from .widgets import _card  # noqa: E402


class AIEnginePage(QWidget):
    def __init__(self, engine: CasterEngine):
        super().__init__()
        self.engine = engine
        root = QVBoxLayout(self)
        frame, lay = _card("AI Engine — Koi Bhi AI Key Paste Karo")

        form = QFormLayout()
        self.provider = QComboBox()
        for pid, preset in PRESETS.items():
            self.provider.addItem(preset.label, pid)
        self.model = QComboBox(); self.model.setEditable(True)
        self.base_url = QLineEdit(); self.base_url.setPlaceholderText("khali = preset default endpoint")
        self.timeout = QSpinBox(); self.timeout.setRange(2, 60); self.timeout.setSuffix(" s")
        self.timeout.setValue(int(engine.config.providers.llm_timeout_sec))
        from PySide6.QtCore import Qt
        self.threshold = QSlider(Qt.Horizontal); self.threshold.setRange(50, 95)
        self.threshold.setValue(int(engine.config.vision.confidence_threshold * 100))
        self.ocr_combo = QComboBox()
        self.ocr_combo.addItems(["auto", "paddle", "tesseract", "none"])
        self.ocr_combo.setCurrentText(engine.config.vision.ocr_provider)
        form.addRow("OCR Engine (screen reading: naam/count)", self.ocr_combo)
        form.addRow("AI Provider (LLM Brain)", self.provider)
        form.addRow("Model", self.model)
        form.addRow("Base URL (custom/Ollama)", self.base_url)
        form.addRow("Request timeout", self.timeout)
        form.addRow("Event confidence threshold (%)", self.threshold)
        lay.addLayout(form)
        self.provider.currentIndexChanged.connect(self._on_provider_changed)

        lay.addWidget(QLabel("API Key — paste karo, app khud provider recognize karke secure save karega "
                             "(Groq gsk_…, OpenAI sk-…, OpenRouter sk-or-v1-…, Gemini AIza…, Anthropic sk-ant-…)"))
        self.key_edit = QLineEdit(); self.key_edit.setEchoMode(QLineEdit.Password)
        self.key_edit.setPlaceholderText("koi bhi AI key paste karo…")
        lay.addWidget(self.key_edit)
        btns = QHBoxLayout()
        for text, fn in (("🔑 Paste, Recognize & Save Key", self._paste_key),
                         ("Test Connection", self._test_connection),
                         ("Apply Provider", self._apply_provider)):
            b = QPushButton(text); b.clicked.connect(fn); btns.addWidget(b)
        lay.addLayout(btns)

        lay.addWidget(QLabel("🎙 ElevenLabs Voice Key (realistic voice ke liye, optional)"))
        self.el_edit = QLineEdit(); self.el_edit.setEchoMode(QLineEdit.Password)
        self.el_edit.setPlaceholderText("ElevenLabs API key…")
        lay.addWidget(self.el_edit)
        el_btn = QPushButton("Save ElevenLabs Key Securely")
        el_btn.clicked.connect(self._save_elevenlabs); lay.addWidget(el_btn)

        self.status_label = QLabel("status: —"); self.status_label.setWordWrap(True)
        lay.addWidget(self.status_label)
        save_btn = QPushButton("💾 Save Non-Secret Settings to config/local.toml")
        save_btn.clicked.connect(self._save_settings); lay.addWidget(save_btn)
        lay.addWidget(QLabel("Keys env/keyring/secure-file mein rehti hain — TOML, SQLite, logs aur git mein KABHI nahi. "
                             "Groq/OpenAI/etc fail ho toh template brain fallback karta hai."))
        root.addWidget(frame)
        self._sync_from_engine()
        self.refresh_status()

    # ---------------------------------------------------------------------
    def _sync_from_engine(self):
        p = self.engine.config.providers
        idx = self.provider.findData(p.llm_provider)
        if idx >= 0:
            self.provider.setCurrentIndex(idx)
        self._on_provider_changed()
        if p.llm_model:
            self.model.setCurrentText(p.llm_model)
        self.base_url.setText(p.llm_base_url or "")

    def _on_provider_changed(self):
        pid = self.provider.currentData() or "template"
        preset = PRESETS.get(pid)
        current = self.model.currentText()
        self.model.clear()
        if preset and preset.suggested_models:
            self.model.addItems(list(preset.suggested_models))
        if current:
            self.model.setCurrentText(current)
        elif preset and preset.default_model:
            self.model.setCurrentText(preset.default_model)
        self.base_url.setPlaceholderText((preset.base_url or "custom endpoint URL") + "  (khali = yehi use hoga)")

    def refresh_status(self):
        st = self.engine.ai_status()
        key = st.get("key") or {}
        el = st.get("elevenlabs_key") or {}
        self.status_label.setText(
            f"brain: {st['active_provider']} · provider: {st['label']} · model: {st['model'] or '-'}\n"
            f"key: {key.get('masked', '(not set)')} ({key.get('source', 'none')}) · "
            f"ElevenLabs key: {el.get('masked', '(not set)')}")

    def _paste_key(self):
        key = self.key_edit.text().strip()
        if not key:
            self.status_label.setText("pehle key paste karo")
            return
        self.key_edit.clear()
        result = self.engine.paste_and_recognize_key(key, None)
        rec = result.get("key_recognition") or {}
        self._sync_from_engine()
        self.status_label.setText(
            f"✔ Key saved securely ({rec.get('masked', '')})\n"
            f"Recognized: {rec.get('provider_id')} — {rec.get('note', '')}\n"
            f"Active brain: {result.get('llm_provider')}")
        self.refresh_status()

    def _apply_provider(self):
        self.engine.set_ocr_provider(self.ocr_combo.currentText())
        pid = self.provider.currentData() or "template"
        p = self.engine.config.providers
        p.llm_timeout_sec = float(self.timeout.value())
        self.engine.config.vision.confidence_threshold = self.threshold.value() / 100
        self.engine.validator.v = self.engine.config.vision
        result = self.engine.set_ai_provider(pid, model=self.model.currentText().strip() or None,
                                             base_url=self.base_url.text().strip())
        err = result.get("ai_error")
        self.status_label.setText(f"provider applied: {pid}" if not err else f"error: {err}")
        self.refresh_status()

    def _test_connection(self):
        self._apply_provider()
        result = self.engine.test_ai_connection()
        self.status_label.setText(("✔ " if result.get("ok") else "✘ ") + str(result.get("detail", "")))

    def _save_elevenlabs(self):
        key = self.el_edit.text().strip()
        if not key:
            self.status_label.setText("pehle ElevenLabs key paste karo")
            return
        self.el_edit.clear()
        self.engine.save_elevenlabs_key(key)
        self.refresh_status()

    def _save_settings(self):
        self._apply_provider()
        path = self.engine.config.save_local()
        self.status_label.setText(f"settings saved → {path} (keys is file mein NAHI hain)")
