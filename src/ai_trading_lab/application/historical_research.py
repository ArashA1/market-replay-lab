"""Deterministic, point-in-time historical scanner and baseline simulation for research only."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from hashlib import sha256
from statistics import median

from ai_trading_lab.application.historical_snapshot_codec import canonical_snapshot_bytes
from ai_trading_lab.domain.data import KnowledgeCutoffs, PointInTimeQuery, QualityStatus
from ai_trading_lab.domain.historical import (
    BacktestAggregateStatus,
    BacktestResult,
    CorporateAction,
    CorporateActionKind,
    DailyBar,
    DailyBarSelection,
    HistoricalSnapshot,
    ScannerCandidate,
    TradingSession,
    accepted_for_research,
    select_corporate_actions_at,
    select_daily_bars_at,
    select_universe_memberships_at,
)
from ai_trading_lab.domain.identifiers import InstrumentId, VersionRef
from ai_trading_lab.domain.temporal import UtcTimestamp

_ONE = Decimal("1")
_ZERO = Decimal("0")
_MIN_CLOSE = Decimal("5")
_MIN_DOLLAR_VOLUME = Decimal("10000000")
_COST_PER_SIDE = Decimal("0.0015")
_SCANNER_VERSION = VersionRef("m3-momentum-rvol-v2")
_BACKTEST_VERSION = VersionRef("m3-five-session-baseline-v2")
_COST_MODEL_VERSION = VersionRef("m3-all-in-15bp-per-side-v1")
_CORPORATE_ACTION_PROCESSING_ORDER = {
    CorporateActionKind.SPLIT: 0,
    CorporateActionKind.CASH_DIVIDEND: 1,
    CorporateActionKind.DELISTING: 2,
}


def _require_session_date(value: date, *, field: str) -> None:
    if not isinstance(value, date):
        raise TypeError(f"{field} must be a date")


@dataclass(frozen=True, slots=True)
class ScannerExclusion:
    """Deterministic abstention evidence retained instead of silently dropping an instrument."""

    instrument_id: InstrumentId
    reason: str
    quality_status: QualityStatus | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("reason must be a non-empty string")
        if self.quality_status is not None and not isinstance(self.quality_status, QualityStatus):
            raise TypeError("quality_status must be a QualityStatus or None")


@dataclass(frozen=True, slots=True)
class ScannerRun:
    """Versioned scan output with configuration, point-in-time, quality, and exclusion evidence."""

    as_of_session: date
    candidates: tuple[ScannerCandidate, ...]
    exclusions: tuple[ScannerExclusion, ...]
    scanner_version: VersionRef
    data_version: VersionRef
    snapshot_digest: str
    effective_at: UtcTimestamp
    configuration: tuple[str, ...]
    quality_warnings: tuple[str, ...]

    def __post_init__(self) -> None:
        _require_session_date(self.as_of_session, field="as_of_session")
        if not isinstance(self.candidates, tuple) or not all(
            isinstance(candidate, ScannerCandidate) for candidate in self.candidates
        ):
            raise TypeError("candidates must be a tuple of ScannerCandidate values")
        if len(self.candidates) > 5:
            raise ValueError("scanner output must contain at most five candidates")
        candidate_ids = tuple(candidate.instrument.instrument_id for candidate in self.candidates)
        if len(candidate_ids) != len(set(candidate_ids)):
            raise ValueError("scanner candidates must not repeat an instrument")
        if tuple(candidate.rank for candidate in self.candidates) != tuple(
            range(1, len(self.candidates) + 1)
        ):
            raise ValueError("scanner candidate ranks must be contiguous and deterministic")
        if not isinstance(self.exclusions, tuple) or not all(
            isinstance(exclusion, ScannerExclusion) for exclusion in self.exclusions
        ):
            raise TypeError("exclusions must be a tuple of ScannerExclusion values")
        if not isinstance(self.scanner_version, VersionRef):
            raise TypeError("scanner_version must be a VersionRef")
        if not isinstance(self.data_version, VersionRef):
            raise TypeError("data_version must be a VersionRef")
        if len(self.snapshot_digest) != 64:
            raise ValueError("snapshot_digest must be a SHA-256 digest")
        if not isinstance(self.effective_at, UtcTimestamp):
            raise TypeError("effective_at must be a UtcTimestamp")
        for values, field in (
            (self.configuration, "configuration"),
            (self.quality_warnings, "quality_warnings"),
        ):
            if not isinstance(values, tuple) or not all(
                isinstance(value, str) and value.strip() for value in values
            ):
                raise TypeError(f"{field} must be a tuple of non-empty strings")


@dataclass(frozen=True, slots=True)
class BacktestFill:
    """Non-executable fill or explicit unavailable-fill audit evidence; never a broker instruction."""

    instrument_id: InstrumentId
    side: str
    at: UtcTimestamp
    price: Decimal | None
    session_date: date
    status: str = "filled"
    reason: str | None = None
    cash_dividend: Decimal = _ZERO

    def __post_init__(self) -> None:
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        if self.side not in {"entry", "exit", "benchmark_entry", "benchmark_exit"}:
            raise ValueError("side must be an allowed research fill side")
        if not isinstance(self.at, UtcTimestamp):
            raise TypeError("at must be a UtcTimestamp")
        _require_session_date(self.session_date, field="session_date")
        if self.status not in {"filled", "unavailable"}:
            raise ValueError("status must be filled or unavailable")
        if self.status == "filled":
            if (
                not isinstance(self.price, Decimal)
                or not self.price.is_finite()
                or self.price <= _ZERO
            ):
                raise ValueError("a filled audit entry requires a positive finite Decimal price")
            if self.reason is not None:
                raise ValueError("a filled audit entry must not contain an unavailable reason")
        elif self.price is not None:
            raise ValueError("an unavailable audit entry must not contain a fill price")
        if self.reason is not None and (
            not isinstance(self.reason, str) or not self.reason.strip()
        ):
            raise ValueError("reason must be a non-empty string or None")
        if not isinstance(self.cash_dividend, Decimal) or not self.cash_dividend.is_finite():
            raise TypeError("cash_dividend must be a finite Decimal")
        if self.cash_dividend < _ZERO:
            raise ValueError("cash_dividend must not be negative")


@dataclass(frozen=True, slots=True)
class BacktestRun:
    """Aggregate experimental result plus non-executable fill audit supporting it."""

    result: BacktestResult
    fills: tuple[BacktestFill, ...]
    scans: tuple[ScannerRun, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.result, BacktestResult):
            raise TypeError("result must be a BacktestResult")
        if not isinstance(self.fills, tuple) or not all(
            isinstance(fill, BacktestFill) for fill in self.fills
        ):
            raise TypeError("fills must be a tuple of BacktestFill values")
        if self.result.fill_count != len(self.fills):
            raise ValueError("result fill_count must equal retained fill audit length")
        if not isinstance(self.scans, tuple) or not all(
            isinstance(scan, ScannerRun) for scan in self.scans
        ):
            raise TypeError("scans must be a tuple of ScannerRun values")


def scan_momentum_relative_volume(
    *, snapshot: HistoricalSnapshot, query: PointInTimeQuery, as_of_session: date
) -> ScannerRun:
    """Rank up to five snapshot-backed candidates after a completed session closes.

    The service requires an immutable :class:`HistoricalSnapshot`, so unresolved critical conflict
    state cannot be omitted by a caller. It caps every independent caller knowledge cutoff and
    economic effectiveness to the selected session close.
    """
    if not isinstance(snapshot, HistoricalSnapshot):
        raise TypeError("snapshot must be a HistoricalSnapshot")
    if not isinstance(query, PointInTimeQuery):
        raise TypeError("query must be a PointInTimeQuery")
    _require_session_date(as_of_session, field="as_of_session")
    target = _session_by_date(snapshot.sessions, as_of_session)
    if target is None:
        raise ValueError("as_of_session must identify a retained completed session")
    if query.effective_at < target.closes_at:
        raise ValueError("effective_at must not precede the selected completed session close")
    as_of_query = _query_at_session_close(query, target)
    ordered_sessions = tuple(
        sorted(
            _visible_sessions(snapshot, as_of_query, as_of_session),
            key=lambda value: value.session_date,
        )
    )
    if as_of_session not in {session.session_date for session in ordered_sessions}:
        raise ValueError("as_of_session must be a knowledge-visible completed session")
    identifiers = _snapshot_instrument_ids(snapshot)
    session_index = next(
        index
        for index, session in enumerate(ordered_sessions)
        if session.session_date == as_of_session
    )
    if session_index < 20:
        return _scanner_run(
            snapshot,
            as_of_session,
            as_of_query,
            (),
            tuple(
                ScannerExclusion(identifier, "fewer than 21 completed calendar sessions")
                for identifier in identifiers
            ),
            (),
        )
    window_dates = tuple(
        session.session_date for session in ordered_sessions[session_index - 20 : session_index + 1]
    )
    bar_selection = select_daily_bars_at(snapshot.bars, as_of_query)
    action_selection = select_corporate_actions_at(snapshot.actions, as_of_query)
    grouped = _bars_by_instrument(
        tuple(bar for bar in bar_selection.bars if bar.session_date <= as_of_session)
    )
    membership_selection = select_universe_memberships_at(
        snapshot.memberships, as_of_query, as_of_session
    )
    member_ids = {
        membership.instrument.instrument_id for membership in membership_selection.memberships
    }
    ambiguous_membership_ids = {
        ambiguity.instrument_id for ambiguity in membership_selection.ambiguities
    }
    topology_conflicted_ids = {
        *(conflict.instrument_id for conflict in bar_selection.unresolved_conflicts),
        *(conflict.instrument_id for conflict in action_selection.unresolved_conflicts),
        *(conflict.instrument_id for conflict in membership_selection.topology_conflicts),
    }
    conflicts = snapshot.unresolved_critical_instruments(as_of_query)
    provisional: list[tuple[DailyBar, str, Decimal, Decimal, Decimal]] = []
    exclusions: list[ScannerExclusion] = []
    quality_warnings: list[str] = []
    for instrument_id in identifiers:
        if instrument_id in topology_conflicted_ids:
            exclusions.append(ScannerExclusion(instrument_id, "visible revision topology conflict"))
            continue
        if instrument_id in ambiguous_membership_ids:
            exclusions.append(
                ScannerExclusion(instrument_id, "ambiguous point-in-time universe membership")
            )
            continue
        if instrument_id not in member_ids:
            exclusions.append(ScannerExclusion(instrument_id, "not in the point-in-time universe"))
            continue
        if instrument_id in conflicts:
            exclusions.append(ScannerExclusion(instrument_id, "unresolved critical data conflict"))
            continue
        symbol = snapshot.display_symbol(instrument_id, as_of_query)
        if symbol is None:
            exclusions.append(ScannerExclusion(instrument_id, "symbol continuity is unavailable"))
            continue
        rejected_action = next(
            (
                action
                for action in _visible_corporate_actions(
                    snapshot, instrument_id, as_of_query, None, as_of_session
                )
                if not _accepted_corporate_action_for_research(action)
            ),
            None,
        )
        if rejected_action is not None:
            reason = _corporate_action_quality_reason(rejected_action)
            exclusions.append(
                ScannerExclusion(instrument_id, reason, rejected_action.quality.status)
            )
            quality_warnings.append(f"{instrument_id.value}: {reason}")
            continue
        window = tuple(
            grouped.get(instrument_id, {}).get(session_date) for session_date in window_dates
        )
        if any(bar is None for bar in window):
            exclusions.append(
                ScannerExclusion(instrument_id, "missing bar in required 21-session window")
            )
            continue
        typed_window = tuple(bar for bar in window if bar is not None)
        invalid = next((bar for bar in typed_window if not accepted_for_research(bar)), None)
        if invalid is not None:
            reason = (
                "price basis is not proven unadjusted"
                if invalid.price_basis.value != "unadjusted"
                else "quality gate abstention"
            )
            exclusions.append(ScannerExclusion(instrument_id, reason, invalid.quality.status))
            quality_warnings.append(f"{instrument_id.value}: {reason}")
            continue
        current = typed_window[-1]
        if current.close < _MIN_CLOSE:
            exclusions.append(ScannerExclusion(instrument_id, "close below $5 minimum"))
            continue
        prior = typed_window[:-1]
        median_dollar_volume = Decimal(
            str(median(tuple(bar.close * Decimal(bar.volume) for bar in prior)))
        )
        if median_dollar_volume < _MIN_DOLLAR_VOLUME:
            exclusions.append(
                ScannerExclusion(instrument_id, "trailing median dollar volume below $10M")
            )
            continue
        median_volume = Decimal(str(median(tuple(bar.volume for bar in prior))))
        if median_volume <= _ZERO:
            exclusions.append(
                ScannerExclusion(instrument_id, "prior 20-session median volume is zero")
            )
            continue
        adjusted_start = _split_adjusted_close(
            prior[0], snapshot.actions, as_of_query, as_of_session
        )
        provisional.append(
            (
                current,
                symbol,
                (current.close / adjusted_start) - _ONE,
                Decimal(current.volume) / median_volume,
                median_dollar_volume,
            )
        )
    provisional.sort(key=lambda item: (-item[2], -item[3], item[0].instrument.instrument_id.value))
    candidates = tuple(
        ScannerCandidate(
            bar.instrument,
            symbol,
            as_of_session,
            momentum,
            relative_volume,
            bar.close,
            median_dollar_volume,
            snapshot.manifest.data_version,
            _snapshot_content_digest(snapshot),
            _SCANNER_VERSION,
            rank,
        )
        for rank, (bar, symbol, momentum, relative_volume, median_dollar_volume) in enumerate(
            provisional[:5], start=1
        )
    )
    return _scanner_run(
        snapshot,
        as_of_session,
        as_of_query,
        candidates,
        tuple(sorted(exclusions, key=lambda value: (value.instrument_id.value, value.reason))),
        tuple(sorted(set(quality_warnings))),
    )


def run_five_session_baseline_backtest(
    *, snapshot: HistoricalSnapshot, query: PointInTimeQuery
) -> BacktestRun:
    """Run the costed baseline with per-signal knowledge cutoffs and explicit unavailable fills."""
    if not isinstance(snapshot, HistoricalSnapshot):
        raise TypeError("snapshot must be a HistoricalSnapshot")
    if not isinstance(query, PointInTimeQuery):
        raise TypeError("query must be a PointInTimeQuery")
    ordered_sessions = tuple(
        sorted(
            (
                session
                for session in _visible_sessions(snapshot, query, None)
                if session.closes_at <= query.effective_at
            ),
            key=lambda value: value.session_date,
        )
    )
    if len(ordered_sessions) < 27:
        raise ValueError("baseline requires at least 27 completed sessions")
    strategy_net = _ONE
    strategy_gross = _ONE
    benchmark_net = _ONE
    benchmark_gross = _ONE
    equity_curve = [_ONE]
    fills: list[BacktestFill] = []
    warnings: list[str] = []
    exclusions: list[str] = []
    quality_warnings: list[str] = []
    scans: list[ScannerRun] = []
    trade_count = 0
    benchmark_trade_count = 0
    strategy_entry_count = 0
    benchmark_entry_count = 0
    strategy_unexited_entries: list[BacktestFill] = []
    benchmark_unexited_entries: list[BacktestFill] = []
    skipped_fill_count = 0
    winning_trades = 0
    for signal_index in range(20, len(ordered_sessions) - 5, 5):
        signal_session = ordered_sessions[signal_index]
        entry_session = ordered_sessions[signal_index + 1]
        exit_session = ordered_sessions[signal_index + 5]
        signal_query = _query_at_session_close(query, signal_session)
        scan = scan_momentum_relative_volume(
            snapshot=snapshot, query=signal_query, as_of_session=signal_session.session_date
        )
        scans.append(scan)
        exclusions.extend(
            f"{signal_session.session_date.isoformat()}:{item.instrument_id.value}:{item.reason}"
            for item in scan.exclusions
        )
        quality_warnings.extend(scan.quality_warnings)
        strategy_ids = tuple(candidate.instrument.instrument_id for candidate in scan.candidates)
        strategy_returns, strategy_fills, strategy_skips, strategy_reasons = _period_returns(
            snapshot=snapshot,
            query=query,
            signal_query=signal_query,
            instrument_ids=strategy_ids,
            entry_session=entry_session,
            exit_session=exit_session,
            entry_side="entry",
            exit_side="exit",
        )
        fills.extend(strategy_fills)
        strategy_entry_count += _filled_entry_count(strategy_fills, "entry")
        strategy_unexited_entries.extend(
            _entered_but_unexited_entries(strategy_fills, "entry", "exit")
        )
        skipped_fill_count += strategy_skips
        exclusions.extend(strategy_reasons)
        if strategy_returns:
            net_values = [value[0] for value in strategy_returns]
            gross_values = [value[1] for value in strategy_returns]
            period_net = sum(net_values) / Decimal(len(net_values))
            strategy_net *= _ONE + period_net
            strategy_gross *= _ONE + (sum(gross_values) / Decimal(len(gross_values)))
            equity_curve.append(strategy_net)
            trade_count += len(net_values)
            winning_trades += sum(value > _ZERO for value in net_values)
        elif scan.candidates:
            warnings.append(
                f"{signal_session.session_date.isoformat()}: all candidate fills unavailable"
            )
        (
            benchmark_ids,
            benchmark_membership_exclusions,
            benchmark_conflicted_ids,
        ) = _eligible_universe_ids(snapshot, query, entry_session)
        exclusions.extend(
            f"{signal_session.session_date.isoformat()}:benchmark:{reason}"
            for reason in benchmark_membership_exclusions
        )
        benchmark_entry_conflicts = tuple(
            sorted(benchmark_conflicted_ids, key=lambda identifier: identifier.value)
        )
        if benchmark_entry_conflicts:
            benchmark_ids = tuple(
                sorted(
                    {*benchmark_ids, *benchmark_entry_conflicts},
                    key=lambda identifier: identifier.value,
                )
            )
            exclusions.extend(
                (
                    f"{signal_session.session_date.isoformat()}:benchmark:{identifier.value}:"
                    "unresolved critical data conflict makes the entry fill unavailable"
                )
                for identifier in benchmark_entry_conflicts
            )
        benchmark_returns, benchmark_fills, benchmark_skips, benchmark_reasons = _period_returns(
            snapshot=snapshot,
            query=query,
            signal_query=signal_query,
            instrument_ids=benchmark_ids,
            entry_session=entry_session,
            exit_session=exit_session,
            entry_side="benchmark_entry",
            exit_side="benchmark_exit",
        )
        fills.extend(benchmark_fills)
        benchmark_entry_count += _filled_entry_count(benchmark_fills, "benchmark_entry")
        benchmark_unexited_entries.extend(
            _entered_but_unexited_entries(benchmark_fills, "benchmark_entry", "benchmark_exit")
        )
        skipped_fill_count += benchmark_skips
        exclusions.extend(benchmark_reasons)
        if benchmark_returns:
            benchmark_net *= _ONE + (
                sum(value[0] for value in benchmark_returns) / Decimal(len(benchmark_returns))
            )
            benchmark_gross *= _ONE + (
                sum(value[1] for value in benchmark_returns) / Decimal(len(benchmark_returns))
            )
            benchmark_trade_count += len(benchmark_returns)
        elif benchmark_ids:
            warnings.append(
                f"{signal_session.session_date.isoformat()}: benchmark fills unavailable"
            )
    strategy_unexited_count = len(strategy_unexited_entries)
    benchmark_unexited_count = len(benchmark_unexited_entries)
    strategy_incomplete = strategy_unexited_count > 0
    benchmark_incomplete = benchmark_unexited_count > 0
    if strategy_incomplete:
        warnings.append(
            "strategy aggregate incomplete: entered-but-unexited positions withhold "
            "strategy return, gross return, hit rate, and drawdown"
        )
    if benchmark_incomplete:
        warnings.append(
            "benchmark aggregate incomplete: entered-but-unexited positions withhold "
            "benchmark net and gross return"
        )
    strategy_unexited_notional = _entry_notional(strategy_unexited_entries)
    benchmark_unexited_notional = _entry_notional(benchmark_unexited_entries)
    result = BacktestResult(
        strategy_version=_BACKTEST_VERSION,
        snapshot_digest=_snapshot_content_digest(snapshot),
        cost_model_version=_COST_MODEL_VERSION,
        start_session=ordered_sessions[20].session_date,
        end_session=ordered_sessions[-1].session_date,
        strategy_return=None if strategy_incomplete else strategy_net - _ONE,
        benchmark_return=None if benchmark_incomplete else benchmark_net - _ONE,
        gross_return=None if strategy_incomplete else strategy_gross - _ONE,
        benchmark_gross_return=None if benchmark_incomplete else benchmark_gross - _ONE,
        turnover=Decimal(trade_count * 2 + strategy_unexited_count),
        hit_rate=(
            None
            if strategy_incomplete
            else (Decimal(winning_trades) / Decimal(trade_count) if trade_count else _ZERO)
        ),
        max_drawdown=None if strategy_incomplete else _max_drawdown(tuple(equity_curve)),
        trade_count=trade_count,
        skipped_fill_count=skipped_fill_count,
        fill_count=len(fills),
        scanner_version=_SCANNER_VERSION,
        configuration=(
            "signal_cadence_sessions=5",
            "entry=next_session_open",
            "holding_completed_sessions=5",
            "cost_per_side=0.0015",
            "benchmark=point_in_time_equal_weight_same_dates_and_costs",
            "unexited_positions=withhold_affected_aggregate_statistics_and_count_entry_turnover",
        ),
        exclusions=tuple(sorted(set(exclusions))),
        quality_warnings=tuple(sorted(set(quality_warnings))),
        warnings=tuple(sorted(set(warnings))),
        benchmark_turnover=Decimal(benchmark_trade_count * 2 + benchmark_unexited_count),
        benchmark_trade_count=benchmark_trade_count,
        strategy_entry_count=strategy_entry_count,
        benchmark_entry_count=benchmark_entry_count,
        strategy_unexited_position_count=strategy_unexited_count,
        benchmark_unexited_position_count=benchmark_unexited_count,
        strategy_unexited_entry_notional=strategy_unexited_notional,
        benchmark_unexited_entry_notional=benchmark_unexited_notional,
        strategy_unexited_entry_cost=strategy_unexited_notional * _COST_PER_SIDE,
        benchmark_unexited_entry_cost=benchmark_unexited_notional * _COST_PER_SIDE,
        aggregate_status=(
            BacktestAggregateStatus.INCOMPLETE_POSITIONS
            if strategy_incomplete or benchmark_incomplete
            else BacktestAggregateStatus.COMPLETE
        ),
    )
    return BacktestRun(result, tuple(fills), tuple(scans))


def _scanner_run(
    snapshot: HistoricalSnapshot,
    as_of_session: date,
    query: PointInTimeQuery,
    candidates: tuple[ScannerCandidate, ...],
    exclusions: tuple[ScannerExclusion, ...],
    quality_warnings: tuple[str, ...],
) -> ScannerRun:
    return ScannerRun(
        as_of_session,
        candidates,
        exclusions,
        _SCANNER_VERSION,
        snapshot.manifest.data_version,
        _snapshot_content_digest(snapshot),
        query.effective_at,
        (
            "lookback_completed_sessions=20",
            "relative_volume=latest_volume/median_prior_20",
            "minimum_close=5",
            "minimum_median_dollar_volume=10000000",
            "maximum_candidates=5",
        ),
        quality_warnings,
    )


def _query_at_session_close(query: PointInTimeQuery, session: TradingSession) -> PointInTimeQuery:
    """Cap every independent knowledge cutoff at the signal/session close; never reuse final data."""
    close = session.closes_at
    cutoffs = query.knowledge_cutoffs
    return PointInTimeQuery(
        KnowledgeCutoffs(
            min(cutoffs.source_availability_cutoff, close),
            min(cutoffs.local_ingestion_cutoff, close),
            min(cutoffs.revision_availability_cutoff, close),
            min(cutoffs.normalized_parsing_cutoff, close),
            min(cutoffs.recording_cutoff, close),
        ),
        close,
    )


def _query_at_session_open(query: PointInTimeQuery, session: TradingSession) -> PointInTimeQuery:
    """Cap every independent knowledge cutoff and economic instant at a next-session opening fill."""
    open_at = session.opens_at
    cutoffs = query.knowledge_cutoffs
    return PointInTimeQuery(
        KnowledgeCutoffs(
            min(cutoffs.source_availability_cutoff, open_at),
            min(cutoffs.local_ingestion_cutoff, open_at),
            min(cutoffs.revision_availability_cutoff, open_at),
            min(cutoffs.normalized_parsing_cutoff, open_at),
            min(cutoffs.recording_cutoff, open_at),
        ),
        open_at,
    )


def _visible_sessions(
    snapshot: HistoricalSnapshot, query: PointInTimeQuery, through: date | None
) -> tuple[TradingSession, ...]:
    if through is not None:
        _require_session_date(through, field="through")
    selected = tuple(
        session
        for session in snapshot.sessions
        if session.is_knowledge_eligible(query)
        and (through is None or session.session_date <= through)
    )
    dates = tuple(session.session_date for session in selected)
    if len(dates) != len(set(dates)):
        raise ValueError("visible sessions must not contain a duplicate session date")
    return selected


def _session_by_date(
    sessions: tuple[TradingSession, ...], session_date: date
) -> TradingSession | None:
    return next((session for session in sessions if session.session_date == session_date), None)


def _snapshot_instrument_ids(snapshot: HistoricalSnapshot) -> tuple[InstrumentId, ...]:
    return tuple(
        sorted(
            {
                *(bar.instrument.instrument_id for bar in snapshot.bars),
                *(membership.instrument.instrument_id for membership in snapshot.memberships),
            },
            key=lambda identifier: identifier.value,
        )
    )


def _bars_by_instrument(bars: tuple[DailyBar, ...]) -> dict[InstrumentId, dict[date, DailyBar]]:
    grouped: dict[InstrumentId, dict[date, DailyBar]] = {}
    for bar in bars:
        by_date = grouped.setdefault(bar.instrument.instrument_id, {})
        if bar.session_date in by_date:
            raise ValueError("duplicate bars require an immutable unresolved critical conflict")
        by_date[bar.session_date] = bar
    return grouped


def _accepted_corporate_action_for_research(action: CorporateAction) -> bool:
    """Return whether an action's economics may be used by deterministic research."""
    if not isinstance(action, CorporateAction):
        raise TypeError("action must be a CorporateAction")
    return action.quality.status is QualityStatus.ACCEPTED


