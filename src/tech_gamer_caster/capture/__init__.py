"""Gameplay input sources. One active source at a time (blueprint §4)."""
from .base import FrameSource, CaptureError
from .obs_source import OBSFrameSource, decode_image_bytes
from .png import frame_to_png
from .replay import ReplaySource
from .screen import ScreenSource, SyntheticSource, list_monitors, list_windows
from .worker import CaptureWorker, downsample

__all__ = ["FrameSource", "CaptureError", "ReplaySource", "ScreenSource",
           "SyntheticSource", "OBSFrameSource", "decode_image_bytes",
           "CaptureWorker", "downsample", "frame_to_png",
           "list_monitors", "list_windows"]
