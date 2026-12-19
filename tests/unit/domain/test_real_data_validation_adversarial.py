"""Adversarial primitive-event tests for Milestone 7 Slice 2."""

from __future__ import annotations

import json
from collections.abc import Callable
from decimal import ROUND_DOWN, Context, Decimal, DefaultContext, getcontext, setcontext
from hashlib import sha256
from typing import Any, cast

import pytest

from ai_trading_lab.domain.real_data_validation import (
    STARTING_EQUITY,
    AccountingSnapshot,
    CloseValuation,
    CompletedRoundTrip,
    CorporateActionEvent,
    CorporateActionType,
    ExecutedFill,
    FeeEvent,
    FillSide,
    FrozenUniverse,
    LiquidityObservation,
    OrderInstruction,
    PortfolioPrimitiveEvidence,
    PortfolioRole,
    PrivateValidationOutcome,
    RealDataLeanCase,
    RealDataLeanEvidence,
    RealDataReconciliationStatus,
    ScheduledFillEvent,
    SessionRange,
    SlippageEvent,
    TerminalValidationEvidence,
    calculate_core_performance,
    freeze_session_19_top_50,
    real_data_lean_case_from_bytes,
    real_data_lean_evidence_from_bytes,
    reconcile_lean_performance,
    reconcile_real_data_lean_runs,
    spy_relative_return,
)

_DIGEST = sha256(b"m7-v2-test").hexdigest()


def stable_id(value: object) -> str:
    return f"sid-v1-{sha256(str(value).encode('ascii')).hexdigest()}"


def frozen_universe() -> FrozenUniverse:
    return FrozenUniverse(
        tuple(stable_id(f"asset-{index:02d}") for index in range(50)),
        stable_id("spy"),
    )


def core_evidence(
    session_range: SessionRange,
    *,
    round_trips: int = 1,
    exit_price: str = "102",
    portfolio_role: PortfolioRole = PortfolioRole.STRATEGY,
) -> PortfolioPrimitiveEvidence:
    universe = frozen_universe()
    if portfolio_role is PortfolioRole.BENCHMARK:
        round_trips = 1
    quantity = 190
    orders: list[OrderInstruction] = []
    fills: list[ExecutedFill] = []
    valuations: list[CloseValuation] = []
    held_by_session: dict[int, str] = {}
    for index in range(round_trips):
        entry_session = session_range.start + index * 2
        exit_session = (
            session_range.end if portfolio_role is PortfolioRole.BENCHMARK else entry_session + 1
        )
        instrument_id = (
            stable_id("spy")
            if portfolio_role is PortfolioRole.BENCHMARK
            else stable_id(f"asset-{index:02d}")
        )
        orders.extend(
            (
                OrderInstruction(
                    f"decision-entry-{index:02d}",
                    f"order-entry-{index:02d}",
                    instrument_id,
                    entry_session,
                    ScheduledFillEvent.ENTRY,
                    FillSide.BUY,
                    quantity,
                    Decimal("100"),
                    Decimal("100"),
                    1_000_000,
                ),
                OrderInstruction(
                    f"decision-exit-{index:02d}",
                    f"order-exit-{index:02d}",
                    instrument_id,
                    exit_session,
                    ScheduledFillEvent.EXIT,
                    FillSide.SELL,
                    quantity,
                    Decimal(exit_price),
                    Decimal(exit_price),
                    1_000_000,
                ),
            )
        )
        fills.extend(
            (
                ExecutedFill(
                    f"fill-entry-{index:02d}",
                    f"order-entry-{index:02d}",
                    instrument_id,
                    entry_session,
                    ScheduledFillEvent.ENTRY,
                    FillSide.BUY,
                    quantity,
                    Decimal("100"),
                ),
                ExecutedFill(
                    f"fill-exit-{index:02d}",
                    f"order-exit-{index:02d}",
                    instrument_id,
                    exit_session,
                    ScheduledFillEvent.EXIT,
                    FillSide.SELL,
                    quantity,
                    Decimal(exit_price),
                ),
            )
        )
        held_by_session[entry_session] = instrument_id
    for session in range(session_range.start, session_range.end + 1):
        idle_id = (
            stable_id("spy") if portfolio_role is PortfolioRole.BENCHMARK else stable_id("asset-49")
        )
        valuations.append(CloseValuation(session, idle_id, Decimal("100")))
        held_id = held_by_session.get(session)
        if held_id is not None and held_id != idle_id:
            valuations.append(CloseValuation(session, held_id, Decimal("100")))
    return PortfolioPrimitiveEvidence(
        session_range,
        portfolio_role,
        universe.digest,
        universe.benchmark_instrument_id,
        tuple(orders),
        tuple(fills),
        (),
        tuple(valuations),
    )


