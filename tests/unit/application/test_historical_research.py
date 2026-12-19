"""Financially sensitive deterministic scanner and baseline simulation regressions."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from ai_trading_lab.application.historical_fixtures import (
    HistoricalFixtureSet,
    build_synthetic_fixture_set,
)
from ai_trading_lab.application.historical_research import (
    ScannerRun,
    _period_returns,
    _query_at_session_close,
    _query_at_session_open,
    run_five_session_baseline_backtest,
    scan_momentum_relative_volume,
)
from ai_trading_lab.domain.data import (
    Availability,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    PointInTimeQuery,
    QualityAssessment,
    QualityFinding,
    QualitySeverity,
    QualityStatus,
    RevisionConflictKind,
    RevisionKind,
    RevisionMetadata,
)
from ai_trading_lab.domain.historical import (
    ConflictCriticality,
    CriticalInstrumentConflict,
    DailyBar,
    HistoricalSnapshot,
    select_corporate_actions_at,
    select_daily_bars_at,
    select_universe_memberships_at,
)
from ai_trading_lab.domain.identifiers import (
    ConflictId,
    InstrumentId,
    UniverseMembershipLineageId,
    VersionRef,
)
from ai_trading_lab.domain.temporal import TimestampQuality, UtcTimestamp


def _final_query() -> tuple[HistoricalFixtureSet, PointInTimeQuery]:
    fixture = build_synthetic_fixture_set()
    return fixture, PointInTimeQuery(fixture.query, fixture.sessions[-1].closes_at)


def _snapshot_with_bar_count(
    fixture: HistoricalFixtureSet, bars: tuple[DailyBar, ...]
) -> HistoricalSnapshot:
    return replace(
        fixture.snapshot,
        manifest=replace(fixture.manifest, bar_count=len(bars)),
        bars=bars,
    )


def _late_evidence(
    fixture: HistoricalFixtureSet, at: UtcTimestamp
) -> tuple[KnowledgeTimeline, RevisionMetadata]:
    availability = Availability(at, TimestampQuality.KNOWN, at)
    knowledge = KnowledgeTimeline(availability, at, at)
    revision = RevisionMetadata(
        RevisionKind.CORRECTION,
        VersionRef("m3-late-correction-v1"),
        VersionRef("version-synthetic-m3"),
        at,
    )
    return knowledge, revision


def _snapshot_with_conflict_visible_at(
    fixture: HistoricalFixtureSet, at: UtcTimestamp, instrument_id: InstrumentId
) -> HistoricalSnapshot:
    availability = Availability(at, TimestampQuality.KNOWN, at)
    knowledge = KnowledgeTimeline(availability, at, at)
    conflict = replace(
        fixture.observation_conflicts[0],
        conflict_id=ConflictId(f"synthetic-{instrument_id.value}-late-conflict"),
        detail="Synthetic conflict used to verify fill-time abstention.",
        knowledge=knowledge,
        revision=RevisionMetadata(
            RevisionKind.ORIGINAL,
            VersionRef(f"m3-{instrument_id.value}-late-conflict-v1"),
            None,
            at,
        ),
        affected_instrument_ids=(instrument_id,),
    )
    return replace(
        fixture.snapshot,
        observation_conflicts=(*fixture.observation_conflicts, conflict),
        critical_conflicts=(
            *fixture.snapshot.critical_conflicts,
            CriticalInstrumentConflict(
                instrument_id, conflict.conflict_id, ConflictCriticality.CRITICAL
            ),
        ),
    )


def _rejected_action_quality(status: QualityStatus) -> QualityAssessment:
    severity = (
        QualitySeverity.ERROR if status is QualityStatus.QUARANTINED else QualitySeverity.WARNING
    )
    return QualityAssessment(
        status,
        (
            QualityFinding(
                f"synthetic-{status.value}-action",
                severity,
                "Synthetic action quality rejection used to exercise deterministic abstention.",
            ),
        ),
    )


def _snapshot_with_rejected_action(
    fixture: HistoricalFixtureSet, action_id: str, status: QualityStatus
) -> HistoricalSnapshot:
    action = next(action for action in fixture.actions if action.action_id == action_id)
    memberships = fixture.memberships
    if action.instrument.instrument_id == InstrumentId("eee"):
        memberships = tuple(
            replace(membership, effective_until=None)
            if membership.instrument.instrument_id == InstrumentId("eee")
            else membership
            for membership in memberships
        )
    return replace(
        fixture.snapshot,
        actions=tuple(
            replace(candidate, quality=_rejected_action_quality(status))
            if candidate.action_id == action_id
            else candidate
            for candidate in fixture.actions
        ),
        memberships=memberships,
    )


def test_scanner_uses_snapshot_conflicts_split_adjusted_momentum_and_stable_ranking() -> None:
    fixture, query = _final_query()
    scan = scan_momentum_relative_volume(
        snapshot=fixture.snapshot, query=query, as_of_session=fixture.sessions[-1].session_date
    )

    assert [candidate.symbol for candidate in scan.candidates] == [
        "AAA",
        "CCC",
        "DDD",
        "NEW",
        "SPY_SYN",
    ]
    assert [candidate.rank for candidate in scan.candidates] == [1, 2, 3, 4, 5]
    assert scan.candidates[0].momentum == Decimal("0.089285714285714285714285714")
    assert scan.candidates[0].relative_volume > Decimal("1")
    assert scan.candidates[0].trailing_median_dollar_volume >= Decimal("10000000")
    assert scan.candidates[0].scanner_version == scan.scanner_version
    assert scan.data_version == fixture.manifest.data_version
    assert scan.snapshot_digest != fixture.manifest.digest
    assert {candidate.snapshot_digest for candidate in scan.candidates} == {scan.snapshot_digest}
    assert (InstrumentId("bbb"), "unresolved critical data conflict") in {
        (item.instrument_id, item.reason) for item in scan.exclusions
    }


def test_revision_selection_replaces_visible_bars_and_actions_without_lookahead() -> None:
    fixture, final_query = _final_query()
    target = fixture.sessions[60]
    correction_at = fixture.sessions[55].closes_at
    knowledge, revision = _late_evidence(fixture, correction_at)
    original_bar = next(
        bar
        for bar in fixture.bars
        if bar.instrument.instrument_id == InstrumentId("aaa")
        and bar.session_date == target.session_date
    )
    corrected_bar = replace(
        original_bar,
        close=original_bar.close + Decimal("10"),
        high=original_bar.high + Decimal("10"),
        knowledge=knowledge,
        revision=revision,
    )
    original_action = next(
        action
        for action in fixture.actions
        if action.instrument.instrument_id == InstrumentId("aaa")
    )
    corrected_action = replace(
        original_action,
        split_ratio=Decimal("3"),
        knowledge=knowledge,
        revision=replace(
            revision,
            version_id=VersionRef("m3-action-correction-for-pit-v1"),
            predecessor_version_id=original_action.revision.version_id,
        ),
    )
    corrected = replace(
        fixture.snapshot,
        manifest=replace(fixture.manifest, bar_count=len(fixture.bars) + 1),
        bars=(*fixture.bars, corrected_bar),
        actions=(*fixture.actions, corrected_action),
    )
    before = UtcTimestamp(correction_at.value - timedelta(seconds=1))
    before_query = PointInTimeQuery(
        KnowledgeCutoffs(before, before, before, before, before), target.closes_at
    )

    assert (
        next(
            bar.close
            for bar in select_daily_bars_at(corrected.bars, before_query)
            if bar.instrument.instrument_id == InstrumentId("aaa")
            and bar.session_date == target.session_date
        )
        == original_bar.close
    )
    assert (
        next(
            bar.close
            for bar in select_daily_bars_at(corrected.bars, final_query)
            if bar.instrument.instrument_id == InstrumentId("aaa")
            and bar.session_date == target.session_date
        )
        == corrected_bar.close
    )
    assert (
        next(
            action
            for action in select_corporate_actions_at(corrected.actions, before_query)
            if action.action_id == original_action.action_id
        )
        == original_action
    )
    assert any(
        action == corrected_action
        for action in select_corporate_actions_at(corrected.actions, final_query)
    )

    before_scan = scan_momentum_relative_volume(
        snapshot=corrected, query=before_query, as_of_session=target.session_date
    )
    visible_scan = scan_momentum_relative_volume(
        snapshot=corrected, query=final_query, as_of_session=target.session_date
    )
    before_aaa = next(
        candidate
        for candidate in before_scan.candidates
        if candidate.instrument.instrument_id == InstrumentId("aaa")
    )
    visible_aaa = next(
        candidate
        for candidate in visible_scan.candidates
        if candidate.instrument.instrument_id == InstrumentId("aaa")
    )
    assert before_aaa.close == original_bar.close
    assert visible_aaa.close == corrected_bar.close
    assert before_aaa.momentum != visible_aaa.momentum


def test_independent_cutoffs_preserve_orphan_topology_and_force_research_abstention() -> None:
    fixture, _ = _final_query()
    bar = next(
        value
        for value in fixture.bars
        if value.instrument.instrument_id == InstrumentId("aaa")
        and value.session_date == fixture.sessions[40].session_date
    )
    action = next(
        value for value in fixture.actions if value.instrument.instrument_id == InstrumentId("aaa")
    )
    membership = next(
        value
        for value in fixture.memberships
        if value.instrument.instrument_id == InstrumentId("aaa")
    )
    correction_source_at = fixture.sessions[49].closes_at
    retraction_source_at = UtcTimestamp(correction_source_at.value + timedelta(minutes=1))
    original_source_at = UtcTimestamp(correction_source_at.value + timedelta(minutes=2))
    correction_revision_at = UtcTimestamp(correction_source_at.value + timedelta(minutes=3))
    retraction_revision_at = UtcTimestamp(correction_source_at.value + timedelta(minutes=4))

    def knowledge_at(source_at: UtcTimestamp, recorded_at: UtcTimestamp) -> KnowledgeTimeline:
        return KnowledgeTimeline(
            Availability(source_at, TimestampQuality.KNOWN, source_at), source_at, recorded_at
        )

    original_knowledge = knowledge_at(original_source_at, original_source_at)
    correction_knowledge = knowledge_at(correction_source_at, correction_revision_at)
    retraction_knowledge = knowledge_at(retraction_source_at, retraction_revision_at)

    original_bar = replace(
        bar,
        knowledge=original_knowledge,
        revision=replace(bar.revision, revision_available_at=original_source_at),
    )
    corrected_bar = replace(
        original_bar,
        close=original_bar.close + Decimal("1"),
        high=original_bar.high + Decimal("1"),
        knowledge=correction_knowledge,
        revision=RevisionMetadata(
            RevisionKind.CORRECTION,
            VersionRef("m3-independent-bar-correction-v1"),
            original_bar.revision.version_id,
            correction_revision_at,
        ),
    )
    retracted_bar = replace(
        corrected_bar,
        knowledge=retraction_knowledge,
        revision=RevisionMetadata(
            RevisionKind.RETRACTION,
            VersionRef("m3-independent-bar-retraction-v1"),
            corrected_bar.revision.version_id,
            retraction_revision_at,
        ),
    )

    original_action = replace(
        action,
        knowledge=original_knowledge,
        revision=replace(action.revision, revision_available_at=original_source_at),
    )
    corrected_action = replace(
        original_action,
        split_ratio=Decimal("3"),
        knowledge=correction_knowledge,
        revision=RevisionMetadata(
            RevisionKind.CORRECTION,
            VersionRef("m3-independent-action-correction-v1"),
            original_action.revision.version_id,
            correction_revision_at,
        ),
    )
    retracted_action = replace(
        corrected_action,
        knowledge=retraction_knowledge,
        revision=RevisionMetadata(
            RevisionKind.RETRACTION,
            VersionRef("m3-independent-action-retraction-v1"),
            corrected_action.revision.version_id,
            retraction_revision_at,
        ),
    )

    original_membership = replace(
        membership,
        knowledge=original_knowledge,
        revision=replace(membership.revision, revision_available_at=original_source_at),
    )
    corrected_membership = replace(
        original_membership,
        knowledge=correction_knowledge,
        revision=RevisionMetadata(
            RevisionKind.CORRECTION,
            VersionRef("m3-independent-membership-correction-v1"),
            original_membership.revision.version_id,
            correction_revision_at,
        ),
    )
    retracted_membership = replace(
        corrected_membership,
        knowledge=retraction_knowledge,
        revision=RevisionMetadata(
            RevisionKind.RETRACTION,
            VersionRef("m3-independent-membership-retraction-v1"),
            corrected_membership.revision.version_id,
            retraction_revision_at,
        ),
    )
    snapshot = replace(
        fixture.snapshot,
        manifest=replace(fixture.manifest, bar_count=len(fixture.bars) + 2),
        bars=(
            *(value for value in fixture.bars if value is not bar),
            original_bar,
            corrected_bar,
            retracted_bar,
        ),
        actions=(
            *(value for value in fixture.actions if value is not action),
            original_action,
            corrected_action,
            retracted_action,
        ),
        memberships=(
            *(value for value in fixture.memberships if value is not membership),
            original_membership,
            corrected_membership,
            retracted_membership,
        ),
    )
    correction_only_query = PointInTimeQuery(
        KnowledgeCutoffs(
            correction_source_at,
            retraction_revision_at,
            retraction_revision_at,
            retraction_revision_at,
            retraction_revision_at,
        ),
        fixture.sessions[-1].closes_at,
    )
    retraction_without_original_query = PointInTimeQuery(
        KnowledgeCutoffs(
            retraction_source_at,
            retraction_revision_at,
            retraction_revision_at,
            retraction_revision_at,
            retraction_revision_at,
        ),
        fixture.sessions[-1].closes_at,
    )

    for query in (correction_only_query, retraction_without_original_query):
        bars = select_daily_bars_at(snapshot.bars, query)
        actions = select_corporate_actions_at(snapshot.actions, query)
        memberships = select_universe_memberships_at(
            snapshot.memberships, query, fixture.sessions[-1].session_date
        )
        assert not any(
            value.instrument.instrument_id == InstrumentId("aaa")
            and value.session_date == bar.session_date
            for value in bars.bars
        )
        assert not any(value.action_id == action.action_id for value in actions.actions)
        assert not any(
            value.instrument.instrument_id == InstrumentId("aaa")
            for value in memberships.memberships
        )
        assert [conflict.kind for conflict in bars.unresolved_conflicts] == [
            RevisionConflictKind.MISSING_PREDECESSOR
        ]
        assert [conflict.kind for conflict in actions.unresolved_conflicts] == [
            RevisionConflictKind.MISSING_PREDECESSOR
        ]
        assert [conflict.kind for conflict in memberships.topology_conflicts] == [
            RevisionConflictKind.MISSING_PREDECESSOR
        ]

    scan = scan_momentum_relative_volume(
        snapshot=snapshot,
        query=correction_only_query,
        as_of_session=fixture.sessions[-1].session_date,
    )
    backtest = run_five_session_baseline_backtest(snapshot=snapshot, query=correction_only_query)

    assert (InstrumentId("aaa"), "visible revision topology conflict") in {
        (exclusion.instrument_id, exclusion.reason) for exclusion in scan.exclusions
    }
    assert any(
        "aaa:visible revision topology conflict" in reason for reason in backtest.result.exclusions
    )


def test_scanner_and_backtest_bind_full_snapshot_content_not_only_manifest_metadata() -> None:
    fixture, query = _final_query()
    first = fixture.bars[0]
    changed_bar = replace(first, close=first.close + Decimal("1"), high=first.high + Decimal("1"))
    changed = replace(fixture.snapshot, bars=(changed_bar, *fixture.bars[1:]))

    original_scan = scan_momentum_relative_volume(
        snapshot=fixture.snapshot, query=query, as_of_session=fixture.sessions[-1].session_date
    )
    changed_scan = scan_momentum_relative_volume(
        snapshot=changed, query=query, as_of_session=fixture.sessions[-1].session_date
    )
    original_backtest = run_five_session_baseline_backtest(snapshot=fixture.snapshot, query=query)
    changed_backtest = run_five_session_baseline_backtest(snapshot=changed, query=query)

    assert changed.manifest.digest == fixture.manifest.digest
    assert changed_scan.snapshot_digest != original_scan.snapshot_digest
    assert {candidate.snapshot_digest for candidate in changed_scan.candidates} == {
        changed_scan.snapshot_digest
    }
    assert changed_backtest.result.snapshot_digest != original_backtest.result.snapshot_digest


def test_scanner_canonicalizes_same_session_split_order_for_momentum_and_ranking() -> None:
    fixture, query = _final_query()
    original_split = next(
        action for action in fixture.actions if action.action_id == "synthetic-split-aaa"
    )
    replacement_actions = tuple(
        action for action in fixture.actions if action.action_id != original_split.action_id
    )
    two_times_split = replace(
        original_split,
        action_id="z-split-2x",
        split_ratio=Decimal("2"),
    )
    three_times_split = replace(
        original_split,
        action_id="a-split-3x",
        split_ratio=Decimal("3"),
    )
    scans = tuple(
        scan_momentum_relative_volume(
            snapshot=replace(
                fixture.snapshot,
                actions=(*replacement_actions, *split_actions),
            ),
            query=query,
            as_of_session=fixture.sessions[45].session_date,
        )
        for split_actions in (
            (two_times_split, three_times_split),
            (three_times_split, two_times_split),
        )
    )

    expected_momentum = (
        Decimal("56.25") / (Decimal("102.50") / Decimal("3") / Decimal("2"))
    ) - Decimal("1")
    assert expected_momentum == Decimal("2.292682926829268292682926828")
    assert scans[0].candidates == scans[1].candidates
    assert (
        scans[0].candidates[0].instrument.instrument_id,
        scans[0].candidates[0].momentum,
        scans[0].candidates[0].rank,
    ) == (InstrumentId("aaa"), expected_momentum, 1)


@pytest.mark.parametrize(
    ("action_id", "status"),
    (
        pytest.param("synthetic-split-aaa", QualityStatus.QUARANTINED, id="quarantined-split"),
        pytest.param("synthetic-split-aaa", QualityStatus.UNCERTAIN, id="uncertain-split"),
        pytest.param(
            "synthetic-dividend-ddd", QualityStatus.QUARANTINED, id="quarantined-dividend"
        ),
        pytest.param("synthetic-dividend-ddd", QualityStatus.UNCERTAIN, id="uncertain-dividend"),
        pytest.param(
            "synthetic-delisting-eee", QualityStatus.QUARANTINED, id="quarantined-delisting"
        ),
        pytest.param("synthetic-delisting-eee", QualityStatus.UNCERTAIN, id="uncertain-delisting"),
    ),
)
def test_scanner_excludes_visible_quality_rejected_corporate_actions(
    action_id: str, status: QualityStatus
) -> None:
    fixture, query = _final_query()
    action = next(action for action in fixture.actions if action.action_id == action_id)
    snapshot = _snapshot_with_rejected_action(fixture, action_id, status)

    scan = scan_momentum_relative_volume(
        snapshot=snapshot, query=query, as_of_session=fixture.sessions[-1].session_date
    )

    reason = f"corporate action quality gate abstention: {action.kind.value} ({status.value})"
    assert action.instrument.instrument_id not in {
        candidate.instrument.instrument_id for candidate in scan.candidates
    }
    assert (
        action.instrument.instrument_id,
        reason,
        status,
    ) in {
        (exclusion.instrument_id, exclusion.reason, exclusion.quality_status)
        for exclusion in scan.exclusions
    }
    assert f"{action.instrument.instrument_id.value}: {reason}" in scan.quality_warnings


def test_scanner_excludes_every_instrument_mapped_to_a_visible_unresolved_conflict() -> None:
    fixture, query = _final_query()
    conflict = replace(
        fixture.observation_conflicts[0],
        affected_instrument_ids=(InstrumentId("bbb"), InstrumentId("aaa")),
    )
    snapshot = replace(
        fixture.snapshot,
        observation_conflicts=(conflict,),
        critical_conflicts=(
            CriticalInstrumentConflict(
                InstrumentId("bbb"), conflict.conflict_id, ConflictCriticality.CRITICAL
            ),
            CriticalInstrumentConflict(
                InstrumentId("aaa"), conflict.conflict_id, ConflictCriticality.CRITICAL
            ),
        ),
    )

    scan = scan_momentum_relative_volume(
        snapshot=snapshot, query=query, as_of_session=fixture.sessions[-1].session_date
    )

    excluded = {item.instrument_id for item in scan.exclusions}
    candidate_ids = {item.instrument.instrument_id for item in scan.candidates}
    assert {InstrumentId("aaa"), InstrumentId("bbb")} <= excluded
    assert not {InstrumentId("aaa"), InstrumentId("bbb")} & candidate_ids


def test_scanner_rejects_pre_close_query_and_resolves_old_then_new_symbol_by_session() -> None:
    fixture, final_query = _final_query()
    with pytest.raises(ValueError, match="must not precede"):
        scan_momentum_relative_volume(
            snapshot=fixture.snapshot,
            query=PointInTimeQuery(fixture.query, fixture.sessions[-1].opens_at),
            as_of_session=fixture.sessions[-1].session_date,
        )
    old_scan = scan_momentum_relative_volume(
        snapshot=fixture.snapshot,
        query=final_query,
        as_of_session=fixture.sessions[34].session_date,
    )
    new_scan = scan_momentum_relative_volume(
        snapshot=fixture.snapshot,
        query=final_query,
        as_of_session=fixture.sessions[35].session_date,
    )
    assert (
        next(
            item.symbol
            for item in old_scan.candidates
            if item.instrument.instrument_id == InstrumentId("renamed")
        )
        == "OLD"
    )
    assert (
        next(
            item.symbol
            for item in new_scan.candidates
            if item.instrument.instrument_id == InstrumentId("renamed")
        )
        == "NEW"
    )


def test_direct_scanner_caps_late_query_cutoffs_and_backtest_uses_same_signal_query() -> None:
    fixture, query = _final_query()
    signal = fixture.sessions[30]
    capped_query = _query_at_session_close(query, signal)
    assert capped_query.effective_at == signal.closes_at
    assert capped_query.knowledge_cutoffs == KnowledgeCutoffs(
        signal.closes_at,
        signal.closes_at,
        signal.closes_at,
        signal.closes_at,
        signal.closes_at,
    )
    before = scan_momentum_relative_volume(
        snapshot=fixture.snapshot, query=query, as_of_session=signal.session_date
    )
    assert next(
        item.momentum
        for item in before.candidates
        if item.instrument.instrument_id == InstrumentId("aaa")
    ) == Decimal("0.105263157894736842105263158")
    late_at = UtcTimestamp(signal.closes_at.value + timedelta(days=2))
    late_knowledge, late_revision = _late_evidence(fixture, late_at)
    late_action = replace(
        fixture.actions[0],
        effective_session=fixture.sessions[25].session_date,
        knowledge=late_knowledge,
        revision=late_revision,
        quality=_rejected_action_quality(QualityStatus.UNCERTAIN),
    )
    original_bar = next(
        bar
        for bar in fixture.bars
        if bar.instrument.instrument_id == InstrumentId("aaa")
        and bar.session_date == fixture.sessions[25].session_date
    )
    late_bad_revision = replace(
        original_bar,
        knowledge=late_knowledge,
        revision=late_revision,
        quality=QualityAssessment(
            QualityStatus.UNCERTAIN,
            (QualityFinding("late-quality", QualitySeverity.WARNING, "Late correction."),),
        ),
    )
    changed_snapshot = replace(
        fixture.snapshot,
        manifest=replace(fixture.manifest, bar_count=len(fixture.bars) + 1),
        bars=(*fixture.bars, late_bad_revision),
        actions=(*fixture.actions, late_action),
    )
    after = scan_momentum_relative_volume(
        snapshot=changed_snapshot, query=query, as_of_session=signal.session_date
    )
    assert [
        (
            item.instrument.instrument_id,
            item.symbol,
            item.momentum,
            item.relative_volume,
            item.close,
            item.trailing_median_dollar_volume,
            item.rank,
            item.eligibility,
            item.quality_status,
        )
        for item in after.candidates
    ] == [
        (
            item.instrument.instrument_id,
            item.symbol,
            item.momentum,
            item.relative_volume,
            item.close,
            item.trailing_median_dollar_volume,
            item.rank,
            item.eligibility,
            item.quality_status,
        )
        for item in before.candidates
    ]
    assert (
        after.as_of_session,
        after.effective_at,
        after.exclusions,
        after.configuration,
        after.quality_warnings,
    ) == (
        before.as_of_session,
        before.effective_at,
        before.exclusions,
        before.configuration,
        before.quality_warnings,
    )
    action_snapshot = replace(fixture.snapshot, actions=(*fixture.actions, late_action))
    replay = run_five_session_baseline_backtest(snapshot=action_snapshot, query=query)
    replay_scan = replay.scans[2]
    assert replay_scan.as_of_session == signal.session_date
    assert [
        (item.instrument.instrument_id, item.symbol, item.momentum, item.relative_volume)
        for item in replay_scan.candidates
    ] == [
        (item.instrument.instrument_id, item.symbol, item.momentum, item.relative_volume)
        for item in before.candidates
    ]


def test_membership_correction_is_visible_only_when_known_without_scanner_or_backtest_leakage() -> (
    None
):
    fixture, final_query = _final_query()
    final_session = fixture.sessions[-1]
    membership = next(
        value
        for value in fixture.memberships
        if value.instrument.instrument_id == InstrumentId("eee")
    )
    correction_at = fixture.sessions[62].closes_at
    knowledge, revision = _late_evidence(fixture, correction_at)
    correction = replace(
        membership,
        effective_until=None,
        knowledge=knowledge,
        revision=revision,
    )
    corrected_snapshot = replace(
        fixture.snapshot,
        memberships=(*fixture.memberships, correction),
    )
    before_correction = UtcTimestamp(correction_at.value - timedelta(seconds=1))
    unavailable_query = PointInTimeQuery(
        KnowledgeCutoffs(
            before_correction,
            before_correction,
            before_correction,
            before_correction,
            before_correction,
        ),
        final_session.closes_at,
    )

    unavailable_scan = scan_momentum_relative_volume(
        snapshot=corrected_snapshot,
        query=unavailable_query,
        as_of_session=final_session.session_date,
    )
    visible_scan = scan_momentum_relative_volume(
        snapshot=corrected_snapshot,
        query=final_query,
        as_of_session=final_session.session_date,
    )

    assert InstrumentId("eee") not in {
        candidate.instrument.instrument_id for candidate in unavailable_scan.candidates
    }
    assert (InstrumentId("eee"), "not in the point-in-time universe") in {
        (exclusion.instrument_id, exclusion.reason) for exclusion in unavailable_scan.exclusions
    }
    assert InstrumentId("eee") in {
        candidate.instrument.instrument_id for candidate in visible_scan.candidates
    }

    baseline = run_five_session_baseline_backtest(snapshot=fixture.snapshot, query=final_query)
    corrected = run_five_session_baseline_backtest(snapshot=corrected_snapshot, query=final_query)

    def scan_semantics(scan: ScannerRun) -> object:
        return (
            scan.as_of_session,
            tuple(
                (
                    candidate.instrument,
                    candidate.symbol,
                    candidate.momentum,
                    candidate.relative_volume,
                    candidate.close,
                    candidate.trailing_median_dollar_volume,
                    candidate.rank,
                )
                for candidate in scan.candidates
            ),
            scan.exclusions,
            scan.quality_warnings,
        )

    assert [scan_semantics(scan) for scan in corrected.scans] == [
        scan_semantics(scan) for scan in baseline.scans
    ]
    assert all(
        scan.snapshot_digest != baseline_scan.snapshot_digest
        for scan, baseline_scan in zip(corrected.scans, baseline.scans, strict=True)
    )


def test_overlapping_membership_lineages_exclude_scanner_and_benchmark_eligibility() -> None:
    fixture, query = _final_query()
    membership = next(
        value
        for value in fixture.memberships
        if value.instrument.instrument_id == InstrumentId("aaa")
    )
    overlapping = replace(
        membership,
        lineage_id=UniverseMembershipLineageId("synthetic-overlap-aaa-membership"),
        revision=replace(
            membership.revision,
            version_id=VersionRef("m3-overlapping-membership-v1"),
        ),
    )
    ambiguous_snapshot = replace(
        fixture.snapshot,
        memberships=(*fixture.memberships, overlapping),
    )

    scan = scan_momentum_relative_volume(
        snapshot=ambiguous_snapshot,
        query=query,
        as_of_session=fixture.sessions[-1].session_date,
    )
    backtest = run_five_session_baseline_backtest(snapshot=ambiguous_snapshot, query=query)

    assert InstrumentId("aaa") not in {
        candidate.instrument.instrument_id for candidate in scan.candidates
    }
    assert (InstrumentId("aaa"), "ambiguous point-in-time universe membership") in {
        (exclusion.instrument_id, exclusion.reason) for exclusion in scan.exclusions
    }
    assert all(
        fill.instrument_id != InstrumentId("aaa")
        for fill in backtest.fills
        if fill.side in {"benchmark_entry", "benchmark_exit"}
    )
    assert any(
        exclusion.endswith("benchmark:aaa:ambiguous point-in-time universe membership")
        for exclusion in backtest.result.exclusions
    )


def test_non_overlapping_membership_reentry_remains_selectable_as_a_distinct_lineage() -> None:
    fixture, query = _final_query()
    membership = next(
        value
        for value in fixture.memberships
        if value.instrument.instrument_id == InstrumentId("eee")
    )
    reentry = replace(
        membership,
        lineage_id=UniverseMembershipLineageId("synthetic-eee-reentry-membership"),
        effective_from=fixture.sessions[60].session_date,
        effective_until=None,
        revision=replace(
            membership.revision,
            version_id=VersionRef("m3-eee-reentry-membership-v1"),
        ),
    )
    snapshot = replace(
        fixture.snapshot,
        memberships=(*fixture.memberships, reentry),
    )

    scan = scan_momentum_relative_volume(
        snapshot=snapshot,
        query=query,
        as_of_session=fixture.sessions[-1].session_date,
    )

    assert InstrumentId("eee") in {
        candidate.instrument.instrument_id for candidate in scan.candidates
    }
    assert (InstrumentId("eee"), "ambiguous point-in-time universe membership") not in {
        (exclusion.instrument_id, exclusion.reason) for exclusion in scan.exclusions
    }


def test_scanner_abstains_for_quality_delisting_and_missing_window_bar_without_optional_conflict_override() -> (
    None
):
    fixture, query = _final_query()
    final_scan = scan_momentum_relative_volume(
        snapshot=fixture.snapshot, query=query, as_of_session=fixture.sessions[-1].session_date
    )
    assert {(item.instrument_id.value, item.reason) for item in final_scan.exclusions} == {
        ("bbb", "unresolved critical data conflict"),
        ("eee", "not in the point-in-time universe"),
        ("qqq-synthetic", "quality gate abstention"),
    }
    missing_as_of = fixture.sessions[32]
    missing_scan = scan_momentum_relative_volume(
        snapshot=fixture.snapshot,
        query=PointInTimeQuery(fixture.query, missing_as_of.closes_at),
        as_of_session=missing_as_of.session_date,
    )
    assert (InstrumentId("ccc"), "missing bar in required 21-session window") in {
        (item.instrument_id, item.reason) for item in missing_scan.exclusions
    }


def test_backtest_uses_next_open_five_sessions_costs_dividends_and_explicit_audit_contract() -> (
    None
):
    fixture, query = _final_query()
    backtest = run_five_session_baseline_backtest(snapshot=fixture.snapshot, query=query)
    result = backtest.result
    assert result.cost_model_version.value == "m3-all-in-15bp-per-side-v1"
    assert "not a profitability claim" in result.experimental_label
    assert result.trade_count > 0
    assert result.fill_count == len(backtest.fills)
    assert result.configuration[-2] == "benchmark=point_in_time_equal_weight_same_dates_and_costs"
    assert (
        result.configuration[-1]
        == "unexited_positions=withhold_affected_aggregate_statistics_and_count_entry_turnover"
    )
    assert result.exclusions and result.scanner_version.value == "m3-momentum-rvol-v2"
    filled_entries = [
        fill for fill in backtest.fills if fill.side == "entry" and fill.status == "filled"
    ]
    filled_exits = [
        fill for fill in backtest.fills if fill.side == "exit" and fill.status == "filled"
    ]
    assert all(
        any(
            entry.instrument_id == exit_fill.instrument_id and entry.at < exit_fill.at
            for entry in filled_entries
        )
        for exit_fill in filled_exits
    )
    assert any(
        fill.cash_dividend == Decimal("0.50") for fill in backtest.fills if fill.status == "filled"
    )
    assert any(
        fill.status == "unavailable" and fill.reason == "delisting makes the exit fill unavailable"
        for fill in backtest.fills
    )
    bbb_benchmark_entries = [
        fill
        for fill in backtest.fills
        if fill.instrument_id == InstrumentId("bbb") and fill.side == "benchmark_entry"
    ]
    assert bbb_benchmark_entries
    assert all(
        fill.status == "unavailable"
        and fill.price is None
        and fill.reason == "unresolved critical data conflict makes the entry fill unavailable"
        for fill in bbb_benchmark_entries
    )
    eee_unexited_fills = [
        fill
        for fill in backtest.fills
        if fill.instrument_id == InstrumentId("eee")
        and fill.side in {"entry", "exit", "benchmark_entry", "benchmark_exit"}
        and fill.session_date
        in {fixture.sessions[56].session_date, fixture.sessions[60].session_date}
    ]
    assert [(fill.side, fill.status, fill.price, fill.reason) for fill in eee_unexited_fills] == [
        ("entry", "filled", Decimal("133.60"), None),
        ("exit", "unavailable", None, "delisting makes the exit fill unavailable"),
        ("benchmark_entry", "filled", Decimal("133.60"), None),
        ("benchmark_exit", "unavailable", None, "delisting makes the exit fill unavailable"),
    ]
    assert result.aggregate_status.value == "incomplete_positions"
    assert result.strategy_entry_count == 40
    assert result.trade_count == 39
    assert result.turnover == Decimal("79")
    assert result.strategy_unexited_position_count == 1
    assert result.strategy_unexited_entry_notional == Decimal("133.60")
    assert result.strategy_unexited_entry_cost == Decimal("0.20040")
    assert result.benchmark_entry_count == 56
    assert result.benchmark_trade_count == 55
    assert result.benchmark_turnover == Decimal("111")
    assert result.benchmark_unexited_position_count == 1
    assert result.benchmark_unexited_entry_notional == Decimal("133.60")
    assert result.benchmark_unexited_entry_cost == Decimal("0.20040")
    assert result.strategy_return is None
    assert result.gross_return is None
    assert result.hit_rate is None
    assert result.max_drawdown is None
    assert result.benchmark_return is None
    assert result.benchmark_gross_return is None
    assert (
        "strategy aggregate incomplete: entered-but-unexited positions withhold "
        "strategy return, gross return, hit rate, and drawdown"
    ) in result.warnings
    assert (
        "benchmark aggregate incomplete: entered-but-unexited positions withhold "
        "benchmark net and gross return"
    ) in result.warnings
    with pytest.raises(ValueError, match="strategy statistics must be withheld"):
        replace(result, strategy_return=Decimal("0"))
    with pytest.raises(ValueError, match="benchmark statistics must be withheld"):
        replace(result, benchmark_return=Decimal("0"))


def test_backtest_bounds_sessions_scans_and_fills_to_effective_at() -> None:
    fixture, _ = _final_query()
    cutoff_session = fixture.sessions[26]
    cutoff_query = PointInTimeQuery(fixture.query, cutoff_session.closes_at)

    backtest = run_five_session_baseline_backtest(snapshot=fixture.snapshot, query=cutoff_query)

    assert backtest.result.start_session == fixture.sessions[20].session_date
    assert backtest.result.end_session == cutoff_session.session_date
    assert [scan.as_of_session for scan in backtest.scans] == [fixture.sessions[20].session_date]
    assert backtest.fills
    assert all(scan.effective_at <= cutoff_session.closes_at for scan in backtest.scans)
    assert all(fill.at <= cutoff_session.closes_at for fill in backtest.fills)


def test_backtest_blocks_conflict_newly_visible_at_entry_for_strategy_and_benchmark() -> None:
    fixture, query = _final_query()
    signal_session = fixture.sessions[40]
    entry_session = fixture.sessions[41]
    conflict_at = UtcTimestamp(signal_session.closes_at.value + timedelta(hours=1))
    snapshot = _snapshot_with_conflict_visible_at(fixture, conflict_at, InstrumentId("aaa"))
    signal_query = _query_at_session_close(query, signal_session)
    entry_query = _query_at_session_open(query, entry_session)

    assert conflict_at < entry_session.opens_at
    assert InstrumentId("aaa") not in snapshot.unresolved_critical_instruments(signal_query)
    assert InstrumentId("aaa") in snapshot.unresolved_critical_instruments(entry_query)

    backtest = run_five_session_baseline_backtest(snapshot=snapshot, query=query)
    target_scan = next(
        scan for scan in backtest.scans if scan.as_of_session == signal_session.session_date
    )
    assert InstrumentId("aaa") in {
        candidate.instrument.instrument_id for candidate in target_scan.candidates
    }

    reason = "unresolved critical data conflict makes the entry fill unavailable"
    target_entries = [
        (fill.side, fill.status, fill.price, fill.reason)
        for fill in backtest.fills
        if fill.instrument_id == InstrumentId("aaa")
        and fill.session_date == entry_session.session_date
        and fill.side in {"entry", "benchmark_entry"}
    ]
    assert target_entries == [
        ("entry", "unavailable", None, reason),
        ("benchmark_entry", "unavailable", None, reason),
    ]
    assert f"aaa:{reason}" in backtest.result.exclusions
    assert (
        f"{signal_session.session_date.isoformat()}:benchmark:aaa:{reason}"
        in backtest.result.exclusions
    )


def test_backtest_audits_benchmark_only_conflict_newly_visible_at_entry() -> None:
    fixture, query = _final_query()
    signal_session = fixture.sessions[40]
    entry_session = fixture.sessions[41]
    conflict_at = UtcTimestamp(signal_session.closes_at.value + timedelta(hours=1))
    snapshot = _snapshot_with_conflict_visible_at(fixture, conflict_at, InstrumentId("ccc"))

    backtest = run_five_session_baseline_backtest(snapshot=snapshot, query=query)
    target_scan = next(
        scan for scan in backtest.scans if scan.as_of_session == signal_session.session_date
    )
    assert InstrumentId("ccc") not in {
        candidate.instrument.instrument_id for candidate in target_scan.candidates
    }

    reason = "unresolved critical data conflict makes the entry fill unavailable"
    assert [
        (fill.side, fill.status, fill.price, fill.reason)
        for fill in backtest.fills
        if fill.instrument_id == InstrumentId("ccc")
        and fill.session_date == entry_session.session_date
        and fill.side == "benchmark_entry"
    ] == [("benchmark_entry", "unavailable", None, reason)]
    assert not any(
        fill.instrument_id == InstrumentId("ccc")
        and fill.session_date == entry_session.session_date
        and fill.side == "entry"
        for fill in backtest.fills
    )
    assert (
        f"{signal_session.session_date.isoformat()}:benchmark:ccc:{reason}"
        in backtest.result.exclusions
    )


def test_backtest_preserves_entry_when_conflict_first_becomes_visible_before_exit() -> None:
    fixture, query = _final_query()
    entry_session = fixture.sessions[41]
    exit_session = fixture.sessions[45]
    conflict_at = UtcTimestamp(entry_session.opens_at.value + timedelta(hours=1))
    snapshot = _snapshot_with_conflict_visible_at(fixture, conflict_at, InstrumentId("aaa"))
    entry_query = _query_at_session_open(query, entry_session)
    exit_query = _query_at_session_close(query, exit_session)
    entry_bar = next(
        bar
        for bar in fixture.bars
        if bar.instrument.instrument_id == InstrumentId("aaa")
        and bar.session_date == entry_session.session_date
    )

    assert entry_session.opens_at < conflict_at < exit_session.closes_at
    assert InstrumentId("aaa") not in snapshot.unresolved_critical_instruments(entry_query)
    assert InstrumentId("aaa") in snapshot.unresolved_critical_instruments(exit_query)

    backtest = run_five_session_baseline_backtest(snapshot=snapshot, query=query)
    target_entries = [
        (fill.side, fill.status, fill.price, fill.reason)
        for fill in backtest.fills
        if fill.instrument_id == InstrumentId("aaa")
        and fill.session_date == entry_session.session_date
        and fill.side in {"entry", "benchmark_entry"}
    ]
    reason = "unresolved critical data conflict makes the exit fill unavailable"
    target_exits = [
        (fill.side, fill.status, fill.price, fill.reason)
        for fill in backtest.fills
        if fill.instrument_id == InstrumentId("aaa")
        and fill.session_date == exit_session.session_date
        and fill.side in {"exit", "benchmark_exit"}
    ]

    assert target_entries == [
        ("entry", "filled", entry_bar.open, None),
        ("benchmark_entry", "filled", entry_bar.open, None),
    ]
    assert target_exits == [
        ("exit", "unavailable", None, reason),
        ("benchmark_exit", "unavailable", None, reason),
    ]
    assert f"aaa:{reason}" in backtest.result.exclusions


def test_period_returns_include_cash_dividend_costs_delisting_and_missing_fill_audits() -> None:
    fixture, query = _final_query()
    entry = fixture.sessions[41]
    exit_session = fixture.sessions[45]
    returns, fills, skipped, reasons = _period_returns(
        snapshot=fixture.snapshot,
        query=query,
        signal_query=PointInTimeQuery(fixture.query, fixture.sessions[40].closes_at),
        instrument_ids=(InstrumentId("ddd"),),
        entry_session=entry,
        exit_session=exit_session,
        entry_side="entry",
        exit_side="exit",
    )
    entry_bar = next(
        bar
        for bar in fixture.bars
        if bar.instrument.instrument_id == InstrumentId("ddd")
        and bar.session_date == entry.session_date
    )
    exit_bar = next(
        bar
        for bar in fixture.bars
        if bar.instrument.instrument_id == InstrumentId("ddd")
        and bar.session_date == exit_session.session_date
    )
    assert returns == [
        (
            (
                (exit_bar.close * Decimal("0.9985") + Decimal("0.50"))
                / (entry_bar.open * Decimal("1.0015"))
            )
            - Decimal("1"),
            ((exit_bar.close + Decimal("0.50")) / entry_bar.open) - Decimal("1"),
        )
    ]
    assert fills[-1].cash_dividend == Decimal("0.50") and skipped == 0 and not reasons
    _, delisting_fills, delisting_skipped, delisting_reasons = _period_returns(
        snapshot=fixture.snapshot,
        query=query,
        signal_query=PointInTimeQuery(fixture.query, fixture.sessions[56].closes_at),
        instrument_ids=(InstrumentId("eee"),),
        entry_session=fixture.sessions[57],
        exit_session=fixture.sessions[61],
        entry_side="entry",
        exit_side="exit",
    )
    delisting_entry = next(
        bar
        for bar in fixture.bars
        if bar.instrument.instrument_id == InstrumentId("eee")
        and bar.session_date == fixture.sessions[57].session_date
    )
    assert delisting_skipped == 1
    assert [(fill.side, fill.status, fill.price, fill.reason) for fill in delisting_fills] == [
        ("entry", "filled", delisting_entry.open, None),
        ("exit", "unavailable", None, "delisting makes the exit fill unavailable"),
    ]
    assert delisting_reasons == ["eee:delisting makes the exit fill unavailable"]
    missing_snapshot = _snapshot_with_bar_count(
        fixture,
        tuple(
            bar
            for bar in fixture.bars
            if not (
                bar.instrument.instrument_id == InstrumentId("aaa")
                and bar.session_date == fixture.sessions[21].session_date
            )
        ),
    )
    _, missing_fills, missing_skipped, _ = _period_returns(
        snapshot=missing_snapshot,
        query=query,
        signal_query=PointInTimeQuery(fixture.query, fixture.sessions[20].closes_at),
        instrument_ids=(InstrumentId("aaa"),),
        entry_session=fixture.sessions[21],
        exit_session=fixture.sessions[25],
        entry_side="entry",
        exit_side="exit",
    )
    assert missing_skipped == 1 and missing_fills[0].status == "unavailable"


def test_period_returns_caps_every_entry_fact_at_next_open_and_audits_later_delisting() -> None:
    fixture, query = _final_query()
    entry_session = fixture.sessions[41]
    exit_session = fixture.sessions[45]
    original_entry = next(
        bar
        for bar in fixture.bars
        if bar.instrument.instrument_id == InstrumentId("aaa")
        and bar.session_date == entry_session.session_date
    )
    correction_at = UtcTimestamp(entry_session.opens_at.value + timedelta(hours=1))
    knowledge, revision = _late_evidence(fixture, correction_at)
    corrected_entry = replace(
        original_entry,
        open=original_entry.open + Decimal("100"),
        high=original_entry.high + Decimal("100"),
        low=original_entry.low + Decimal("100"),
        close=original_entry.close + Decimal("100"),
        knowledge=knowledge,
        revision=revision,
    )
    corrected_snapshot = _snapshot_with_bar_count(fixture, (*fixture.bars, corrected_entry))

    returns, fills, skipped, reasons = _period_returns(
        snapshot=corrected_snapshot,
        query=query,
        signal_query=PointInTimeQuery(fixture.query, fixture.sessions[40].closes_at),
        instrument_ids=(InstrumentId("aaa"),),
        entry_session=entry_session,
        exit_session=exit_session,
        entry_side="entry",
        exit_side="exit",
    )

    assert returns and skipped == 0 and not reasons
    assert fills[0].side == "entry"
    assert fills[0].at == entry_session.opens_at
    assert fills[0].price == original_entry.open
    assert fills[0].price != corrected_entry.open

    _, delisting_fills, delisting_skipped, delisting_reasons = _period_returns(
        snapshot=fixture.snapshot,
        query=query,
        signal_query=PointInTimeQuery(fixture.query, fixture.sessions[56].closes_at),
        instrument_ids=(InstrumentId("eee"),),
        entry_session=fixture.sessions[57],
        exit_session=fixture.sessions[61],
        entry_side="entry",
        exit_side="exit",
    )

    assert delisting_skipped == 1
    assert [fill.side for fill in delisting_fills] == ["entry", "exit"]
    assert delisting_fills[0].status == "filled"
    assert delisting_fills[1].status == "unavailable"
    assert delisting_reasons == ["eee:delisting makes the exit fill unavailable"]


def test_period_returns_apply_accepted_split_economics_with_benchmark_parity() -> None:
    fixture, query = _final_query()
    entry = fixture.sessions[40]
    exit_session = fixture.sessions[45]
    expected = (
        (
            (
                Decimal("56.25")
                * Decimal("2")
                * Decimal("0.9985")
                / (Decimal("109.60") * Decimal("1.0015"))
            )
            - Decimal("1")
        ),
        ((Decimal("56.25") * Decimal("2") / Decimal("109.60")) - Decimal("1")),
    )
    strategy_returns, strategy_fills, strategy_skipped, strategy_reasons = _period_returns(
        snapshot=fixture.snapshot,
        query=query,
        signal_query=PointInTimeQuery(fixture.query, fixture.sessions[39].closes_at),
        instrument_ids=(InstrumentId("aaa"),),
        entry_session=entry,
        exit_session=exit_session,
        entry_side="entry",
        exit_side="exit",
    )
    benchmark_returns, benchmark_fills, benchmark_skipped, benchmark_reasons = _period_returns(
        snapshot=fixture.snapshot,
        query=query,
        signal_query=PointInTimeQuery(fixture.query, fixture.sessions[39].closes_at),
        instrument_ids=(InstrumentId("aaa"),),
        entry_session=entry,
        exit_session=exit_session,
        entry_side="benchmark_entry",
        exit_side="benchmark_exit",
    )

    assert expected[1] == Decimal("0.026459854014598540145985401")
    assert strategy_returns == [expected]
    assert benchmark_returns == [expected]
    assert strategy_skipped == benchmark_skipped == 0
    assert not strategy_reasons and not benchmark_reasons
    assert [fill.price for fill in strategy_fills] == [Decimal("109.60"), Decimal("56.25")]
    assert [fill.price for fill in benchmark_fills] == [Decimal("109.60"), Decimal("56.25")]


def test_period_returns_compounds_splits_and_ignores_actions_outside_the_hold() -> None:
    fixture, query = _final_query()
    entry = fixture.sessions[40]
    exit_session = fixture.sessions[45]
    split = next(action for action in fixture.actions if action.action_id == "synthetic-split-aaa")
    compounded_snapshot = replace(
        fixture.snapshot,
        actions=(
            *fixture.actions,
            replace(
                split,
                action_id="synthetic-second-split-aaa",
                effective_session=fixture.sessions[44].session_date,
                split_ratio=Decimal("3"),
            ),
        ),
    )
    compounded_returns, _, compounded_skipped, compounded_reasons = _period_returns(
        snapshot=compounded_snapshot,
        query=query,
        signal_query=PointInTimeQuery(fixture.query, fixture.sessions[39].closes_at),
        instrument_ids=(InstrumentId("aaa"),),
        entry_session=entry,
        exit_session=exit_session,
        entry_side="entry",
        exit_side="exit",
    )
    expected_compounded = (
        (
            (
                Decimal("56.25")
                * Decimal("6")
                * Decimal("0.9985")
                / (Decimal("109.60") * Decimal("1.0015"))
            )
            - Decimal("1")
        ),
        ((Decimal("56.25") * Decimal("6") / Decimal("109.60")) - Decimal("1")),
    )

    assert compounded_returns == [expected_compounded]
    assert compounded_skipped == 0 and not compounded_reasons

    outside_actions = (
        *(action for action in fixture.actions if action.action_id != split.action_id),
        replace(
            split,
            action_id="synthetic-entry-session-split-aaa",
            effective_session=entry.session_date,
        ),
        replace(
            split,
            action_id="synthetic-after-exit-split-aaa",
            effective_session=fixture.sessions[46].session_date,
        ),
    )
    outside_snapshot = replace(fixture.snapshot, actions=outside_actions)
    outside_returns, _, outside_skipped, outside_reasons = _period_returns(
        snapshot=outside_snapshot,
        query=query,
        signal_query=PointInTimeQuery(fixture.query, fixture.sessions[39].closes_at),
        instrument_ids=(InstrumentId("aaa"),),
        entry_session=entry,
        exit_session=exit_session,
        entry_side="entry",
        exit_side="exit",
    )
    expected_unadjusted = (
        (
            (Decimal("56.25") * Decimal("0.9985") / (Decimal("109.60") * Decimal("1.0015")))
            - Decimal("1")
        ),
        (Decimal("56.25") / Decimal("109.60")) - Decimal("1"),
    )

    assert outside_returns == [expected_unadjusted]
    assert outside_skipped == 0 and not outside_reasons


def test_period_returns_credit_dividend_at_post_split_share_quantity() -> None:
    fixture, query = _final_query()
    entry = fixture.sessions[40]
    exit_session = fixture.sessions[45]
    split = next(action for action in fixture.actions if action.action_id == "synthetic-split-aaa")
    dividend = next(
        action for action in fixture.actions if action.action_id == "synthetic-dividend-ddd"
    )
    snapshot = replace(
        fixture.snapshot,
        actions=(
            *fixture.actions,
            replace(
                dividend,
                action_id="synthetic-post-split-dividend-aaa",
                instrument=split.instrument,
                effective_session=exit_session.session_date,
            ),
        ),
    )
    returns, fills, skipped, reasons = _period_returns(
        snapshot=snapshot,
        query=query,
        signal_query=PointInTimeQuery(fixture.query, fixture.sessions[39].closes_at),
        instrument_ids=(InstrumentId("aaa"),),
        entry_session=entry,
        exit_session=exit_session,
        entry_side="entry",
        exit_side="exit",
    )
    expected = (
        (
            ((Decimal("56.25") * Decimal("2") * Decimal("0.9985")) + Decimal("1.00"))
            / (Decimal("109.60") * Decimal("1.0015"))
        )
        - Decimal("1"),
        ((Decimal("56.25") * Decimal("2") + Decimal("1.00")) / Decimal("109.60")) - Decimal("1"),
    )

    assert returns == [expected]
    assert skipped == 0 and not reasons
    assert fills[-1].price == Decimal("56.25")
    assert fills[-1].cash_dividend == Decimal("1.00")


def test_period_returns_process_same_session_split_before_dividend_regardless_of_action_id() -> (
    None
):
    fixture, query = _final_query()
    entry = fixture.sessions[40]
    exit_session = fixture.sessions[45]
    split = next(action for action in fixture.actions if action.action_id == "synthetic-split-aaa")
    dividend = next(
        action for action in fixture.actions if action.action_id == "synthetic-dividend-ddd"
    )
    snapshot = replace(
        fixture.snapshot,
        actions=(
            *(
                action
                for action in fixture.actions
                if action.action_id not in {split.action_id, dividend.action_id}
            ),
            replace(split, action_id="zzz-split-aaa"),
            replace(
                dividend,
                action_id="aaa-dividend-aaa",
                instrument=split.instrument,
                effective_session=split.effective_session,
            ),
        ),
    )
    expected = (
        Decimal("0.032495508561974556413554850"),
        Decimal("0.035583941605839416058394161"),
    )

    strategy_returns, strategy_fills, strategy_skipped, strategy_reasons = _period_returns(
        snapshot=snapshot,
        query=query,
        signal_query=PointInTimeQuery(fixture.query, fixture.sessions[39].closes_at),
        instrument_ids=(InstrumentId("aaa"),),
        entry_session=entry,
        exit_session=exit_session,
        entry_side="entry",
        exit_side="exit",
    )
    benchmark_returns, benchmark_fills, benchmark_skipped, benchmark_reasons = _period_returns(
        snapshot=snapshot,
        query=query,
        signal_query=PointInTimeQuery(fixture.query, fixture.sessions[39].closes_at),
        instrument_ids=(InstrumentId("aaa"),),
        entry_session=entry,
        exit_session=exit_session,
        entry_side="benchmark_entry",
        exit_side="benchmark_exit",
    )

    assert strategy_returns == benchmark_returns == [expected]
    assert strategy_skipped == benchmark_skipped == 0
    assert not strategy_reasons and not benchmark_reasons
    assert strategy_fills[-1].cash_dividend == Decimal("1.00")
    assert benchmark_fills[-1].cash_dividend == Decimal("1.00")


@pytest.mark.parametrize(
    ("action_id", "status", "entry_index", "exit_index"),
    (
        pytest.param(
            "synthetic-split-aaa",
            QualityStatus.QUARANTINED,
            41,
            45,
            id="quarantined-split",
        ),
        pytest.param("synthetic-split-aaa", QualityStatus.UNCERTAIN, 41, 45, id="uncertain-split"),
        pytest.param(
            "synthetic-dividend-ddd",
            QualityStatus.QUARANTINED,
            41,
            45,
            id="quarantined-dividend",
        ),
        pytest.param(
            "synthetic-dividend-ddd", QualityStatus.UNCERTAIN, 41, 45, id="uncertain-dividend"
        ),
        pytest.param(
            "synthetic-delisting-eee",
            QualityStatus.QUARANTINED,
            57,
            61,
            id="quarantined-delisting",
        ),
        pytest.param(
            "synthetic-delisting-eee", QualityStatus.UNCERTAIN, 57, 61, id="uncertain-delisting"
        ),
    ),
)
def test_period_returns_fail_closed_for_visible_quality_rejected_actions(
    action_id: str, status: QualityStatus, entry_index: int, exit_index: int
) -> None:
    fixture, query = _final_query()
    action = next(action for action in fixture.actions if action.action_id == action_id)
    snapshot = _snapshot_with_rejected_action(fixture, action_id, status)
    entry = fixture.sessions[entry_index]
    exit_session = fixture.sessions[exit_index]

    returns, fills, skipped, reasons = _period_returns(
        snapshot=snapshot,
        query=query,
        signal_query=PointInTimeQuery(fixture.query, fixture.sessions[entry_index - 1].closes_at),
        instrument_ids=(action.instrument.instrument_id,),
        entry_session=entry,
        exit_session=exit_session,
        entry_side="entry",
        exit_side="exit",
    )

    reason = (
        f"corporate action quality gate abstention: {action.kind.value} ({status.value}) "
        "makes the exit fill unavailable"
    )
    assert returns == []
    assert skipped == 1
    entry_bar = next(
        bar
        for bar in fixture.bars
        if bar.instrument.instrument_id == action.instrument.instrument_id
        and bar.session_date == entry.session_date
    )
    assert [
        (fill.side, fill.status, fill.price, fill.cash_dividend, fill.reason) for fill in fills
    ] == [
        ("entry", "filled", entry_bar.open, Decimal("0"), None),
        ("exit", "unavailable", None, Decimal("0"), reason),
    ]
    assert reasons == [f"{action.instrument.instrument_id.value}:{reason}"]


@pytest.mark.parametrize("status", (QualityStatus.QUARANTINED, QualityStatus.UNCERTAIN))
def test_backtest_and_benchmark_record_unavailable_exit_for_rejected_dividend(
    status: QualityStatus,
) -> None:
    fixture, query = _final_query()
    snapshot = _snapshot_with_rejected_action(fixture, "synthetic-dividend-ddd", status)

    backtest = run_five_session_baseline_backtest(snapshot=snapshot, query=query)

    reason = (
        f"corporate action quality gate abstention: cash_dividend ({status.value}) "
        "makes the exit fill unavailable"
    )
    rejected_exits = [
        fill
        for fill in backtest.fills
        if fill.instrument_id == InstrumentId("ddd")
        and fill.session_date == fixture.sessions[45].session_date
        and fill.side in {"exit", "benchmark_exit"}
    ]
    assert {
        (fill.side, fill.status, fill.price, fill.cash_dividend, fill.reason)
        for fill in rejected_exits
    } == {
        ("exit", "unavailable", None, Decimal("0"), reason),
        ("benchmark_exit", "unavailable", None, Decimal("0"), reason),
    }
    assert all(
        not (
            fill.instrument_id == InstrumentId("ddd")
            and fill.session_date == fixture.sessions[45].session_date
            and fill.status == "filled"
        )
        for fill in backtest.fills
    )
    assert f"ddd:{reason}" in backtest.result.exclusions
