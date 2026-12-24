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
        """Live source health for dashboards.

        Contract: every key beyond ``name``/``connected`` is optional, but
        when a source knows a fact (OBS: scene/source/resolution/
        last-frame/acquire-ms/reconnects; replay: path) it must report it
        honestly — dashboards must never label one input mode as another.
        """
        return {"name": self.name, "connected": True}