def lean_evidence(core: PortfolioPrimitiveEvidence) -> PortfolioPrimitiveEvidence:
    engine_fills: list[ExecutedFill] = []
    fees: list[FeeEvent] = []
    slippage: list[SlippageEvent] = []
    for order in core.orders:
        share = min(Decimal(order.quantity) / Decimal(order.reference_volume), Decimal("0.025"))
        per_share = (order.slippage_reference_price * Decimal("0.1") * share * share).quantize(
            Decimal("0.000000000000000001")
        )
        price = (
            order.base_execution_price + per_share
            if order.side is FillSide.BUY
            else order.base_execution_price - per_share
        ).quantize(Decimal("0.000000000000000001"))
        fill = next(value for value in core.fills if value.order_id == order.order_id)
        engine_fills.append(
            ExecutedFill(
                fill.fill_id,
                fill.order_id,
                fill.stable_instrument_id,
                fill.session_index,
                fill.event,
                fill.side,
                fill.quantity,
                price,
            )
        )
        fill_value = (price * order.quantity).quantize(Decimal("0.000000000000000001"))
        fee = min(
            max(Decimal(order.quantity) * Decimal("0.005"), Decimal("1")),
            fill_value * Decimal("0.01"),
        ).quantize(Decimal("0.000000000000000001"))
        fees.append(FeeEvent(order.order_id, fee))
        slippage.append(
            SlippageEvent(
                order.order_id,
                (per_share * order.quantity).quantize(Decimal("0.000000000000000001")),
            )
        )
    orders_by_session = {order.session_index: order for order in core.orders}
    valuations_by_session: dict[int, dict[str, Decimal]] = {}
    for value in core.close_valuations:
        valuations_by_session.setdefault(value.session_index, {})[value.stable_instrument_id] = (
            value.raw_close
        )
    cash = STARTING_EQUITY
    holdings: dict[str, int] = {}
    entry_orders: dict[str, str] = {}
    snapshots: list[AccountingSnapshot] = []
    trips: list[CompletedRoundTrip] = []
    fills_by_order = {fill.order_id: fill for fill in engine_fills}
    fee_by_order = {value.order_id: value.amount for value in fees}
    for session in range(core.evaluation_range.start, core.evaluation_range.end + 1):
        session_order = orders_by_session.get(session)
        if session_order is not None:
            fill = fills_by_order[session_order.order_id]
            if session_order.event is ScheduledFillEvent.ENTRY:
                cash -= fill.execution_price * fill.quantity
                holdings[session_order.stable_instrument_id] = fill.quantity
                entry_orders[session_order.stable_instrument_id] = session_order.order_id
            else:
                cash += fill.execution_price * fill.quantity
                holdings[session_order.stable_instrument_id] = 0
                trips.append(
                    CompletedRoundTrip(
                        session_order.stable_instrument_id,
                        entry_orders.pop(session_order.stable_instrument_id),
                        session_order.order_id,
                    )
                )
            cash -= fee_by_order[session_order.order_id]
        held = tuple(sorted((key, value) for key, value in holdings.items() if value))
        equity = cash + sum(
            Decimal(quantity) * valuations_by_session[session][stable_id]
            for stable_id, quantity in held
        )
        snapshots.append(AccountingSnapshot(session, cash, held, equity))
    return PortfolioPrimitiveEvidence(
        core.evaluation_range,
        core.portfolio_role,
        core.frozen_universe_digest,
        core.benchmark_instrument_id,
        core.orders,
        tuple(engine_fills),
        core.corporate_actions,
        core.close_valuations,
        tuple(fees),
        tuple(slippage),
        tuple(snapshots),
        tuple(trips),
    )


def test_authoritative_performance_is_reconstructed_from_primitives() -> None:
    primitive = core_evidence(SessionRange(10, 11))
    result = calculate_core_performance(primitive, frozen_universe())
    assert result.ending_equity == Decimal("100322.430")
    assert result.net_return == result.ending_equity / STARTING_EQUITY - 1
    assert result.turnover == Decimal("0.3838")
    assert result.completed_round_trips == 1
    with pytest.raises(TypeError):
        cast(Callable[..., object], type(result))(STARTING_EQUITY, Decimal("999999"))


