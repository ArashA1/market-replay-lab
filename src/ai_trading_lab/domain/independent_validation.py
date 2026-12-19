"""Framework-independent contracts for bounded independent research validation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from ai_trading_lab.domain.identifiers import InstrumentId
from ai_trading_lab.domain.temporal import UtcTimestamp

_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_ZERO = Decimal("0")


def _text(value: object, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value


def _digest(value: object, *, field: str) -> str:
    text = _text(value, field=field)
    if _SHA256.fullmatch(text) is None:
        raise ValueError(f"{field} must be a lowercase SHA-256 digest")
    return text


def _decimal(value: object, *, field: str, nonnegative: bool = False) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise TypeError(f"{field} must be a finite Decimal")
    if nonnegative and value < _ZERO:
        raise ValueError(f"{field} must not be negative")
    return value


def _tuple_of(values: object, item_type: type[object], *, field: str) -> tuple[object, ...]:
    if not isinstance(values, tuple) or not all(isinstance(value, item_type) for value in values):
        raise TypeError(f"{field} must be a tuple of {item_type.__name__} values")
    return values


class ValidationStatus(StrEnum):
    """Fail-closed result of comparing independent evidence with the canonical case."""

    MATCH = "MATCH"
    MISMATCH = "MISMATCH"
    ENGINE_ERROR = "ENGINE_ERROR"


@dataclass(frozen=True, slots=True)
class ValidationSession:
    """One completed US-equity session exported to the independent engine."""

    session_date: date
    opens_at: UtcTimestamp
    closes_at: UtcTimestamp

    def __post_init__(self) -> None:
        if not isinstance(self.session_date, date):
            raise TypeError("session_date must be a date")
        if not isinstance(self.opens_at, UtcTimestamp) or not isinstance(
            self.closes_at, UtcTimestamp
        ):
            raise TypeError("session boundaries must be UtcTimestamp values")
        if self.opens_at >= self.closes_at:
            raise ValueError("session open must precede its close")
        if (
            self.opens_at.value.date() != self.session_date
            or self.closes_at.value.date() != self.session_date
        ):
            raise ValueError("session timestamps must remain on the named session date")


@dataclass(frozen=True, slots=True)
class ValidationBar:
    """Raw synthetic daily OHLCV input retained for independent calculation."""

    instrument_id: InstrumentId
    symbol: str
    asset_class: str
    session_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    price_basis: str = "raw"

    def __post_init__(self) -> None:
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        _text(self.symbol, field="symbol")
        if self.asset_class not in {"EQUITY", "ETF"}:
            raise ValueError("asset_class must be EQUITY or ETF")
        if not isinstance(self.session_date, date):
            raise TypeError("session_date must be a date")
        for value, field in (
            (self.open, "open"),
            (self.high, "high"),
            (self.low, "low"),
            (self.close, "close"),
        ):
            _decimal(value, field=field)
            if value <= _ZERO:
                raise ValueError(f"{field} must be positive")
        if self.high < max(self.open, self.close) or self.low > min(self.open, self.close):
            raise ValueError("bar OHLC ordering is invalid")
        if not isinstance(self.volume, int) or isinstance(self.volume, bool) or self.volume < 0:
            raise ValueError("volume must be a non-negative integer")
        if self.price_basis != "raw":
            raise ValueError("independent validation accepts raw prices only")


@dataclass(frozen=True, slots=True)
class ValidationCorporateAction:
    """Split or cash-dividend evidence inside the exported pre-holdout range."""

    action_id: str
    instrument_id: InstrumentId
    effective_session: date
    kind: str
    split_ratio: Decimal | None = None
    cash_amount: Decimal | None = None

    def __post_init__(self) -> None:
        _text(self.action_id, field="action_id")
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        if not isinstance(self.effective_session, date):
            raise TypeError("effective_session must be a date")
        if self.kind == "split":
            if (
                self.split_ratio is None
                or self.split_ratio <= _ZERO
                or self.cash_amount is not None
            ):
                raise ValueError("a split needs one positive split_ratio")
        elif self.kind == "cash_dividend":
            if self.cash_amount is None or self.cash_amount < _ZERO or self.split_ratio is not None:
                raise ValueError("a cash dividend needs one non-negative cash_amount")
        else:
            raise ValueError("independent validation exports only split and cash_dividend actions")


@dataclass(frozen=True, slots=True)
class ValidationMembership:
    """Effective-dated synthetic universe membership used by every scan date."""

    instrument_id: InstrumentId
    effective_from: date
    effective_to: date | None

    def __post_init__(self) -> None:
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        if not isinstance(self.effective_from, date):
            raise TypeError("effective_from must be a date")
        if self.effective_to is not None:
            if not isinstance(self.effective_to, date):
                raise TypeError("effective_to must be a date or None")
            if self.effective_to < self.effective_from:
                raise ValueError("effective_to must not precede effective_from")


@dataclass(frozen=True, slots=True)
class ValidationRawInput:
    """One exact close/volume input in a candidate's 21-session calculation window."""

    session_date: date
    close: Decimal
    volume: int

    def __post_init__(self) -> None:
        if not isinstance(self.session_date, date):
            raise TypeError("session_date must be a date")
        _decimal(self.close, field="close")
        if self.close <= _ZERO:
            raise ValueError("close must be positive")
        if not isinstance(self.volume, int) or isinstance(self.volume, bool) or self.volume < 0:
            raise ValueError("volume must be a non-negative integer")


