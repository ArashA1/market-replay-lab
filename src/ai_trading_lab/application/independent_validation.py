"""Build and compare a bounded, digest-bound independent validation case."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields, is_dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from enum import Enum
from hashlib import sha256
from statistics import median
from typing import cast

from ai_trading_lab.application.historical_research import scan_momentum_relative_volume
from ai_trading_lab.application.ports.independent_validation import IndependentValidationEngine
from ai_trading_lab.application.research_validation import PreHoldoutResearchValidation
from ai_trading_lab.domain.data import PointInTimeQuery
from ai_trading_lab.domain.historical import (
    CorporateActionKind,
    DailyBar,
    select_corporate_actions_at,
    select_daily_bars_at,
)
from ai_trading_lab.domain.identifiers import InstrumentId
from ai_trading_lab.domain.independent_validation import (
    IndependentEngineEvidence,
    IndependentValidationCase,
    IndependentValidationComparison,
    ValidationBar,
    ValidationCandidate,
    ValidationCash,
    ValidationCorporateAction,
    ValidationExclusion,
    ValidationExecutionPlan,
    ValidationFee,
    ValidationFill,
    ValidationHolding,
    ValidationMembership,
    ValidationOrder,
    ValidationPortfolioValue,
    ValidationRawInput,
    ValidationSession,
    ValidationSignal,
    ValidationSlippage,
    ValidationStatus,
)
from ai_trading_lab.domain.temporal import UtcTimestamp

_DECIMAL_CONTEXT = Context(prec=28, rounding=ROUND_HALF_EVEN)
_QUANTUM = Decimal("0.000000000000000001")
_SIGNAL_DATES = (
    date(2022, 2, 1),
    date(2022, 2, 8),
    date(2022, 2, 15),
    date(2022, 2, 23),
    date(2022, 3, 2),
    date(2022, 3, 9),
)
_ENGINE_CONFIGURATION = (
    "exchange_hours=US-equity 09:30-16:00 America/New_York",
    "data_normalization=Raw",
    "fill_model=EquityFillModel",
    "fee_model=InteractiveBrokersFeeModel",
    "slippage_model=VolumeShareSlippageModel(0.025,0.1)",
    "long_only=true",
    "leverage=1",
    "whole_shares=true",
    "allocation_per_instrument=0.19",
    "maximum_gross_exposure=0.95",
    "fee_slippage_reserve=0.05",
)
_FINAL_INSTRUMENTS = tuple(
    InstrumentId(value) for value in ("aaa", "ddd", "eee", "renamed", "spy-synthetic")
)
_APPROVED_CASE_DIGEST = "4b7b3c7c9e205340bd0bbe398d2f34e23447f721d5dc03716ad4b71b5ffa3d0d"
_PROHIBITED_CASE_PROPERTIES = frozenset(
    {
        "holdout_observations",
        "holdout_seal",
        "seal",
        "commitment",
        "commitments",
        "release_request",
        "release_requests",
        "release_authority",
        "holdout_release",
    }
)


def _quantize(value: Decimal) -> Decimal:
    with localcontext(_DECIMAL_CONTEXT):
        return value.quantize(_QUANTUM)


def _timestamp_text(value: UtcTimestamp) -> str:
    return value.value.isoformat(timespec="seconds").replace("+00:00", "Z")


def _primitive(value: object) -> object:
    if isinstance(value, Decimal):
        return format(_quantize(value), "f")
    if isinstance(value, UtcTimestamp):
        return _timestamp_text(value)
    if isinstance(value, InstrumentId):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds").replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: _primitive(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, tuple | list):
        return [_primitive(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _primitive(item) for key, item in value.items()}
    return value


def _canonical_bytes(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
        "ascii"
    )


def independent_validation_case_bytes(validation_case: IndependentValidationCase) -> bytes:
    """Return the one canonical, deterministic case representation."""
    if not isinstance(validation_case, IndependentValidationCase):
        raise TypeError("validation_case must be an IndependentValidationCase")
    payload = cast(dict[str, object], _primitive(validation_case))
    return _canonical_bytes({"schema_version": "m7-independent-validation-v1", **payload})


def independent_validation_case_digest(validation_case: IndependentValidationCase) -> str:
    """Bind every exported case input with SHA-256."""
    return sha256(independent_validation_case_bytes(validation_case)).hexdigest()


def independent_engine_evidence_bytes(evidence: IndependentEngineEvidence) -> bytes:
    """Return canonical engine evidence bytes."""
    if not isinstance(evidence, IndependentEngineEvidence):
        raise TypeError("evidence must be IndependentEngineEvidence")
    payload = cast(dict[str, object], _primitive(evidence))
    return _canonical_bytes({"schema_version": "m7-independent-evidence-v1", **payload})


def independent_engine_evidence_digest(evidence: IndependentEngineEvidence) -> str:
    """Return the digest compared across the two required independent executions."""
    return sha256(independent_engine_evidence_bytes(evidence)).hexdigest()


def independent_validation_comparison_bytes(
    comparison: IndependentValidationComparison,
) -> bytes:
    """Return canonical fail-closed comparison evidence."""
    if not isinstance(comparison, IndependentValidationComparison):
        raise TypeError("comparison must be IndependentValidationComparison")
    payload = cast(dict[str, object], _primitive(comparison))
    return _canonical_bytes({"schema_version": "m7-independent-comparison-v1", **payload})


def _split_adjusted_start(
    *,
    start_bar: DailyBar,
    actions: Sequence[ValidationCorporateAction],
    signal_session: date,
) -> Decimal:
    value = start_bar.close
    for action in actions:
        if (
            action.instrument_id == start_bar.instrument.instrument_id
            and action.kind == "split"
            and start_bar.session_date < action.effective_session <= signal_session
        ):
            assert action.split_ratio is not None
            value /= action.split_ratio
    return value


def build_independent_validation_case(
    prepared: PreHoldoutResearchValidation,
) -> IndependentValidationCase:
    """Export only the revalidated sessions 0-54 projection and canonical scan evidence."""
    if type(prepared) is not PreHoldoutResearchValidation:
        raise TypeError("builder accepts only an exact PreHoldoutResearchValidation")
    snapshot = prepared.pre_holdout_snapshot
    if prepared.split_plan.untouched_holdout.start != 55 or len(snapshot.sessions) != 55:
        raise ValueError("Slice 1 requires a pre-holdout projection covering only sessions 0-54")
    sessions = tuple(sorted(snapshot.sessions, key=lambda item: item.session_date))
    if tuple(item.session_date for item in sessions)[20::5][:6] != _SIGNAL_DATES:
        raise ValueError("pre-holdout projection does not contain the six canonical schedules")
    final_query = PointInTimeQuery(prepared.intake.knowledge_cutoffs, sessions[-1].closes_at)
    bar_selection = select_daily_bars_at(snapshot.bars, final_query)
    if bar_selection.unresolved_conflicts:
        raise ValueError("case export rejects visible bar revision-topology conflicts")
    action_selection = select_corporate_actions_at(snapshot.actions, final_query)
    if action_selection.unresolved_conflicts:
        raise ValueError("case export rejects visible action revision-topology conflicts")

    exported_sessions = tuple(
        ValidationSession(item.session_date, item.opens_at, item.closes_at) for item in sessions
    )
    exported_bars: list[ValidationBar] = []
    for bar in sorted(
        bar_selection.bars,
        key=lambda item: (item.session_date, item.instrument.instrument_id.value),
    ):
        query = PointInTimeQuery(prepared.intake.knowledge_cutoffs, bar.session.closes_at)
        symbol = snapshot.display_symbol(bar.instrument.instrument_id, query)
        if symbol is None:
            raise ValueError("every exported bar requires point-in-time symbol continuity")
        exported_bars.append(
            ValidationBar(
                bar.instrument.instrument_id,
                symbol,
                bar.instrument.asset_class.value.upper(),
                bar.session_date,
                bar.open,
                bar.high,
                bar.low,
                bar.close,
                bar.volume,
            )
        )
    exported_actions = tuple(
        ValidationCorporateAction(
            action.action_id,
            action.instrument.instrument_id,
            action.effective_session,
            action.kind.value,
            action.split_ratio,
            action.cash_amount,
        )
        for action in sorted(
            action_selection.actions,
            key=lambda item: (
                item.effective_session,
                item.instrument.instrument_id.value,
                item.action_id,
            ),
        )
        if action.kind in {CorporateActionKind.SPLIT, CorporateActionKind.CASH_DIVIDEND}
    )
    exported_memberships = tuple(
        ValidationMembership(
            membership.instrument.instrument_id,
            membership.effective_from,
            None
            if membership.effective_until is None
            or membership.effective_until > sessions[-1].session_date
            else membership.effective_until,
        )
        for membership in sorted(
            snapshot.memberships,
            key=lambda item: (
                item.instrument.instrument_id.value,
                item.effective_from,
            ),
        )
        if membership.is_knowledge_eligible(final_query)
    )
    conflicts = tuple(
        ValidationExclusion(conflict.instrument_id, "unresolved critical data conflict")
        for conflict in sorted(
            snapshot.critical_conflicts, key=lambda item: item.instrument_id.value
        )
        if conflict.instrument_id in snapshot.unresolved_critical_instruments(final_query)
    )
    if conflicts != (
        ValidationExclusion(InstrumentId("bbb"), "unresolved critical data conflict"),
    ):
        raise ValueError("Slice 1 requires the explicit critical bbb exclusion")

    bars_by_key = {
        (bar.instrument.instrument_id, bar.session_date): bar for bar in bar_selection.bars
    }
    signals: list[ValidationSignal] = []
    with localcontext(_DECIMAL_CONTEXT):
        for signal_index, signal_date in zip(range(20, 50, 5), _SIGNAL_DATES, strict=True):
            signal_session = sessions[signal_index]
            scan = scan_momentum_relative_volume(
                snapshot=snapshot,
                query=PointInTimeQuery(prepared.intake.knowledge_cutoffs, signal_session.closes_at),
                as_of_session=signal_date,
            )
            window_dates = tuple(
                item.session_date for item in sessions[signal_index - 20 : signal_index + 1]
            )
            candidates: list[ValidationCandidate] = []
            for candidate in scan.candidates:
                instrument_id = candidate.instrument.instrument_id
                window = tuple(bars_by_key[(instrument_id, value)] for value in window_dates)
                prior = window[:-1]
                median_volume = Decimal(str(median(tuple(bar.volume for bar in prior))))
                median_dollar_volume = Decimal(
                    str(median(tuple(bar.close * Decimal(bar.volume) for bar in prior)))
                )
                adjusted_start = _split_adjusted_start(
                    start_bar=prior[0],
                    actions=exported_actions,
                    signal_session=signal_date,
                )
                candidates.append(
                    ValidationCandidate(
                        instrument_id,
                        candidate.symbol,
                        candidate.rank,
                        tuple(
                            ValidationRawInput(bar.session_date, bar.close, bar.volume)
                            for bar in window
                        ),
                        _quantize(adjusted_start),
                        _quantize(median_volume),
                        _quantize(median_dollar_volume),
                        _quantize(candidate.momentum),
                        _quantize(candidate.relative_volume),
                        candidate.data_version.value,
                        candidate.scanner_version.value,
                        candidate.snapshot_digest,
                    )
                )
            signals.append(
                ValidationSignal(
                    signal_date,
                    sessions[signal_index + 1].session_date,
                    sessions[signal_index + 5].session_date,
                    tuple(candidates),
                    tuple(
                        ValidationExclusion(item.instrument_id, item.reason)
                        for item in scan.exclusions
                    ),
                    scan.configuration,
                )
            )
    if tuple(candidate.instrument_id for candidate in signals[-1].candidates) != _FINAL_INSTRUMENTS:
        raise ValueError("canonical final scanner cohort changed")
    universe_ids = tuple(
        sorted(
            {membership.instrument_id for membership in exported_memberships},
            key=lambda item: item.value,
        )
    )
    validation_case = IndependentValidationCase(
        prepared.pre_holdout_identity,
        prepared.pre_holdout_digest,
        prepared.intake.strategy.strategy_id.value,
        prepared.intake.strategy.version.value,
        "QuantConnect.Lean-2.5.17924",
        snapshot.manifest.data_version.value,
        "m3-momentum-rvol-v2",
        prepared.pre_holdout_digest,
        exported_sessions,
        tuple(exported_bars),
        exported_actions,
        exported_memberships,
        universe_ids,
        conflicts,
        tuple(signals),
        ValidationExecutionPlan(
            date(2022, 3, 9),
            date(2022, 3, 10),
            date(2022, 3, 16),
            _FINAL_INSTRUMENTS,
            Decimal("100000"),
            Decimal("0.19"),
            Decimal("0.95"),
            Decimal("0.05"),
        ),
        _ENGINE_CONFIGURATION,
    )
    if independent_validation_case_digest(validation_case) != _APPROVED_CASE_DIGEST:
        raise ValueError("built case differs from the approved digest-bound Slice 1 projection")
    return validation_case


def _mapping(value: object, field: str) -> Mapping[str, object]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ValueError(f"{field} must be an object")
    return cast(Mapping[str, object], value)


def _require_keys(value: Mapping[str, object], expected: frozenset[str], field: str) -> None:
    if frozenset(value) != expected:
        raise ValueError(f"{field} must contain exactly {sorted(expected)}")


def _checked_mapping(value: object, field: str, expected: frozenset[str]) -> Mapping[str, object]:
    item = _mapping(value, field)
    _require_keys(item, expected, field)
    return item


def _reject_prohibited_case_properties(value: object) -> None:
    if isinstance(value, dict):
        prohibited = _PROHIBITED_CASE_PROPERTIES & {str(key).lower() for key in value}
        if prohibited:
            raise ValueError(f"prohibited case properties: {sorted(prohibited)}")
        for item in value.values():
            _reject_prohibited_case_properties(item)
    elif isinstance(value, list):
        for item in value:
            _reject_prohibited_case_properties(item)


def _sequence(value: object, field: str) -> Sequence[object]:
    if not isinstance(value, list):
        raise ValueError(f"{field} must be an array")
    return value


def _text(value: object, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    return value


def _integer(value: object, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{field} must be an integer")
    return value


def _optional_text(value: object, field: str) -> str | None:
    return None if value is None else _text(value, field)


def _date(value: object, field: str) -> date:
    return date.fromisoformat(_text(value, field))


def _timestamp(value: object, field: str) -> UtcTimestamp:
    return UtcTimestamp(datetime.fromisoformat(_text(value, field).replace("Z", "+00:00")))


def _decimal(value: object, field: str) -> Decimal:
    return Decimal(_text(value, field))


def _session(value: object) -> ValidationSession:
    item = _mapping(value, "session")
    _require_keys(item, frozenset({"session_date", "opens_at", "closes_at"}), "session")
    return ValidationSession(
        _date(item.get("session_date"), "session_date"),
        _timestamp(item.get("opens_at"), "opens_at"),
        _timestamp(item.get("closes_at"), "closes_at"),
    )


def _raw_input(value: object) -> ValidationRawInput:
    item = _mapping(value, "raw_input")
    _require_keys(item, frozenset({"session_date", "close", "volume"}), "raw_input")
    return ValidationRawInput(
        _date(item.get("session_date"), "session_date"),
        _decimal(item.get("close"), "close"),
        _integer(item.get("volume"), "volume"),
    )


def _exclusion(value: object) -> ValidationExclusion:
    item = _mapping(value, "exclusion")
    _require_keys(item, frozenset({"instrument_id", "reason"}), "exclusion")
    return ValidationExclusion(
        InstrumentId(_text(item.get("instrument_id"), "instrument_id")),
        _text(item.get("reason"), "reason"),
    )


def _candidate(value: object) -> ValidationCandidate:
    item = _mapping(value, "candidate")
    _require_keys(
        item,
        frozenset(
            {
                "instrument_id",
                "symbol",
                "rank",
                "window",
                "adjusted_start_close",
                "median_volume",
                "median_dollar_volume",
                "momentum",
                "relative_volume",
                "data_version",
                "scanner_version",
                "snapshot_digest",
            }
        ),
        "candidate",
    )
    return ValidationCandidate(
        InstrumentId(_text(item.get("instrument_id"), "instrument_id")),
        _text(item.get("symbol"), "symbol"),
        _integer(item.get("rank"), "rank"),
        tuple(_raw_input(value) for value in _sequence(item.get("window"), "window")),
        _decimal(item.get("adjusted_start_close"), "adjusted_start_close"),
        _decimal(item.get("median_volume"), "median_volume"),
        _decimal(item.get("median_dollar_volume"), "median_dollar_volume"),
        _decimal(item.get("momentum"), "momentum"),
        _decimal(item.get("relative_volume"), "relative_volume"),
        _text(item.get("data_version"), "data_version"),
        _text(item.get("scanner_version"), "scanner_version"),
        _text(item.get("snapshot_digest"), "snapshot_digest"),
    )


def _signal(value: object) -> ValidationSignal:
    item = _mapping(value, "signal")
    _require_keys(
        item,
        frozenset(
            {
                "signal_session",
                "entry_session",
                "exit_session",
                "candidates",
                "exclusions",
                "configuration",
            }
        ),
        "signal",
    )
    return ValidationSignal(
        _date(item.get("signal_session"), "signal_session"),
        _date(item.get("entry_session"), "entry_session"),
        _date(item.get("exit_session"), "exit_session"),
        tuple(_candidate(value) for value in _sequence(item.get("candidates"), "candidates")),
        tuple(_exclusion(value) for value in _sequence(item.get("exclusions"), "exclusions")),
        tuple(
            _text(value, "configuration item")
            for value in _sequence(item.get("configuration"), "configuration")
        ),
    )


def independent_engine_evidence_from_bytes(content: bytes) -> IndependentEngineEvidence:
    """Parse strict canonical-schema LEAN evidence into the typed boundary."""
    decoded: object = json.loads(content)
    payload = _mapping(decoded, "evidence")
    _require_keys(
        payload,
        frozenset(
            {
                "schema_version",
                "case_digest",
                "engine",
                "engine_version",
                "configuration",
                "sessions",
                "signals",
                "orders",
                "fills",
                "fees",
                "slippage",
                "cash",
                "holdings",
                "portfolio_values",
                "execution_blocked_reason",
            }
        ),
        "evidence",
    )
    if payload.get("schema_version") != "m7-independent-evidence-v1":
        raise ValueError("unsupported independent evidence schema")

    def values(field: str) -> Sequence[object]:
        return _sequence(payload.get(field), field)

    def order(value: object) -> ValidationOrder:
        item = _checked_mapping(
            value,
            "order",
            frozenset(
                {
                    "order_id",
                    "instrument_id",
                    "order_type",
                    "side",
                    "quantity",
                    "submitted_at",
                    "scheduled_at",
                }
            ),
        )
        return ValidationOrder(
            _text(item.get("order_id"), "order_id"),
            InstrumentId(_text(item.get("instrument_id"), "instrument_id")),
            _text(item.get("order_type"), "order_type"),
            _text(item.get("side"), "side"),
            _integer(item.get("quantity"), "quantity"),
            _timestamp(item.get("submitted_at"), "submitted_at"),
            _timestamp(item.get("scheduled_at"), "scheduled_at"),
        )

    def fill(value: object) -> ValidationFill:
        item = _checked_mapping(
            value,
            "fill",
            frozenset({"order_id", "instrument_id", "filled_at", "quantity", "price", "value"}),
        )
        return ValidationFill(
            _text(item.get("order_id"), "order_id"),
            InstrumentId(_text(item.get("instrument_id"), "instrument_id")),
            _timestamp(item.get("filled_at"), "filled_at"),
            _integer(item.get("quantity"), "quantity"),
            _decimal(item.get("price"), "price"),
            _decimal(item.get("value"), "value"),
        )

    def fee(value: object) -> ValidationFee:
        item = _checked_mapping(
            value, "fee", frozenset({"order_id", "amount", "currency", "model"})
        )
        return ValidationFee(
            _text(item.get("order_id"), "order_id"),
            _decimal(item.get("amount"), "amount"),
            _text(item.get("currency"), "currency"),
            _text(item.get("model"), "model"),
        )

    def slip(value: object) -> ValidationSlippage:
        item = _checked_mapping(
            value,
            "slippage",
            frozenset(
                {
                    "order_id",
                    "reference_price",
                    "amount_per_share",
                    "fill_price",
                    "model",
                }
            ),
        )
        return ValidationSlippage(
            _text(item.get("order_id"), "order_id"),
            _decimal(item.get("reference_price"), "reference_price"),
            _decimal(item.get("amount_per_share"), "amount_per_share"),
            _decimal(item.get("fill_price"), "fill_price"),
            _text(item.get("model"), "model"),
        )

    def cash_state(value: object) -> ValidationCash:
        item = _checked_mapping(value, "cash", frozenset({"event_id", "at", "amount", "currency"}))
        return ValidationCash(
            _text(item.get("event_id"), "event_id"),
            _timestamp(item.get("at"), "at"),
            _decimal(item.get("amount"), "amount"),
            _text(item.get("currency"), "currency"),
        )

    def holding(value: object) -> ValidationHolding:
        item = _checked_mapping(
            value,
            "holding",
            frozenset(
                {
                    "event_id",
                    "at",
                    "instrument_id",
                    "quantity",
                    "market_price",
                    "market_value",
                }
            ),
        )
        return ValidationHolding(
            _text(item.get("event_id"), "event_id"),
            _timestamp(item.get("at"), "at"),
            InstrumentId(_text(item.get("instrument_id"), "instrument_id")),
            _integer(item.get("quantity"), "quantity"),
            _decimal(item.get("market_price"), "market_price"),
            _decimal(item.get("market_value"), "market_value"),
        )

    def portfolio_value(value: object) -> ValidationPortfolioValue:
        item = _checked_mapping(
            value,
            "portfolio value",
            frozenset({"event_id", "at", "cash", "gross_exposure", "portfolio_value"}),
        )
        return ValidationPortfolioValue(
            _text(item.get("event_id"), "event_id"),
            _timestamp(item.get("at"), "at"),
            _decimal(item.get("cash"), "cash"),
            _decimal(item.get("gross_exposure"), "gross_exposure"),
            _decimal(item.get("portfolio_value"), "portfolio_value"),
        )

    orders = tuple(order(value) for value in values("orders"))
    fills = tuple(fill(value) for value in values("fills"))
    fees = tuple(fee(value) for value in values("fees"))
    slippage = tuple(slip(value) for value in values("slippage"))
    cash = tuple(cash_state(value) for value in values("cash"))
    holdings = tuple(holding(value) for value in values("holdings"))
    portfolio_values = tuple(portfolio_value(value) for value in values("portfolio_values"))
    return IndependentEngineEvidence(
        _text(payload.get("case_digest"), "case_digest"),
        _text(payload.get("engine"), "engine"),
        _text(payload.get("engine_version"), "engine_version"),
        tuple(_text(value, "configuration") for value in values("configuration")),
        tuple(_session(value) for value in values("sessions")),
        tuple(_signal(value) for value in values("signals")),
        orders,
        fills,
        fees,
        slippage,
        cash,
        holdings,
        portfolio_values,
        _optional_text(payload.get("execution_blocked_reason"), "execution_blocked_reason"),
    )


def independent_validation_case_from_bytes(content: bytes) -> IndependentValidationCase:
    """Parse a previously built case for CLI use without any holdout-capable object."""
    decoded: object = json.loads(content)
    _reject_prohibited_case_properties(decoded)
    payload = _mapping(decoded, "case")
    _require_keys(
        payload,
        frozenset(
            {
                "schema_version",
                "pre_holdout_identity",
                "pre_holdout_digest",
                "strategy_id",
                "strategy_version",
                "engine_version",
                "data_version",
                "scanner_version",
                "snapshot_digest",
                "sessions",
                "bars",
                "actions",
                "memberships",
                "universe_instrument_ids",
                "critical_conflicts",
                "expected_signals",
                "execution",
                "engine_configuration",
            }
        ),
        "case",
    )
    if payload.get("schema_version") != "m7-independent-validation-v1":
        raise ValueError("unsupported independent validation case schema")

    def values(field: str) -> Sequence[object]:
        return _sequence(payload.get(field), field)

    bars = tuple(
        ValidationBar(
            InstrumentId(_text(item.get("instrument_id"), "instrument_id")),
            _text(item.get("symbol"), "symbol"),
            _text(item.get("asset_class"), "asset_class"),
            _date(item.get("session_date"), "session_date"),
            _decimal(item.get("open"), "open"),
            _decimal(item.get("high"), "high"),
            _decimal(item.get("low"), "low"),
            _decimal(item.get("close"), "close"),
            _integer(item.get("volume"), "volume"),
            _text(item.get("price_basis"), "price_basis"),
        )
        for value in values("bars")
        for item in (
            _checked_mapping(
                value,
                "bar",
                frozenset(
                    {
                        "instrument_id",
                        "symbol",
                        "asset_class",
                        "session_date",
                        "open",
                        "high",
                        "low",
                        "close",
                        "volume",
                        "price_basis",
                    }
                ),
            ),
        )
    )
    actions = tuple(
        ValidationCorporateAction(
            _text(item.get("action_id"), "action_id"),
            InstrumentId(_text(item.get("instrument_id"), "instrument_id")),
            _date(item.get("effective_session"), "effective_session"),
            _text(item.get("kind"), "kind"),
            None
            if item.get("split_ratio") is None
            else _decimal(item.get("split_ratio"), "split_ratio"),
            None
            if item.get("cash_amount") is None
            else _decimal(item.get("cash_amount"), "cash_amount"),
        )
        for value in values("actions")
        for item in (
            _checked_mapping(
                value,
                "action",
                frozenset(
                    {
                        "action_id",
                        "instrument_id",
                        "effective_session",
                        "kind",
                        "split_ratio",
                        "cash_amount",
                    }
                ),
            ),
        )
    )
    memberships = tuple(
        ValidationMembership(
            InstrumentId(_text(item.get("instrument_id"), "instrument_id")),
            _date(item.get("effective_from"), "effective_from"),
            None
            if item.get("effective_to") is None
            else _date(item.get("effective_to"), "effective_to"),
        )
        for value in values("memberships")
        for item in (
            _checked_mapping(
                value,
                "membership",
                frozenset({"instrument_id", "effective_from", "effective_to"}),
            ),
        )
    )
    execution_data = _mapping(payload.get("execution"), "execution")
    _require_keys(
        execution_data,
        frozenset(
            {
                "signal_session",
                "entry_session",
                "exit_session",
                "instrument_ids",
                "initial_cash",
                "allocation_per_instrument",
                "maximum_gross_exposure",
                "fee_slippage_reserve",
                "currency",
            }
        ),
        "execution",
    )
    execution = ValidationExecutionPlan(
        _date(execution_data.get("signal_session"), "signal_session"),
        _date(execution_data.get("entry_session"), "entry_session"),
        _date(execution_data.get("exit_session"), "exit_session"),
        tuple(
            InstrumentId(_text(value, "instrument_id"))
            for value in _sequence(execution_data.get("instrument_ids"), "instrument_ids")
        ),
        _decimal(execution_data.get("initial_cash"), "initial_cash"),
        _decimal(execution_data.get("allocation_per_instrument"), "allocation_per_instrument"),
        _decimal(execution_data.get("maximum_gross_exposure"), "maximum_gross_exposure"),
        _decimal(execution_data.get("fee_slippage_reserve"), "fee_slippage_reserve"),
        _text(execution_data.get("currency"), "currency"),
    )
    validation_case = IndependentValidationCase(
        _text(payload.get("pre_holdout_identity"), "pre_holdout_identity"),
        _text(payload.get("pre_holdout_digest"), "pre_holdout_digest"),
        _text(payload.get("strategy_id"), "strategy_id"),
        _text(payload.get("strategy_version"), "strategy_version"),
        _text(payload.get("engine_version"), "engine_version"),
        _text(payload.get("data_version"), "data_version"),
        _text(payload.get("scanner_version"), "scanner_version"),
        _text(payload.get("snapshot_digest"), "snapshot_digest"),
        tuple(_session(value) for value in values("sessions")),
        bars,
        actions,
        memberships,
        tuple(
            InstrumentId(_text(value, "instrument_id"))
            for value in values("universe_instrument_ids")
        ),
        tuple(_exclusion(value) for value in values("critical_conflicts")),
        tuple(_signal(value) for value in values("expected_signals")),
        execution,
        tuple(_text(value, "engine configuration") for value in values("engine_configuration")),
    )
    if sha256(content).hexdigest() != _APPROVED_CASE_DIGEST:
        raise ValueError("serialized case differs from the approved digest-bound Slice 1 case")
    if independent_validation_case_bytes(validation_case) != content:
        raise ValueError("serialized case must use the approved canonical representation")
    return validation_case


@dataclass(frozen=True, slots=True)
class _ExpectedTransaction:
    order_id: str
    instrument_id: InstrumentId
    order_type: str
    side: str
    quantity: int
    submitted_at: UtcTimestamp
    scheduled_at: UtcTimestamp
    fill_quantity: int
    reference_price: Decimal
    slippage_amount: Decimal
    fill_price: Decimal
    fill_value: Decimal
    fee: Decimal
    holding_event_id: str
    holding_quantity: int
    holding_price: Decimal
    holding_value: Decimal


def _expected_transactions(
    validation_case: IndependentValidationCase,
) -> tuple[tuple[_ExpectedTransaction, ...], tuple[str, ...]]:
    session_by_date = {item.session_date: item for item in validation_case.sessions}
    required_dates = (
        validation_case.execution.signal_session,
        validation_case.execution.entry_session,
        validation_case.execution.exit_session,
    )
    if any(value not in session_by_date for value in required_dates):
        return (), ("execution.schedule_sessions",)
    bar_by_key = {(item.instrument_id, item.session_date): item for item in validation_case.bars}
    if any(
        (instrument_id, session_date) not in bar_by_key
        for instrument_id in validation_case.execution.instrument_ids
        for session_date in (
            validation_case.execution.entry_session,
            validation_case.execution.exit_session,
        )
    ):
        return (), ("execution.reference_bars",)

    signal_close = session_by_date[validation_case.execution.signal_session].closes_at
    entry_open = session_by_date[validation_case.execution.entry_session].opens_at
    exit_close = session_by_date[validation_case.execution.exit_session].closes_at
    exit_submit = UtcTimestamp(exit_close.value - timedelta(hours=1))
    quantities: dict[InstrumentId, int] = {}
    expected: list[_ExpectedTransaction] = []
    with localcontext(_DECIMAL_CONTEXT):
        for instrument_id in validation_case.execution.instrument_ids:
            bar = bar_by_key[(instrument_id, validation_case.execution.entry_session)]
            quantity = int(
                validation_case.execution.initial_cash
                * validation_case.execution.allocation_per_instrument
                / bar.open
            )
            if quantity <= 0 or bar.volume <= 0:
                return (), ("execution.whole_share_quantity",)
            quantities[instrument_id] = quantity
            volume_share = min(Decimal(quantity) / Decimal(bar.volume), Decimal("0.025"))
            slippage = _quantize(bar.close * Decimal("0.1") * volume_share * volume_share)
            fill_price = _quantize(bar.open + slippage)
            fill_value = _quantize(fill_price * quantity)
            fee = _quantize(
                min(
                    max(Decimal(quantity) * Decimal("0.005"), Decimal("1")),
                    fill_value * Decimal("0.01"),
                )
            )
            expected.append(
                _ExpectedTransaction(
                    f"entry-{instrument_id.value}",
                    instrument_id,
                    "MOO",
                    "BUY",
                    quantity,
                    signal_close,
                    entry_open,
                    quantity,
                    _quantize(bar.open),
                    slippage,
                    fill_price,
                    fill_value,
                    fee,
                    "post-entry",
                    quantity,
                    _quantize(bar.open),
                    _quantize(bar.open * quantity),
                )
            )
        for instrument_id in validation_case.execution.instrument_ids:
            bar = bar_by_key[(instrument_id, validation_case.execution.exit_session)]
            quantity = quantities[instrument_id]
            if bar.volume <= 0:
                return (), ("execution.reference_volume",)
            volume_share = min(Decimal(quantity) / Decimal(bar.volume), Decimal("0.025"))
            slippage = _quantize(bar.close * Decimal("0.1") * volume_share * volume_share)
            fill_price = _quantize(bar.close - slippage)
            fill_value = _quantize(fill_price * quantity)
            fee = _quantize(
                min(
                    max(Decimal(quantity) * Decimal("0.005"), Decimal("1")),
                    fill_value * Decimal("0.01"),
                )
            )
            expected.append(
                _ExpectedTransaction(
                    f"exit-{instrument_id.value}",
                    instrument_id,
                    "MOC",
                    "SELL",
                    quantity,
                    exit_submit,
                    exit_close,
                    -quantity,
                    _quantize(bar.close),
                    slippage,
                    fill_price,
                    fill_value,
                    fee,
                    "post-exit",
                    0,
                    _quantize(bar.close),
                    Decimal("0").quantize(_QUANTUM),
                )
            )
    return tuple(expected), ()


def _execution_evidence_mismatches(
    validation_case: IndependentValidationCase, evidence: IndependentEngineEvidence
) -> tuple[str, ...]:
    """Independently reconcile every fixed-cohort transaction and account state."""
    expected, mismatches = _expected_transactions(validation_case)
    result = list(mismatches)

    def add(value: str) -> None:
        if value not in result:
            result.append(value)

    if not expected:
        return tuple(result)
    expected_ids = tuple(item.order_id for item in expected)
    for field, actual_ids in (
        ("orders.order_ids", tuple(item.order_id for item in evidence.orders)),
        ("fills.order_ids", tuple(item.order_id for item in evidence.fills)),
        ("fees.order_ids", tuple(item.order_id for item in evidence.fees)),
        ("slippage.order_ids", tuple(item.order_id for item in evidence.slippage)),
    ):
        if actual_ids != expected_ids:
            add(field)
        if len(set(actual_ids)) != len(actual_ids):
            add(f"{field}.duplicates")

    orders = {item.order_id: item for item in evidence.orders}
    fills = {item.order_id: item for item in evidence.fills}
    fees = {item.order_id: item for item in evidence.fees}
    slippage = {item.order_id: item for item in evidence.slippage}
    for item in expected:
        order = orders.get(item.order_id)
        if order is None or (
            order.instrument_id,
            order.order_type,
            order.side,
            order.quantity,
            order.submitted_at,
            order.scheduled_at,
        ) != (
            item.instrument_id,
            item.order_type,
            item.side,
            item.quantity,
            item.submitted_at,
            item.scheduled_at,
        ):
            add(f"orders.{item.order_id}")
        fill = fills.get(item.order_id)
        if fill is None or (
            fill.instrument_id,
            fill.filled_at,
            fill.quantity,
            fill.price,
        ) != (
            item.instrument_id,
            item.scheduled_at,
            item.fill_quantity,
            item.fill_price,
        ):
            add(f"fills.{item.order_id}")
        fee = fees.get(item.order_id)
        if fill is not None:
            displayed_value_error = abs(fill.value - item.fill_value)
            displayed_value_tolerance = _QUANTUM * (abs(fill.quantity) + 1) / 2
            if displayed_value_error > displayed_value_tolerance:
                add(f"fills.{item.order_id}.value")
        if fee is None or fee.amount != item.fee:
            add(f"fees.{item.order_id}")
        slip = slippage.get(item.order_id)
        if (
            slip is None
            or fill is None
            or (
                slip.reference_price,
                slip.amount_per_share,
                slip.fill_price,
            )
            != (item.reference_price, item.slippage_amount, item.fill_price)
        ):
            add(f"slippage.{item.order_id}")

    initial_time = expected[0].submitted_at
    entry_time = expected[0].scheduled_at
    exit_time = expected[-1].scheduled_at
    entry_count = len(validation_case.execution.instrument_ids)
    actual_entry_fills = evidence.fills[:entry_count]
    actual_exit_fills = evidence.fills[entry_count:]
    actual_entry_fees = evidence.fees[:entry_count]
    actual_exit_fees = evidence.fees[entry_count:]
    with localcontext(_DECIMAL_CONTEXT):
        initial_cash = _quantize(validation_case.execution.initial_cash)
        post_entry_cash = _quantize(
            initial_cash
            - sum((item.value for item in actual_entry_fills), Decimal(0))
            - sum((item.amount for item in actual_entry_fees), Decimal(0))
        )
        post_exit_cash = _quantize(
            post_entry_cash
            + sum((item.value for item in actual_exit_fills), Decimal(0))
            - sum((item.amount for item in actual_exit_fees), Decimal(0))
        )
        entry_gross = _quantize(
            sum((item.holding_value for item in expected[:entry_count]), Decimal(0))
        )
        if entry_gross > _quantize(
            validation_case.execution.initial_cash
            * validation_case.execution.maximum_gross_exposure
        ):
            add("portfolio.maximum_gross_exposure")
        if post_entry_cash < _quantize(
            validation_case.execution.initial_cash * validation_case.execution.fee_slippage_reserve
        ):
            add("cash.fee_slippage_reserve")

    expected_cash = (
        ("initial", initial_time, initial_cash),
        ("post-entry", entry_time, post_entry_cash),
        ("post-exit", exit_time, post_exit_cash),
    )
    if len(evidence.cash) != len(expected_cash):
        add("cash.count")
    else:
        for cash_item, expected_cash_state in zip(evidence.cash, expected_cash, strict=True):
            if (cash_item.event_id, cash_item.at, cash_item.amount, cash_item.currency) != (
                *expected_cash_state,
                "USD",
            ):
                add(f"cash.{expected_cash_state[0]}")

    expected_holdings = tuple(
        (
            item.holding_event_id,
            item.scheduled_at,
            item.instrument_id,
            item.holding_quantity,
            item.holding_price,
            item.holding_value,
        )
        for item in expected
    )
    if len(evidence.holdings) != len(expected_holdings):
        add("holdings.count")
    else:
        for holding_item, expected_holding_state in zip(
            evidence.holdings, expected_holdings, strict=True
        ):
            if (
                holding_item.event_id,
                holding_item.at,
                holding_item.instrument_id,
                holding_item.quantity,
                holding_item.market_price,
                holding_item.market_value,
            ) != expected_holding_state:
                add(f"holdings.{expected_holding_state[0]}.{expected_holding_state[2].value}")

    expected_portfolio = (
        ("initial", initial_time, initial_cash, _quantize(Decimal(0)), initial_cash),
        (
            "post-entry",
            entry_time,
            post_entry_cash,
            entry_gross,
            _quantize(post_entry_cash + entry_gross),
        ),
        (
            "post-exit",
            exit_time,
            post_exit_cash,
            _quantize(Decimal(0)),
            post_exit_cash,
        ),
    )
    if len(evidence.portfolio_values) != len(expected_portfolio):
        add("portfolio_values.count")
    else:
        for portfolio_item, expected_portfolio_state in zip(
            evidence.portfolio_values, expected_portfolio, strict=True
        ):
            if (
                portfolio_item.event_id,
                portfolio_item.at,
                portfolio_item.cash,
                portfolio_item.gross_exposure,
                portfolio_item.portfolio_value,
            ) != expected_portfolio_state:
                add(f"portfolio_values.{expected_portfolio_state[0]}")
    return tuple(result)


def _comparison_mismatches(
    validation_case: IndependentValidationCase, evidence: IndependentEngineEvidence
) -> tuple[str, ...]:
    expected = _primitive(validation_case.expected_signals)
    actual = _primitive(evidence.signals)
    mismatches: list[str] = []
    if evidence.case_digest != independent_validation_case_digest(validation_case):
        mismatches.append("case_digest")
    if evidence.engine_version != validation_case.engine_version:
        mismatches.append("engine_version")
    if evidence.configuration != validation_case.engine_configuration:
        mismatches.append("configuration")
    if evidence.sessions != validation_case.sessions:
        mismatches.append("sessions")
    if expected != actual:
        mismatches.append("signals")
    if evidence.execution_blocked_reason is not None:
        mismatches.append(f"execution_blocked:{evidence.execution_blocked_reason}")
    mismatches.extend(
        value
        for value in _execution_evidence_mismatches(validation_case, evidence)
        if value not in mismatches
    )
    return tuple(mismatches)


class IndependentValidationComparisonService:
    """Run a replaceable engine twice and require complete canonical agreement."""

    def __init__(self, engine: IndependentValidationEngine) -> None:
        self._engine = engine

    def compare(
        self, validation_case: IndependentValidationCase
    ) -> IndependentValidationComparison:
        """Return MATCH only when both complete runs agree with the canonical case and each other."""
        comparison, _ = self.compare_with_evidence(validation_case)
        return comparison

    def compare_with_evidence(
        self, validation_case: IndependentValidationCase
    ) -> tuple[IndependentValidationComparison, IndependentEngineEvidence | None]:
        """Return the comparison and first retained run without executing a third time."""
        if not isinstance(validation_case, IndependentValidationCase):
            raise TypeError("validation_case must be IndependentValidationCase")
        case_digest = independent_validation_case_digest(validation_case)
        first: IndependentEngineEvidence | None = None
        first_digest: str | None = None
        try:
            first = self._engine.execute(validation_case)
            first_digest = independent_engine_evidence_digest(first)
            second = self._engine.execute(validation_case)
            second_digest = independent_engine_evidence_digest(second)
        except Exception as error:
            return (
                IndependentValidationComparison(
                    ValidationStatus.ENGINE_ERROR,
                    case_digest,
                    first_digest,
                    None,
                    (),
                    f"{type(error).__name__}: {error}",
                ),
                first,
            )
        mismatches = [*_comparison_mismatches(validation_case, first)]
        mismatches.extend(
            value
            for value in _comparison_mismatches(validation_case, second)
            if value not in mismatches
        )
        if first_digest != second_digest:
            mismatches.append("two_run_evidence_digest")
        if mismatches:
            return (
                IndependentValidationComparison(
                    ValidationStatus.MISMATCH,
                    case_digest,
                    first_digest,
                    second_digest,
                    tuple(mismatches),
                ),
                first,
            )
        return (
            IndependentValidationComparison(
                ValidationStatus.MATCH,
                case_digest,
                first_digest,
                second_digest,
                (),
            ),
            first,
        )
