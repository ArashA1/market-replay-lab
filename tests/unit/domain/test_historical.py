"""Construction and financial-safety tests for Milestone 3 domain contracts."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any, cast

import pytest

from ai_trading_lab.application.historical_fixtures import build_synthetic_fixture_set
from ai_trading_lab.domain.data import (
    ConflictStatus,
    ContentHash,
    ContentHashAlgorithm,
    ContentIdentity,
    RevisionKind,
)
from ai_trading_lab.domain.historical import (
    BacktestResult,
    ConflictCriticality,
    CorporateAction,
    CorporateActionKind,
    CriticalInstrumentConflict,
    DailyBar,
)
from ai_trading_lab.domain.identifiers import InstrumentId, VersionRef


def test_daily_bar_requires_strict_decimal_bounded_ohlc_and_nonnegative_integer_volume() -> None:
    fixture = build_synthetic_fixture_set()
    bar = fixture.bars[0]

    with pytest.raises(TypeError, match="Decimal"):
        DailyBar(
            bar.instrument,
            bar.session,
            cast(Any, 1.0),
            bar.high,
            bar.low,
            bar.close,
            bar.volume,
            bar.data_version,
            bar.provenance,
            bar.knowledge,
            bar.revision,
            bar.quality,
        )
    with pytest.raises(ValueError, match="bound"):
        replace(bar, high=bar.open - Decimal("1"))
    with pytest.raises(TypeError, match="integer"):
        replace(bar, volume=cast(Any, True))
    with pytest.raises(ValueError, match="negative"):
        replace(bar, volume=-1)


def test_corporate_action_rejects_ambiguous_or_invalid_economics() -> None:
    fixture = build_synthetic_fixture_set()
    split = fixture.actions[0]
    dividend = fixture.actions[1]
    delisting = fixture.actions[2]

    with pytest.raises(ValueError, match="cash_amount"):
        replace(split, cash_amount=Decimal("1"))
    with pytest.raises(ValueError, match="split_ratio"):
        replace(dividend, split_ratio=Decimal("2"))
    with pytest.raises(ValueError, match="must not contain"):
        replace(delisting, cash_amount=Decimal("1"))
    with pytest.raises(ValueError, match="greater than zero"):
        CorporateAction(
            "invalid-split",
            split.instrument,
            split.effective_session,
            CorporateActionKind.SPLIT,
            Decimal("0"),
            None,
            split.data_version,
            split.provenance,
            split.knowledge,
            split.revision,
            split.quality,
        )


def test_manifest_digest_excludes_audit_created_time_but_not_source_identity() -> None:
    fixture = build_synthetic_fixture_set()
    manifest = fixture.manifest
    changed_audit_time = replace(manifest, created_at=fixture.sessions[-1].closes_at)
    assert changed_audit_time.digest == manifest.digest
    changed_count = replace(manifest, bar_count=manifest.bar_count + 1)
    assert changed_count.digest != manifest.digest


def test_manifest_canonicalizes_same_digest_artifacts_by_byte_length() -> None:
    fixture = build_synthetic_fixture_set()
    content_hash = ContentHash(ContentHashAlgorithm.SHA256, "0" * 64)
    one_byte = ContentIdentity(content_hash, 1)
    two_bytes = ContentIdentity(content_hash, 2)

    first = replace(fixture.manifest, source_artifacts=(two_bytes, one_byte))
    reversed_input = replace(fixture.manifest, source_artifacts=(one_byte, two_bytes))

    assert first.source_artifacts == (one_byte, two_bytes)
    assert first == reversed_input
    assert first.digest == reversed_input.digest


def test_snapshot_requires_exact_authoritative_conflict_mapping_and_critical_unresolved_links() -> (
    None
):
    fixture = build_synthetic_fixture_set()
    conflict = fixture.observation_conflicts[0]

    with pytest.raises(ValueError, match="requires an affected-instrument classification"):
        replace(fixture.snapshot, critical_conflicts=())

    remapped = CriticalInstrumentConflict(
        InstrumentId("aaa"), conflict.conflict_id, ConflictCriticality.CRITICAL
    )
    with pytest.raises(ValueError, match="exactly match authoritative"):
        replace(fixture.snapshot, critical_conflicts=(remapped,))

    extra_mapping = CriticalInstrumentConflict(
        InstrumentId("aaa"), conflict.conflict_id, ConflictCriticality.CRITICAL
    )
    with pytest.raises(ValueError, match="exactly match authoritative"):
        replace(
            fixture.snapshot,
            critical_conflicts=(*fixture.snapshot.critical_conflicts, extra_mapping),
        )

    two_instrument_conflict = replace(
        conflict,
        affected_instrument_ids=(InstrumentId("bbb"), InstrumentId("aaa")),
    )
    two_instrument_snapshot = replace(
        fixture.snapshot,
        observation_conflicts=(two_instrument_conflict,),
        critical_conflicts=(
            CriticalInstrumentConflict(
                InstrumentId("bbb"), conflict.conflict_id, ConflictCriticality.CRITICAL
            ),
            CriticalInstrumentConflict(
                InstrumentId("aaa"), conflict.conflict_id, ConflictCriticality.CRITICAL
            ),
        ),
    )
    with pytest.raises(ValueError, match="exactly match authoritative"):
        replace(
            two_instrument_snapshot,
            critical_conflicts=two_instrument_snapshot.critical_conflicts[:1],
        )

    noncritical = CriticalInstrumentConflict(
        InstrumentId("bbb"),
        conflict.conflict_id,
        ConflictCriticality.NONCRITICAL,
    )
    with pytest.raises(ValueError, match="unresolved conflict cannot have a noncritical"):
        replace(fixture.snapshot, critical_conflicts=(noncritical,))

    resolved_conflict = replace(
        conflict,
        status=ConflictStatus.RESOLVED,
        resolution_note="Reviewed as a non-blocking source discrepancy.",
    )
    resolved_snapshot = replace(
        fixture.snapshot,
        observation_conflicts=(resolved_conflict,),
        critical_conflicts=(noncritical,),
    )
    assert resolved_snapshot.critical_conflicts == (noncritical,)

    resolved_remapped = CriticalInstrumentConflict(
        InstrumentId("aaa"), conflict.conflict_id, ConflictCriticality.NONCRITICAL
    )
    with pytest.raises(ValueError, match="exactly match authoritative"):
        replace(
            resolved_snapshot,
            critical_conflicts=(resolved_remapped,),
        )


def test_snapshot_rejects_duplicate_universe_membership_lineage_version_before_selection() -> None:
    fixture = build_synthetic_fixture_set()
    membership = next(
        value
        for value in fixture.memberships
        if value.instrument.instrument_id == InstrumentId("eee")
    )
    malformed_revision = replace(membership, effective_until=None)

    with pytest.raises(ValueError, match="duplicate version identity"):
        replace(
            fixture.snapshot,
            memberships=(*fixture.memberships, malformed_revision),
        )


def test_snapshot_accepts_a_linear_corporate_action_correction_and_rejects_reused_version() -> None:
    fixture = build_synthetic_fixture_set()
    split = next(action for action in fixture.actions if action.kind is CorporateActionKind.SPLIT)
    correction = replace(
        split,
        split_ratio=Decimal("3"),
        revision=replace(
            split.revision,
            kind=RevisionKind.CORRECTION,
            version_id=VersionRef("m3-split-correction-v1"),
            predecessor_version_id=split.revision.version_id,
        ),
    )
    snapshot = replace(fixture.snapshot, actions=(*fixture.actions, correction))
    assert snapshot.actions[-1].split_ratio == Decimal("3")

    with pytest.raises(ValueError, match="duplicate version identity"):
        replace(
            fixture.snapshot,
            actions=(
                *fixture.actions,
                correction,
                replace(correction, split_ratio=Decimal("4")),
            ),
        )


def test_snapshot_rejects_corporate_action_lineage_that_changes_instrument_identity() -> None:
    fixture = build_synthetic_fixture_set()
    split = next(action for action in fixture.actions if action.kind is CorporateActionKind.SPLIT)
    dividend = next(
        action for action in fixture.actions if action.kind is CorporateActionKind.CASH_DIVIDEND
    )

    correction = replace(
        dividend,
        action_id=split.action_id,
        revision=replace(
            dividend.revision,
            kind=RevisionKind.CORRECTION,
            version_id=VersionRef("m3-illegal-action-instrument-change-v1"),
            predecessor_version_id=split.revision.version_id,
        ),
    )
    with pytest.raises(ValueError, match="changes immutable identity"):
        replace(
            fixture.snapshot,
            actions=(
                *fixture.actions,
                correction,
            ),
        )


def test_snapshot_rejects_a_bar_with_a_noncanonical_embedded_session() -> None:
    fixture = build_synthetic_fixture_set()
    bar = fixture.bars[0]
    mismatched = replace(bar, session=replace(bar.session, calendar_id="m3-noncanonical-calendar"))

    with pytest.raises(ValueError, match="exact canonical snapshot session"):
        replace(fixture.snapshot, bars=(mismatched, *fixture.bars[1:]))


def test_snapshot_rejects_corporate_action_outside_completed_session_calendar() -> None:
    fixture = build_synthetic_fixture_set()
    non_session_split = replace(fixture.actions[0], effective_session=date(2022, 3, 19))

    with pytest.raises(
        ValueError, match="effective_session must match a completed snapshot session"
    ):
        replace(
            fixture.snapshot,
            actions=(non_session_split, *fixture.actions[1:]),
        )


def test_backtest_result_requires_an_explicit_non_profitability_label() -> None:
    fixture = build_synthetic_fixture_set()
    with pytest.raises(ValueError, match="disclaim profitability"):
        BacktestResult(
            strategy_version=VersionRef("strategy"),
            snapshot_digest=fixture.manifest.digest,
            cost_model_version=VersionRef("cost"),
            start_session=fixture.sessions[0].session_date,
            end_session=fixture.sessions[-1].session_date,
            strategy_return=Decimal("0"),
            benchmark_return=Decimal("0"),
            gross_return=Decimal("0"),
            benchmark_gross_return=Decimal("0"),
            turnover=Decimal("0"),
            hit_rate=Decimal("0"),
            max_drawdown=Decimal("0"),
            trade_count=0,
            skipped_fill_count=0,
            fill_count=0,
            scanner_version=VersionRef("scanner"),
            configuration=("test",),
            exclusions=(),
            quality_warnings=(),
            warnings=(),
            experimental_label="historical result",
        )