def test_fill_fabrication_and_missing_close_fail_closed() -> None:
    primitive = core_evidence(SessionRange(10, 11))
    partial = ExecutedFill(
        "fill-entry-00",
        "order-entry-00",
        stable_id("asset-00"),
        10,
        ScheduledFillEvent.ENTRY,
        FillSide.BUY,
        2,
        Decimal("100"),
    )
    forged = PortfolioPrimitiveEvidence(
        primitive.evaluation_range,
        primitive.portfolio_role,
        primitive.frozen_universe_digest,
        primitive.benchmark_instrument_id,
        primitive.orders,
        (partial, *primitive.fills[1:]),
        (),
        primitive.close_valuations,
    )
    with pytest.raises(ValueError, match="partial or residual"):
        calculate_core_performance(forged, frozen_universe())
    missing = PortfolioPrimitiveEvidence(
        primitive.evaluation_range,
        primitive.portfolio_role,
        primitive.frozen_universe_digest,
        primitive.benchmark_instrument_id,
        primitive.orders,
        primitive.fills,
        (),
        tuple(
            v for v in primitive.close_valuations if v.stable_instrument_id == stable_id("asset-49")
        ),
    )
    with pytest.raises(ValueError, match="lacks an unambiguous"):
        calculate_core_performance(missing, frozen_universe())

    undersized_orders = tuple(
        OrderInstruction(
            value.decision_id,
            value.order_id,
            value.stable_instrument_id,
            value.session_index,
            value.event,
            value.side,
            1,
            value.base_execution_price,
            value.slippage_reference_price,
            value.reference_volume,
        )
        for value in primitive.orders
    )
    undersized_fills = tuple(
        ExecutedFill(
            value.fill_id,
            value.order_id,
            value.stable_instrument_id,
            value.session_index,
            value.event,
            value.side,
            1,
            value.execution_price,
        )
        for value in primitive.fills
    )
    undersized = PortfolioPrimitiveEvidence(
        primitive.evaluation_range,
        primitive.portfolio_role,
        primitive.frozen_universe_digest,
        primitive.benchmark_instrument_id,
        undersized_orders,
        undersized_fills,
        (),
        primitive.close_valuations,
    )
    with pytest.raises(ValueError, match=r"exact whole-share 0\.19"):
        calculate_core_performance(undersized, frozen_universe())


def test_ambiguous_corporate_action_fails_closed() -> None:
    with pytest.raises(ValueError, match="exact source artifact digest"):
        CorporateActionEvent("delisting", stable_id("asset-00"), 10, CorporateActionType.DELISTING)
    with pytest.raises(ValueError, match="exact source artifact digest"):
        CorporateActionEvent(
            "invented-dividend",
            stable_id("asset-00"),
            10,
            CorporateActionType.CASH_DIVIDEND,
            cash_amount_per_share=Decimal("1000"),
        )
    with pytest.raises(ValueError, match="economics must reconcile exactly"):
        CorporateActionEvent(
            "split",
            stable_id("asset-00"),
            10,
            CorporateActionType.SPLIT,
            split_ratio=Decimal("2"),
            exact_economics_reconciled=False,
        )
    with pytest.raises(ValueError, match="economics must reconcile exactly"):
        CorporateActionEvent(
            "dividend",
            stable_id("asset-00"),
            10,
            CorporateActionType.CASH_DIVIDEND,
            cash_amount_per_share=Decimal("1000"),
            exact_economics_reconciled=False,
        )


