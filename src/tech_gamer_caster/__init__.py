"""TECH GAMER AI CASTER — dual-AI Hinglish esports commentary assistant.

Core is stdlib-only so the commentary brain, match memory, event
validation and audio queue are unit-testable on any machine. Heavy or
platform-specific pieces (OpenCV capture, OCR, PySide6 desktop UI,
edge-tts playback, OBS websockets) are optional extras behind small
provider interfaces, so a provider swap never rewrites the app.
"""

__version__ = "0.1.0"
__all__ = ["__version__"]
