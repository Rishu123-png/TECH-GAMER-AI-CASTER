"""Vision engine: frame sampling, ROI diffing, optional OCR, event detection."""
from .detector import EventDetector, Frame, roi_mean, roi_bytes  # noqa: F401
from .ocr import NullOCR, OCRProvider, TesseractOCR  # noqa: F401
from .roi import CalibrationProfile, roi_map_ascii, validate_roi, validate_rois  # noqa: F401
from .calibration import analyze_frames, evaluate_frames, suggest_threshold  # noqa: F401
