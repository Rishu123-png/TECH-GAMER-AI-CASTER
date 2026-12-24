from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator

from ..vision.detector import Frame


class CaptureError(RuntimeError):
    pass


class FrameSource(ABC):
    """A gameplay feed. Implementations: replay file, screen/window, synthetic."""

    name: str = "source"

    @abstractmethod
    def frames(self) -> Iterator[Frame]:
        """Yield frames until exhausted/stopped. Raise CaptureError on failure."""
        raise NotImplementedError

    def stop(self) -> None:
        pass

    def status(self) -> dict:
        return {"name": self.name, "connected": True}