def test_same_session_entry_precedes_exit_independent_of_order_identifiers() -> None:
    universe = frozen_universe()

    def replay(entry_id: str, exit_id: str) -> tuple[Decimal, Decimal, Decimal, int]:
        original = core_evidence(SessionRange(10, 11))
        entry, exit_order = original.orders
        entry_fill, exit_fill = original.fills
        orders = (
            OrderInstruction(
                entry.decision_id,
                entry_id,
                entry.stable_instrument_id,
                10,
                entry.event,
                entry.side,
                entry.quantity,
                entry.base_execution_price,
                entry.slippage_reference_price,
                entry.reference_volume,
            ),
            OrderInstruction(
                exit_order.decision_id,
                exit_id,
                exit_order.stable_instrument_id,
                10,
                exit_order.event,
                exit_order.side,
                exit_order.quantity,
                exit_order.base_execution_price,
                exit_order.slippage_reference_price,
                exit_order.reference_volume,
            ),
        )
        fills = (
            ExecutedFill(
                entry_fill.fill_id,
                entry_id,
                entry_fill.stable_instrument_id,
                10,
                entry_fill.event,
                entry_fill.side,
                entry_fill.quantity,
                entry_fill.execution_price,
            ),
            ExecutedFill(
                exit_fill.fill_id,
                exit_id,
                exit_fill.stable_instrument_id,
                10,
                exit_fill.event,
                exit_fill.side,
                exit_fill.quantity,
                exit_fill.execution_price,
            ),
        )
        result = calculate_core_performance(
            PortfolioPrimitiveEvidence(
                original.evaluation_range,
                original.portfolio_role,
                original.frozen_universe_digest,
                original.benchmark_instrument_id,
                orders,
                fills,
                original.corporate_actions,
                original.close_valuations,
            ),
            universe,
        )
        return (
            result.ending_equity,
            result.net_return,
            result.turnover,
            result.completed_round_trips,
        )

    assert replay("a-entry", "z-exit") == replay("z-entry", "a-exit")
    assert replay("z-entry", "a-exit")[-1] == 1


def test_fractional_split_uses_exact_same_session_cash_in_lieu() -> None:
    universe = frozen_universe()
    original = core_evidence(SessionRange(10, 11))
    entry_order, original_exit = original.orders
    entry_fill, original_exit_fill = original.fills
    exit_order = OrderInstruction(
        original_exit.decision_id,
        original_exit.order_id,
        original_exit.stable_instrument_id,
        original_exit.session_index,
        original_exit.event,
        original_exit.side,
        62,
        Decimal("300"),
        Decimal("300"),
        original_exit.reference_volume,
    )
    exit_fill = ExecutedFill(
        original_exit_fill.fill_id,
        original_exit_fill.order_id,
        original_exit_fill.stable_instrument_id,
        original_exit_fill.session_index,
        original_exit_fill.event,
        original_exit_fill.side,
        62,
        Decimal("300"),
    )
    split = CorporateActionEvent(
        "reverse-split",
        entry_order.stable_instrument_id,
        11,
        CorporateActionType.SPLIT,
        split_ratio=Decimal("0.33"),
        economics_digest=_DIGEST,
    )
    cash_in_lieu = CorporateActionEvent(
        "fractional-cash",
        entry_order.stable_instrument_id,
        11,
        CorporateActionType.CASH_IN_LIEU,
        cash_amount_per_share=Decimal("300"),
        economics_digest=_DIGEST,
    )

    def evidence(actions: tuple[CorporateActionEvent, ...]) -> PortfolioPrimitiveEvidence:
        return PortfolioPrimitiveEvidence(
            original.evaluation_range,
            original.portfolio_role,
            original.frozen_universe_digest,
            original.benchmark_instrument_id,
            (entry_order, exit_order),
            (entry_fill, exit_fill),
            actions,
            original.close_valuations,
        )

    result = calculate_core_performance(evidence((cash_in_lieu, split)), universe)

    assert result.completed_round_trips == 1
    assert result.ending_equity == Decimal("99753.60")
    assert result.turnover == Decimal("0.376")
    with pytest.raises(ValueError, match="requires sourced cash-in-lieu"):
        calculate_core_performance(evidence((split,)), universe)
    orphan_cash = CorporateActionEvent(
        "orphan-cash",
        entry_order.stable_instrument_id,
        10,
        CorporateActionType.CASH_IN_LIEU,
        cash_amount_per_share=Decimal("300"),
        economics_digest=_DIGEST,
    )
    with pytest.raises(ValueError, match="requires one same-session fractional split"):
        calculate_core_performance(evidence((orphan_cash,)), universe)
    duplicate_cash = CorporateActionEvent(
        "second-fractional-cash",
        entry_order.stable_instrument_id,
        11,
        CorporateActionType.CASH_IN_LIEU,
        cash_amount_per_share=Decimal("300"),
        economics_digest=_DIGEST,
    )
    with pytest.raises(ValueError, match="requires one same-session fractional split"):
        calculate_core_performance(evidence((split, cash_in_lieu, duplicate_cash)), universe)
    second_split = CorporateActionEvent(
        "second-split",
        entry_order.stable_instrument_id,
        11,
        CorporateActionType.SPLIT,
        split_ratio=Decimal("2"),
        economics_digest=_DIGEST,
    )
    for actions in (
        (split, second_split, cash_in_lieu),
        (
            CorporateActionEvent(
                "z-split",
                entry_order.stable_instrument_id,
                11,
                CorporateActionType.SPLIT,
                split_ratio=split.split_ratio,
                economics_digest=_DIGEST,
            ),
            CorporateActionEvent(
                "a-split",
                entry_order.stable_instrument_id,
                11,
                CorporateActionType.SPLIT,
                split_ratio=second_split.split_ratio,
                economics_digest=_DIGEST,
            ),
            cash_in_lieu,
        ),
    ):
        with pytest.raises(ValueError, match="lack authoritative chronology"):
            calculate_core_performance(evidence(actions), universe)


