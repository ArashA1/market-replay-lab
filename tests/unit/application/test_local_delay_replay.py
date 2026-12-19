"""Pure service regressions for saved-event delay replay."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest

from ai_trading_lab.application.delay_replay import replay_saved_event
from ai_trading_lab.domain.data import (
    Availability,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    RevisionKind,
    RevisionMetadata,
)
from ai_trading_lab.domain.delay_replay import (
    REQUIRED_DELAY_SECONDS,
    DelayReplayDecision,
    DelayReplayExclusion,
    DelayReplayManifest,
    DelayReplaySelectionContext,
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

EVENT_AT = UtcTimestamp(datetime(2026, 8, 1, 14, tzinfo=UTC))
FIXTURE = (
    Path(__file__).resolve().parents[2] / "fixtures" / "milestone6" / "fictitious-delay-replay.json"
)


def _at(seconds: int) -> UtcTimestamp:
    return UtcTimestamp(EVENT_AT.value + timedelta(seconds=seconds))


def _observation(
    delay: int,
    *,
    state: ReferenceObservationState = ReferenceObservationState.AVAILABLE,
    suffix: str = "v1",
    revision_seconds: int | None = None,
    predecessor: VersionRef | None = None,
    kind: RevisionKind = RevisionKind.ORIGINAL,
    value: Decimal | None = None,
    knowledge: KnowledgeTimeline | None = None,
) -> SavedReferenceObservation:
    revision_at = _at(delay if revision_seconds is None else revision_seconds)
    timeline = knowledge or KnowledgeTimeline(
        Availability(revision_at, TimestampQuality.KNOWN, revision_at),
        revision_at,
        revision_at,
    )
    return SavedReferenceObservation(
        delay,
        _at(delay),
        ObservationLineageId(f"fictional-delay-{delay}-lineage"),
        EvidenceRef(
            EvidenceId(f"fictional-delay-{delay}-{suffix}"),
            ProvenanceRef(
                ProvenanceId(f"fictional-provenance-{delay}-{suffix}"),
                "synthetic_fixture",
                f"fixture:milestone6:delay-{delay}:{suffix}",
            ),
        ),
        state,
        Decimal(f"100.{delay:02d}")
        if state is ReferenceObservationState.AVAILABLE and value is None
        else value,
        timeline,
        RevisionMetadata(
            kind,
            VersionRef(f"fictional-delay-{delay}-{suffix}"),
            predecessor,
            revision_at,
        ),
    )


def _reference_set(
    replacements: dict[int, tuple[SavedReferenceObservation, ...]] | None = None,
) -> SavedEventReferenceSet:
    observations = tuple(
        observation
        for delay in REQUIRED_DELAY_SECONDS
        for observation in (
            replacements.get(delay, (_observation(delay),))
            if replacements is not None
            else (_observation(delay),)
        )
    )
    return SavedEventReferenceSet(
        EvidenceId("fictional-event-orion-2026-08-01"),
        EVENT_AT,
        observations,
    )


def _manifest(
    *,
    replay_seconds: int = 120,
    cutoffs: KnowledgeCutoffs | None = None,
) -> DelayReplayManifest:
    replay_at = _at(replay_seconds)
    return DelayReplayManifest(
        ExperimentId("fictional-delay-replay-experiment"),
        EvidenceId("fictional-event-orion-2026-08-01"),
        EVENT_AT,
        replay_at,
        cutoffs or KnowledgeCutoffs(replay_at, replay_at, replay_at, replay_at, replay_at),
        DataSnapshotRef(
            DataSnapshotId("fictional-delay-snapshot"),
            VersionRef("fictional-data-v1"),
            replay_at,
        ),
        VersionRef("delay-config-v1"),
        VersionRef("delay-code-v1"),
        OneSideCostPolicy(VersionRef("one-side-cost-v1"), Decimal("7.5"), Decimal("0.01")),
    )


def test_replay_reports_exact_offsets_eligible_references_and_one_side_costs() -> None:
    result = replay_saved_event(_reference_set(), _manifest())

    assert tuple(offset.delay_seconds for offset in result.offsets) == (1, 5, 15, 30, 60)
    assert tuple(
        offset.eligible_observation.reference_value  # type: ignore[union-attr]
        for offset in result.offsets
    ) == (
        Decimal("100.01"),
        Decimal("100.05"),
        Decimal("100.15"),
        Decimal("100.30"),
        Decimal("100.60"),
    )
    assert all(offset.one_side_cost_estimate is not None for offset in result.offsets)
    assert all(
        offset.one_side_cost_estimate.cost_assumption_version == VersionRef("one-side-cost-v1")
        for offset in result.offsets
        if offset.one_side_cost_estimate is not None
    )
    assert result.manifest.trading_enabled is False
    assert len(result.result_digest) == 64
    assert result.result_digest == replay_saved_event(_reference_set(), _manifest()).result_digest
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert result.result_digest == fixture["expected_result_digest"]


@pytest.mark.parametrize(
    "invalid_delay",
    [True, 1.0, Decimal("1")],
)
def test_offset_result_rejects_non_builtin_integer_delay_values(invalid_delay: object) -> None:
    result = replay_saved_event(_reference_set(), _manifest())

    with pytest.raises(TypeError, match="built-in integer"):
        replace(result.offsets[0], delay_seconds=cast(int, invalid_delay))


def test_forged_offset_delay_cannot_reach_result_canonical_json_or_digest() -> None:
    result = replay_saved_event(_reference_set(), _manifest())
    object.__setattr__(result.offsets[0], "delay_seconds", True)

    with pytest.raises(TypeError, match="built-in integer"):
        result.canonical_payload()
    with pytest.raises(TypeError, match="built-in integer"):
        _ = result.result_digest


def test_forged_result_requires_the_exact_complete_ordered_offsets_before_hashing() -> None:
    result = replay_saved_event(_reference_set(), _manifest())
    object.__setattr__(result, "_offsets", (result.offsets[1], *result.offsets[1:]))

    with pytest.raises(ValueError, match="five required delays"):
        result.canonical_payload()
    with pytest.raises(ValueError, match="five required delays"):
        _ = result.result_digest


def test_forged_result_requires_decisions_to_correspond_to_their_offset_before_hashing() -> None:
    result = replay_saved_event(_reference_set(), _manifest())
    object.__setattr__(result.offsets[0], "decisions", result.offsets[1].decisions)

    with pytest.raises(ValueError, match="offset selection context"):
        result.canonical_payload()
    with pytest.raises(ValueError, match="offset selection context"):
        _ = result.result_digest


def test_forged_result_recursively_revalidates_its_manifest_before_hashing() -> None:
    result = replay_saved_event(_reference_set(), _manifest())
    object.__setattr__(result.manifest, "trading_enabled", True)

    with pytest.raises(ValueError, match="trading-disabled"):
        result.canonical_payload()
    with pytest.raises(ValueError, match="trading-disabled"):
        _ = result.result_digest


def test_replay_revalidates_forged_manifest_before_revision_selection() -> None:
    original = _observation(5)
    correction = _observation(
        5,
        suffix="v2",
        revision_seconds=90,
        predecessor=original.revision.version_id,
        kind=RevisionKind.CORRECTION,
        value=Decimal("101.05"),
    )
    manifest = _manifest()
    object.__setattr__(manifest, "replay_as_of", _at(80))

    with pytest.raises(ValueError, match="cutoffs"):
        replay_saved_event(_reference_set({5: (original, correction)}), manifest)


def test_replay_revalidates_forged_trading_and_reference_set_invariants() -> None:
    manifest = _manifest()
    object.__setattr__(manifest, "trading_enabled", True)
    with pytest.raises(ValueError, match="trading-disabled"):
        replay_saved_event(_reference_set(), manifest)

    reference_set = _reference_set()
    object.__setattr__(reference_set, "observations", tuple(reversed(reference_set.observations)))
    with pytest.raises(ValueError, match="canonical"):
        replay_saved_event(reference_set, _manifest())


def test_replay_revalidates_forged_nested_observation_invariants_before_selection() -> None:
    reference_set = _reference_set()
    availability = reference_set.observations[0].knowledge.availability
    object.__setattr__(availability, "source_available_at", _at(2))
    with pytest.raises(ValueError, match="source_available_at must not be after ingested_at"):
        replay_saved_event(reference_set, _manifest())

    reference_set = _reference_set()
    revision = reference_set.observations[0].revision
    object.__setattr__(revision, "predecessor_version_id", revision.version_id)
    with pytest.raises(ValueError, match="original revision must not name a predecessor"):
        replay_saved_event(reference_set, _manifest())

    reference_set = _reference_set()
    provenance = reference_set.observations[0].evidence.provenance
    object.__setattr__(provenance, "source_reference", "https://example.test/?access_token=secret")
    with pytest.raises(ValueError, match="secret-bearing parameter"):
        replay_saved_event(reference_set, _manifest())

    reference_set = _reference_set()
    object.__setattr__(reference_set.observations[0].evidence.evidence_id, "value", "")
    with pytest.raises(ValueError, match="evidence_id must be non-empty"):
        replay_saved_event(reference_set, _manifest())


def test_direct_selector_excludes_singleton_correction_with_absent_predecessor() -> None:
    correction = _observation(
        5,
        suffix="v2",
        revision_seconds=90,
        predecessor=VersionRef("missing-v1"),
        kind=RevisionKind.CORRECTION,
        value=Decimal("101.05"),
    )

    assert observation_history_exclusions((correction,), _manifest()) == (
        (
            DelayReplayExclusion.MISSING_VISIBLE_PREDECESSOR,
            DelayReplayExclusion.REVISION_TOPOLOGY_CONFLICT,
        ),
    )


def test_visible_disconnected_revision_fails_closed_before_terminal_selection() -> None:
    original = _observation(5)
    orphan = _observation(
        5,
        suffix="orphan-v2",
        revision_seconds=90,
        predecessor=VersionRef("absent-v1"),
        kind=RevisionKind.CORRECTION,
        value=Decimal("101.05"),
    )
    later = _observation(
        5,
        suffix="later-v2",
        revision_seconds=100,
        predecessor=original.revision.version_id,
        kind=RevisionKind.CORRECTION,
        value=Decimal("102.05"),
    )
    observations = (original, orphan, later)
    manifest = _manifest()

    exclusions = observation_history_exclusions(observations, manifest)

    assert exclusions == (
        (DelayReplayExclusion.REVISION_TOPOLOGY_CONFLICT,),
        (
            DelayReplayExclusion.MISSING_VISIBLE_PREDECESSOR,
            DelayReplayExclusion.REVISION_TOPOLOGY_CONFLICT,
        ),
        (DelayReplayExclusion.REVISION_TOPOLOGY_CONFLICT,),
    )
    assert all(
        DelayReplayExclusion.SUPERSEDED_BY_VISIBLE_REVISION not in reasons for reasons in exclusions
    )
    context = DelayReplaySelectionContext(manifest, observations)
    decisions = tuple(
        DelayReplayDecision(observation, reasons, None, context)
        for observation, reasons in zip(observations, exclusions, strict=True)
    )
    assert all(not decision.eligible for decision in decisions)
    assert all(decision.cost_estimate is None for decision in decisions)
    assert later.reference_value is not None
    with pytest.raises(ValueError, match="exact manifest-derived exclusions"):
        DelayReplayDecision(
            later,
            (),
            manifest.cost_policy.estimate(later.reference_value),
            context,
        )


def test_direct_selector_checks_complete_multi_revision_chain_visibility() -> None:
    original = _observation(
        5,
        revision_seconds=70,
        knowledge=KnowledgeTimeline(
            Availability(_at(70), TimestampQuality.KNOWN, _at(70)),
            _at(100),
            _at(100),
        ),
    )
    correction = _observation(
        5,
        suffix="v2",
        revision_seconds=90,
        predecessor=original.revision.version_id,
        kind=RevisionKind.CORRECTION,
        value=Decimal("101.05"),
    )
    restatement = _observation(
        5,
        suffix="v3",
        revision_seconds=110,
        predecessor=correction.revision.version_id,
        kind=RevisionKind.RESTATEMENT,
        value=Decimal("102.05"),
    )
    cutoff = _at(95)
    cutoff_manifest = _manifest(cutoffs=KnowledgeCutoffs(cutoff, cutoff, cutoff, cutoff, cutoff))

    cutoff_reasons = observation_history_exclusions(
        (original, correction, restatement),
        cutoff_manifest,
    )

    assert DelayReplayExclusion.MISSING_VISIBLE_PREDECESSOR in cutoff_reasons[1]
    assert DelayReplayExclusion.MISSING_VISIBLE_PREDECESSOR in cutoff_reasons[2]
    assert observation_history_exclusions(
        (original, correction, restatement),
        _manifest(),
    ) == (
        (DelayReplayExclusion.SUPERSEDED_BY_VISIBLE_REVISION,),
        (DelayReplayExclusion.SUPERSEDED_BY_VISIBLE_REVISION,),
        (),
    )
    assert observation_history_exclusions(
        (restatement, correction, original),
        _manifest(),
    ) == (
        (),
        (DelayReplayExclusion.SUPERSEDED_BY_VISIBLE_REVISION,),
        (DelayReplayExclusion.SUPERSEDED_BY_VISIBLE_REVISION,),
    )


def test_direct_selector_excludes_every_visible_revision_in_a_branched_history() -> None:
    original = _observation(5)
    correction_a = _observation(
        5,
        suffix="v2a",
        revision_seconds=90,
        predecessor=original.revision.version_id,
        kind=RevisionKind.CORRECTION,
        value=Decimal("101.05"),
    )
    correction_b = _observation(
        5,
        suffix="v2b",
        revision_seconds=100,
        predecessor=original.revision.version_id,
        kind=RevisionKind.CORRECTION,
        value=Decimal("102.05"),
    )
    observations = (original, correction_a, correction_b)
    manifest = _manifest()

    exclusions = observation_history_exclusions(observations, manifest)

    assert exclusions == tuple(
        (DelayReplayExclusion.REVISION_TOPOLOGY_CONFLICT,) for _ in observations
    )
    context = DelayReplaySelectionContext(manifest, observations)
    decisions = tuple(
        DelayReplayDecision(observation, reasons, None, context)
        for observation, reasons in zip(observations, exclusions, strict=True)
    )
    assert all(not decision.eligible for decision in decisions)
    assert all(decision.cost_estimate is None for decision in decisions)
    assert correction_b.reference_value is not None
    with pytest.raises(ValueError, match="exact manifest-derived exclusions"):
        DelayReplayDecision(
            correction_b,
            (),
            manifest.cost_policy.estimate(correction_b.reference_value),
            context,
        )


def test_direct_selector_excludes_duplicate_children_and_rejoined_identity() -> None:
    original = _observation(5)
    correction_a = _observation(
        5,
        suffix="v2a",
        revision_seconds=80,
        predecessor=original.revision.version_id,
        kind=RevisionKind.CORRECTION,
        value=Decimal("101.05"),
    )
    correction_b = _observation(
        5,
        suffix="v2b",
        revision_seconds=90,
        predecessor=original.revision.version_id,
        kind=RevisionKind.CORRECTION,
        value=Decimal("102.05"),
    )
    rejoined_a = _observation(
        5,
        suffix="v3",
        revision_seconds=100,
        predecessor=correction_a.revision.version_id,
        kind=RevisionKind.RESTATEMENT,
        value=Decimal("103.05"),
    )
    rejoined_b = replace(
        rejoined_a,
        revision=replace(
            rejoined_a.revision,
            predecessor_version_id=correction_b.revision.version_id,
        ),
    )

    duplicate_child = (original, correction_a, correction_a)
    rejoined_identity = (original, correction_a, correction_b, rejoined_a, rejoined_b)

    for observations in (duplicate_child, rejoined_identity):
        exclusions = observation_history_exclusions(observations, _manifest())
        assert all(
            DelayReplayExclusion.REVISION_TOPOLOGY_CONFLICT in reasons for reasons in exclusions
        )
        with pytest.raises(ValueError, match="revision identifiers must be unique"):
            DelayReplaySelectionContext(_manifest(), observations)


def test_direct_selector_excludes_cycles_and_multiple_originals() -> None:
    cycle_a = _observation(
        5,
        suffix="cycle-a",
        revision_seconds=80,
        predecessor=VersionRef("fictional-delay-5-cycle-b"),
        kind=RevisionKind.CORRECTION,
        value=Decimal("101.05"),
    )
    cycle_b = _observation(
        5,
        suffix="cycle-b",
        revision_seconds=90,
        predecessor=cycle_a.revision.version_id,
        kind=RevisionKind.RESTATEMENT,
        value=Decimal("102.05"),
    )
    original_a = _observation(5)
    original_b = _observation(
        5,
        suffix="second-original",
        revision_seconds=90,
        value=Decimal("103.05"),
    )

    for observations in ((cycle_a, cycle_b), (original_a, original_b)):
        exclusions = observation_history_exclusions(observations, _manifest())
        assert all(
            DelayReplayExclusion.REVISION_TOPOLOGY_CONFLICT in reasons for reasons in exclusions
        )


def test_future_branch_does_not_change_an_earlier_linear_visible_history() -> None:
    original = _observation(5)
    correction_a = _observation(
        5,
        suffix="v2a",
        revision_seconds=90,
        predecessor=original.revision.version_id,
        kind=RevisionKind.CORRECTION,
        value=Decimal("101.05"),
    )
    correction_b = _observation(
        5,
        suffix="v2b",
        revision_seconds=100,
        predecessor=original.revision.version_id,
        kind=RevisionKind.CORRECTION,
        value=Decimal("102.05"),
    )
    cutoff = _at(80)
    manifest = _manifest(cutoffs=KnowledgeCutoffs(cutoff, cutoff, cutoff, cutoff, cutoff))

    exclusions = observation_history_exclusions(
        (original, correction_a, correction_b),
        manifest,
    )

    assert exclusions[0] == ()
    assert DelayReplayExclusion.REVISION_TOPOLOGY_CONFLICT not in exclusions[1]
    assert DelayReplayExclusion.REVISION_TOPOLOGY_CONFLICT not in exclusions[2]


@pytest.mark.parametrize(
    ("field", "reason"),
    [
        ("source_availability_cutoff", DelayReplayExclusion.AFTER_SOURCE_AVAILABILITY_CUTOFF),
        ("local_ingestion_cutoff", DelayReplayExclusion.AFTER_LOCAL_INGESTION_CUTOFF),
        ("revision_availability_cutoff", DelayReplayExclusion.AFTER_REVISION_AVAILABILITY_CUTOFF),
        ("normalized_parsing_cutoff", DelayReplayExclusion.AFTER_NORMALIZED_PARSING_CUTOFF),
        ("recording_cutoff", DelayReplayExclusion.AFTER_RECORDING_CUTOFF),
    ],
)
def test_each_knowledge_cutoff_independently_excludes_late_reference(
    field: str,
    reason: DelayReplayExclusion,
) -> None:
    replay_at = _at(120)
    values = {
        "source_availability_cutoff": replay_at,
        "local_ingestion_cutoff": replay_at,
        "revision_availability_cutoff": replay_at,
        "normalized_parsing_cutoff": replay_at,
        "recording_cutoff": replay_at,
    }
    values[field] = _at(59)
    result = replay_saved_event(
        _reference_set(),
        _manifest(cutoffs=KnowledgeCutoffs(**values)),
    )

    decision = result.offsets[-1].decisions[0]
    assert decision.eligible is False
    assert reason in decision.exclusions
    assert decision.cost_estimate is None
    assert decision.observation is result.reference_set.observations[-1]


def test_observation_after_replay_as_of_is_retained_without_cost() -> None:
    result = replay_saved_event(_reference_set(), _manifest(replay_seconds=30))

    assert result.offsets[:4][-1].eligible_observation is not None
    assert result.offsets[-1].eligible_observation is None
    assert DelayReplayExclusion.AFTER_REPLAY_AS_OF in result.offsets[-1].decisions[0].exclusions
    assert result.offsets[-1].decisions[0].cost_estimate is None


def test_forged_late_exclusions_fail_closed_at_every_selection_accessor() -> None:
    result = replay_saved_event(_reference_set(), _manifest(replay_seconds=30))
    offset = result.offsets[-1]
    decision = offset.decisions[0]
    object.__setattr__(decision, "exclusions", ())

    with pytest.raises(ValueError, match="exact manifest-derived exclusions"):
        _ = decision.eligible
    with pytest.raises(ValueError, match="exact manifest-derived exclusions"):
        _ = decision.cost_estimate
    with pytest.raises(ValueError, match="exact manifest-derived exclusions"):
        _ = offset.eligible_observation
    with pytest.raises(ValueError, match="exact manifest-derived exclusions"):
        _ = offset.one_side_cost_estimate


def test_forged_late_exclusions_and_cost_cannot_return_a_reference_or_cost() -> None:
    result = replay_saved_event(_reference_set(), _manifest(replay_seconds=30))
    offset = result.offsets[-1]
    decision = offset.decisions[0]
    cost_policy = result.manifest.cost_policy
    assert decision.observation.reference_value is not None
    object.__setattr__(decision, "exclusions", ())
    object.__setattr__(
        decision,
        "_cost_estimate",
        cost_policy.estimate(decision.observation.reference_value),
    )

    with pytest.raises(ValueError, match="exact manifest-derived exclusions"):
        _ = decision.eligible
    with pytest.raises(ValueError, match="exact manifest-derived exclusions"):
        _ = decision.cost_estimate
    with pytest.raises(ValueError, match="exact manifest-derived exclusions"):
        _ = offset.eligible_observation
    with pytest.raises(ValueError, match="exact manifest-derived exclusions"):
        _ = offset.one_side_cost_estimate


def test_forged_nested_observation_state_cannot_return_a_reference_or_cost() -> None:
    blocked = _observation(15, state=ReferenceObservationState.UNKNOWN)
    result = replay_saved_event(_reference_set({15: (blocked,)}), _manifest())
    offset = result.offsets[2]
    decision = offset.decisions[0]
    cost_policy = result.manifest.cost_policy
    object.__setattr__(decision.observation, "state", ReferenceObservationState.AVAILABLE)
    object.__setattr__(decision.observation, "reference_value", Decimal("999.15"))
    object.__setattr__(decision, "exclusions", ())
    object.__setattr__(
        decision,
        "_cost_estimate",
        cost_policy.estimate(Decimal("999.15")),
    )

    with pytest.raises(ValueError, match="selection context changed"):
        _ = decision.eligible
    with pytest.raises(ValueError, match="selection context changed"):
        _ = decision.cost_estimate
    with pytest.raises(ValueError, match="selection context changed"):
        _ = offset.eligible_observation
    with pytest.raises(ValueError, match="selection context changed"):
        _ = offset.one_side_cost_estimate


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        (ReferenceObservationState.UNKNOWN, DelayReplayExclusion.OBSERVATION_UNKNOWN),
        (ReferenceObservationState.UNAVAILABLE, DelayReplayExclusion.OBSERVATION_UNAVAILABLE),
        (ReferenceObservationState.CONFLICTED, DelayReplayExclusion.OBSERVATION_CONFLICTED),
        (ReferenceObservationState.INCOMPLETE, DelayReplayExclusion.OBSERVATION_INCOMPLETE),
    ],
)
def test_unknown_unavailable_conflicted_and_incomplete_are_retained_exclusions(
    state: ReferenceObservationState,
    reason: DelayReplayExclusion,
) -> None:
    blocked = _observation(15, state=state)
    result = replay_saved_event(_reference_set({15: (blocked,)}), _manifest())

    decision = result.offsets[2].decisions[0]
    assert decision.observation is blocked
    assert decision.exclusions == (reason,)
    assert decision.cost_estimate is None


def test_later_correction_never_rewrites_an_earlier_replay_result() -> None:
    original = _observation(5)
    correction = _observation(
        5,
        suffix="v2",
        revision_seconds=90,
        predecessor=original.revision.version_id,
        kind=RevisionKind.CORRECTION,
        value=Decimal("101.05"),
    )
    reference_set = _reference_set({5: (original, correction)})
    early_at = _at(80)
    early_manifest = _manifest(
        replay_seconds=80,
        cutoffs=KnowledgeCutoffs(early_at, early_at, early_at, early_at, early_at),
    )

    early = replay_saved_event(reference_set, early_manifest)
    early_digest = early.result_digest
    later = replay_saved_event(reference_set, _manifest())

    assert early.offsets[1].eligible_observation is original
    assert DelayReplayExclusion.AFTER_REVISION_AVAILABILITY_CUTOFF in (
        early.offsets[1].decisions[1].exclusions
    )
    assert later.offsets[1].eligible_observation is correction
    assert later.offsets[1].decisions[0].exclusions == (
        DelayReplayExclusion.SUPERSEDED_BY_VISIBLE_REVISION,
    )
    assert early.offsets[1].eligible_observation is original
    assert early.result_digest == early_digest


def test_visible_correction_without_visible_predecessor_is_retained_without_cost() -> None:
    original = _observation(
        5,
        revision_seconds=70,
        knowledge=KnowledgeTimeline(
            Availability(_at(70), TimestampQuality.KNOWN, _at(70)),
            _at(100),
            _at(100),
        ),
    )
    correction = _observation(
        5,
        suffix="v2",
        revision_seconds=90,
        predecessor=original.revision.version_id,
        kind=RevisionKind.CORRECTION,
        value=Decimal("101.05"),
    )
    cutoff = _at(95)

    result = replay_saved_event(
        _reference_set({5: (original, correction)}),
        _manifest(cutoffs=KnowledgeCutoffs(cutoff, cutoff, cutoff, cutoff, cutoff)),
    )

    offset = result.offsets[1]
    assert tuple(decision.observation for decision in offset.decisions) == (
        original,
        correction,
    )
    assert offset.decisions[0].exclusions == (
        DelayReplayExclusion.AFTER_NORMALIZED_PARSING_CUTOFF,
        DelayReplayExclusion.AFTER_RECORDING_CUTOFF,
    )
    assert offset.decisions[1].exclusions == (
        DelayReplayExclusion.MISSING_VISIBLE_PREDECESSOR,
        DelayReplayExclusion.REVISION_TOPOLOGY_CONFLICT,
    )
    assert offset.eligible_observation is None
    assert all(decision.cost_estimate is None for decision in offset.decisions)


def test_later_visible_conflict_blocks_earlier_available_revision() -> None:
    original = _observation(30)
    conflicted = _observation(
        30,
        state=ReferenceObservationState.CONFLICTED,
        suffix="v2",
        revision_seconds=90,
        predecessor=original.revision.version_id,
        kind=RevisionKind.CORRECTION,
    )
    result = replay_saved_event(
        _reference_set({30: (original, conflicted)}),
        _manifest(),
    )

    offset = result.offsets[3]
    assert offset.eligible_observation is None
    assert offset.decisions[0].exclusions == (DelayReplayExclusion.SUPERSEDED_BY_VISIBLE_REVISION,)
    assert offset.decisions[1].exclusions == (DelayReplayExclusion.OBSERVATION_CONFLICTED,)


def test_result_retains_every_revision_and_binds_event_identity_and_as_of() -> None:
    reference_set = _reference_set()
    result = replay_saved_event(reference_set, _manifest())

    assert result.reference_set is reference_set
    assert (
        tuple(decision.observation for offset in result.offsets for decision in offset.decisions)
        == reference_set.observations
    )

    with pytest.raises(ValueError, match="same event"):
        replay_saved_event(
            reference_set,
            replace(_manifest(), event_id=EvidenceId("different-event")),
        )
    with pytest.raises(ValueError, match="same event_as_of"):
        replay_saved_event(
            reference_set,
            replace(_manifest(), event_as_of=_at(1)),
        )


def test_selection_accessors_reject_equal_manifest_identity_substitution() -> None:
    result = replay_saved_event(_reference_set(), _manifest())
    offset = result.offsets[0]
    decision = offset.decisions[0]
    authoritative_manifest = result.manifest
    detached_manifest = replace(authoritative_manifest)
    assert detached_manifest == authoritative_manifest
    assert detached_manifest is not authoritative_manifest

    object.__setattr__(offset.selection_context, "manifest", detached_manifest)
    object.__setattr__(authoritative_manifest, "trading_enabled", True)

    with pytest.raises(ValueError, match="manifest identity changed"):
        _ = decision.eligible
    with pytest.raises(ValueError, match="manifest identity changed"):
        _ = decision.cost_estimate
    with pytest.raises(ValueError, match="manifest identity changed"):
        _ = offset.eligible_observation
    with pytest.raises(ValueError, match="manifest identity changed"):
        _ = offset.one_side_cost_estimate
    with pytest.raises(ValueError, match="trading-disabled"):
        result.canonical_payload()
    with pytest.raises(ValueError, match="trading-disabled"):
        _ = result.result_digest


def test_result_public_access_fails_closed_after_valid_manifest_replacement() -> None:
    result = replay_saved_event(_reference_set(), _manifest())
    replacement = replace(
        result.manifest,
        experiment_id=ExperimentId("different-delay-replay-experiment"),
    )

    with pytest.raises(AttributeError):
        object.__setattr__(result, "manifest", replacement)
    object.__setattr__(result, "_manifest", replacement)

    with pytest.raises(ValueError, match="result manifest identity changed"):
        _ = result.manifest
    with pytest.raises(ValueError, match="result manifest identity changed"):
        _ = result.offsets
    with pytest.raises(ValueError, match="result manifest identity changed"):
        _ = result.offsets[0].eligible_observation
    with pytest.raises(ValueError, match="result manifest identity changed"):
        _ = result.offsets[0].one_side_cost_estimate
    with pytest.raises(ValueError, match="result manifest identity changed"):
        result.canonical_payload()
    with pytest.raises(ValueError, match="result manifest identity changed"):
        _ = result.result_digest


def test_result_public_access_fails_closed_after_manifest_content_mutation() -> None:
    result = replay_saved_event(_reference_set(), _manifest())
    authoritative_manifest = result.manifest
    object.__setattr__(
        authoritative_manifest,
        "configuration_version",
        VersionRef("different-delay-config-v1"),
    )

    with pytest.raises(ValueError, match="result manifest changed after construction"):
        _ = result.manifest
    with pytest.raises(ValueError, match="result manifest changed after construction"):
        _ = result.offsets[0].eligible_observation
    with pytest.raises(ValueError, match="result manifest changed after construction"):
        _ = result.offsets[0].one_side_cost_estimate
    with pytest.raises(ValueError, match="result manifest changed after construction"):
        result.canonical_payload()
    with pytest.raises(ValueError, match="result manifest changed after construction"):
        _ = result.result_digest


def test_result_public_access_fails_closed_after_snapshot_audit_time_mutation() -> None:
    manifest = _manifest()
    distinct_created_at = UtcTimestamp(manifest.data_snapshot.created_at.value)
    assert distinct_created_at is not manifest.replay_as_of
    manifest = replace(
        manifest,
        data_snapshot=replace(manifest.data_snapshot, created_at=distinct_created_at),
    )
    result = replay_saved_event(_reference_set(), manifest)
    offset = result.offsets[0]
    decision = offset.decisions[0]
    canonical_manifest = manifest.canonical_payload()
    manifest_digest = manifest.manifest_digest

    object.__setattr__(
        distinct_created_at,
        "value",
        distinct_created_at.value + timedelta(seconds=1),
    )

    assert manifest.canonical_payload() == canonical_manifest
    assert manifest.manifest_digest == manifest_digest
    with pytest.raises(ValueError, match="result manifest changed after construction"):
        result.validate()
    with pytest.raises(ValueError, match="result manifest changed after construction"):
        _ = result.manifest
    with pytest.raises(ValueError, match="result manifest changed after construction"):
        _ = result.reference_set
    with pytest.raises(ValueError, match="result manifest changed after construction"):
        _ = result.offsets
    with pytest.raises(ValueError, match="selection context changed after construction"):
        _ = decision.eligible
    with pytest.raises(ValueError, match="selection context changed after construction"):
        _ = decision.cost_estimate
    with pytest.raises(ValueError, match="selection context changed after construction"):
        _ = offset.eligible_observation
    with pytest.raises(ValueError, match="selection context changed after construction"):
        _ = offset.one_side_cost_estimate
    with pytest.raises(ValueError, match="result manifest changed after construction"):
        result.canonical_payload()
    with pytest.raises(ValueError, match="result manifest changed after construction"):
        _ = result.result_digest


def test_result_rejects_coordinated_valid_reference_set_and_offset_replacement() -> None:
    manifest = _manifest()
    first = replay_saved_event(_reference_set(), manifest)
    changed = _observation(1, suffix="different", value=Decimal("200.01"))
    second = replay_saved_event(_reference_set({1: (changed,)}), manifest)
    assert second.manifest is first.manifest
    assert second.offsets[0].eligible_observation is changed

    object.__setattr__(first, "_reference_set", second.reference_set)
    object.__setattr__(first, "_offsets", second.offsets)

    with pytest.raises(ValueError, match="result reference_set identity changed"):
        first.validate()
    with pytest.raises(ValueError, match="result reference_set identity changed"):
        _ = first.manifest
    with pytest.raises(ValueError, match="result reference_set identity changed"):
        _ = first.reference_set
    with pytest.raises(ValueError, match="result reference_set identity changed"):
        _ = first.offsets
    with pytest.raises(ValueError, match="result reference_set identity changed"):
        _ = first.offsets[0].eligible_observation
    with pytest.raises(ValueError, match="result reference_set identity changed"):
        _ = first.offsets[0].one_side_cost_estimate
    with pytest.raises(ValueError, match="result reference_set identity changed"):
        first.canonical_payload()
    with pytest.raises(ValueError, match="result reference_set identity changed"):
        _ = first.result_digest


def test_result_rejects_valid_offsets_replacement_for_the_same_exact_inputs() -> None:
    manifest = _manifest()
    reference_set = _reference_set()
    first = replay_saved_event(reference_set, manifest)
    second = replay_saved_event(reference_set, manifest)
    assert second.offsets == first.offsets
    assert second.offsets is not first.offsets

    object.__setattr__(first, "_offsets", second.offsets)

    with pytest.raises(ValueError, match="result offsets identity changed"):
        first.validate()
    with pytest.raises(ValueError, match="result offsets identity changed"):
        first.canonical_payload()
    with pytest.raises(ValueError, match="result offsets identity changed"):
        _ = first.result_digest


def test_result_rejects_coordinated_nested_valid_history_rewrite() -> None:
    manifest = _manifest()
    first = replay_saved_event(_reference_set(), manifest)
    authoritative_reference_set = first.reference_set
    authoritative_offsets = first.offsets
    changed = _observation(1, suffix="different", value=Decimal("200.01"))
    second = replay_saved_event(_reference_set({1: (changed,)}), manifest)

    object.__setattr__(
        authoritative_reference_set,
        "observations",
        second.reference_set.observations,
    )
    for authoritative_offset, replacement_offset in zip(
        authoritative_offsets,
        second.offsets,
        strict=True,
    ):
        object.__setattr__(
            authoritative_offset,
            "selection_context",
            replacement_offset.selection_context,
        )
        object.__setattr__(
            authoritative_offset,
            "decisions",
            replacement_offset.decisions,
        )

    with pytest.raises(ValueError, match="result reference_set changed after construction"):
        first.validate()
    with pytest.raises(ValueError, match="result reference_set changed after construction"):
        _ = first.manifest
    with pytest.raises(ValueError, match="result reference_set changed after construction"):
        _ = first.reference_set
    with pytest.raises(ValueError, match="result reference_set changed after construction"):
        _ = first.offsets
    with pytest.raises(ValueError, match="result reference_set changed after construction"):
        first.canonical_payload()
    with pytest.raises(ValueError, match="result reference_set changed after construction"):
        _ = first.result_digest


def test_retained_children_reject_authoritative_parent_graph_mutation() -> None:
    result = replay_saved_event(_reference_set(), _manifest())
    authoritative_reference_set = result.reference_set
    retained_offset = result.offsets[0]
    retained_context = retained_offset.selection_context
    retained_decision = retained_offset.decisions[0]
    retained_observation = retained_offset.eligible_observation
    retained_cost = retained_offset.one_side_cost_estimate
    parent_guard = retained_offset._parent_integrity_guard
    assert retained_observation is not None
    assert retained_cost is not None
    assert parent_guard is not None
    assert parent_guard is retained_context._parent_integrity_guard
    assert parent_guard is retained_decision._parent_integrity_guard
    assert not hasattr(parent_guard, "__dict__")
    with pytest.raises(FrozenInstanceError):
        parent_guard._offsets = ()  # type: ignore[misc]
    assert retained_decision.eligible is True
    assert retained_decision.cost_estimate is retained_cost

    object.__setattr__(authoritative_reference_set.event_id, "value", "mutated-event")

    with pytest.raises(ValueError, match="same event"):
        result.validate()
    with pytest.raises(ValueError, match="parent result reference_set content changed"):
        _ = retained_offset.eligible_observation
    with pytest.raises(ValueError, match="parent result reference_set content changed"):
        _ = retained_offset.one_side_cost_estimate
    with pytest.raises(ValueError, match="parent result reference_set content changed"):
        _ = retained_decision.eligible
    with pytest.raises(ValueError, match="parent result reference_set content changed"):
        _ = retained_decision.cost_estimate


def test_result_and_retained_children_reject_equal_content_nested_identity_substitution() -> None:
    result = replay_saved_event(_reference_set(), _manifest())
    manifest = result.manifest
    authoritative_reference_set = result.reference_set
    authoritative_offsets = result.offsets
    retained_offset = authoritative_offsets[0]
    retained_context = retained_offset.selection_context
    retained_decision = retained_offset.decisions[0]
    original_observations = authoritative_reference_set.observations
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    golden_payload = result.canonical_payload()
    golden_digest = result.result_digest
    assert golden_digest == fixture["expected_result_digest"]

    replacement_observations = tuple(replace(observation) for observation in original_observations)
    replacement_graphs: list[
        tuple[DelayReplaySelectionContext, tuple[DelayReplayDecision, ...]]
    ] = []
    for offset in authoritative_offsets:
        observations = tuple(
            observation
            for observation in replacement_observations
            if observation.delay_seconds == offset.delay_seconds
        )
        replacement_context = DelayReplaySelectionContext(manifest, observations)
        replacement_decisions = tuple(
            DelayReplayDecision(
                replacement_observation,
                original_decision.exclusions,
                original_decision.cost_estimate,
                replacement_context,
            )
            for replacement_observation, original_decision in zip(
                observations,
                offset.decisions,
                strict=True,
            )
        )
        assert replacement_context == offset.selection_context
        assert replacement_context is not offset.selection_context
        replacement_context.validate()
        assert replacement_decisions == offset.decisions
        assert all(
            replacement is not original
            for replacement, original in zip(
                replacement_decisions,
                offset.decisions,
                strict=True,
            )
        )
        assert tuple(decision.eligible for decision in replacement_decisions) == tuple(
            decision.eligible for decision in offset.decisions
        )
        assert tuple(decision.cost_estimate for decision in replacement_decisions) == tuple(
            decision.cost_estimate for decision in offset.decisions
        )
        replacement_graphs.append((replacement_context, replacement_decisions))

    assert all(
        replacement is not original
        for replacement, original in zip(
            replacement_observations,
            original_observations,
            strict=True,
        )
    )
    object.__setattr__(
        authoritative_reference_set,
        "observations",
        replacement_observations,
    )
    for offset, (replacement_context, replacement_decisions) in zip(
        authoritative_offsets,
        replacement_graphs,
        strict=True,
    ):
        object.__setattr__(offset, "selection_context", replacement_context)
        object.__setattr__(offset, "decisions", replacement_decisions)

    assert result._reference_set is authoritative_reference_set
    assert result._offsets is authoritative_offsets
    assert result._current_reference_set_content_digest() == result._reference_set_content_digest
    assert result._current_offsets_content_digest() == result._offsets_content_digest
    assert result._manifest.manifest_digest == golden_payload["manifest_digest"]

    with pytest.raises(ValueError, match=r"parent result .*graph identity changed"):
        result.validate()
    with pytest.raises(ValueError, match=r"parent result .*graph identity changed"):
        _ = result.offsets
    with pytest.raises(ValueError, match=r"parent result .*graph identity changed"):
        result.canonical_payload()
    with pytest.raises(ValueError, match=r"parent result .*graph identity changed"):
        _ = result.result_digest
    with pytest.raises(ValueError, match=r"parent result .*graph identity changed"):
        _ = retained_offset.eligible_observation
    with pytest.raises(ValueError, match=r"parent result .*graph identity changed"):
        _ = retained_offset.one_side_cost_estimate
    with pytest.raises(ValueError, match=r"parent result .*graph identity changed"):
        retained_context.validate()
    with pytest.raises(ValueError, match=r"parent result .*graph identity changed"):
        _ = retained_decision.eligible
    with pytest.raises(ValueError, match=r"parent result .*graph identity changed"):
        _ = retained_decision.cost_estimate


def test_result_rejects_forged_exclusions_and_cost_policy() -> None:
    result = replay_saved_event(_reference_set(), _manifest())
    forged_decision = result.offsets[0].decisions[0]
    object.__setattr__(
        forged_decision,
        "exclusions",
        (DelayReplayExclusion.OBSERVATION_INCOMPLETE,),
    )
    object.__setattr__(forged_decision, "_cost_estimate", None)
    with pytest.raises(ValueError, match="exact manifest-derived exclusions"):
        result.validate()

    result = replay_saved_event(_reference_set(), _manifest())
    first_decision = result.offsets[0].decisions[0]
    wrong_policy = OneSideCostPolicy(
        VersionRef("different-cost-v1"),
        Decimal("8"),
        Decimal("0.02"),
    )
    assert first_decision.observation.reference_value is not None
    object.__setattr__(
        first_decision,
        "_cost_estimate",
        wrong_policy.estimate(first_decision.observation.reference_value),
    )
    with pytest.raises(ValueError, match="manifest policy"):
        result.validate()
