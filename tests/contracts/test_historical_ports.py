"""Contract coverage for the provider-neutral, local-only historical ports."""

from __future__ import annotations

import inspect
from collections.abc import Sequence
from datetime import date
from typing import get_type_hints

from ai_trading_lab.application.historical_fixtures import (
    FixtureHistoricalSource,
    build_synthetic_fixture_set,
)
from ai_trading_lab.application.ports.historical import (
    HistoricalMarketDataSource,
    HistoricalMarketDataStore,
    HistoricalSnapshotStore,
    TradingCalendarStore,
)
from ai_trading_lab.domain.data import PointInTimeQuery
from ai_trading_lab.domain.historical import (
    CorporateAction,
    DailyBar,
    HistoricalDatasetManifest,
    HistoricalSnapshot,
    TradingSession,
    UniverseMembership,
)


class _Source:
    def historical_manifest(self) -> HistoricalDatasetManifest:
        raise NotImplementedError

    def historical_snapshot(self) -> HistoricalSnapshot:
        raise NotImplementedError

    def daily_bars(self, query: PointInTimeQuery) -> Sequence[DailyBar]:
        raise NotImplementedError

    def corporate_actions(self, query: PointInTimeQuery) -> Sequence[CorporateAction]:
        raise NotImplementedError

    def universe_memberships(self, query: PointInTimeQuery) -> Sequence[UniverseMembership]:
        raise NotImplementedError


class _Store:
    def append_bar(self, bar: DailyBar) -> None:
        raise NotImplementedError

    def append_corporate_action(self, action: CorporateAction) -> None:
        raise NotImplementedError

    def append_universe_membership(self, membership: UniverseMembership) -> None:
        raise NotImplementedError

    def query_bars(self, query: PointInTimeQuery) -> Sequence[DailyBar]:
        raise NotImplementedError

    def query_corporate_actions(self, query: PointInTimeQuery) -> Sequence[CorporateAction]:
        raise NotImplementedError

    def query_universe_memberships(self, query: PointInTimeQuery) -> Sequence[UniverseMembership]:
        raise NotImplementedError


class _CalendarStore:
    def append_session(self, session: TradingSession) -> None:
        raise NotImplementedError

    def sessions(self, query: PointInTimeQuery) -> Sequence[TradingSession]:
        raise NotImplementedError

    def next_session_after(
        self, session_date: date, query: PointInTimeQuery
    ) -> TradingSession | None:
        raise NotImplementedError


class _SnapshotStore:
    def write_snapshot(self, snapshot: HistoricalSnapshot) -> object:
        raise NotImplementedError

    def read_snapshot(self, artifact: object) -> HistoricalSnapshot:
        raise NotImplementedError


def _public_operations(protocol: type[object]) -> set[str]:
    return {
        name
        for name, member in inspect.getmembers(protocol, predicate=inspect.isfunction)
        if not name.startswith("_")
    }


def test_historical_ports_are_runtime_checkable_and_exclude_live_operations() -> None:
    assert isinstance(_Source(), HistoricalMarketDataSource)
    assert isinstance(_Store(), HistoricalMarketDataStore)
    assert isinstance(_SnapshotStore(), HistoricalSnapshotStore)
    assert isinstance(_CalendarStore(), TradingCalendarStore)
    assert isinstance(
        FixtureHistoricalSource(build_synthetic_fixture_set().snapshot), HistoricalMarketDataSource
    )
    assert _public_operations(HistoricalMarketDataSource) == {
        "corporate_actions",
        "daily_bars",
        "historical_manifest",
        "historical_snapshot",
        "universe_memberships",
    }
    assert _public_operations(HistoricalMarketDataStore) == {
        "append_bar",
        "append_corporate_action",
        "append_universe_membership",
        "query_bars",
        "query_corporate_actions",
        "query_universe_memberships",
    }
    forbidden = {"connect", "fetch", "login", "refresh", "submit", "trade"}
    assert not (forbidden & _public_operations(HistoricalMarketDataSource))
    assert not (forbidden & _public_operations(HistoricalMarketDataStore))
    assert _public_operations(HistoricalSnapshotStore) == {"read_snapshot", "write_snapshot"}
    assert not (forbidden & _public_operations(HistoricalSnapshotStore))
    assert _public_operations(TradingCalendarStore) == {
        "append_session",
        "next_session_after",
        "sessions",
    }


def test_historical_port_annotations_remain_domain_types() -> None:
    assert get_type_hints(HistoricalMarketDataSource.daily_bars) == {
        "query": PointInTimeQuery,
        "return": Sequence[DailyBar],
    }
    assert get_type_hints(HistoricalMarketDataStore.append_corporate_action) == {
        "action": CorporateAction,
        "return": type(None),
    }
    assert get_type_hints(HistoricalMarketDataSource.historical_snapshot) == {
        "return": HistoricalSnapshot,
    }
