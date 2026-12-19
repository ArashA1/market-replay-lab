"""Application-owned one-time release boundary for sealed research holdouts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from ai_trading_lab.domain.research_validation import HoldoutReleaseCommitment
from ai_trading_lab.domain.temporal import UtcTimestamp

_SHA256_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


@dataclass(frozen=True, slots=True)
class HoldoutReleaseClaim:
    """One atomic claim that a stable raw holdout identity has been consumed."""

    holdout_identity: str
    experiment_fingerprint: str
    released_at: UtcTimestamp

    def __post_init__(self) -> None:
        for value, field in (
            (self.holdout_identity, "holdout_identity"),
            (self.experiment_fingerprint, "experiment_fingerprint"),
        ):
            if not isinstance(value, str):
                raise TypeError(f"{field} must be a string")
            if _SHA256_DIGEST.fullmatch(value) is None:
                raise ValueError(f"{field} must be a lowercase SHA-256 digest")
        if not isinstance(self.released_at, UtcTimestamp):
            raise TypeError("released_at must be a UtcTimestamp")


class HoldoutReleaseLedger(Protocol):
    """Authoritative immutable-commitment and one-time-release boundary."""

    def register_canonical_commitment(self, commitment: HoldoutReleaseCommitment) -> bool:
        """Register once, accept an identical retry, and reject a conflicting overwrite."""
        ...

    def claim_matching_release(
        self,
        commitment: HoldoutReleaseCommitment,
        claim: HoldoutReleaseClaim,
    ) -> bool:
        """Atomically compare the commitment and transition sealed to released once."""
        ...