@dataclass(frozen=True, slots=True)
class ValidationExclusion:
    """A retained fail-closed scanner exclusion."""

    instrument_id: InstrumentId
    reason: str

    def __post_init__(self) -> None:
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        _text(self.reason, field="reason")


@dataclass(frozen=True, slots=True)
class ValidationCandidate:
    """Canonical or independently derived scanner candidate and its raw inputs."""

    instrument_id: InstrumentId
    symbol: str
    rank: int
    window: tuple[ValidationRawInput, ...]
    adjusted_start_close: Decimal
    median_volume: Decimal
    median_dollar_volume: Decimal
    momentum: Decimal
    relative_volume: Decimal
    data_version: str
    scanner_version: str
    snapshot_digest: str

    def __post_init__(self) -> None:
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        _text(self.symbol, field="symbol")
        if not isinstance(self.rank, int) or isinstance(self.rank, bool) or self.rank < 1:
            raise ValueError("rank must be a positive integer")
        _tuple_of(self.window, ValidationRawInput, field="window")
        if len(self.window) != 21:
            raise ValueError("a scanner candidate must retain exactly 21 completed sessions")
        if tuple(item.session_date for item in self.window) != tuple(
            sorted(item.session_date for item in self.window)
        ):
            raise ValueError("candidate raw inputs must be in session order")
        for value, field in (
            (self.adjusted_start_close, "adjusted_start_close"),
            (self.median_volume, "median_volume"),
            (self.median_dollar_volume, "median_dollar_volume"),
            (self.momentum, "momentum"),
            (self.relative_volume, "relative_volume"),
        ):
            _decimal(value, field=field)
        if (
            min(
                self.adjusted_start_close,
                self.median_volume,
                self.median_dollar_volume,
                self.relative_volume,
            )
            <= _ZERO
        ):
            raise ValueError("candidate liquidity and price components must be positive")
        _text(self.data_version, field="data_version")
        _text(self.scanner_version, field="scanner_version")
        _digest(self.snapshot_digest, field="snapshot_digest")


@dataclass(frozen=True, slots=True)
class ValidationSignal:
    """One complete scan plus its fixed next-open/five-session schedule."""

    signal_session: date
    entry_session: date
    exit_session: date
    candidates: tuple[ValidationCandidate, ...]
    exclusions: tuple[ValidationExclusion, ...]
    configuration: tuple[str, ...]

    def __post_init__(self) -> None:
        if not all(
            isinstance(value, date)
            for value in (self.signal_session, self.entry_session, self.exit_session)
        ):
            raise TypeError("signal schedule fields must be dates")
        if not self.signal_session < self.entry_session < self.exit_session:
            raise ValueError("signal, entry, and exit sessions must be strictly ordered")
        _tuple_of(self.candidates, ValidationCandidate, field="candidates")
        _tuple_of(self.exclusions, ValidationExclusion, field="exclusions")
        if len(self.candidates) > 5:
            raise ValueError("a signal may contain at most five candidates")
        if tuple(candidate.rank for candidate in self.candidates) != tuple(
            range(1, len(self.candidates) + 1)
        ):
            raise ValueError("candidate ranks must be contiguous")
        if not isinstance(self.configuration, tuple) or not all(
            isinstance(value, str) and value.strip() for value in self.configuration
        ):
            raise TypeError("configuration must be a tuple of non-empty strings")


