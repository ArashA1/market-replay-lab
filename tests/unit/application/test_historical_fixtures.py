"""Regression coverage for legal-static and explicitly synthetic Milestone 3 fixtures."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from ai_trading_lab.application.historical_fixtures import (
    build_synthetic_fixture_set,
    load_legal_static_sample,
)
from ai_trading_lab.domain.data import PointInTimeQuery
from ai_trading_lab.domain.historical import PriceBasis
from ai_trading_lab.domain.identifiers import InstrumentId
from ai_trading_lab.domain.temporal import TimestampQuality

FIXTURE_ROOT = Path(__file__).parents[2] / "fixtures" / "milestone3"


def test_synthetic_fixture_has_us_equity_sessions_dst_hours_eight_instruments_and_required_events() -> (
    None
):
    fixture = build_synthetic_fixture_set()

    assert len(fixture.sessions) == 65
    assert all(session.session_date.weekday() < 5 for session in fixture.sessions)
    assert date(2022, 1, 17) not in {session.session_date for session in fixture.sessions}
    assert date(2022, 2, 21) not in {session.session_date for session in fixture.sessions}
    before_dst = next(
        session for session in fixture.sessions if session.session_date == date(2022, 3, 11)
    )
    after_dst = next(
        session for session in fixture.sessions if session.session_date == date(2022, 3, 14)
    )
    assert before_dst.opens_at.value.hour == 14 and before_dst.closes_at.value.hour == 21
    assert after_dst.opens_at.value.hour == 13 and after_dst.closes_at.value.hour == 20
    assert {bar.instrument.instrument_id for bar in fixture.bars} == {
        InstrumentId("aaa"),
        InstrumentId("bbb"),
        InstrumentId("ccc"),
        InstrumentId("ddd"),
        InstrumentId("eee"),
        InstrumentId("renamed"),
        InstrumentId("spy-synthetic"),
        InstrumentId("qqq-synthetic"),
    }
    assert len(fixture.bars) == 519  # One explicit missing synthetic CCC bar.
    assert tuple(action.kind.value for action in fixture.actions) == (
        "split",
        "cash_dividend",
        "delisting",
    )
    assert tuple(assignment.symbol for assignment in fixture.symbol_history) == ("OLD", "NEW")
    assert fixture.memberships[4].effective_until == fixture.sessions[60].session_date
    assert fixture.duplicate_conflict_bars[0].close != fixture.duplicate_conflict_bars[1].close
    assert fixture.unresolved_critical_conflicts == frozenset({InstrumentId("bbb")})
    assert fixture.observation_conflicts[0].status.value == "unresolved"
    assert fixture.observation_conflicts[0].affected_instrument_ids == (InstrumentId("bbb"),)
    assert fixture.snapshot.unresolved_critical_instruments(
        PointInTimeQuery(fixture.query, fixture.sessions[-1].closes_at)
    ) == frozenset({InstrumentId("bbb")})


def test_legal_static_pair_retains_original_bytes_and_normalizes_a_stock_and_etf() -> None:
    sample = load_legal_static_sample(FIXTURE_ROOT / "raw")

    assert len(sample.sessions) == 65
    assert len(sample.bars) == 130
    assert {bar.instrument.instrument_id for bar in sample.bars} == {
        InstrumentId("aapl"),
        InstrumentId("spy"),
    }
    assert tuple(artifact.content.content_hash.digest for artifact in sample.raw_artifacts) == (
        "eec55683c145ebbeda7cc9aec08477f2988709bc5246a66db04b9ad0c3693668",
        "8dbf1740e1336d6808d2aeb1a2c3f67d17731564f901c40a25256a1ba9c2a952",
    )
    assert sample.manifest.source_artifacts == tuple(
        sorted(sample.manifest.source_artifacts, key=lambda item: item.content_hash.digest)
    )
    assert all(bar.price_basis is PriceBasis.ADJUSTMENT_STATUS_UNVERIFIED for bar in sample.bars)
    assert all(bar.quality.status.value == "uncertain" for bar in sample.bars)
    assert all(
        artifact.availability.source_availability_quality is TimestampQuality.INFERRED
        and artifact.availability.source_available_at == artifact.availability.ingested_at
        for artifact in sample.raw_artifacts
    )


def test_legal_static_loader_fails_closed_on_changed_raw_bytes(tmp_path: Path) -> None:
    raw_directory = tmp_path / "raw"
    raw_directory.mkdir()
    for name in ("AAPL.csv", "SPY.csv"):
        (raw_directory / name).write_bytes((FIXTURE_ROOT / "raw" / name).read_bytes())
    (raw_directory / "AAPL.csv").write_bytes(b"changed")

    with pytest.raises(ValueError, match="does not match"):
        load_legal_static_sample(raw_directory)