def test_boolean_designation_cannot_substitute_non_spy_benchmark() -> None:
    observations = tuple(
        LiquidityObservation(
            stable_id("fake-benchmark" if candidate == 60 else f"asset-{candidate:02d}"),
            "qqq" if candidate == 60 else f"a{candidate:02d}",
            session,
            Decimal("10"),
            1_000_000 - candidate,
            candidate == 60,
        )
        for candidate in range(61)
        for session in range(20)
    )

    with pytest.raises(ValueError, match="SPY ticker evidence"):
        freeze_session_19_top_50(observations)


def test_top_50_requires_complete_selection_window() -> None:
    observations = tuple(
        LiquidityObservation(
            stable_id("spy" if candidate == 60 else f"id-{candidate:02d}"),
            "spy" if candidate == 60 else f"s{candidate:02d}",
            session,
            Decimal(candidate + 1),
            100,
            candidate == 60,
        )
        for candidate in range(61)
        for session in range(20)
    )
    assert freeze_session_19_top_50(observations).selected_instrument_ids[0] == stable_id("id-59")
    with pytest.raises(ValueError, match="sessions 0-19 exactly once"):
        freeze_session_19_top_50(observations[:-1])


def test_top_50_rejects_only_49_complete_rankable_series() -> None:
    observations = tuple(
        LiquidityObservation(
            stable_id("spy" if candidate == 49 else f"id-{candidate:02d}"),
            "SPY" if candidate == 49 else f"S{candidate:02d}",
            session,
            Decimal(candidate + 1),
            100,
            candidate == 49,
        )
        for candidate in range(50)
        for session in range(20)
    )

    with pytest.raises(ValueError, match="at least 50 non-benchmark candidates"):
        freeze_session_19_top_50(observations)


def test_lean_match_reconstructs_claims_and_rejects_false_self_claim() -> None:
    core_strategy = core_evidence(SessionRange(405, 499), round_trips=20)
    core_spy = core_evidence(SessionRange(405, 499), portfolio_role=PortfolioRole.BENCHMARK)
    case = RealDataLeanCase(
        _DIGEST,
        _DIGEST,
        _DIGEST,
        _DIGEST,
        "configuration",
        _DIGEST,
        frozen_universe(),
        core_strategy,
        core_spy,
        _DIGEST,
        _DIGEST,
    )
    evidence = RealDataLeanEvidence(
        case.digest,
        case.decisions_digest,
        lean_evidence(core_strategy),
        lean_evidence(core_spy),
    )
    raw = evidence.canonical_bytes()
    assert real_data_lean_evidence_from_bytes(raw) == evidence
    reconciliation, performance = reconcile_real_data_lean_runs(case, raw, raw)
    assert reconciliation.status is RealDataReconciliationStatus.MATCH
    assert performance is not None and performance[0].completed_round_trips == 20

    snapshots = list(evidence.strategy.reported_snapshots)
    first = snapshots[0]
    snapshots[0] = AccountingSnapshot(
        first.session_index,
        first.cash + 1,
        first.holdings,
        first.portfolio_equity + 1,
    )
    false_claim = RealDataLeanEvidence(
        case.digest,
        case.decisions_digest,
        PortfolioPrimitiveEvidence(
            evidence.strategy.evaluation_range,
            evidence.strategy.portfolio_role,
            evidence.strategy.frozen_universe_digest,
            evidence.strategy.benchmark_instrument_id,
            evidence.strategy.orders,
            evidence.strategy.fills,
            evidence.strategy.corporate_actions,
            evidence.strategy.close_valuations,
            evidence.strategy.fee_events,
            evidence.strategy.slippage_events,
            tuple(snapshots),
            evidence.strategy.reported_round_trips,
        ),
        evidence.benchmark,
    ).canonical_bytes()
    mismatch, _ = reconcile_real_data_lean_runs(case, false_claim, false_claim)
    assert mismatch.status is RealDataReconciliationStatus.MISMATCH
    assert any("independently reconcile" in value for value in mismatch.mismatches)


