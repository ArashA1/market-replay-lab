"""Focused application tests for the bounded Milestone 7 validation case."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest

from ai_trading_lab.application.historical_fixtures import build_synthetic_fixture_set
from ai_trading_lab.application.historical_snapshot_codec import canonical_snapshot_bytes
from ai_trading_lab.application.independent_validation import (
    IndependentValidationComparisonService,
    build_independent_validation_case,
    independent_engine_evidence_from_bytes,
    independent_validation_case_bytes,
    independent_validation_case_digest,
    independent_validation_case_from_bytes,
)
from ai_trading_lab.application.ports.research_validation import HoldoutReleaseClaim
from ai_trading_lab.application.research_validation import ResearchValidationService
from ai_trading_lab.domain.financial import CurrencyCode
from ai_trading_lab.domain.identifiers import (
    ExperimentId,
    InstrumentId,
    StrategyId,
    VersionRef,
)
from ai_trading_lab.domain.independent_validation import (
    IndependentEngineEvidence,
    IndependentValidationCase,
    ValidationStatus,
)
from ai_trading_lab.domain.research_validation import (
    CanonicalConfiguration,
    ConfigurationParameter,
    HoldoutReleaseCommitment,
    ResearchCostPolicy,
    ResearchExperimentIntake,
    WalkForwardSplitPolicy,
)
from ai_trading_lab.domain.strategies import StrategyRef
from ai_trading_lab.domain.temporal import UtcTimestamp

_FIXTURE_DIRECTORY = Path(__file__).parents[2] / "fixtures" / "milestone7"
_INSTRUMENT_IDS = tuple(
    InstrumentId(value)
    for value in ("aaa", "ccc", "ddd", "eee", "renamed", "spy-synthetic", "qqq-synthetic")
)


class _ReleaseLedger:
    def __init__(self) -> None:
        self.commitments: dict[str, HoldoutReleaseCommitment] = {}
        self.claims: dict[str, HoldoutReleaseClaim] = {}

    def register_canonical_commitment(self, commitment: HoldoutReleaseCommitment) -> bool:
        existing = self.commitments.get(commitment.holdout_identity)
        if existing is None:
            self.commitments[commitment.holdout_identity] = commitment
            return True
        return existing == commitment

    def claim_matching_release(
        self, commitment: HoldoutReleaseCommitment, claim: HoldoutReleaseClaim
    ) -> bool:
        if self.commitments.get(claim.holdout_identity) != commitment:
            return False
        if claim.holdout_identity in self.claims:
            return False
        self.claims[claim.holdout_identity] = claim
        return True


def _validation_case() -> IndependentValidationCase:
    fixture = build_synthetic_fixture_set()
    intake = ResearchExperimentIntake(
        experiment_id=ExperimentId("m6-research-validation-fixture"),
        snapshot_manifest_id=fixture.manifest.manifest_id,
        snapshot_digest=sha256(canonical_snapshot_bytes(fixture.snapshot)).hexdigest(),
        strategy=StrategyRef(StrategyId("synthetic-momentum"), VersionRef("strategy-v1")),
        instrument_ids=_INSTRUMENT_IDS,
        configuration=CanonicalConfiguration(
            VersionRef("configuration-v1"),
            (
                ConfigurationParameter("minimum_volume", 100_000),
                ConfigurationParameter("threshold", Decimal("0.05")),
            ),
        ),
        data_version=fixture.manifest.data_version,
        code_version=VersionRef("0d22bb53-research-validation"),
        cost_policy_version=VersionRef("research-cost-v1"),
        split_policy_version=VersionRef("walk-forward-v1"),
        knowledge_cutoffs=fixture.query,
        created_at=UtcTimestamp(datetime(2022, 4, 5, 1, tzinfo=UTC)),
    )
    prepared = ResearchValidationService(_ReleaseLedger()).prepare_research_validation(
        fixture.snapshot,
        intake,
        ResearchCostPolicy(
            VersionRef("research-cost-v1"),
            CurrencyCode("USD"),
            Decimal("0.0005"),
            Decimal("0.01"),
        ),
        WalkForwardSplitPolicy(
            version=VersionRef("walk-forward-v1"),
            train_sessions=25,
            validation_sessions=5,
            step_sessions=10,
            purge_sessions=5,
            embargo_sessions=5,
            holdout_sessions=10,
            label_horizon_sessions=5,
        ),
    )
    return build_independent_validation_case(prepared)


class _EvidenceEngine:
    def __init__(self, evidence: IndependentEngineEvidence) -> None:
        self.evidence = evidence
        self.call_count = 0

    def execute(self, validation_case: IndependentValidationCase) -> IndependentEngineEvidence:
        del validation_case
        self.call_count += 1
        return self.evidence


def test_case_builder_exports_only_sessions_zero_through_fifty_four() -> None:
    validation_case = _validation_case()
    payload = independent_validation_case_bytes(validation_case)

    assert len(validation_case.sessions) == 55
    assert validation_case.sessions[0].session_date.isoformat() == "2022-01-03"
    assert validation_case.sessions[-1].session_date.isoformat() == "2022-03-22"
    assert {item.instrument_id.value for item in validation_case.critical_conflicts} == {"bbb"}
    assert not {bar.instrument_id.value for bar in validation_case.bars} & {"bbb"}
    assert {membership.instrument_id.value for membership in validation_case.memberships} >= {"bbb"}
    assert (
        next(
            item
            for item in validation_case.memberships
            if item.instrument_id == InstrumentId("eee")
        ).effective_to
        is None
    )
    assert tuple(
        candidate.instrument_id.value
        for candidate in validation_case.expected_signals[-1].candidates
    ) == ("aaa", "ddd", "eee", "renamed", "spy-synthetic")
    assert b'"holdout_observations"' not in payload
    assert b'"holdout_seal"' not in payload
    assert b'"commitment"' not in payload
    assert b'"release_request"' not in payload
    assert b'"release_authority"' not in payload


def test_serialized_case_recursively_contains_no_post_projection_value_or_authority() -> None:
    payload = json.loads(independent_validation_case_bytes(_validation_case()))
    boundary = date(2022, 3, 22)
    prohibited = {
        "holdout_observations",
        "holdout_seal",
        "seal",
        "commitment",
        "commitments",
        "release_request",
        "release_requests",
        "release_authority",
        "holdout_release",
    }

    def visit(value: object) -> None:
        if isinstance(value, dict):
            assert not prohibited & {str(key).lower() for key in value}
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, str) and re.match(r"^\d{4}-\d{2}-\d{2}", value):
            assert date.fromisoformat(value[:10]) <= boundary

    visit(payload)


def test_deserialization_rejects_future_membership_and_conflicted_observations() -> None:
    original = json.loads(independent_validation_case_bytes(_validation_case()))
    future_membership = json.loads(json.dumps(original))
    next(item for item in future_membership["memberships"] if item["instrument_id"] == "eee")[
        "effective_to"
    ] = "2022-03-30"
    with pytest.raises(ValueError, match="membership dates"):
        independent_validation_case_from_bytes(
            json.dumps(future_membership, separators=(",", ":"), sort_keys=True).encode()
        )

    conflicted_observation = json.loads(json.dumps(original))
    conflicted_observation["bars"][0]["instrument_id"] = "bbb"
    with pytest.raises(ValueError, match="critically conflicted"):
        independent_validation_case_from_bytes(
            json.dumps(conflicted_observation, separators=(",", ":"), sort_keys=True).encode()
        )

    future_raw_input = json.loads(json.dumps(original))
    future_raw_input["expected_signals"][0]["candidates"][0]["window"][-1]["session_date"] = (
        "2022-03-30"
    )
    with pytest.raises(ValueError, match="signal schedules and raw inputs"):
        independent_validation_case_from_bytes(
            json.dumps(future_raw_input, separators=(",", ":"), sort_keys=True).encode()
        )

    release_metadata = json.loads(json.dumps(original))
    release_metadata["release_authority"] = "none"
    with pytest.raises(ValueError, match="prohibited case properties"):
        independent_validation_case_from_bytes(
            json.dumps(release_metadata, separators=(",", ":"), sort_keys=True).encode()
        )

    self_consistent_mutation = json.loads(json.dumps(original))
    self_consistent_mutation["bars"][-1]["volume"] += 1
    with pytest.raises(ValueError, match="approved digest-bound"):
        independent_validation_case_from_bytes(
            json.dumps(self_consistent_mutation, separators=(",", ":"), sort_keys=True).encode()
        )


def test_case_matches_golden_fixture_and_round_trips() -> None:
    validation_case = _validation_case()
    expected = (_FIXTURE_DIRECTORY / "independent-validation-case.json").read_bytes()

    assert independent_validation_case_bytes(validation_case) == expected
    assert independent_validation_case_from_bytes(expected) == validation_case
    assert independent_validation_case_digest(validation_case) == (
        "4b7b3c7c9e205340bd0bbe398d2f34e23447f721d5dc03716ad4b71b5ffa3d0d"
    )


def test_comparison_requires_matching_case_signals_and_two_run_digest() -> None:
    validation_case = _validation_case()
    evidence = independent_engine_evidence_from_bytes(
        (_FIXTURE_DIRECTORY / "independent-engine-evidence.json").read_bytes()
    )
    engine = _EvidenceEngine(evidence)

    comparison = IndependentValidationComparisonService(engine).compare(validation_case)

    assert comparison.status is ValidationStatus.MATCH
    assert comparison.first_evidence_digest == comparison.second_evidence_digest
    assert engine.call_count == 2

    mismatched = replace(evidence, signals=evidence.signals[:-1])
    mismatch = IndependentValidationComparisonService(_EvidenceEngine(mismatched)).compare(
        validation_case
    )
    assert mismatch.status is ValidationStatus.MISMATCH
    assert "signals" in mismatch.mismatches


def test_comparison_rejects_every_invalid_execution_evidence_surface() -> None:
    validation_case = _validation_case()
    evidence = independent_engine_evidence_from_bytes(
        (_FIXTURE_DIRECTORY / "independent-engine-evidence.json").read_bytes()
    )
    invalid_evidence = (
        replace(
            evidence,
            orders=(
                replace(evidence.orders[0], instrument_id=InstrumentId("bbb")),
                *evidence.orders[1:],
            ),
        ),
        replace(
            evidence,
            orders=(
                replace(evidence.orders[0], order_type="MOC", side="SELL"),
                *evidence.orders[1:],
            ),
        ),
        replace(
            evidence,
            fills=(replace(evidence.fills[0], quantity=1), *evidence.fills[1:]),
        ),
        replace(
            evidence,
            fees=(
                replace(evidence.fees[0], amount=evidence.fees[0].amount + 1),
                *evidence.fees[1:],
            ),
        ),
        replace(
            evidence,
            slippage=(
                replace(
                    evidence.slippage[0],
                    amount_per_share=evidence.slippage[0].amount_per_share + 1,
                ),
                *evidence.slippage[1:],
            ),
        ),
        replace(
            evidence,
            cash=(replace(evidence.cash[0], amount=Decimal("1")), *evidence.cash[1:]),
        ),
        replace(
            evidence,
            holdings=(
                *evidence.holdings[:-1],
                replace(
                    evidence.holdings[-1],
                    quantity=1,
                    market_value=evidence.holdings[-1].market_price,
                ),
            ),
        ),
        replace(
            evidence,
            portfolio_values=(
                evidence.portfolio_values[0],
                replace(
                    evidence.portfolio_values[1],
                    portfolio_value=evidence.portfolio_values[1].portfolio_value + 1,
                ),
                evidence.portfolio_values[2],
            ),
        ),
    )
    for invalid in invalid_evidence:
        comparison = IndependentValidationComparisonService(_EvidenceEngine(invalid)).compare(
            validation_case
        )
        assert comparison.status is ValidationStatus.MISMATCH
        assert comparison.mismatches


def test_comparison_rejects_coherent_forged_fill_and_accounting() -> None:
    validation_case = _validation_case()
    evidence = independent_engine_evidence_from_bytes(
        (_FIXTURE_DIRECTORY / "independent-engine-evidence.json").read_bytes()
    )
    delta_per_share = Decimal("0.001")
    value_delta = delta_per_share * evidence.fills[0].quantity
    forged = replace(
        evidence,
        fills=(
            replace(
                evidence.fills[0],
                price=evidence.fills[0].price + delta_per_share,
                value=evidence.fills[0].value + value_delta,
            ),
            *evidence.fills[1:],
        ),
        slippage=(
            replace(
                evidence.slippage[0],
                amount_per_share=evidence.slippage[0].amount_per_share + delta_per_share,
                fill_price=evidence.slippage[0].fill_price + delta_per_share,
            ),
            *evidence.slippage[1:],
        ),
        cash=(
            evidence.cash[0],
            replace(evidence.cash[1], amount=evidence.cash[1].amount - value_delta),
            replace(evidence.cash[2], amount=evidence.cash[2].amount - value_delta),
        ),
        portfolio_values=(
            evidence.portfolio_values[0],
            replace(
                evidence.portfolio_values[1],
                cash=evidence.portfolio_values[1].cash - value_delta,
                portfolio_value=evidence.portfolio_values[1].portfolio_value - value_delta,
            ),
            replace(
                evidence.portfolio_values[2],
                cash=evidence.portfolio_values[2].cash - value_delta,
                portfolio_value=evidence.portfolio_values[2].portfolio_value - value_delta,
            ),
        ),
    )

    comparison = IndependentValidationComparisonService(_EvidenceEngine(forged)).compare(
        validation_case
    )

    assert comparison.status is ValidationStatus.MISMATCH
    assert "fills.entry-aaa" in comparison.mismatches
    assert "slippage.entry-aaa" in comparison.mismatches


def test_case_builder_accepts_only_the_typed_pre_holdout_projection() -> None:
    with pytest.raises(TypeError, match="PreHoldoutResearchValidation"):
        build_independent_validation_case(object())  # type: ignore[arg-type]