@dataclass(frozen=True, slots=True)
class ValidationExecutionPlan:
    """The only synthetic cohort this slice is permitted to execute."""

    signal_session: date
    entry_session: date
    exit_session: date
    instrument_ids: tuple[InstrumentId, ...]
    initial_cash: Decimal
    allocation_per_instrument: Decimal
    maximum_gross_exposure: Decimal
    fee_slippage_reserve: Decimal
    currency: str = "USD"

    def __post_init__(self) -> None:
        if (self.signal_session, self.entry_session, self.exit_session) != (
            date(2022, 3, 9),
            date(2022, 3, 10),
            date(2022, 3, 16),
        ):
            raise ValueError("Slice 1 execution schedule is fixed to the approved final cohort")
        expected = ("aaa", "ddd", "eee", "renamed", "spy-synthetic")
        if tuple(value.value for value in self.instrument_ids) != expected:
            raise ValueError("Slice 1 execution instruments must match the approved final cohort")
        for value, field in (
            (self.initial_cash, "initial_cash"),
            (self.allocation_per_instrument, "allocation_per_instrument"),
            (self.maximum_gross_exposure, "maximum_gross_exposure"),
            (self.fee_slippage_reserve, "fee_slippage_reserve"),
        ):
            _decimal(value, field=field)
        if (
            self.initial_cash != Decimal("100000")
            or self.allocation_per_instrument != Decimal("0.19")
            or self.maximum_gross_exposure != Decimal("0.95")
            or self.fee_slippage_reserve != Decimal("0.05")
        ):
            raise ValueError("Slice 1 cash and allocation controls are fixed")
        if self.currency != "USD":
            raise ValueError("Slice 1 supports USD only")


