"""Audio: replaceable TTS providers + strictly-sequential speech queue."""
from .queue import AudioMixer
from .tts import (ElevenLabsProvider, NullTTS, PiperTTSProvider, TTSProvider,
                  WindowsSAPITTS, build_tts_provider, play_audio_file,
                  playback_available, tts_diagnostics)

__all__ = ["AudioMixer", "TTSProvider", "NullTTS", "WindowsSAPITTS",
           "ElevenLabsProvider", "PiperTTSProvider",
           "build_tts_provider", "play_audio_file", "playback_available", "tts_diagnostics"]