def _corporate_action_quality_reason(action: CorporateAction) -> str:
    """Describe an action-quality abstention without misclassifying it as missing data."""
    return (
        "corporate action quality gate abstention: "
        f"{action.kind.value} ({action.quality.status.value})"
    )


def _corporate_action_processing_key(action: CorporateAction) -> tuple[date, int, str]:
    """Return the canonical economic processing order for corporate actions."""
    return (
        action.effective_session,
        _CORPORATE_ACTION_PROCESSING_ORDER[action.kind],
        action.action_id,
    )


def _visible_corporate_actions(
    snapshot: HistoricalSnapshot,
    instrument_id: InstrumentId,
    query: PointInTimeQuery,
    first_session_exclusive: date | None,
    last_session_inclusive: date,
) -> tuple[CorporateAction, ...]:
    """Select point-in-time-visible actions in deterministic economic processing order.

    On one effective session, splits precede cash dividends so the dividend cash flow uses the
    post-split share count. The action ID remains the stable deterministic tiebreak within an
    action kind.
    """
    return tuple(
        sorted(
            (
                action
                for action in select_corporate_actions_at(snapshot.actions, query).actions
                if action.instrument.instrument_id == instrument_id
                and (
                    first_session_exclusive is None
                    or action.effective_session > first_session_exclusive
                )
                and action.effective_session <= last_session_inclusive
            ),
            key=_corporate_action_processing_key,
        )
    )