@dataclass(frozen=True, slots=True)
class IndependentValidationCase:
    """Digest-bound, pre-holdout-only input for a replaceable independent engine."""

    pre_holdout_identity: str
    pre_holdout_digest: str
    strategy_id: str
    strategy_version: str
    engine_version: str
    data_version: str
    scanner_version: str
    snapshot_digest: str
    sessions: tuple[ValidationSession, ...]
    bars: tuple[ValidationBar, ...]
    actions: tuple[ValidationCorporateAction, ...]
    memberships: tuple[ValidationMembership, ...]
    universe_instrument_ids: tuple[InstrumentId, ...]
    critical_conflicts: tuple[ValidationExclusion, ...]
    expected_signals: tuple[ValidationSignal, ...]
    execution: ValidationExecutionPlan
    engine_configuration: tuple[str, ...]

    def __post_init__(self) -> None:
        _digest(self.pre_holdout_identity, field="pre_holdout_identity")
        _digest(self.pre_holdout_digest, field="pre_holdout_digest")
        for value, field in (
            (self.strategy_id, "strategy_id"),
            (self.strategy_version, "strategy_version"),
            (self.engine_version, "engine_version"),
            (self.data_version, "data_version"),
            (self.scanner_version, "scanner_version"),
        ):
            _text(value, field=field)
        _digest(self.snapshot_digest, field="snapshot_digest")
        _tuple_of(self.sessions, ValidationSession, field="sessions")
        _tuple_of(self.bars, ValidationBar, field="bars")
        _tuple_of(self.actions, ValidationCorporateAction, field="actions")
        _tuple_of(self.memberships, ValidationMembership, field="memberships")
        _tuple_of(self.universe_instrument_ids, InstrumentId, field="universe_instrument_ids")
        _tuple_of(self.critical_conflicts, ValidationExclusion, field="critical_conflicts")
        _tuple_of(self.expected_signals, ValidationSignal, field="expected_signals")
        if not isinstance(self.execution, ValidationExecutionPlan):
            raise TypeError("execution must be a ValidationExecutionPlan")
        if len(self.sessions) != 55:
            raise ValueError("Slice 1 must contain exactly sessions 0-54")
        session_dates = tuple(session.session_date for session in self.sessions)
        if session_dates != tuple(sorted(session_dates)) or len(set(session_dates)) != 55:
            raise ValueError("sessions must be ordered and unique")
        if session_dates[0] != date(2022, 1, 3) or session_dates[-1] != date(2022, 3, 22):
            raise ValueError("Slice 1 session boundary must be 2022-01-03 through 2022-03-22")
        allowed_dates = frozenset(session_dates)
        if any(bar.session_date not in allowed_dates for bar in self.bars) or any(
            action.effective_session not in allowed_dates for action in self.actions
        ):
            raise ValueError("case observations must stay inside sessions 0-54")
        if any(
            membership.effective_from not in allowed_dates
            or (
                membership.effective_to is not None and membership.effective_to not in allowed_dates
            )
            for membership in self.memberships
        ):
            raise ValueError("case membership dates must stay inside sessions 0-54")
        expected_conflicts = (
            ValidationExclusion(InstrumentId("bbb"), "unresolved critical data conflict"),
        )
        if self.critical_conflicts != expected_conflicts:
            raise ValueError("Slice 1 must retain exactly the critical bbb exclusion")
        critical_ids = frozenset(item.instrument_id for item in self.critical_conflicts)
        if any(bar.instrument_id in critical_ids for bar in self.bars) or any(
            action.instrument_id in critical_ids for action in self.actions
        ):
            raise ValueError("critically conflicted instruments cannot export observations")
        bar_keys = tuple((bar.instrument_id, bar.session_date) for bar in self.bars)
        if len(set(bar_keys)) != len(bar_keys):
            raise ValueError("case bars must be unique by instrument and session")
        expected_dates = (
            date(2022, 2, 1),
            date(2022, 2, 8),
            date(2022, 2, 15),
            date(2022, 2, 23),
            date(2022, 3, 2),
            date(2022, 3, 9),
        )
        if tuple(signal.signal_session for signal in self.expected_signals) != expected_dates:
            raise ValueError("Slice 1 must compare all six canonical signal dates")
        if any(
            signal.entry_session not in allowed_dates
            or signal.exit_session not in allowed_dates
            or any(
                raw_input.session_date not in allowed_dates
                for candidate in signal.candidates
                for raw_input in candidate.window
            )
            for signal in self.expected_signals
        ):
            raise ValueError("signal schedules and raw inputs must stay inside sessions 0-54")
        if not isinstance(self.engine_configuration, tuple) or not all(
            isinstance(value, str) and value.strip() for value in self.engine_configuration
        ):
            raise TypeError("engine_configuration must contain non-empty strings")


@dataclass(frozen=True, slots=True)
class ValidationOrder:
    order_id: str
    instrument_id: InstrumentId
    order_type: str
    side: str
    quantity: int
    submitted_at: UtcTimestamp
    scheduled_at: UtcTimestamp

    def __post_init__(self) -> None:
        _text(self.order_id, field="order_id")
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        if (self.order_type, self.side) not in {("MOO", "BUY"), ("MOC", "SELL")}:
            raise ValueError("orders must be BUY MOO or SELL MOC evidence")
        if (
            not isinstance(self.quantity, int)
            or isinstance(self.quantity, bool)
            or self.quantity <= 0
        ):
            raise ValueError("order quantity must be a positive whole number")
        if not isinstance(self.submitted_at, UtcTimestamp) or not isinstance(
            self.scheduled_at, UtcTimestamp
        ):
            raise TypeError("order times must be UtcTimestamp values")
        if self.submitted_at > self.scheduled_at:
            raise ValueError("an order cannot be submitted after its scheduled event")


