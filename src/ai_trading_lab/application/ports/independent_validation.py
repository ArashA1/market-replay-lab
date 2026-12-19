"""Replaceable outward engine port for independent research validation."""

from __future__ import annotations

from typing import Protocol

from ai_trading_lab.domain.independent_validation import (
    IndependentEngineEvidence,
    IndependentValidationCase,
)


class IndependentValidationEngine(Protocol):
    """Execute one bounded validation case without promotion or trading authority."""

    def execute(self, validation_case: IndependentValidationCase) -> IndependentEngineEvidence:
        """Return deterministic evidence for one independent execution."""
        ...
