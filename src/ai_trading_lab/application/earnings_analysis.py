"""Deterministic application services for Milestone 5 earnings candidates."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from ai_trading_lab.application.ports.llm_router import (
    LLMRouterRequest,
    LLMRouterResponse,
    claim_payload_validation_reasons,
    evidence_artifacts_have_accepted_quality,
)
from ai_trading_lab.domain.data import KnowledgeCutoffs, QualityStatus
from ai_trading_lab.domain.earnings import (
    ActionabilityAssessment,
    ActionabilityInputs,
    ActionabilityPolicy,
    NormalizedEarningsFact,
    assess_actionability,
    select_earnings_fact_at,
)
from ai_trading_lab.domain.identifiers import EarningsFactLineageId
from ai_trading_lab.domain.recommendations import (
    AbstentionReason,
    Recommendation,
    RecommendationAction,
)
from ai_trading_lab.domain.temporal import UtcTimestamp


class NormalizationStatus(StrEnum):
    """An attributable normalized fact is accepted only when all deterministic gates hold."""

    ACCEPTED = "accepted"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class NormalizationResult:
    """Retain accepted facts and each exact rejection reason without inventing a replacement value."""

    status: NormalizationStatus
    facts: tuple[NormalizedEarningsFact, ...]
    reason_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.status, NormalizationStatus):
            raise TypeError("status must be a NormalizationStatus")
        if not isinstance(self.facts, tuple) or not all(
            isinstance(fact, NormalizedEarningsFact) for fact in self.facts
        ):
            raise TypeError("facts must contain only NormalizedEarningsFact values")
        if not isinstance(self.reason_codes, tuple) or not all(
            isinstance(code, str) and code.strip() for code in self.reason_codes
        ):
            raise TypeError("reason_codes must contain only non-empty strings")
        if self.status is NormalizationStatus.ACCEPTED and self.reason_codes:
            raise ValueError("accepted normalization must not retain rejection codes")
        if self.status is NormalizationStatus.REJECTED and not self.reason_codes:
            raise ValueError("rejected normalization must retain a reason code")


@dataclass(frozen=True, slots=True)
class DeterministicEarningsNormalizer:
    """Accept only complete, visible, quality-accepted and exact-mapped facts."""

    def normalize(
        self, facts: tuple[NormalizedEarningsFact, ...], cutoffs: KnowledgeCutoffs
    ) -> NormalizationResult:
        if not isinstance(facts, tuple) or not facts:
            raise ValueError("facts must be a non-empty tuple")
        if not all(isinstance(fact, NormalizedEarningsFact) for fact in facts):
            raise TypeError("facts must contain only NormalizedEarningsFact values")
        if not isinstance(cutoffs, KnowledgeCutoffs):
            raise TypeError("cutoffs must be a KnowledgeCutoffs")
        reasons: list[str] = []
        visible_by_lineage: dict[EarningsFactLineageId, list[NormalizedEarningsFact]] = {}
        for fact in facts:
            try:
                artifact_quality_is_accepted = all(
                    span.document.artifact.quality.status is QualityStatus.ACCEPTED
                    for span in (*fact.evidence, *fact.mapping.evidence)
                )
            except (AttributeError, TypeError):
                reasons.append(f"{fact.fact_id.value}:invalid_fact_contract")
                continue
            if not artifact_quality_is_accepted:
                reasons.append(f"{fact.fact_id.value}:evidence_artifact_quality_not_accepted")
                continue
            try:
                replace(fact)
            except (TypeError, ValueError):
                reasons.append(f"{fact.fact_id.value}:invalid_fact_contract")
                continue
            if not fact.is_knowledge_eligible(cutoffs):
                reasons.append(f"{fact.fact_id.value}:after_cutoff")
                continue
            visible_by_lineage.setdefault(fact.lineage_id, []).append(fact)

        selected_facts: list[NormalizedEarningsFact] = []
        for lineage_id in sorted(visible_by_lineage, key=lambda value: value.value):
            selection = select_earnings_fact_at(tuple(visible_by_lineage[lineage_id]), cutoffs)
            if selection.unresolved_conflict is not None:
                reasons.append(f"{lineage_id.value}:revision_conflict")
                continue
            if selection.retracted:
                reasons.append(f"{lineage_id.value}:retracted")
                continue
            if selection.fact is not None and not selection.mapping_is_eligible:
                reasons.append(f"{lineage_id.value}:mapping_after_cutoff_or_not_effective")
            if selection.fact is None:
                reasons.append(f"{lineage_id.value}:no_visible_terminal_fact")
                continue
            selected_facts.append(selection.fact)

        for fact in selected_facts:
            if fact.mapping.status.value != "exact":
                reasons.append(f"{fact.fact_id.value}:mapping_{fact.mapping.status.value}")
            elif not fact.mapping.is_knowledge_eligible_at(cutoffs, fact.effective_at):
                reasons.append(f"{fact.fact_id.value}:mapping_after_cutoff_or_not_effective")
            if fact.quality.status is not QualityStatus.ACCEPTED:
                reasons.append(f"{fact.fact_id.value}:quality_{fact.quality.status.value}")
            if fact.value is None:
                reasons.append(f"{fact.fact_id.value}:missing_value")
        if reasons:
            return NormalizationResult(
                NormalizationStatus.REJECTED, facts, tuple(sorted(set(reasons)))
            )
        return NormalizationResult(NormalizationStatus.ACCEPTED, tuple(selected_facts))


class LLMValidationStatus(StrEnum):
    """Only the deterministic validator, never the router, decides candidate admissibility."""

    ACCEPTED = "accepted"
    REJECTED = "rejected"
    ABSTAINED = "abstained"


@dataclass(frozen=True, slots=True)
class LLMValidationResult:
    """An untrusted-router validation result; accepted claims still require later normalization."""

    status: LLMValidationStatus
    response: LLMRouterResponse
    reason_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.status, LLMValidationStatus):
            raise TypeError("status must be an LLMValidationStatus")
        if not isinstance(self.response, LLMRouterResponse):
            raise TypeError("response must be an LLMRouterResponse")
        if not isinstance(self.reason_codes, tuple) or not all(
            isinstance(code, str) and code.strip() for code in self.reason_codes
        ):
            raise TypeError("reason_codes must contain only non-empty strings")
        if self.status is LLMValidationStatus.ACCEPTED and self.reason_codes:
            raise ValueError("accepted router output must not carry rejection codes")
        if self.status is not LLMValidationStatus.ACCEPTED and not self.reason_codes:
            raise ValueError("rejected or abstained router output needs reason codes")


@dataclass(frozen=True, slots=True)
class DeterministicLLMCandidateValidator:
    """Validate identity, timing, task/schema, and exact requested spans without calling a router."""

    def validate(
        self, request: LLMRouterRequest, response: LLMRouterResponse
    ) -> LLMValidationResult:
        if not isinstance(request, LLMRouterRequest):
            raise TypeError("request must be an LLMRouterRequest")
        if not isinstance(response, LLMRouterResponse):
            raise TypeError("response must be an LLMRouterResponse")
        reasons: list[str] = []
        try:
            replace(request)
        except (AttributeError, TypeError, ValueError):
            reasons.append("request_contract_invalid")
        try:
            replace(response)
        except (AttributeError, TypeError, ValueError):
            reasons.append("response_contract_invalid")
        if not evidence_artifacts_have_accepted_quality(getattr(request, "evidence", None)):
            reasons.append("request_evidence_artifact_quality_not_accepted")
        if reasons:
            return LLMValidationResult(
                LLMValidationStatus.REJECTED, response, tuple(sorted(set(reasons)))
            )
        if response.request_id != request.request_id:
            reasons.append("request_identity_mismatch")
        if response.task is not request.task:
            reasons.append("task_mismatch")
        if response.schema_version != request.schema_version:
            reasons.append("schema_version_mismatch")
        if response.received_at < request.requested_at:
            reasons.append("response_before_request")
        if not all(span.is_raw_available_at(request.requested_at) for span in request.evidence):
            reasons.append("request_before_raw_evidence_availability")
        requested_spans = set(request.evidence)
        for claim in response.claims:
            try:
                replace(claim)
            except (AttributeError, TypeError, ValueError):
                reasons.append("claim_contract_invalid")
                continue
            reasons.extend(
                claim_payload_validation_reasons(
                    claim.field_path, claim.candidate_value, claim.evidence
                )
            )
            if not evidence_artifacts_have_accepted_quality(claim.evidence):
                reasons.append("claim_evidence_artifact_quality_not_accepted")
            if not set(claim.evidence) <= requested_spans:
                reasons.append("claim_references_unrequested_evidence")
        if reasons:
            return LLMValidationResult(
                LLMValidationStatus.REJECTED, response, tuple(sorted(set(reasons)))
            )
        if not response.claims:
            return LLMValidationResult(
                LLMValidationStatus.ABSTAINED, response, ("router_returned_no_candidates",)
            )
        return LLMValidationResult(LLMValidationStatus.ACCEPTED, response)


@dataclass(frozen=True, slots=True)
class EarningsRecommendationService:
    """Turn deterministic reaction/actionability gates into a retained research recommendation state."""

    policy: ActionabilityPolicy

    def evaluate(
        self,
        recommendation: Recommendation,
        actionability_inputs: ActionabilityInputs,
        as_of: UtcTimestamp,
    ) -> Recommendation:
        if not isinstance(recommendation, Recommendation):
            raise TypeError("recommendation must be a Recommendation")
        if not isinstance(actionability_inputs, ActionabilityInputs):
            raise TypeError("actionability_inputs must be an ActionabilityInputs")
        if not isinstance(as_of, UtcTimestamp):
            raise TypeError("as_of must be a UtcTimestamp")
        missing_score_dimensions = recommendation.missing_required_score_dimensions()
        if missing_score_dimensions:
            missing_dimension_code = "required_score_dimensions_missing:" + ",".join(
                dimension.value for dimension in missing_score_dimensions
            )
            return replace(
                recommendation,
                action=RecommendationAction.WAIT,
                abstention_reason=AbstentionReason.MISSING_CRITICAL_DATA,
                missing_information=tuple(
                    dict.fromkeys((*recommendation.missing_information, missing_dimension_code))
                ),
            )
        recommendation_evidence = (
            *recommendation.supporting_evidence,
            *recommendation.counter_evidence,
            *(span for score in recommendation.scorecard.scores for span in score.evidence_spans),
        )
        if any(
            span.document.artifact.quality.status is not QualityStatus.ACCEPTED
            for span in recommendation_evidence
        ):
            raise ValueError(
                "recommendation service requires cited evidence artifacts with accepted quality"
            )
        actionability_evidence = (
            *actionability_inputs.evidence,
            *actionability_inputs.reaction.evidence,
        )
        if any(
            span.document.artifact.quality.status is not QualityStatus.ACCEPTED
            for span in actionability_evidence
        ):
            return replace(
                recommendation,
                action=RecommendationAction.WAIT,
                abstention_reason=AbstentionReason.LOW_DATA_QUALITY,
                quality_warnings=(
                    *recommendation.quality_warnings,
                    "actionability_evidence_artifact_quality_not_accepted",
                ),
            )
        if actionability_inputs.evidence_context != recommendation.evidence_context:
            return replace(
                recommendation,
                action=RecommendationAction.WAIT,
                abstention_reason=AbstentionReason.INSUFFICIENT_EVIDENCE,
                quality_warnings=(
                    *recommendation.quality_warnings,
                    "actionability_evidence_context_mismatch",
                ),
            )
        cited_evidence = (
            recommendation.supporting_evidence
            + recommendation.counter_evidence
            + tuple(
                span for score in recommendation.scorecard.scores for span in score.evidence_spans
            )
        )
        if not set(actionability_inputs.evidence) <= set(cited_evidence):
            return replace(
                recommendation,
                action=RecommendationAction.WAIT,
                abstention_reason=AbstentionReason.INSUFFICIENT_EVIDENCE,
                quality_warnings=(
                    *recommendation.quality_warnings,
                    "actionability_evidence_not_cited_by_recommendation",
                ),
            )
        if not recommendation.evidence_context.covers_spans(actionability_inputs.reaction.evidence):
            return replace(
                recommendation,
                action=RecommendationAction.WAIT,
                abstention_reason=AbstentionReason.INSUFFICIENT_EVIDENCE,
                quality_warnings=(
                    *recommendation.quality_warnings,
                    "reaction_evidence_not_bound_to_recommendation_context",
                ),
            )
        if not set(actionability_inputs.reaction.evidence) <= set(cited_evidence):
            return replace(
                recommendation,
                action=RecommendationAction.WAIT,
                abstention_reason=AbstentionReason.INSUFFICIENT_EVIDENCE,
                quality_warnings=(
                    *recommendation.quality_warnings,
                    "reaction_evidence_not_cited_by_recommendation",
                ),
            )
        if not recommendation.is_valid_at(as_of):
            return replace(
                recommendation,
                action=RecommendationAction.NO_TRADE,
                abstention_reason=AbstentionReason.EXPIRED,
            )
        assessment: ActionabilityAssessment = assess_actionability(
            actionability_inputs, self.policy
        )
        if assessment.action in {RecommendationAction.WAIT, RecommendationAction.NO_TRADE}:
            assert assessment.abstention_reason is not None
            return replace(
                recommendation,
                action=assessment.action,
                abstention_reason=assessment.abstention_reason,
                quality_warnings=recommendation.quality_warnings + assessment.reason_codes,
            )
        if assessment.action is not recommendation.action:
            return replace(
                recommendation,
                action=RecommendationAction.WAIT,
                abstention_reason=AbstentionReason.INCOMPATIBLE_HORIZON,
                quality_warnings=(
                    *recommendation.quality_warnings,
                    "actionability_direction_mismatch",
                ),
            )
        return recommendation