def test_lean_runs_must_be_byte_identical() -> None:
    core = core_evidence(SessionRange(405, 499), round_trips=1)
    benchmark = core_evidence(SessionRange(405, 499), portfolio_role=PortfolioRole.BENCHMARK)
    case = RealDataLeanCase(
        _DIGEST,
        _DIGEST,
        _DIGEST,
        _DIGEST,
        "configuration",
        _DIGEST,
        frozen_universe(),
        core,
        benchmark,
        _DIGEST,
        _DIGEST,
    )
    reconciliation, evidence = reconcile_real_data_lean_runs(case, b"{}", b"[]")
    assert evidence is None
    assert reconciliation.status is RealDataReconciliationStatus.MISMATCH
    assert "byte-identical" in reconciliation.mismatches[0]


def test_decimal_results_ignore_hostile_context_and_default_context() -> None:
    original_current = getcontext().copy()
    original_default = DefaultContext.copy()
    primitive = core_evidence(SessionRange(10, 11))
    holdout_strategy = core_evidence(SessionRange(405, 499), round_trips=20)
    holdout_spy = core_evidence(
        SessionRange(405, 499),
        exit_price="100",
        portfolio_role=PortfolioRole.BENCHMARK,
    )
    case = RealDataLeanCase(
        _DIGEST,
        _DIGEST,
        _DIGEST,
        _DIGEST,
        "configuration",
        _DIGEST,
        frozen_universe(),
        holdout_strategy,
        holdout_spy,
        _DIGEST,
        _DIGEST,
    )
    lean = RealDataLeanEvidence(
        case.digest,
        case.decisions_digest,
        lean_evidence(holdout_strategy),
        lean_evidence(holdout_spy),
    )
    lean_raw = lean.canonical_bytes()
    reconciliation, lean_performance = reconcile_real_data_lean_runs(case, lean_raw, lean_raw)
    assert lean_performance is not None
    lean_strategy, lean_spy = lean_performance
    core_strategy = calculate_core_performance(holdout_strategy, frozen_universe())
    core_spy = calculate_core_performance(holdout_spy, frozen_universe())
    observations = tuple(
        LiquidityObservation(
            stable_id("spy" if candidate == 60 else f"id-{candidate:02d}"),
            "spy" if candidate == 60 else f"s{candidate:02d}",
            session,
            Decimal("1.23456789") + candidate,
            100_000 + session,
            candidate == 60,
        )
        for candidate in range(61)
        for session in range(20)
    )
    try:
        setcontext(Context(prec=3, rounding=ROUND_DOWN))
        DefaultContext.prec = 2
        DefaultContext.rounding = ROUND_DOWN
        first = calculate_core_performance(primitive, frozen_universe())
        first_relative = spy_relative_return(Decimal("0.123456789"), Decimal("0.0123456789"))
        first_universe = freeze_session_19_top_50(observations)
        first_case_bytes = real_data_lean_case_from_bytes(case.canonical_bytes()).canonical_bytes()
        first_terminal = TerminalValidationEvidence(
            PrivateValidationOutcome.WATCH,
            _DIGEST,
            reconciliation,
            core_strategy,
            spy_relative_return(core_strategy.net_return, core_spy.net_return),
            lean_strategy,
            spy_relative_return(lean_strategy.net_return, lean_spy.net_return),
            (),
        )
        setcontext(Context(prec=7, rounding=ROUND_DOWN))
        DefaultContext.prec = 5
        second = calculate_core_performance(primitive, frozen_universe())
        second_relative = spy_relative_return(Decimal("0.123456789"), Decimal("0.0123456789"))
        second_universe = freeze_session_19_top_50(observations)
        second_case_bytes = real_data_lean_case_from_bytes(case.canonical_bytes()).canonical_bytes()
        second_terminal = TerminalValidationEvidence(
            PrivateValidationOutcome.WATCH,
            _DIGEST,
            reconciliation,
            core_strategy,
            spy_relative_return(core_strategy.net_return, core_spy.net_return),
            lean_strategy,
            spy_relative_return(lean_strategy.net_return, lean_spy.net_return),
            (),
        )
    finally:
        setcontext(original_current)
        DefaultContext.prec = original_default.prec
        DefaultContext.rounding = original_default.rounding
    assert first == second
    assert first_relative == second_relative
    assert first_universe == second_universe
    assert first_case_bytes == second_case_bytes
    assert first_terminal == second_terminal


