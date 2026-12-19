"""Application-owned deterministic ranking use case for later research consumers."""

from __future__ import annotations

from dataclasses import dataclass

from ai_trading_lab.domain.ranking import (
    CandidateRankingPolicy,
    RankedCandidateSet,
    ResearchCandidate,
    rank_candidates,
)
from ai_trading_lab.domain.temporal import UtcTimestamp


@dataclass(frozen=True, slots=True)
class RankResearchCandidates:
    """Produce a policy-versioned, explainable input set without dashboard, alert, or execution work."""

    policy: CandidateRankingPolicy

    def __post_init__(self) -> None:
        if not isinstance(self.policy, CandidateRankingPolicy):
            raise TypeError("policy must be a CandidateRankingPolicy")

    def execute(
        self, candidates: tuple[ResearchCandidate, ...], as_of: UtcTimestamp
    ) -> RankedCandidateSet:
        """Rank eligible research candidates and retain every exclusion decision."""
        return rank_candidates(candidates, self.policy, as_of)
