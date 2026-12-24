"""Gameplay input sources. One active source at a time (blueprint §4)."""
from .base import FrameSource, CaptureError
from .png import frame_to_png
from .replay import ReplaySource
from .screen import ScreenSource, SyntheticSource, list_monitors, list_windows
from .worker import CaptureWorker, downsample

__all__ = ["FrameSource", "CaptureError", "ReplaySource", "ScreenSource",
           "SyntheticSource", "CaptureWorker", "downsample", "frame_to_png",
           "list_monitors", "list_windows"]
