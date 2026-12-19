"""Provider-neutral ports for historical market research; no live acquisition capability."""

from collections.abc import Sequence
from datetime import date
from typing import Protocol, runtime_checkable

from ai_trading_lab.domain.data import PointInTimeQuery
from ai_trading_lab.domain.historical import (
    CorporateAction,
    DailyBar,
    HistoricalDatasetManifest,
    HistoricalSnapshot,
    TradingSession,
    UniverseMembership,
)


@runtime_checkable
class HistoricalMarketDataSource(Protocol):
    """Read-only source boundary for already approved historical records.

    Implementations may read a locally retained static artifact.  This port does not describe a
    network client, credentials, polling, or a live quote endpoint.
    """

    def historical_manifest(self) -> HistoricalDatasetManifest:
        """Return the immutable manifest describing this source's local snapshot."""
        ...

    def historical_snapshot(self) -> HistoricalSnapshot:
        """Return the complete immutable ingestion result; callers cannot omit retained conflicts."""
        ...

    def daily_bars(self, query: PointInTimeQuery) -> Sequence[DailyBar]:
        """Return all knowledge-visible daily bars without selecting a strategy universe."""
        ...

    def corporate_actions(self, query: PointInTimeQuery) -> Sequence[CorporateAction]:
        """Return all knowledge-visible corporate actions without silently resolving revisions."""
        ...

    def universe_memberships(self, query: PointInTimeQuery) -> Sequence[UniverseMembership]:
        """Return all knowledge-visible effective-dated universe memberships."""
        ...


@runtime_checkable
class HistoricalMarketDataStore(Protocol):
    """Append-only local historical metadata port with explicit point-in-time reads."""

    def append_bar(self, bar: DailyBar) -> None:
        """Persist an immutable daily-bar version without overwrite semantics."""
        ...

    def append_corporate_action(self, action: CorporateAction) -> None:
        """Persist an immutable corporate action without overwriting historical evidence."""
        ...

    def append_universe_membership(self, membership: UniverseMembership) -> None:
        """Persist an immutable effective-dated universe membership."""
        ...

    def query_bars(self, query: PointInTimeQuery) -> Sequence[DailyBar]:
        """Return all knowledge-visible bar versions; domain code owns final selection."""
        ...

    def query_corporate_actions(self, query: PointInTimeQuery) -> Sequence[CorporateAction]:
        """Return all knowledge-visible action versions; no hidden conflict resolution."""
        ...

    def query_universe_memberships(self, query: PointInTimeQuery) -> Sequence[UniverseMembership]:
        """Return all knowledge-visible memberships; no survivor-only filtering."""
        ...


@runtime_checkable
class HistoricalSnapshotStore(Protocol):
    """Immutable full-snapshot persistence boundary used by scanner/backtest integration tests."""

    def write_snapshot(self, snapshot: HistoricalSnapshot) -> object:
        """Persist one full typed snapshot, retaining conflicts, actions, membership, and identity."""
        ...

    def read_snapshot(self, artifact: object) -> HistoricalSnapshot:
        """Read an exact immutable artifact and reconstruct the full typed snapshot fail-closed."""
        ...


@runtime_checkable
class TradingCalendarStore(Protocol):
    """Point-in-time calendar persistence port separate from bar persistence."""

    def append_session(self, session: TradingSession) -> None:
        """Persist one immutable completed session."""
        ...

    def sessions(self, query: PointInTimeQuery) -> Sequence[TradingSession]:
        """Return all knowledge-visible completed sessions under the five cutoffs."""
        ...

    def next_session_after(
        self, session_date: date, query: PointInTimeQuery
    ) -> TradingSession | None:
        """Return the first known completed session after *session_date*, or None."""
        ...
