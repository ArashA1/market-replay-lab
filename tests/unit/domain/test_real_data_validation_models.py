"""Financial and fail-closed models for Milestone 7 Slice 2 real-data validation."""

from __future__ import annotations

from decimal import (
    ROUND_CEILING,
    ROUND_DOWN,
    ROUND_FLOOR,
    Context,
    Decimal,
    DefaultContext,
    getcontext,
    setcontext,
)
from hashlib import sha256
from itertools import pairwise

import pytest
from test_real_data_validation_adversarial import (
    core_evidence,
    frozen_universe,
    lean_evidence,
    stable_id,
)

import ai_trading_lab.domain.real_data_validation_evidence as duration_model
from ai_trading_lab.domain.real_data_validation import (
    STARTING_EQUITY,
    AcquisitionBudget,
    CloseValuation,
    ConfigurationPerformance,
    ExecutedFill,
    FillSide,
    FoldEvaluationBinding,
    FoldPerformance,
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
    TerminalValidationEvidence,
    calculate_core_performance,
    evaluate_fold,
    fixed_real_data_folds,
    freeze_session_19_top_50,
    real_data_lean_evidence_from_bytes,
    reconcile_lean_fills,
    reconcile_real_data_lean_runs,
    select_configuration,
    spy_relative_return,
)

_DIGEST = sha256(b"m7-test").hexdigest()


def test_acquisition_duration_growth_model_zero_and_one_request_boundaries() -> None:
    budget = AcquisitionBudget()
    zero = duration_model._acquisition_duration_breakdown(
        estimated_requests=0,
        minimum_request_interval_seconds=12.5,
        estimated_raw_bytes=0,
        existing_requests=0,
        existing_raw_bytes=0,
    )
    one = duration_model._acquisition_duration_breakdown(
        estimated_requests=1,
        minimum_request_interval_seconds=12.5,
        estimated_raw_bytes=0,
        existing_requests=0,
        existing_raw_bytes=0,
    )

    assert zero.target_metadata_checks == 0
    assert zero.metadata_local_seconds == 0
    assert zero.target_verification_seconds == 1
    assert budget.estimated_duration_seconds(0, estimated_raw_bytes=0) == zero.total_seconds == 1
    assert one.target_metadata_checks == 18 * (16 + 4)
    assert one.paced_seconds == 13
    assert one.linear_local_seconds == 5
    assert one.metadata_local_seconds == 1
    assert budget.estimated_duration_seconds(1, estimated_raw_bytes=0) == one.total_seconds == 19


@pytest.mark.parametrize(
    ("estimated_requests", "existing_requests"),
    ((1, 0), (1, 17), (7, 3), (393, 17), (500, 0)),
)
def test_acquisition_duration_growth_envelope_is_the_exact_post_addition_sum(
    estimated_requests: int, existing_requests: int
) -> None:
    base_targets = 16 + existing_requests * 4
    independently_summed = 18 * sum(
        base_targets + request_number * 4 for request_number in range(1, estimated_requests + 1)
    )
    modeled = duration_model._growth_aware_metadata_checks(estimated_requests, existing_requests)

    assert modeled == independently_summed
    assert modeled >= estimated_requests * 18 * (base_targets + 4)


def test_acquisition_duration_existing_requests_contribute_to_every_new_guarded_write() -> None:
    requests = 11
    without_existing = duration_model._growth_aware_metadata_checks(requests, 0)
    with_existing = duration_model._growth_aware_metadata_checks(requests, 17)

    assert with_existing - without_existing == 18 * requests * 17 * 4


def test_acquisition_duration_exact_v5_projection_and_integer_ceiling() -> None:
    breakdown = duration_model._acquisition_duration_breakdown(
        estimated_requests=393,
        minimum_request_interval_seconds=12.5,
        estimated_raw_bytes=1_215_534_911,
        existing_requests=17,
        existing_raw_bytes=999,
    )
    denominator = 2_198 * 466
    scaled_metadata_work = 6_168_528 * 620

    assert breakdown.target_metadata_checks == 6_168_528
    assert breakdown.metadata_local_seconds == 3_734
    assert breakdown.paced_seconds == 4_913
    assert breakdown.target_verification_seconds == 10
    assert breakdown.total_seconds == 8_657
    assert (breakdown.metadata_local_seconds - 1) * denominator < scaled_metadata_work
    assert scaled_metadata_work <= breakdown.metadata_local_seconds * denominator
    assert Decimal("214.434175") + breakdown.total_seconds == Decimal("8871.434175")
    assert Decimal("8871.434175").to_integral_value(rounding=ROUND_CEILING) == 8_872