@dataclass(frozen=True, slots=True)
class ValidationFill:
    order_id: str
    instrument_id: InstrumentId
    filled_at: UtcTimestamp
    quantity: int
    price: Decimal
    value: Decimal

    def __post_init__(self) -> None:
        _text(self.order_id, field="order_id")
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        if not isinstance(self.filled_at, UtcTimestamp):
            raise TypeError("filled_at must be a UtcTimestamp")
        if (
            not isinstance(self.quantity, int)
            or isinstance(self.quantity, bool)
            or self.quantity == 0
        ):
            raise ValueError("fill quantity must be a non-zero whole number")
        _decimal(self.price, field="price")
        _decimal(self.value, field="value")
        if self.price <= _ZERO or self.value <= _ZERO:
            raise ValueError("fill price and absolute value must be positive")


@dataclass(frozen=True, slots=True)
class ValidationFee:
    order_id: str
    amount: Decimal
    currency: str
    model: str

    def __post_init__(self) -> None:
        _text(self.order_id, field="order_id")
        _decimal(self.amount, field="amount", nonnegative=True)
        if self.currency != "USD" or self.model != "InteractiveBrokersFeeModel":
            raise ValueError("Slice 1 fee evidence must use the configured USD IB fee model")


@dataclass(frozen=True, slots=True)
class ValidationSlippage:
    order_id: str
    reference_price: Decimal
    amount_per_share: Decimal
    fill_price: Decimal
    model: str

    def __post_init__(self) -> None:
        _text(self.order_id, field="order_id")
        for value, field in (
            (self.reference_price, "reference_price"),
            (self.amount_per_share, "amount_per_share"),
            (self.fill_price, "fill_price"),
        ):
            _decimal(value, field=field)
        if self.reference_price <= _ZERO or self.fill_price <= _ZERO:
            raise ValueError("slippage prices must be positive")
        if self.amount_per_share < _ZERO:
            raise ValueError("slippage amount_per_share must not be negative")
        if self.model != "VolumeShareSlippageModel(0.025,0.1)":
            raise ValueError("Slice 1 slippage evidence must use the configured model")


@dataclass(frozen=True, slots=True)
class ValidationCash:
    event_id: str
    at: UtcTimestamp
    amount: Decimal
    currency: str = "USD"

    def __post_init__(self) -> None:
        _text(self.event_id, field="event_id")
        if not isinstance(self.at, UtcTimestamp):
            raise TypeError("cash time must be a UtcTimestamp")
        _decimal(self.amount, field="amount")
        if self.currency != "USD":
            raise ValueError("Slice 1 cash evidence must use USD")


@dataclass(frozen=True, slots=True)
class ValidationHolding:
    event_id: str
    at: UtcTimestamp
    instrument_id: InstrumentId
    quantity: int
    market_price: Decimal
    market_value: Decimal

    def __post_init__(self) -> None:
        _text(self.event_id, field="event_id")
        if not isinstance(self.at, UtcTimestamp):
            raise TypeError("holding time must be a UtcTimestamp")
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        if (
            not isinstance(self.quantity, int)
            or isinstance(self.quantity, bool)
            or self.quantity < 0
        ):
            raise ValueError("holding quantity must be a non-negative whole number")
        _decimal(self.market_price, field="market_price", nonnegative=True)
        _decimal(self.market_value, field="market_value", nonnegative=True)


@dataclass(frozen=True, slots=True)
class ValidationPortfolioValue:
    event_id: str
    at: UtcTimestamp
    cash: Decimal
    gross_exposure: Decimal
    portfolio_value: Decimal

    def __post_init__(self) -> None:
        _text(self.event_id, field="event_id")
        if not isinstance(self.at, UtcTimestamp):
            raise TypeError("portfolio time must be a UtcTimestamp")
        for value, field in (
            (self.cash, "cash"),
            (self.gross_exposure, "gross_exposure"),
            (self.portfolio_value, "portfolio_value"),
        ):
            _decimal(value, field=field)
        if self.gross_exposure < _ZERO or self.portfolio_value <= _ZERO:
            raise ValueError("portfolio exposure must be non-negative and value positive")