def test_cash_only_or_substituted_spy_fails_closed() -> None:
    universe = frozen_universe()
    session_range = SessionRange(405, 499)
    cash_only = PortfolioPrimitiveEvidence(
        session_range,
        PortfolioRole.BENCHMARK,
        universe.digest,
        universe.benchmark_instrument_id,
        (),
        (),
        (),
        tuple(
            CloseValuation(session, stable_id("spy"), Decimal("100")) for session in range(405, 500)
        ),
    )
    with pytest.raises(ValueError, match="one real same-window"):
        calculate_core_performance(cash_only, universe)

    substituted = core_evidence(session_range, portfolio_role=PortfolioRole.BENCHMARK)
    object.__setattr__(substituted.orders[0], "stable_instrument_id", stable_id("asset-00"))
    with pytest.raises(ValueError, match="outside their issued universe"):
        calculate_core_performance(substituted, universe)


def test_lean_fee_slippage_volume_and_direction_are_independently_derived() -> None:
    universe = frozen_universe()
    core = core_evidence(SessionRange(10, 11))
    engine = lean_evidence(core)

    forged_fees = list(engine.fee_events)
    forged_fees[0] = FeeEvent(forged_fees[0].order_id, forged_fees[0].amount + Decimal("0.01"))
    bad_fee = PortfolioPrimitiveEvidence(
        engine.evaluation_range,
        engine.portfolio_role,
        engine.frozen_universe_digest,
        engine.benchmark_instrument_id,
        engine.orders,
        engine.fills,
        engine.corporate_actions,
        engine.close_valuations,
        tuple(forged_fees),
        engine.slippage_events,
        engine.reported_snapshots,
        engine.reported_round_trips,
    )
    with pytest.raises(ValueError, match="IB order fee"):
        reconcile_lean_performance(bad_fee, universe)

    forged_slippage = list(engine.slippage_events)
    forged_slippage[0] = SlippageEvent(
        forged_slippage[0].order_id, forged_slippage[0].amount + Decimal("0.01")
    )
    bad_slippage = PortfolioPrimitiveEvidence(
        engine.evaluation_range,
        engine.portfolio_role,
        engine.frozen_universe_digest,
        engine.benchmark_instrument_id,
        engine.orders,
        engine.fills,
        engine.corporate_actions,
        engine.close_valuations,
        engine.fee_events,
        tuple(forged_slippage),
        engine.reported_snapshots,
        engine.reported_round_trips,
    )
    with pytest.raises(ValueError, match="slippage claim"):
        reconcile_lean_performance(bad_slippage, universe)

    first = engine.orders[0]
    forged_order = OrderInstruction(
        first.decision_id,
        first.order_id,
        first.stable_instrument_id,
        first.session_index,
        first.event,
        first.side,
        first.quantity,
        first.base_execution_price,
        first.slippage_reference_price,
        1,
    )
    bad_volume = PortfolioPrimitiveEvidence(
        engine.evaluation_range,
        engine.portfolio_role,
        engine.frozen_universe_digest,
        engine.benchmark_instrument_id,
        (forged_order, *engine.orders[1:]),
        engine.fills,
        engine.corporate_actions,
        engine.close_valuations,
        engine.fee_events,
        engine.slippage_events,
        engine.reported_snapshots,
        engine.reported_round_trips,
    )
    with pytest.raises(ValueError, match="directional slippage"):
        reconcile_lean_performance(bad_volume, universe)

    sell_order = engine.orders[1]
    sell_fill = engine.fills[1]
    wrong_direction = ExecutedFill(
        sell_fill.fill_id,
        sell_fill.order_id,
        sell_fill.stable_instrument_id,
        sell_fill.session_index,
        sell_fill.event,
        sell_fill.side,
        sell_fill.quantity,
        sell_order.base_execution_price
        + (sell_order.base_execution_price - sell_fill.execution_price),
    )
    bad_direction = PortfolioPrimitiveEvidence(
        engine.evaluation_range,
        engine.portfolio_role,
        engine.frozen_universe_digest,
        engine.benchmark_instrument_id,
        engine.orders,
        (engine.fills[0], wrong_direction),
        engine.corporate_actions,
        engine.close_valuations,
        engine.fee_events,
        engine.slippage_events,
        engine.reported_snapshots,
        engine.reported_round_trips,
    )
    with pytest.raises(ValueError, match="directional slippage"):
        reconcile_lean_performance(bad_direction, universe)