def test_acquisition_duration_is_monotone_and_cannot_weaken_the_three_hour_cap() -> None:
    budget = AcquisitionBudget()
    estimates = tuple(
        budget.estimated_duration_seconds(
            requests,
            estimated_raw_bytes=requests * 1024,
            existing_requests=17,
            existing_raw_bytes=999,
        )
        for requests in range(501)
    )

    assert all(later >= earlier for earlier, later in pairwise(estimates))
    assert duration_model.MAXIMUM_DURATION_SECONDS == 10_800
    with pytest.raises(ValueError, match="cannot relax the three-hour cap"):
        AcquisitionBudget(maximum_duration_seconds=10_801)


def _configuration(identifier: str, worst_relative: str, turnover: str) -> ConfigurationPerformance:
    result_folds: list[FoldPerformance] = []
    universe = frozen_universe()
    for fold_index, (train, purge, validation) in enumerate(fixed_real_data_folds()):
        result_folds.append(
            evaluate_fold(
                FoldEvaluationBinding(
                    _DIGEST,
                    _DIGEST,
                    _DIGEST,
                    universe.digest,
                    fold_index,
                    train,
                    purge,
                    validation,
                    identifier,
                    "code-v1",
                    "cost-v1",
                    "split-v1",
                ),
                _targeted_primitives(validation, worst_relative, turnover),
                core_evidence(
                    validation,
                    exit_price="100",
                    portfolio_role=PortfolioRole.BENCHMARK,
                ),
                universe,
            )
        )
    return ConfigurationPerformance(identifier, tuple(result_folds))


def _targeted_primitives(
    session_range: SessionRange,
    net_return: str,
    turnover: str,
) -> PortfolioPrimitiveEvidence:
    round_trips = 10
    with_decimal_cost = Decimal("0.0015")
    total_notional = Decimal(turnover) * STARTING_EQUITY
    profit = Decimal(net_return) * STARTING_EQUITY
    entry_notional = (total_notional * (1 - with_decimal_cost) - profit) / (2 * round_trips)
    exit_notional = total_notional / round_trips - entry_notional
    quantity = int(
        (STARTING_EQUITY * Decimal("0.19") / entry_notional).to_integral_value(rounding=ROUND_FLOOR)
    )
    assert quantity == 1
    orders: list[OrderInstruction] = []
    fills: list[ExecutedFill] = []
    held_by_session: dict[int, tuple[str, Decimal]] = {}
    for index in range(round_trips):
        entry_session = session_range.start + 2 * index
        exit_session = entry_session + 1
        instrument_id = stable_id(f"asset-{index:02d}")
        entry_order = OrderInstruction(
            f"decision-entry-{index:02d}",
            f"order-entry-{index:02d}",
            instrument_id,
            entry_session,
            ScheduledFillEvent.ENTRY,
            FillSide.BUY,
            quantity,
            entry_notional,
            entry_notional,
            1_000_000,
        )
        exit_order = OrderInstruction(
            f"decision-exit-{index:02d}",
            f"order-exit-{index:02d}",
            instrument_id,
            exit_session,
            ScheduledFillEvent.EXIT,
            FillSide.SELL,
            quantity,
            exit_notional,
            exit_notional,
            1_000_000,
        )
        orders.extend((entry_order, exit_order))
        fills.extend(
            (
                ExecutedFill(
                    f"fill-entry-{index:02d}",
                    entry_order.order_id,
                    instrument_id,
                    entry_session,
                    ScheduledFillEvent.ENTRY,
                    FillSide.BUY,
                    quantity,
                    entry_notional,
                ),
                ExecutedFill(
                    f"fill-exit-{index:02d}",
                    exit_order.order_id,
                    instrument_id,
                    exit_session,
                    ScheduledFillEvent.EXIT,
                    FillSide.SELL,
                    quantity,
                    exit_notional,
                ),
            )
        )
        held_by_session[entry_session] = (instrument_id, entry_notional)
    valuations: list[CloseValuation] = []
    for session in range(session_range.start, session_range.end + 1):
        valuations.append(CloseValuation(session, stable_id("asset-49"), Decimal("1")))
        held = held_by_session.get(session)
        if held is not None:
            valuations.append(CloseValuation(session, held[0], held[1]))
    return PortfolioPrimitiveEvidence(
        session_range,
        PortfolioRole.STRATEGY,
        frozen_universe().digest,
        frozen_universe().benchmark_instrument_id,
        tuple(orders),
        tuple(fills),
        (),
        tuple(valuations),
    )


