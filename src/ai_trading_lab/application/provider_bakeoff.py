"""Pure application orchestration for the Milestone 6 contract foundation."""

from __future__ import annotations

from dataclasses import dataclass

from ai_trading_lab.domain.provider_bakeoff import (
    CompositeProviderStackOutcome,
    ProviderBakeoff,
    ProviderCandidate,
    ProviderCapability,
    ProviderEvaluation,
    ProviderEvaluationOutcome,
    ProviderReplayEvidence,
    ProviderReplayQuery,
    ProviderReplayResult,
    replay_provider_evidence,
)


@dataclass(frozen=True, slots=True)
class ProviderEligibility:
    """One candidate's explicit local-contract and empirical eligibility outcome."""

    provider_evaluation: ProviderEvaluation
    query: ProviderReplayQuery

    def __post_init__(self) -> None:
        if not isinstance(self.provider_evaluation, ProviderEvaluation):
            raise TypeError("provider_evaluation must be a ProviderEvaluation")
        if not isinstance(self.query, ProviderReplayQuery):
            raise TypeError("query must be a ProviderReplayQuery")

    @property
    def provider(self) -> ProviderCandidate:
        """Expose the comparison label from the evaluation that determines this outcome."""
        return self.provider_evaluation.provider

    @property
    def outcome(self) -> ProviderEvaluationOutcome:
        """Return the domain outcome without creating a provider operation."""
        return ProviderEvaluationOutcome(self.provider_evaluation, self.query)

    @property
    def applicable_capabilities(self) -> tuple[ProviderCapability, ...]:
        """Expose only the roles declared applicable for this comparison label."""
        return self.outcome.applicable_capabilities

    @property
    def contract_valid(self) -> bool:
        return self.outcome.contract_valid

    @property
    def empirical_evidence_complete(self) -> bool:
        """Expose sourced-evidence metadata completeness without asserting a provider test."""
        return self.outcome.empirical_evidence_complete

    @property
    def production_usable(self) -> bool:
        """REQ-PROVIDER-006 authorization is deferred, so this report always fails closed."""
        return self.outcome.production_usable


@dataclass(frozen=True, slots=True)
class LocalProviderBakeoffReport:
    """A non-trading report containing evidence outcomes and complete replay exclusions."""

    bakeoff: ProviderBakeoff
    records: tuple[ProviderReplayEvidence, ...]
    replay: ProviderReplayResult

    def __post_init__(self) -> None:
        if not isinstance(self.bakeoff, ProviderBakeoff):
            raise TypeError("bakeoff must be a ProviderBakeoff")
        if not isinstance(self.records, tuple) or not all(
            isinstance(record, ProviderReplayEvidence) for record in self.records
        ):
            raise TypeError("records must contain only ProviderReplayEvidence values")
        if not isinstance(self.replay, ProviderReplayResult):
            raise TypeError("replay must be a ProviderReplayResult")
        if self.replay.bakeoff is not self.bakeoff:
            raise ValueError("replay must retain the report canonical bakeoff")
        if self.replay.records is not self.records:
            raise ValueError("replay must retain the report declared replay records")

    @property
    def eligibility(self) -> tuple[ProviderEligibility, ...]:
        """Derive every candidate outcome from canonical evidence and the replay query."""
        return tuple(
            ProviderEligibility(evaluation, self.replay.query)
            for evaluation in self.bakeoff.evaluations
        )

    @property
    def composite(self) -> CompositeProviderStackOutcome:
        """Expose the four-label stack outcome without inferring production suitability."""
        return self.bakeoff.composite_outcome_at(self.replay.query)


def run_local_provider_bakeoff(
    bakeoff: ProviderBakeoff,
    records: tuple[ProviderReplayEvidence, ...],
    query: ProviderReplayQuery,
) -> LocalProviderBakeoffReport:
    """Evaluate local-only metadata and replay it with no provider activation or external I/O."""
    if not isinstance(bakeoff, ProviderBakeoff):
        raise TypeError("bakeoff must be a ProviderBakeoff")
    if not isinstance(records, tuple) or not all(
        isinstance(record, ProviderReplayEvidence) for record in records
    ):
        raise TypeError("records must contain only ProviderReplayEvidence values")
    if not isinstance(query, ProviderReplayQuery):
        raise TypeError("query must be a ProviderReplayQuery")
    return LocalProviderBakeoffReport(
        bakeoff,
        records,
        replay_provider_evidence(bakeoff, records, query),
    )