def _split_adjusted_close(
    bar: DailyBar,
    actions: tuple[CorporateAction, ...],
    query: PointInTimeQuery,
    as_of_session: date,
) -> Decimal:
    adjusted = bar.close
    for action in sorted(
        select_corporate_actions_at(actions, query).actions, key=_corporate_action_processing_key
    ):
        if (
            action.instrument.instrument_id == bar.instrument.instrument_id
            and action.kind is CorporateActionKind.SPLIT
            and bar.session_date < action.effective_session <= as_of_session
        ):
            if not _accepted_corporate_action_for_research(action):
                raise ValueError(
                    "non-accepted corporate actions must be excluded before calculating momentum"
                )
            assert action.split_ratio is not None
            adjusted /= action.split_ratio
    return adjusted


def _snapshot_content_digest(snapshot: HistoricalSnapshot) -> str:
    """Bind research output to every canonical immutable snapshot input, not catalog metadata."""
    return sha256(canonical_snapshot_bytes(snapshot)).hexdigest()


def _eligible_universe_ids(
    snapshot: HistoricalSnapshot, query: PointInTimeQuery, entry_session: TradingSession
) -> tuple[tuple[InstrumentId, ...], tuple[str, ...], frozenset[InstrumentId]]:
    entry_query = _query_at_session_open(query, entry_session)
    conflicts = snapshot.unresolved_critical_instruments(entry_query)
    membership_selection = select_universe_memberships_at(
        snapshot.memberships, entry_query, entry_session.session_date
    )
    identifiers = tuple(
        sorted(
            {
                membership.instrument.instrument_id
                for membership in membership_selection.memberships
                if membership.instrument.instrument_id not in conflicts
            },
            key=lambda identifier: identifier.value,
        )
    )
    ambiguities = tuple(
        f"{ambiguity.instrument_id.value}:ambiguous point-in-time universe membership"
        for ambiguity in membership_selection.ambiguities
    )
    topology_conflicts = tuple(
        f"{conflict.instrument_id.value}:visible revision topology conflict"
        for conflict in membership_selection.topology_conflicts
    )
    conflicted_members = frozenset(
        membership.instrument.instrument_id
        for membership in membership_selection.memberships
        if membership.instrument.instrument_id in conflicts
    )
    return identifiers, (*ambiguities, *topology_conflicts), conflicted_members


