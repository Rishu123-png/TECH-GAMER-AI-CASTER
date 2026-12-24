"""Gameplay input sources. One active source at a time (blueprint §4)."""
from .base import FrameSource, CaptureError
from .replay import ReplaySource
from .screen import ScreenSource, SyntheticSource

__all__ = ["FrameSource", "CaptureError", "ReplaySource", "ScreenSource", "SyntheticSource"]
