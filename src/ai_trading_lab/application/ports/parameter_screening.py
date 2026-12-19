"""Application-owned outward port for optional local parameter screening."""

from __future__ import annotations

from typing import Protocol


class ParameterScreeningPort(Protocol):
    """Transport one canonical case to a replaceable outward screening adapter."""

    def execute(self, case_bytes: bytes) -> bytes:
        """Return exact canonical evidence bytes; no live domain object crosses this port."""
        ...
