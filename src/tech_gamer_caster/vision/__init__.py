"""Vision engine: frame sampling, ROI diffing, optional OCR, event detection."""
from .detector import EventDetector, Frame, roi_mean, roi_bytes  # noqa: F401
from .ocr import NullOCR, OCRProvider, TesseractOCR  # noqa: F401