def test_top_50_uses_median_dollar_volume_and_stable_identity_tie_break() -> None:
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

    frozen = freeze_session_19_top_50(observations)

    assert len(frozen.selected_instrument_ids) == 50
    assert frozen.selected_instrument_ids[0] == stable_id("id-59")
    assert frozen.selected_instrument_ids[-1] == stable_id("id-10")
    assert frozen.benchmark_instrument_id == stable_id("spy")
    assert stable_id("spy") not in frozen.selected_instrument_ids


def test_fill_reconciliation_rejects_residual_partial_fill() -> None:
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


def test_core_performance_applies_each_filled_side_and_samples_all_closes() -> None:
    result = calculate_core_performance(core_evidence(SessionRange(10, 11)), frozen_universe())

    assert result.ending_equity == Decimal("100322.430")
    assert result.net_return == result.ending_equity / STARTING_EQUITY - 1
    assert result.turnover == Decimal("0.3838")
    assert result.completed_round_trips == 1
    assert result.maximum_drawdown == Decimal("0.000285")


def test_lean_may_report_multiple_exact_fill_events_but_core_may_not() -> None:
    primitive = core_evidence(SessionRange(10, 11))
    engine = lean_evidence(primitive)

    assert reconcile_lean_fills(engine, frozen_universe()) == 1
    with pytest.raises(ValueError, match="engine claims"):
        calculate_core_performance(engine, frozen_universe())


def test_spy_relative_return_uses_multiplicative_equation() -> None:
    assert spy_relative_return(Decimal("0.10"), Decimal("0.05")) == (
        Decimal("1.10") / Decimal("1.05") - 1
    )


def test_configuration_tie_break_uses_lower_aggregate_turnover_then_stable_id() -> None:
    values = (
        _configuration("z", "0.03", "3.8"),
        _configuration("b", "0.03", "3.7"),
        _configuration("a", "0.03", "3.7"),
        _configuration("c", "0.02", "3.6"),
        _configuration("d", "0.01", "3.6"),
        _configuration("e", "0.00", "3.6"),
    )

    original_current = getcontext().copy()
    original_default = DefaultContext.copy()
    try:
        setcontext(Context(prec=3, rounding=ROUND_DOWN))
        DefaultContext.prec = 2
        DefaultContext.rounding = ROUND_DOWN
        first = select_configuration(values)
        setcontext(Context(prec=7, rounding=ROUND_DOWN))
        DefaultContext.prec = 5
        second = select_configuration(values)
    finally:
        setcontext(original_current)
        DefaultContext.prec = original_default.prec
        DefaultContext.rounding = original_default.rounding

    assert first.configuration_id == second.configuration_id == "a"


def test_watch_requires_identical_reconciled_lean_runs_and_both_cost_model_gates() -> None:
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

    decoded = real_data_lean_evidence_from_bytes(raw)
    reconciliation, compared = reconcile_real_data_lean_runs(case, raw, raw)

    assert decoded == evidence
    assert compared is not None
    assert reconciliation.status is RealDataReconciliationStatus.MATCH
    lean_strategy, lean_spy = compared
    core_result = calculate_core_performance(core_strategy, frozen_universe())
    core_spy_result = calculate_core_performance(core_spy, frozen_universe())
    terminal = TerminalValidationEvidence(
        PrivateValidationOutcome.WATCH,
        _DIGEST,
        reconciliation,
        core_result,
        spy_relative_return(core_result.net_return, core_spy_result.net_return),
        lean_strategy,
        spy_relative_return(lean_strategy.net_return, lean_spy.net_return),
        (),
    )
    assert terminal.outcome is PrivateValidationOutcome.WATCH


def test_lean_financial_results_need_not_equal_core_cost_model() -> None:
    core_strategy = core_evidence(SessionRange(405, 499), round_trips=1)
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

    reconciliation, compared = reconcile_real_data_lean_runs(
        case, evidence.canonical_bytes(), evidence.canonical_bytes()
    )

    assert reconciliation.status is RealDataReconciliationStatus.MATCH
    assert compared is not None
    assert (
        compared[0].net_return
        != calculate_core_performance(core_strategy, frozen_universe()).net_return
    )


def test_canonical_lean_evidence_rejects_nonidentical_second_run() -> None:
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
