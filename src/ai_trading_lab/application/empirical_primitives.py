"""Provider-neutral construction of fixed M7 empirical portfolio primitives."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal, localcontext

from ai_trading_lab.domain.parameter_screening import (
    ScreeningConfiguration,
    canonical_screening_configurations,
)
from ai_trading_lab.domain.real_data_validation import (
    STARTING_EQUITY,
    BulkAcquisitionReceipt,
    CloseValuation,
    CorporateActionEvent,
    CorporateActionType,
    ExecutedFill,
    FillSide,
    FoldPrimitiveSource,
    FrozenUniverse,
    HoldoutReleaseReceipt,
    OrderInstruction,
    PortfolioPrimitiveEvidence,
    PortfolioRole,
    PrivateBundleSource,
    PrivateCorporateActionSource,
    PrivateHoldoutSource,
    RawHoldoutSeal,
    ScheduledFillEvent,
    SessionRange,
    real_data_decimal_context,
    validate_neutral_stable_instrument_id,
)

_ALLOCATION = Decimal("0.19")


@dataclass(frozen=True, slots=True)
class EmpiricalSessionBar:
    """One provider-neutral raw-price completed-session projection."""

    session_index: int
    raw_open: Decimal
    raw_close: Decimal
    volume: int
    open_reference_volume: int
    close_reference_volume: int

    def __post_init__(self) -> None:
        if type(self.session_index) is not int or not 0 <= self.session_index < 500:
            raise ValueError("empirical bar session index is outside the fixed horizon")
        for price in (self.raw_open, self.raw_close):
            if type(price) is not Decimal or not price.is_finite() or price <= 0:
                raise ValueError("empirical prices must be finite positive Decimals")
        for volume in (self.volume, self.open_reference_volume, self.close_reference_volume):
            if type(volume) is not int or volume <= 0:
                raise ValueError("empirical volumes must be positive whole numbers")


@dataclass(frozen=True, slots=True)
class EmpiricalInstrumentSeries:
    """Exact stable-identity series after provider-specific parsing has finished."""

    stable_instrument_id: str
    bars: tuple[EmpiricalSessionBar, ...]

    def __post_init__(self) -> None:
        validate_neutral_stable_instrument_id(
            self.stable_instrument_id, field_name="empirical series stable identity"
        )
        if type(self.bars) is not tuple or any(
            type(v) is not EmpiricalSessionBar for v in self.bars
        ):
            raise TypeError("empirical bars must be exact typed values")
        if len(self.bars) not in {400, 500} or tuple(
            value.session_index for value in self.bars
        ) != tuple(range(len(self.bars))):
            raise ValueError("empirical series requires exactly sessions 0-399 or 0-499")


def _median(values: tuple[Decimal, ...]) -> Decimal:
    ordered = tuple(sorted(values))
    if len(ordered) != 20:
        raise ValueError("empirical screening requires exactly 20 prior sessions")
    return (ordered[9] + ordered[10]) / Decimal(2)


def _selected_at(
    configuration: ScreeningConfiguration,
    signal_index: int,
    series_by_id: dict[str, EmpiricalInstrumentSeries],
) -> tuple[str, ...]:
    ranked: list[tuple[Decimal, Decimal, str]] = []
    with localcontext(real_data_decimal_context()):
        for stable_id, series in series_by_id.items():
            window = series.bars[signal_index - 20 : signal_index + 1]
            if len(window) != 21:
                raise ValueError("empirical signal lacks its exact 21-session window")
            prior = window[:-1]
            current = window[-1]
            median_volume = _median(tuple(Decimal(value.volume) for value in prior))
            median_dollar_volume = _median(
                tuple(value.raw_close * Decimal(value.volume) for value in prior)
            )
            if median_volume <= 0:
                continue
            momentum = current.raw_close / prior[0].raw_close - Decimal(1)
            relative_volume = Decimal(current.volume) / median_volume
            if (
                current.raw_close >= configuration.minimum_close
                and median_dollar_volume >= configuration.minimum_median_dollar_volume
                and momentum >= configuration.momentum_threshold
                and relative_volume >= configuration.relative_volume_threshold
            ):
                ranked.append((-momentum, -relative_volume, stable_id))
    return tuple(value[2] for value in sorted(ranked)[:5])


def _event(source: PrivateCorporateActionSource) -> CorporateActionEvent:
    return CorporateActionEvent(
        source.action_id,
        source.stable_instrument_id,
        source.session_index,
        source.action_type,
        source.split_ratio,
        source.cash_amount_per_share,
        source.new_ticker,
        True,
        source.source_artifact.content_sha256,
    )


def _quantity_after_actions(
    quantity: int,
    actions: tuple[PrivateCorporateActionSource, ...],
) -> int:
    with localcontext(real_data_decimal_context()):
        current = Decimal(quantity)
        fractional = Decimal(0)
        priority = {
            CorporateActionType.SPLIT: 0,
            CorporateActionType.CASH_DIVIDEND: 1,
            CorporateActionType.TICKER_CHANGE: 2,
            CorporateActionType.DELISTING: 3,
            CorporateActionType.CASH_IN_LIEU: 4,
        }
        for action in sorted(
            actions,
            key=lambda value: (
                value.session_index,
                priority[value.action_type],
                value.action_id,
            ),
        ):
            if action.action_type is CorporateActionType.SPLIT:
                if action.split_ratio is None:
                    raise ValueError("split action lacks one exact ratio")
                current *= action.split_ratio
                integral = current.to_integral_value(rounding=ROUND_FLOOR)
                fractional = current - integral
                current = integral
            elif action.action_type is CorporateActionType.CASH_IN_LIEU:
                if fractional == 0:
                    raise ValueError("cash-in-lieu lacks one fractional split")
                fractional = Decimal(0)
            elif action.action_type is CorporateActionType.DELISTING and current > 0:
                raise ValueError("held delisting has no scheduled round-trip exit")
        if fractional != 0:
            raise ValueError("fractional split lacks exact cash-in-lieu economics")
        return int(current)


def _portfolio(
    evaluation: SessionRange,
    role: PortfolioRole,
    universe: FrozenUniverse,
    configuration: ScreeningConfiguration,
    series_by_id: dict[str, EmpiricalInstrumentSeries],
    action_sources: tuple[PrivateCorporateActionSource, ...],
) -> PortfolioPrimitiveEvidence:
    orders: list[OrderInstruction] = []
    fills: list[ExecutedFill] = []
    cohorts: tuple[tuple[int, tuple[str, ...], int], ...]
    if role is PortfolioRole.BENCHMARK:
        cohorts = ((evaluation.start, (universe.benchmark_instrument_id,), evaluation.end),)
    else:
        cohorts = tuple(
            (
                signal + 1,
                _selected_at(configuration, signal, series_by_id),
                signal + 5,
            )
            for signal in range(evaluation.start, evaluation.end - 4, 5)
        )
    traded: set[str] = set()
    for cohort_index, (entry_index, identities, exit_index) in enumerate(cohorts):
        for stable_id in identities:
            series = series_by_id[stable_id]
            entry_bar = series.bars[entry_index]
            exit_bar = series.bars[exit_index]
            with localcontext(real_data_decimal_context()):
                quantity = int(
                    (STARTING_EQUITY * _ALLOCATION / entry_bar.raw_open).to_integral_value(
                        rounding=ROUND_FLOOR
                    )
                )
            if quantity <= 0:
                raise ValueError("fixed allocation produced no whole shares")
            relevant_actions = tuple(
                value
                for value in action_sources
                if value.stable_instrument_id == stable_id
                and entry_index <= value.session_index <= exit_index
            )
            exit_quantity = _quantity_after_actions(
                quantity,
                tuple(value for value in relevant_actions if value.session_index > entry_index),
            )
            prefix = f"{role.value.lower()}-{cohort_index:03d}-{stable_id}"
            entry_order = OrderInstruction(
                f"decision-{prefix}-entry",
                f"order-{prefix}-entry",
                stable_id,
                entry_index,
                ScheduledFillEvent.ENTRY,
                FillSide.BUY,
                quantity,
                entry_bar.raw_open,
                entry_bar.raw_open,
                entry_bar.open_reference_volume,
            )
            exit_order = OrderInstruction(
                f"decision-{prefix}-exit",
                f"order-{prefix}-exit",
                stable_id,
                exit_index,
                ScheduledFillEvent.EXIT,
                FillSide.SELL,
                exit_quantity,
                exit_bar.raw_close,
                exit_bar.raw_close,
                exit_bar.close_reference_volume,
            )
            orders.extend((entry_order, exit_order))
            fills.extend(
                (
                    ExecutedFill(
                        f"fill-{prefix}-entry",
                        entry_order.order_id,
                        stable_id,
                        entry_index,
                        ScheduledFillEvent.ENTRY,
                        FillSide.BUY,
                        quantity,
                        entry_bar.raw_open,
                    ),
                    ExecutedFill(
                        f"fill-{prefix}-exit",
                        exit_order.order_id,
                        stable_id,
                        exit_index,
                        ScheduledFillEvent.EXIT,
                        FillSide.SELL,
                        exit_quantity,
                        exit_bar.raw_close,
                    ),
                )
            )
            traded.add(stable_id)
    idle_identity = (
        universe.benchmark_instrument_id
        if role is PortfolioRole.BENCHMARK
        else universe.selected_instrument_ids[-1]
    )
    valuations = tuple(
        CloseValuation(session, stable_id, series_by_id[stable_id].bars[session].raw_close)
        for session in range(evaluation.start, evaluation.end + 1)
        for stable_id in sorted(traded | {idle_identity})
    )
    actions = tuple(
        _event(value)
        for value in action_sources
        if value.stable_instrument_id in traded
        and evaluation.start <= value.session_index <= evaluation.end
    )
    return PortfolioPrimitiveEvidence(
        evaluation,
        role,
        universe.digest,
        universe.benchmark_instrument_id,
        tuple(orders),
        tuple(fills),
        actions,
        valuations,
    )


def _exact_series_scope(
    universe: FrozenUniverse,
    selected_series: tuple[EmpiricalInstrumentSeries, ...],
    benchmark_series: EmpiricalInstrumentSeries,
) -> dict[str, EmpiricalInstrumentSeries]:
    selected_ids = tuple(value.stable_instrument_id for value in selected_series)
    if len(selected_series) != len(universe.selected_instrument_ids):
        raise ValueError("empirical selected series count is not the frozen top 50")
    if len(set(selected_ids)) != len(selected_ids):
        raise ValueError("empirical selected series contain duplicate identities")
    if set(selected_ids) != set(universe.selected_instrument_ids):
        raise ValueError("empirical selected series substituted the frozen top 50")
    if benchmark_series.stable_instrument_id != universe.benchmark_instrument_id:
        raise ValueError("empirical benchmark series substituted SPY")
    return {value.stable_instrument_id: value for value in selected_series}


def build_private_bundle_source(
    receipt: BulkAcquisitionReceipt,
    universe: FrozenUniverse,
    selected_series: tuple[EmpiricalInstrumentSeries, ...],
    benchmark_series: EmpiricalInstrumentSeries,
    action_sources: tuple[PrivateCorporateActionSource, ...],
    raw_holdout: RawHoldoutSeal,
) -> PrivateBundleSource:
    """Build the complete pre-holdout source without retaining sessions 400-499 primitives."""
    if any(len(value.bars) != 400 for value in (*selected_series, benchmark_series)):
        raise ValueError("pre-holdout construction may receive only sessions 0-399")
    series_by_id = _exact_series_scope(universe, selected_series, benchmark_series)
    fold_sources: list[FoldPrimitiveSource] = []
    for configuration in canonical_screening_configurations():
        for fold_index, evaluation in enumerate((SessionRange(245, 319), SessionRange(325, 399))):
            fold_sources.append(
                FoldPrimitiveSource(
                    configuration.configuration_id,
                    fold_index,
                    _portfolio(
                        evaluation,
                        PortfolioRole.STRATEGY,
                        universe,
                        configuration,
                        series_by_id,
                        action_sources,
                    ),
                    _portfolio(
                        evaluation,
                        PortfolioRole.BENCHMARK,
                        universe,
                        configuration,
                        {benchmark_series.stable_instrument_id: benchmark_series},
                        action_sources,
                    ),
                )
            )
    return PrivateBundleSource(
        receipt,
        universe,
        "m7-empirical-primitives-v1",
        "core-filled-side-0.0015-v1",
        "raw-price-actions-v1",
        tuple(fold_sources),
        tuple(value for value in action_sources if value.session_index <= 399),
        raw_holdout,
    )


def build_private_holdout_source(
    receipt: HoldoutReleaseReceipt,
    universe: FrozenUniverse,
    selected_series: tuple[EmpiricalInstrumentSeries, ...],
    benchmark_series: EmpiricalInstrumentSeries,
    action_sources: tuple[PrivateCorporateActionSource, ...],
    selected_configuration_id: str,
) -> PrivateHoldoutSource:
    """Construct terminal primitives only after the private port has consumed its claim."""
    if any(len(value.bars) != 500 for value in (*selected_series, benchmark_series)):
        raise ValueError("released holdout construction requires the exact 500-session source")
    configurations = {
        value.configuration_id: value for value in canonical_screening_configurations()
    }
    try:
        configuration = configurations[selected_configuration_id]
    except KeyError as error:
        raise ValueError("released configuration is not canonical") from error
    series_by_id = _exact_series_scope(universe, selected_series, benchmark_series)
    scoped_actions = tuple(value for value in action_sources if value.session_index >= 405)
    return PrivateHoldoutSource(
        receipt,
        receipt.holdout_identity,
        receipt.raw_holdout_digest,
        scoped_actions,
        _portfolio(
            SessionRange(405, 499),
            PortfolioRole.STRATEGY,
            universe,
            configuration,
            series_by_id,
            scoped_actions,
        ),
        _portfolio(
            SessionRange(405, 499),
            PortfolioRole.BENCHMARK,
            universe,
            configuration,
            {benchmark_series.stable_instrument_id: benchmark_series},
            scoped_actions,
        ),
    )


__all__ = (
    "EmpiricalInstrumentSeries",
    "EmpiricalSessionBar",
    "build_private_bundle_source",
    "build_private_holdout_source",
)