def _bar_for_session(
    snapshot: HistoricalSnapshot,
    instrument_id: InstrumentId,
    session: TradingSession,
    query: PointInTimeQuery,
) -> DailyBar | None:
    return _selected_bar_for_session(
        select_daily_bars_at(snapshot.bars, query).bars, instrument_id, session
    )


def _selected_bar_for_session(
    bars: tuple[DailyBar, ...], instrument_id: InstrumentId, session: TradingSession
) -> DailyBar | None:
    """Find one selected bar after its conflict-bearing selection has already been evaluated."""
    matches = tuple(
        bar
        for bar in bars
        if bar.instrument.instrument_id == instrument_id
        and bar.session_date == session.session_date
    )
    if len(matches) > 1:
        raise ValueError("duplicate bars require an immutable unresolved critical conflict")
    return matches[0] if matches else None


def _bar_selection_conflicted(
    selection: DailyBarSelection, instrument_id: InstrumentId, session_date: date
) -> bool:
    """Return whether point-in-time topology withheld the exact requested immutable bar."""
    if not isinstance(selection, DailyBarSelection):
        raise TypeError("selection must be a DailyBarSelection")
    return any(
        conflict.instrument_id == instrument_id
        and conflict.lineage_id == f"{instrument_id.value}:{session_date.isoformat()}"
        for conflict in selection.unresolved_conflicts
    )