def test_lean_multiple_fill_events_must_sum_exact_order_quantity() -> None:
    universe = frozen_universe()
    engine = lean_evidence(core_evidence(SessionRange(10, 11)))
    original = engine.fills[0]
    split = (
        ExecutedFill(
            "fill-entry-part-a",
            original.order_id,
            original.stable_instrument_id,
            original.session_index,
            original.event,
            original.side,
            100,
            original.execution_price,
        ),
        ExecutedFill(
            "fill-entry-part-b",
            original.order_id,
            original.stable_instrument_id,
            original.session_index,
            original.event,
            original.side,
            90,
            original.execution_price,
        ),
    )
    exact = PortfolioPrimitiveEvidence(
        engine.evaluation_range,
        engine.portfolio_role,
        engine.frozen_universe_digest,
        engine.benchmark_instrument_id,
        engine.orders,
        (*split, *engine.fills[1:]),
        engine.corporate_actions,
        engine.close_valuations,
        engine.fee_events,
        engine.slippage_events,
        engine.reported_snapshots,
        engine.reported_round_trips,
    )
    assert reconcile_lean_performance(exact, universe).completed_round_trips == 1
    residual = ExecutedFill(
        split[1].fill_id,
        split[1].order_id,
        split[1].stable_instrument_id,
        split[1].session_index,
        split[1].event,
        split[1].side,
        89,
        split[1].execution_price,
    )
    incomplete = PortfolioPrimitiveEvidence(
        exact.evaluation_range,
        exact.portfolio_role,
        exact.frozen_universe_digest,
        exact.benchmark_instrument_id,
        exact.orders,
        (split[0], residual, *exact.fills[2:]),
        exact.corporate_actions,
        exact.close_valuations,
        exact.fee_events,
        exact.slippage_events,
        exact.reported_snapshots,
        exact.reported_round_trips,
    )
    with pytest.raises(ValueError, match="partial or residual"):
        reconcile_lean_performance(incomplete, universe)


def test_v4_codec_rejects_old_missing_and_extra_schema() -> None:
    core = core_evidence(SessionRange(405, 499))
    benchmark = core_evidence(SessionRange(405, 499), portfolio_role=PortfolioRole.BENCHMARK)
    case = RealDataLeanCase(
        _DIGEST,
        _DIGEST,
        _DIGEST,
        _DIGEST,
        "configuration",
        _DIGEST,
        frozen_universe(),
        core,
        benchmark,
        _DIGEST,
        _DIGEST,
    )
    payload = json.loads(case.canonical_bytes())
    for mutation in ("old", "extra", "missing-volume"):
        candidate: dict[str, Any] = json.loads(case.canonical_bytes())
        if mutation == "old":
            candidate["schema"] = "m7-real-data-lean-case-v3"
        elif mutation == "extra":
            candidate["extra"] = 1
        else:
            candidate["core_strategy"]["orders"][0].pop("reference_volume")
        raw = json.dumps(candidate, sort_keys=True, separators=(",", ":")).encode("ascii")
        with pytest.raises(ValueError):
            real_data_lean_case_from_bytes(raw)
    assert payload["schema"] == "m7-real-data-lean-case-v4"

    raw_identity: dict[str, Any] = json.loads(case.canonical_bytes())
    raw_identity["frozen_universe"]["selected_instrument_ids"][0] = "BBG000000016"
    with pytest.raises(ValueError, match="opaque neutral stable identity"):
        real_data_lean_case_from_bytes(
            json.dumps(raw_identity, sort_keys=True, separators=(",", ":")).encode("ascii")
        )

    evidence = RealDataLeanEvidence(
        case.digest,
        case.decisions_digest,
        lean_evidence(core),
        lean_evidence(benchmark),
    )
    evidence_payload: dict[str, Any] = json.loads(evidence.canonical_bytes())
    evidence_payload["schema"] = "m7-real-data-lean-evidence-v3"
    with pytest.raises(ValueError, match="LEAN evidence schema"):
        real_data_lean_evidence_from_bytes(
            json.dumps(evidence_payload, sort_keys=True, separators=(",", ":")).encode("ascii")
        )


def test_post_release_provider_blocker_is_not_a_terminal_outcome() -> None:
    assert "PROVIDER_BLOCKER" not in PrivateValidationOutcome.__members__