@dataclass(frozen=True, slots=True)
class IndependentEngineEvidence:
    """Canonical, non-promotional evidence returned by one independent engine execution."""

    case_digest: str
    engine: str
    engine_version: str
    configuration: tuple[str, ...]
    sessions: tuple[ValidationSession, ...]
    signals: tuple[ValidationSignal, ...]
    orders: tuple[ValidationOrder, ...]
    fills: tuple[ValidationFill, ...]
    fees: tuple[ValidationFee, ...]
    slippage: tuple[ValidationSlippage, ...]
    cash: tuple[ValidationCash, ...]
    holdings: tuple[ValidationHolding, ...]
    portfolio_values: tuple[ValidationPortfolioValue, ...]
    execution_blocked_reason: str | None = None

    def __post_init__(self) -> None:
        _digest(self.case_digest, field="case_digest")
        if self.engine != "QuantConnect LEAN":
            raise ValueError("Slice 1 evidence must identify QuantConnect LEAN")
        _text(self.engine_version, field="engine_version")
        if not isinstance(self.configuration, tuple) or not all(
            isinstance(value, str) and value.strip() for value in self.configuration
        ):
            raise TypeError("configuration must contain non-empty strings")
        for values, item_type, field in (
            (self.sessions, ValidationSession, "sessions"),
            (self.signals, ValidationSignal, "signals"),
            (self.orders, ValidationOrder, "orders"),
            (self.fills, ValidationFill, "fills"),
            (self.fees, ValidationFee, "fees"),
            (self.slippage, ValidationSlippage, "slippage"),
            (self.cash, ValidationCash, "cash"),
            (self.holdings, ValidationHolding, "holdings"),
            (self.portfolio_values, ValidationPortfolioValue, "portfolio_values"),
        ):
            _tuple_of(values, item_type, field=field)
        if self.execution_blocked_reason is not None:
            _text(self.execution_blocked_reason, field="execution_blocked_reason")
            if any((self.orders, self.fills, self.fees, self.slippage)):
                raise ValueError("a blocked execution cannot retain partial transaction evidence")
        else:
            if not (
                len(self.orders) == len(self.fills) == len(self.fees) == len(self.slippage) == 10
            ):
                raise ValueError("the approved cohort requires five MOO and five MOC records")
            if not self.cash or not self.holdings or not self.portfolio_values:
                raise ValueError(
                    "completed evidence must retain cash, holdings, and portfolio state"
                )
            if self.portfolio_values[-1].gross_exposure != _ZERO:
                raise ValueError("the final MOC cohort must end with zero gross exposure")


@dataclass(frozen=True, slots=True)
class IndependentValidationComparison:
    """Fail-closed comparison result; it carries no recommendation or promotion operation."""

    status: ValidationStatus
    case_digest: str
    first_evidence_digest: str | None
    second_evidence_digest: str | None
    mismatches: tuple[str, ...]
    engine_error: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, ValidationStatus):
            raise TypeError("status must be a ValidationStatus")
        _digest(self.case_digest, field="case_digest")
        for value, field in (
            (self.first_evidence_digest, "first_evidence_digest"),
            (self.second_evidence_digest, "second_evidence_digest"),
        ):
            if value is not None:
                _digest(value, field=field)
        if not isinstance(self.mismatches, tuple) or not all(
            isinstance(value, str) and value.strip() for value in self.mismatches
        ):
            raise TypeError("mismatches must contain non-empty strings")
        if self.status is ValidationStatus.MATCH:
            if (
                self.first_evidence_digest is None
                or self.first_evidence_digest != self.second_evidence_digest
                or self.mismatches
                or self.engine_error is not None
            ):
                raise ValueError("MATCH requires equal two-run digests and no errors")
        elif self.status is ValidationStatus.MISMATCH:
            if self.first_evidence_digest is None or not self.mismatches:
                raise ValueError("MISMATCH requires retained evidence and mismatch details")
        else:
            if self.engine_error is None:
                raise ValueError("ENGINE_ERROR requires a retained error")
            _text(self.engine_error, field="engine_error")