def _filled_entry_count(fills: list[BacktestFill], entry_side: str) -> int:
    """Count entries that became research positions rather than unavailable attempted fills."""
    return sum(fill.side == entry_side and fill.status == "filled" for fill in fills)


def _entered_but_unexited_entries(
    fills: list[BacktestFill], entry_side: str, exit_side: str
) -> tuple[BacktestFill, ...]:
    """Return entered positions whose paired audit exit is explicitly unavailable.

    ``_period_returns`` emits a filled entry immediately followed by that instrument's exit audit.
    Requiring the pair here prevents the aggregate from inferring an exit or silently omitting the
    known entry-side cost basis.
    """
    entries: list[BacktestFill] = []
    for index, entry in enumerate(fills):
        if entry.side != entry_side or entry.status != "filled":
            continue
        if index + 1 == len(fills):
            raise ValueError("a filled entry must retain its paired exit audit")
        exit_fill = fills[index + 1]
        if exit_fill.instrument_id != entry.instrument_id or exit_fill.side != exit_side:
            raise ValueError("a filled entry must be immediately followed by its paired exit audit")
        if exit_fill.status == "unavailable":
            entries.append(entry)
    return tuple(entries)


def _entry_notional(entries: list[BacktestFill]) -> Decimal:
    """Sum one-unit entered notionals without inventing a position size or exit value."""
    notional = _ZERO
    for entry in entries:
        assert entry.status == "filled"
        assert entry.price is not None
        notional += entry.price
    return notional


