"""Domain invariants for trading-disabled saved-event delay replay."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Context, Decimal, localcontext
from pathlib import Path
from typing import cast

import pytest

from ai_trading_lab.domain.data import (
    Availability,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    RevisionKind,
    RevisionMetadata,
)
from ai_trading_lab.domain.delay_replay import (
    DELAY_REPLAY_MANIFEST_SCHEMA_VERSION,
    REQUIRED_DELAY_SECONDS,
    DelayReplayDecision,
    DelayReplayManifest,
    DelayReplayOffsetResult,
    DelayReplayResult,
    DelayReplaySelectionContext,
    OneSideCostEstimate,
    OneSideCostPolicy,
    ReferenceObservationState,
    SavedEventReferenceSet,
    SavedReferenceObservation,
    observation_history_exclusions,
)
from ai_trading_lab.domain.experiments import DataSnapshotRef
from ai_trading_lab.domain.identifiers import (
    DataSnapshotId,
    EvidenceId,
    ExperimentId,
    ObservationLineageId,
    ProvenanceId,
    VersionRef,
)
from ai_trading_lab.domain.provenance import EvidenceRef, ProvenanceRef
from ai_trading_lab.domain.temporal import TimestampQuality, UtcTimestamp

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "tests" / "fixtures" / "milestone6" / "fictitious-delay-replay.json"
EVENT_AT = UtcTimestamp(datetime(2026, 8, 1, 14, tzinfo=UTC))


def _at(*, seconds: int = 0, milliseconds: int = 0) -> UtcTimestamp:
    return UtcTimestamp(EVENT_AT.value + timedelta(seconds=seconds, milliseconds=milliseconds))


def _evidence(delay_seconds: int, suffix: str = "v1") -> EvidenceRef:
    return EvidenceRef(
        EvidenceId(f"fictional-delay-{delay_seconds}-{suffix}"),
        ProvenanceRef(
            ProvenanceId(f"fictional-provenance-{delay_seconds}-{suffix}"),
            "synthetic_fixture",
            f"fixture:milestone6:delay-{delay_seconds}:{suffix}",
        ),
    )


def _observation(
    delay_seconds: int,
    *,
    state: ReferenceObservationState = ReferenceObservationState.AVAILABLE,
    value: Decimal | None = None,
    suffix: str = "v1",
    kind: RevisionKind = RevisionKind.ORIGINAL,
    predecessor: VersionRef | None = None,
    revision_seconds: int | None = None,
) -> SavedReferenceObservation:
    knowledge_seconds = delay_seconds if revision_seconds is None else revision_seconds
    revision_at = _at(seconds=knowledge_seconds)
    return SavedReferenceObservation(
        delay_seconds=delay_seconds,
        observed_at=_at(seconds=delay_seconds),
        lineage_id=ObservationLineageId(f"fictional-delay-{delay_seconds}-lineage"),
        evidence=_evidence(delay_seconds, suffix),
        state=state,
        reference_value=(
            Decimal(f"100.{delay_seconds:02d}")
            if value is None and state is ReferenceObservationState.AVAILABLE
            else value
        ),
        knowledge=KnowledgeTimeline(
            Availability(revision_at, TimestampQuality.KNOWN, revision_at),
            revision_at,
            revision_at,
        ),
        revision=RevisionMetadata(
            kind,
            VersionRef(f"fictional-delay-{delay_seconds}-{suffix}"),
            predecessor,
            revision_at,
        ),
    )


def _reference_set(
    observations: tuple[SavedReferenceObservation, ...] | None = None,
) -> SavedEventReferenceSet:
    return SavedEventReferenceSet(
        EvidenceId("fictional-event-orion-2026-08-01"),
        EVENT_AT,
        observations
        if observations is not None
        else tuple(_observation(delay) for delay in REQUIRED_DELAY_SECONDS),
    )


def _manifest() -> DelayReplayManifest:
    replay_at = _at(seconds=120)
    manifest = DelayReplayManifest(
        experiment_id=ExperimentId("fictional-delay-replay-experiment"),
        event_id=EvidenceId("fictional-event-orion-2026-08-01"),
        event_as_of=EVENT_AT,
        replay_as_of=replay_at,
        knowledge_cutoffs=KnowledgeCutoffs(
            replay_at,
            replay_at,
            replay_at,
            replay_at,
            replay_at,
        ),
        data_snapshot=DataSnapshotRef(
            DataSnapshotId("fictional-delay-snapshot"),
            VersionRef("fictional-data-v1"),
            _at(seconds=121),
        ),
        configuration_version=VersionRef("delay-config-v1"),
        code_version=VersionRef("delay-code-v1"),
        cost_policy=OneSideCostPolicy(
            VersionRef("one-side-cost-v1"), Decimal("7.5"), Decimal("0.01")
        ),
    )
    return manifest


def _standalone_offsets(
    reference_set: SavedEventReferenceSet,
    manifest: DelayReplayManifest,
) -> tuple[DelayReplayOffsetResult, ...]:
    offsets = []
    for delay_seconds in REQUIRED_DELAY_SECONDS:
        observations = tuple(
            observation
            for observation in reference_set.observations
            if observation.delay_seconds == delay_seconds
        )
        selection_context = DelayReplaySelectionContext(manifest, observations)
        decisions = tuple(
            DelayReplayDecision(
                observation,
                exclusions,
                (
                    manifest.cost_policy.estimate(observation.reference_value)
                    if not exclusions and observation.reference_value is not None
                    else None
                ),
                selection_context,
            )
            for observation, exclusions in zip(
                observations,
                observation_history_exclusions(observations, manifest),
                strict=True,
            )
        )
        offsets.append(DelayReplayOffsetResult(delay_seconds, decisions, selection_context))
    return tuple(offsets)


def test_fictitious_fixture_declares_exact_delay_and_version_inputs() -> None:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))

    assert fixture["fixture_kind"] == "fictitious_saved_event_delay_replay"
    assert tuple(fixture["delays_seconds"]) == REQUIRED_DELAY_SECONDS
    assert fixture["reference_values"] == ["100.01", "100.05", "100.15", "100.30", "100.60"]
    assert "Fictitious" in fixture["synthetic_notice"]
    assert "not market data" in fixture["synthetic_notice"]
    assert all(
        fixture[field]
        for field in (
            "configuration_version",
            "code_version",
            "data_version",
            "cost_assumption_version",
        )
    )
    assert _manifest().manifest_digest == fixture["expected_manifest_digest"]


def test_manifest_is_canonical_versioned_and_trading_disabled() -> None:
    manifest = _manifest()

    assert manifest.delay_seconds == (1, 5, 15, 30, 60)
    assert manifest.schema_version == DELAY_REPLAY_MANIFEST_SCHEMA_VERSION
    assert manifest.trading_enabled is False
    assert manifest.canonical_payload()["delay_seconds"] == [1, 5, 15, 30, 60]
    assert manifest.canonical_payload()["data_snapshot"] == {
        "data_version": "fictional-data-v1",
        "snapshot_id": "fictional-delay-snapshot",
    }
    assert len(manifest.manifest_digest) == 64
    assert manifest.manifest_digest == _manifest().manifest_digest

    with pytest.raises(ValueError, match="exactly"):
        replace(_manifest(), delay_seconds=(1, 5, 15, 60, 30))
    with pytest.raises(ValueError, match="trading-disabled"):
        replace(_manifest(), trading_enabled=True)
    with pytest.raises(ValueError, match="supported"):
        replace(_manifest(), schema_version="future-version")


@pytest.mark.parametrize(
    "invalid_delay",
    [True, 1.0, Decimal("1")],
)
def test_manifest_rejects_non_builtin_integer_delay_values(invalid_delay: object) -> None:
    invalid_delays = cast(tuple[int, ...], (invalid_delay, 5, 15, 30, 60))

    with pytest.raises(TypeError, match="built-in integers"):
        replace(_manifest(), delay_seconds=invalid_delays)


def test_forged_manifest_delay_cannot_reach_canonical_json_or_digest() -> None:
    manifest = _manifest()
    object.__setattr__(manifest, "delay_seconds", (True, 5, 15, 30, 60))

    with pytest.raises(TypeError, match="built-in integers"):
        manifest.canonical_payload()
    with pytest.raises(TypeError, match="built-in integers"):
        _ = manifest.manifest_digest


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("trading_enabled", True, "trading-disabled"),
        ("replay_as_of", _at(seconds=80), "cutoffs"),
        ("schema_version", "forged-version", "supported"),
    ],
)
def test_forged_manifest_invariants_cannot_reach_canonical_json_or_digest(
    field: str,
    value: object,
    message: str,
) -> None:
    manifest = _manifest()
    object.__setattr__(manifest, field, value)

    with pytest.raises(ValueError, match=message):
        manifest.canonical_payload()
    with pytest.raises(ValueError, match=message):
        _ = manifest.manifest_digest


def test_forged_nested_cost_policy_cannot_reach_manifest_hashing() -> None:
    manifest = _manifest()
    object.__setattr__(manifest.cost_policy, "proportional_bps", Decimal("-0.1"))

    with pytest.raises(ValueError, match="not be negative"):
        manifest.canonical_payload()
    with pytest.raises(ValueError, match="not be negative"):
        _ = manifest.manifest_digest


def test_forged_nested_manifest_identity_and_timestamp_values_fail_closed() -> None:
    manifest = _manifest()
    object.__setattr__(manifest.configuration_version, "value", "")
    with pytest.raises(ValueError, match="configuration_version must be non-empty"):
        manifest.canonical_payload()

    manifest = _manifest()
    object.__setattr__(manifest.cost_policy.cost_assumption_version, "value", "")
    with pytest.raises(ValueError, match="cost_assumption_version must be non-empty"):
        _ = manifest.manifest_digest

    manifest = _manifest()
    object.__setattr__(manifest.data_snapshot.snapshot_id, "value", "")
    with pytest.raises(ValueError, match="snapshot_id must be non-empty"):
        manifest.canonical_payload()

    manifest = _manifest()
    object.__setattr__(
        manifest.knowledge_cutoffs.source_availability_cutoff,
        "value",
        datetime(2026, 8, 1, 14),
    )
    with pytest.raises(ValueError, match="canonical UTC"):
        _ = manifest.manifest_digest


def test_manifest_requires_explicit_as_ofs_and_all_cutoffs_not_after_replay() -> None:
    replay_at = _at(seconds=120)
    late = _at(seconds=121)

    with pytest.raises(ValueError, match="not be before"):
        replace(_manifest(), replay_as_of=_at(seconds=-1))
    for field in (
        "source_availability_cutoff",
        "local_ingestion_cutoff",
        "revision_availability_cutoff",
        "normalized_parsing_cutoff",
        "recording_cutoff",
    ):
        values = {
            "source_availability_cutoff": replay_at,
            "local_ingestion_cutoff": replay_at,
            "revision_availability_cutoff": replay_at,
            "normalized_parsing_cutoff": replay_at,
            "recording_cutoff": replay_at,
        }
        values[field] = late
        with pytest.raises(ValueError, match="cutoffs"):
            replace(_manifest(), knowledge_cutoffs=KnowledgeCutoffs(**values))


def test_canonical_manifest_normalizes_decimal_scale_and_omits_snapshot_audit_time() -> None:
    baseline = _manifest()
    equivalent_cost = OneSideCostPolicy(
        VersionRef("one-side-cost-v1"),
        Decimal("7.5000"),
        Decimal("0.0100"),
    )
    different_created_at = replace(
        baseline.data_snapshot,
        created_at=_at(seconds=999),
    )

    assert (
        replace(baseline, cost_policy=equivalent_cost).manifest_digest == baseline.manifest_digest
    )
    assert (
        replace(baseline, data_snapshot=different_created_at).manifest_digest
        == baseline.manifest_digest
    )


def test_one_side_cost_is_finite_deterministic_and_independent_of_ambient_context() -> None:
    policy = OneSideCostPolicy(
        VersionRef("one-side-cost-v1"),
        Decimal("7.5"),
        Decimal("0.01"),
    )

    with localcontext(Context(prec=3, rounding=ROUND_DOWN)):
        estimate = policy.estimate(Decimal("100.15"))

    assert estimate.proportional_cost == Decimal("0.0751125")
    assert estimate.total_cost == Decimal("0.0851125")
    assert estimate.cost_assumption_version == VersionRef("one-side-cost-v1")

    for invalid in (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
        with pytest.raises(ValueError, match="finite"):
            policy.estimate(invalid)
    with pytest.raises(ValueError, match="greater than zero"):
        policy.estimate(Decimal("0"))
    with pytest.raises(ValueError, match="derived one-side cost must be finite"):
        OneSideCostPolicy(
            VersionRef("cost-v1"),
            Decimal("1e999999"),
            Decimal("0"),
        ).estimate(Decimal("1e999999"))
    with pytest.raises(ValueError, match="not be negative"):
        OneSideCostPolicy(VersionRef("cost-v1"), Decimal("-0.1"), Decimal("0"))


def test_cost_estimate_rejects_forged_or_nonfinite_values() -> None:
    with pytest.raises(ValueError, match="must equal"):
        OneSideCostEstimate(
            Decimal("100"),
            Decimal("10"),
            Decimal("0.1"),
            Decimal("0.01"),
            Decimal("99"),
            VersionRef("cost-v1"),
        )
    with pytest.raises(ValueError, match="finite"):
        OneSideCostEstimate(
            Decimal("100"),
            Decimal("NaN"),
            Decimal("0"),
            Decimal("0"),
            Decimal("0"),
            VersionRef("cost-v1"),
        )


@pytest.mark.parametrize(
    "state",
    [
        ReferenceObservationState.UNKNOWN,
        ReferenceObservationState.UNAVAILABLE,
        ReferenceObservationState.CONFLICTED,
        ReferenceObservationState.INCOMPLETE,
    ],
)
def test_nonavailable_observation_states_reject_reference_values(
    state: ReferenceObservationState,
) -> None:
    with pytest.raises(ValueError, match="must not carry"):
        _observation(1, state=state, value=Decimal("100"))


def test_available_observation_requires_finite_value_and_causal_timeline() -> None:
    baseline = _observation(1)
    with pytest.raises(ValueError, match="requires"):
        SavedReferenceObservation(
            baseline.delay_seconds,
            baseline.observed_at,
            baseline.lineage_id,
            baseline.evidence,
            baseline.state,
            None,
            baseline.knowledge,
            baseline.revision,
        )
    with pytest.raises(ValueError, match="finite"):
        _observation(1, value=Decimal("NaN"))
    with pytest.raises(ValueError, match="retraction"):
        _observation(
            1,
            kind=RevisionKind.RETRACTION,
            predecessor=VersionRef("fictional-delay-1-v0"),
        )

    with pytest.raises(ValueError, match="observed_at"):
        replace(
            baseline,
            knowledge=KnowledgeTimeline(
                Availability(EVENT_AT, TimestampQuality.KNOWN, EVENT_AT),
                EVENT_AT,
                EVENT_AT,
            ),
        )


def test_reference_set_requires_canonical_complete_linear_revision_histories() -> None:
    baseline = _reference_set()
    with pytest.raises(ValueError, match="canonical"):
        _reference_set(tuple(reversed(baseline.observations)))
    with pytest.raises(ValueError, match="all five"):
        _reference_set(baseline.observations[:-1])

    original = baseline.observations[0]
    correction = _observation(
        1,
        suffix="v2",
        kind=RevisionKind.CORRECTION,
        predecessor=VersionRef("not-the-predecessor"),
        revision_seconds=90,
        value=Decimal("100.02"),
    )
    observations = (original, correction, *baseline.observations[1:])
    with pytest.raises(ValueError, match="immediately preceding"):
        _reference_set(observations)

    wrong_time = replace(baseline.observations[1], observed_at=_at(seconds=4))
    with pytest.raises(ValueError, match="event_as_of"):
        _reference_set((baseline.observations[0], wrong_time, *baseline.observations[2:]))


def test_reference_set_rejects_lineage_identity_reused_across_delay_buckets() -> None:
    baseline = _reference_set()
    reused_lineage = replace(
        baseline.observations[1],
        lineage_id=baseline.observations[0].lineage_id,
    )

    with pytest.raises(ValueError, match="exactly one delay bucket"):
        _reference_set((baseline.observations[0], reused_lineage, *baseline.observations[2:]))


def test_domain_records_are_frozen_and_slotted() -> None:
    manifest = _manifest()
    observation = _reference_set().observations[0]

    assert not hasattr(manifest, "__dict__")
    assert not hasattr(observation, "__dict__")
    with pytest.raises(FrozenInstanceError):
        manifest.trading_enabled = True  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        observation.reference_value = Decimal("999")  # type: ignore[misc]


def test_result_construction_is_failure_atomic_when_a_later_child_is_owned() -> None:
    manifest = _manifest()
    owned_reference_set = _reference_set()
    owned_result = DelayReplayResult(
        manifest,
        owned_reference_set,
        _standalone_offsets(owned_reference_set, manifest),
    )
    fresh_reference_set = _reference_set()
    fresh_offsets = _standalone_offsets(fresh_reference_set, manifest)
    mixed_offsets = (*fresh_offsets[:-1], owned_result.offsets[-1])
    mixed_reference_set = _reference_set(
        tuple(decision.observation for offset in mixed_offsets for decision in offset.decisions)
    )

    with pytest.raises(ValueError, match="already belongs to a result"):
        DelayReplayResult(manifest, mixed_reference_set, mixed_offsets)

    for offset in fresh_offsets:
        assert offset._parent_integrity_guard is None
        assert offset._authoritative_parent_integrity_guard is None
        assert offset.selection_context._parent_integrity_guard is None
        assert offset.selection_context._authoritative_parent_integrity_guard is None
        for decision in offset.decisions:
            assert decision._parent_integrity_guard is None
            assert decision._authoritative_parent_integrity_guard is None

    fresh_result = DelayReplayResult(manifest, fresh_reference_set, fresh_offsets)
    fresh_result.validate()
