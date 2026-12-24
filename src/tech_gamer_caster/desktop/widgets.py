"""Shared desktop widgets (imported only when PySide6 is present)."""
from __future__ import annotations

from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout


def _card(title: str):
    """Standard dark panel: returns (frame, layout) with a titled header."""
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    label = QLabel(title.upper())
    label.setStyleSheet("color:#8fa3c8; font-weight:bold; font-size:12px; letter-spacing:1px;")
    layout.addWidget(label)
    return frame, layout