def _period_returns(
    *,
    snapshot: HistoricalSnapshot,
    query: PointInTimeQuery,
    signal_query: PointInTimeQuery,
    instrument_ids: tuple[InstrumentId, ...],
    entry_session: TradingSession,
    exit_session: TradingSession,
    entry_side: str,
    exit_side: str,
) -> tuple[list[tuple[Decimal, Decimal]], list[BacktestFill], int, list[str]]:
    if (
        exit_session.closes_at <= entry_session.opens_at
        or exit_session.session_date <= entry_session.session_date
    ):
        raise ValueError("baseline fills must use a later session and a positive elapsed duration")
    entry_query = _query_at_session_open(query, entry_session)
    exit_query = _query_at_session_close(query, exit_session)
    entry_selection = select_daily_bars_at(snapshot.bars, entry_query)
    exit_selection = select_daily_bars_at(snapshot.bars, exit_query)
    action_selection = select_corporate_actions_at(snapshot.actions, exit_query)
    entry_conflicts = snapshot.unresolved_critical_instruments(entry_query)
    exit_conflicts = snapshot.unresolved_critical_instruments(exit_query)
    values: list[tuple[Decimal, Decimal]] = []
    fills: list[BacktestFill] = []
    skipped = 0
    exclusions: list[str] = []
    for identifier in instrument_ids:
        entry = _selected_bar_for_session(entry_selection.bars, identifier, entry_session)
        entry_topology_conflicted = _bar_selection_conflicted(
            entry_selection, identifier, entry_session.session_date
        )
        if (
            identifier in entry_conflicts
            or entry_topology_conflicted
            or entry is None
            or not accepted_for_research(entry)
        ):
            skipped += 1
            reason = (
                "unresolved critical data conflict makes the entry fill unavailable"
                if identifier in entry_conflicts
                else (
                    "entry bar revision topology conflict makes the entry fill unavailable"
                    if entry_topology_conflicted
                    else "missing or ineligible entry bar"
                )
            )
            fills.append(
                BacktestFill(
                    identifier,
                    entry_side,
                    entry_session.opens_at,
                    None,
                    entry_session.session_date,
                    "unavailable",
                    reason,
                )
            )
            exclusions.append(f"{identifier.value}:{reason}")
            continue
        fills.append(
            BacktestFill(
                identifier, entry_side, entry_session.opens_at, entry.open, entry.session_date
            )
        )
        if identifier in exit_conflicts:
            skipped += 1
            reason = "unresolved critical data conflict makes the exit fill unavailable"
            fills.append(
                BacktestFill(
                    identifier,
                    exit_side,
                    exit_session.closes_at,
                    None,
                    exit_session.session_date,
                    "unavailable",
                    reason,
                )
            )
            exclusions.append(f"{identifier.value}:{reason}")
            continue
        period_actions = tuple(
            sorted(
                (
                    action
                    for action in action_selection.actions
                    if action.instrument.instrument_id == identifier
                    and action.effective_session > entry_session.session_date
                    and action.effective_session <= exit_session.session_date
                ),
                key=_corporate_action_processing_key,
            )
        )
        if any(
            conflict.instrument_id == identifier
            for conflict in action_selection.unresolved_conflicts
        ):
            skipped += 1
            reason = "corporate action revision topology conflict makes the exit fill unavailable"
            fills.append(
                BacktestFill(
                    identifier,
                    exit_side,
                    exit_session.closes_at,
                    None,
                    exit_session.session_date,
                    "unavailable",
                    reason,
                )
            )
            exclusions.append(f"{identifier.value}:{reason}")
            continue
        rejected_action = next(
            (
                action
                for action in period_actions
                if not _accepted_corporate_action_for_research(action)
            ),
            None,
        )
        if rejected_action is not None:
            skipped += 1
            reason = (
                f"{_corporate_action_quality_reason(rejected_action)} "
                "makes the exit fill unavailable"
            )
            fills.append(
                BacktestFill(
                    identifier,
                    exit_side,
                    exit_session.closes_at,
                    None,
                    exit_session.session_date,
                    "unavailable",
                    reason,
                )
            )
            exclusions.append(f"{identifier.value}:{reason}")
            continue
        exit_bar = _selected_bar_for_session(exit_selection.bars, identifier, exit_session)
        exit_conflicted = _bar_selection_conflicted(
            exit_selection, identifier, exit_session.session_date
        )
        if exit_conflicted or exit_bar is None or not accepted_for_research(exit_bar):
            skipped += 1
            reason = (
                "exit bar revision topology conflict makes the exit fill unavailable"
                if exit_conflicted
                else "missing or ineligible exit bar"
            )
            fills.append(
                BacktestFill(
                    identifier,
                    exit_side,
                    exit_session.closes_at,
                    None,
                    exit_session.session_date,
                    "unavailable",
                    reason,
                )
            )
            exclusions.append(f"{identifier.value}:{reason}")
            continue
        if any(action.kind is CorporateActionKind.DELISTING for action in period_actions):
            skipped += 1
            reason = "delisting makes the exit fill unavailable"
            fills.append(
                BacktestFill(
                    identifier,
                    exit_side,
                    exit_session.closes_at,
                    None,
                    exit_session.session_date,
                    "unavailable",
                    reason,
                )
            )
            exclusions.append(f"{identifier.value}:{reason}")
            continue
        share_multiplier = _ONE
        dividends = _ZERO
        for action in period_actions:
            if action.kind is CorporateActionKind.SPLIT:
                assert action.split_ratio is not None
                share_multiplier *= action.split_ratio
            elif action.kind is CorporateActionKind.CASH_DIVIDEND:
                assert action.cash_amount is not None
                dividends += action.cash_amount * share_multiplier
        economic_exit_value = exit_bar.close * share_multiplier
        fills.append(
            BacktestFill(
                identifier,
                exit_side,
                exit_session.closes_at,
                exit_bar.close,
                exit_bar.session_date,
                cash_dividend=dividends,
            )
        )
        gross = ((economic_exit_value + dividends) / entry.open) - _ONE
        net = (
            (economic_exit_value * (_ONE - _COST_PER_SIDE) + dividends)
            / (entry.open * (_ONE + _COST_PER_SIDE))
        ) - _ONE
        values.append((net, gross))
    return values, fills, skipped, exclusions


def _max_drawdown(equity_curve: tuple[Decimal, ...]) -> Decimal:
    peak = equity_curve[0]
    drawdown = _ZERO
    for value in equity_curve:
        peak = max(peak, value)
        drawdown = min(drawdown, (value / peak) - _ONE)
    return drawdown
