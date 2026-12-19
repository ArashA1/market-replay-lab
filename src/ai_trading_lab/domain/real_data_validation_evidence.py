"""Primitive-event authority for Milestone 7 Slice 2 private validation.

All financial results in this module are reconstructed from immutable primitive events.  Summary
values are deliberately output-only and cannot be supplied to any authoritative calculation.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from datetime import date
from decimal import (
    ROUND_FLOOR,
    ROUND_HALF_EVEN,
    Clamped,
    Context,
    Decimal,
    DivisionByZero,
    FloatOperation,
    InvalidOperation,
    Overflow,
    Subnormal,
    Underflow,
    localcontext,
)
from enum import StrEnum
from hashlib import sha256
from pathlib import PurePosixPath
from statistics import median
from typing import Any, cast

STARTING_EQUITY = Decimal("100000")
ALLOCATION_PER_INSTRUMENT = Decimal("0.19")
MAXIMUM_POSITIONS = 5
MAXIMUM_GROSS_EXPOSURE = Decimal("0.95")
FEE_SLIPPAGE_RESERVE = Decimal("0.05")
CORE_COST_PER_FILLED_SIDE = Decimal("0.0015")
MAXIMUM_DRAWDOWN = Decimal("0.12")
PRE_HOLDOUT_MINIMUM_ROUND_TRIPS = 30
HOLDOUT_MINIMUM_ROUND_TRIPS = 20
REQUIRED_SESSION_COUNT = 500
MAXIMUM_REQUESTS = 500
MAXIMUM_RAW_BYTES = 5 * 1024**3
MAXIMUM_DURATION_SECONDS = 3 * 60 * 60
MINIMUM_REQUEST_INTERVAL_SECONDS = 12.5
# The local operational reserve is grounded in completed offline production-shaped M7 routes, not
# a pacing multiplier.  A completed historical repaired-membership route finished 126 requests,
# 2,198 guarded receipts, 466 targets, two actual local LEAN executions, and all typed publication
# plus forced cache-loss reconstruction in an offline verification file that completed in 518.71
# seconds.  Before this repair, after
# final filesystem lease was completed, an instrumented exact 2,184-receipt/463-target route,
# including both actual local LEAN executions and one forced complete cache-loss reconstruction,
# completed in 596.79 seconds.  Its 6,816 composite captures took 346.98 inclusive seconds, 6,808
# retained-snapshot closures took 130.87 inclusive seconds, 34,032 bounded final file reopens took
# 1.38 seconds, all four empirical transitions took 0.03 seconds, and the 2,184-receipt cache-loss
# reconstruction took 0.32 seconds.  Admission keeps the deliberately conservative 620-second local
# bound, 23.21 seconds above that completed instrumented route.  The prior exact target-set reread measured
# 285.95 MiB/s and a 128 MiB surrogate reread measured 435.60 MiB/s on
# the local runner.  Admission uses the lower binary 256 MiB/s bound.  The guarded-write implementation
# checks stable metadata for the complete current target set, so the measured local ceiling scales
# with guarded-writes times target-files.  The 2,198-receipt observation remains a conservative
# operational ceiling; the current schema-12 synthetic route is asserted separately at exactly
# 2,196 receipts.  Constants round 2,198 / 126 up to 18 guarded writes per
# request and 466 / 126 up to four target files per request, with sixteen fixed control targets.
# Target bytes are charged twice in total: once for bounded publication verification and once for
# a complete startup/cache-loss reconstruction.  They are not charged once per guarded write,
# because hot guarded writes do not reread unchanged targets.  Metadata work is charged against
# each request's post-addition target population rather than charging every write against the final
# population.  Runtime deadline enforcement remains authoritative.
LOCAL_OPERATIONAL_BENCHMARK_REQUESTS = 126
LOCAL_OPERATIONAL_BENCHMARK_SECONDS = 620
LOCAL_OPERATIONAL_BENCHMARK_GUARDED_WRITE_CEILING = 2_198
LOCAL_OPERATIONAL_BENCHMARK_TARGET_FILES = 466
LOCAL_OPERATIONAL_GUARDED_WRITES_PER_REQUEST = 18
LOCAL_OPERATIONAL_FIXED_TARGET_FILES = 16
LOCAL_OPERATIONAL_TARGET_FILES_PER_REQUEST = 4
LOCAL_OPERATIONAL_TARGET_RECONSTRUCTION_PASSES = 2
LOCAL_OPERATIONAL_TARGET_READ_BYTES_PER_SECOND = 256 * 1024**2
LOCAL_OPERATIONAL_NON_RAW_TARGET_BYTES = 64 * 1024**2
PRIVATE_DISK_RESERVE_BYTES = 2 * 1024**3
REAL_DATA_CASE_SCHEMA = "m7-real-data-lean-case-v4"
REAL_DATA_EVIDENCE_SCHEMA = "m7-real-data-lean-evidence-v4"
REAL_DATA_CASE_MAX_BYTES = 16 * 1024 * 1024
REAL_DATA_EVIDENCE_MAX_BYTES = 16 * 1024 * 1024
PRIVATE_SELECTION_SCHEMA = "m7-private-selection-source-v3"
PRIVATE_BUNDLE_SCHEMA = "m7-private-bundle-source-v3"
PRIVATE_HOLDOUT_SCHEMA = "m7-private-holdout-source-v3"
PRIVATE_SOURCE_MAX_BYTES = 64 * 1024 * 1024
NEUTRAL_MEMBERSHIP_IDENTITY_POLICY_VERSION = "m7-xnys-cs-stable-identity-eligibility-v2"
NEUTRAL_IDENTITY_UNAVAILABLE_REASON = "identity_evidence_unavailable"

_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9._:-]{0,127}\Z")
_NEUTRAL_STABLE_INSTRUMENT_ID = re.compile(r"sid-v1-[0-9a-f]{64}\Z")
_SEMANTIC_LABEL = re.compile(r"[a-z0-9][a-z0-9._:-]{0,255}\Z")
_PRIVATE_PATH = re.compile(r"private/m7/[a-z0-9][a-z0-9._/-]*\Z")
_ZERO = Decimal("0")
_ONE = Decimal("1")


class PrivateValidationOutcome(StrEnum):
    WATCH = "WATCH"
    REJECT = "REJECT"


class AvailabilityProbeStatus(StrEnum):
    PASS = "PASS"
    BLOCKER = "BLOCKER"


class FillSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class ScheduledFillEvent(StrEnum):
    ENTRY = "ENTRY"
    EXIT = "EXIT"


class CorporateActionType(StrEnum):
    SPLIT = "SPLIT"
    CASH_DIVIDEND = "CASH_DIVIDEND"
    TICKER_CHANGE = "TICKER_CHANGE"
    DELISTING = "DELISTING"
    CASH_IN_LIEU = "CASH_IN_LIEU"


class CostModel(StrEnum):
    CORE = "core-15bps-per-filled-side-v1"
    LEAN = "lean-ib-fee-volume-share-slippage-v1"


class PortfolioRole(StrEnum):
    STRATEGY = "STRATEGY"
    BENCHMARK = "BENCHMARK"


class RealDataReconciliationStatus(StrEnum):
    MATCH = "MATCH"
    MISMATCH = "MISMATCH"


class BulkArtifactPhase(StrEnum):
    SELECTION = "selection"
    SELECTED = "selected"


def real_data_decimal_context() -> Context:
    """Return a fresh context unaffected by Decimal DefaultContext or caller state."""
    return Context(
        prec=28,
        rounding=ROUND_HALF_EVEN,
        Emin=-999,
        Emax=999,
        capitals=1,
        clamp=0,
        flags=[],
        traps=[
            Clamped,
            DivisionByZero,
            FloatOperation,
            InvalidOperation,
            Overflow,
            Subnormal,
            Underflow,
        ],
    )


def _text(value: object, *, field_name: str) -> str:
    if type(value) is not str or _IDENTIFIER.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a bounded stable identifier")
    return value


def _digest(value: object, *, field_name: str) -> str:
    if type(value) is not str or _DIGEST.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a lowercase SHA-256 digest")
    return value


def validate_neutral_stable_instrument_id(
    value: object, *, field_name: str = "stable_instrument_id"
) -> str:
    """Require the provider-neutral opaque M7 identity representation."""
    if type(value) is not str or _NEUTRAL_STABLE_INSTRUMENT_ID.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be one opaque neutral stable identity")
    return value


def _semantic_label(value: object) -> str:
    if type(value) is not str or _SEMANTIC_LABEL.fullmatch(value) is None:
        raise ValueError("semantic_label must be a bounded canonical label")
    return value


def _decimal(
    value: object, *, field_name: str, positive: bool = False, nonnegative: bool = False
) -> Decimal:
    if type(value) is not Decimal:
        raise TypeError(f"{field_name} must be a finite Decimal")
    with localcontext(real_data_decimal_context()):
        if not value.is_finite():
            raise TypeError(f"{field_name} must be a finite Decimal")
        if positive and value <= _ZERO:
            raise ValueError(f"{field_name} must be positive")
        if nonnegative and value < _ZERO:
            raise ValueError(f"{field_name} must be nonnegative")
    return value


def _canonical_decimal(value: Decimal) -> str:
    value = _decimal(value, field_name="canonical decimal")
    with localcontext(real_data_decimal_context()):
        if value == _ZERO:
            return "0"
        normalized = value.normalize()
        return format(normalized, "f")


def canonical_real_data_decimal(value: Decimal) -> str:
    """Canonical Decimal text under the authoritative local context."""
    return _canonical_decimal(value)


def _quantize(value: Decimal) -> Decimal:
    with localcontext(real_data_decimal_context()):
        return value.quantize(Decimal("0.000000000000000001"))


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )


def _payload_digest(value: object) -> str:
    return sha256(_canonical_bytes(value)).hexdigest()


@dataclass(frozen=True, slots=True)
class SessionRange:
    start: int
    end: int

    def __post_init__(self) -> None:
        if type(self.start) is not int or type(self.end) is not int:
            raise TypeError("session range bounds must be integers")
        if self.start < 0 or self.end < self.start or self.end >= REQUIRED_SESSION_COUNT:
            raise ValueError("session range is outside the frozen 500-session horizon")

    def payload(self) -> list[int]:
        return [self.start, self.end]


@dataclass(frozen=True, slots=True)
class RealDataWalkForwardFold:
    fold_index: int
    train: SessionRange
    purge: SessionRange
    validation: SessionRange

    def __post_init__(self) -> None:
        if type(self.fold_index) is not int or self.fold_index not in {0, 1}:
            raise ValueError("real-data fold_index must be zero or one")
        if (self.train, self.purge, self.validation) != fixed_real_data_folds()[self.fold_index]:
            raise ValueError("real-data fold must use the fixed authorized partition")


def fixed_real_data_folds() -> tuple[tuple[SessionRange, SessionRange, SessionRange], ...]:
    return (
        (SessionRange(0, 239), SessionRange(240, 244), SessionRange(245, 319)),
        (SessionRange(0, 319), SessionRange(320, 324), SessionRange(325, 399)),
    )


@dataclass(frozen=True, slots=True)
class LiquidityObservation:
    stable_instrument_id: str
    ticker: str
    session_index: int
    close: Decimal
    volume: int
    benchmark_only: bool = False

    def __post_init__(self) -> None:
        validate_neutral_stable_instrument_id(self.stable_instrument_id)
        _text(self.ticker.lower(), field_name="ticker")
        if type(self.session_index) is not int or not 0 <= self.session_index <= 19:
            raise ValueError("liquidity observations must cover sessions 0-19 only")
        _decimal(self.close, field_name="close", positive=True)
        if type(self.volume) is not int or self.volume < 0:
            raise ValueError("volume must be a nonnegative whole number")
        if type(self.benchmark_only) is not bool:
            raise TypeError("benchmark_only must be an exact bool")

    @property
    def dollar_volume(self) -> Decimal:
        with localcontext(real_data_decimal_context()):
            return self.close * self.volume

    def payload(self) -> dict[str, object]:
        return {
            "benchmark_only": self.benchmark_only,
            "close": _canonical_decimal(self.close),
            "session_index": self.session_index,
            "stable_instrument_id": self.stable_instrument_id,
            "ticker": self.ticker,
            "volume": self.volume,
        }


@dataclass(frozen=True, slots=True)
class MembershipIdentityExclusion:
    row_locator: str
    ticker: str
    reason: str

    def __post_init__(self) -> None:
        _digest(self.row_locator, field_name="membership exclusion row_locator")
        _text(self.ticker.lower(), field_name="membership exclusion ticker")
        if self.reason != NEUTRAL_IDENTITY_UNAVAILABLE_REASON:
            raise ValueError("membership exclusion reason is not allowlisted")

    def payload(self) -> dict[str, str]:
        return {
            "reason": self.reason,
            "row_locator": self.row_locator,
            "ticker": self.ticker,
        }


@dataclass(frozen=True, slots=True)
class OpaqueSourceProvenance:
    """Opaque binding to private source evidence without importing its representation."""

    evidence_sha256: str

    def __post_init__(self) -> None:
        _digest(self.evidence_sha256, field_name="opaque source evidence")

    def payload(self) -> dict[str, str]:
        return {"evidence_sha256": self.evidence_sha256}


def neutral_membership_eligibility_projection_sha256(
    *,
    policy_version: str,
    session0_date: date,
    page_count: int,
    total_count: int,
    eligible_instrument_ids: tuple[str, ...],
    exclusions: tuple[MembershipIdentityExclusion, ...],
) -> str:
    """Digest the complete retained provider-neutral membership semantics."""
    if policy_version != NEUTRAL_MEMBERSHIP_IDENTITY_POLICY_VERSION:
        raise ValueError("membership projection policy is not the neutral current policy")
    if type(session0_date) is not date:
        raise TypeError("membership projection session0_date must be an exact date")
    if type(page_count) is not int or not 1 <= page_count <= 5:
        raise ValueError("membership projection page count is outside its bound")
    if type(eligible_instrument_ids) is not tuple:
        raise TypeError("membership projection identities must be one exact tuple")
    for value in eligible_instrument_ids:
        validate_neutral_stable_instrument_id(value, field_name="membership projected identity")
    if type(exclusions) is not tuple or any(
        type(value) is not MembershipIdentityExclusion for value in exclusions
    ):
        raise TypeError("membership projection exclusions must be exact neutral evidence")
    if type(total_count) is not int or total_count != len(eligible_instrument_ids) + len(
        exclusions
    ):
        raise ValueError("membership projection accounting is inconsistent")
    return _payload_digest(
        {
            "eligible_count": len(eligible_instrument_ids),
            "eligible_instrument_ids": list(eligible_instrument_ids),
            "excluded_count": len(exclusions),
            "excluded_rows": [value.payload() for value in exclusions],
            "page_count": page_count,
            "policy_version": policy_version,
            "reason_counts": {NEUTRAL_IDENTITY_UNAVAILABLE_REASON: len(exclusions)},
            "session0_date": session0_date.isoformat(),
            "total_count": total_count,
        }
    )


@dataclass(frozen=True, slots=True)
class MembershipEligibilityAudit:
    policy_version: str
    session0_date: date
    source_provenance: OpaqueSourceProvenance
    eligibility_projection_sha256: str
    page_count: int
    total_count: int
    eligible_instrument_ids: tuple[str, ...]
    exclusions: tuple[MembershipIdentityExclusion, ...]

    def __post_init__(self) -> None:
        if self.policy_version != NEUTRAL_MEMBERSHIP_IDENTITY_POLICY_VERSION:
            raise ValueError("membership policy version is not the neutral current policy")
        if type(self.session0_date) is not date:
            raise TypeError("membership audit session0_date must be an exact date")
        if type(self.source_provenance) is not OpaqueSourceProvenance:
            raise TypeError("membership audit requires exact opaque source provenance")
        _digest(
            self.eligibility_projection_sha256,
            field_name="membership eligibility projection",
        )
        if type(self.page_count) is not int or not 1 <= self.page_count <= 5:
            raise ValueError("membership audit page count is outside its bound")
        if (
            type(self.eligible_instrument_ids) is not tuple
            or len(self.eligible_instrument_ids) < 50
            or len(set(self.eligible_instrument_ids)) != len(self.eligible_instrument_ids)
            or tuple(sorted(self.eligible_instrument_ids)) != self.eligible_instrument_ids
        ):
            raise ValueError("membership audit requires at least 50 sorted unique identities")
        for value in self.eligible_instrument_ids:
            validate_neutral_stable_instrument_id(value, field_name="membership eligible identity")
        if (
            type(self.exclusions) is not tuple
            or any(type(value) is not MembershipIdentityExclusion for value in self.exclusions)
            or tuple(
                sorted(
                    self.exclusions,
                    key=lambda value: (value.row_locator, value.ticker, value.reason),
                )
            )
            != self.exclusions
        ):
            raise ValueError("membership exclusions must be canonical exact evidence")
        if type(self.total_count) is not int or self.total_count != (
            len(self.eligible_instrument_ids) + len(self.exclusions)
        ):
            raise ValueError("membership total must equal eligible plus excluded")
        if self.eligibility_projection_sha256 != neutral_membership_eligibility_projection_sha256(
            policy_version=self.policy_version,
            session0_date=self.session0_date,
            page_count=self.page_count,
            total_count=self.total_count,
            eligible_instrument_ids=self.eligible_instrument_ids,
            exclusions=self.exclusions,
        ):
            raise ValueError("membership eligibility projection digest is inconsistent")

    @property
    def eligible_count(self) -> int:
        return len(self.eligible_instrument_ids)

    @property
    def excluded_count(self) -> int:
        return len(self.exclusions)

    def payload(self) -> dict[str, object]:
        return {
            "eligibility_projection_sha256": self.eligibility_projection_sha256,
            "eligible_count": self.eligible_count,
            "eligible_instrument_ids": list(self.eligible_instrument_ids),
            "excluded_count": self.excluded_count,
            "excluded_rows": [value.payload() for value in self.exclusions],
            "page_count": self.page_count,
            "policy_version": self.policy_version,
            "reason_counts": {NEUTRAL_IDENTITY_UNAVAILABLE_REASON: self.excluded_count},
            "session0_date": self.session0_date.isoformat(),
            "source_provenance": self.source_provenance.payload(),
            "total_count": self.total_count,
        }

    @property
    def digest(self) -> str:
        return _payload_digest(self.payload())


def neutral_benchmark_identity_projection_sha256(
    *,
    stable_instrument_id: str,
    session0_date: date,
    ticker: str,
    security_kind: str,
    benchmark_only: bool,
) -> str:
    """Digest the complete retained provider-neutral benchmark semantics."""
    validate_neutral_stable_instrument_id(
        stable_instrument_id, field_name="benchmark projected stable identity"
    )
    if type(session0_date) is not date:
        raise TypeError("benchmark projection session0_date must be an exact date")
    if ticker != "SPY" or security_kind != "ETF" or benchmark_only is not True:
        raise ValueError("benchmark projection requires exact SPY ETF benchmark-only evidence")
    return _payload_digest(
        {
            "benchmark_only": benchmark_only,
            "security_kind": security_kind,
            "session0_date": session0_date.isoformat(),
            "stable_instrument_id": stable_instrument_id,
            "ticker": ticker,
        }
    )


@dataclass(frozen=True, slots=True)
class BenchmarkSelection:
    stable_instrument_id: str
    session0_date: date
    source_provenance: OpaqueSourceProvenance
    identity_projection_sha256: str
    ticker: str = "SPY"
    security_kind: str = "ETF"
    benchmark_only: bool = True

    def __post_init__(self) -> None:
        validate_neutral_stable_instrument_id(
            self.stable_instrument_id, field_name="benchmark stable identity"
        )
        if type(self.session0_date) is not date:
            raise TypeError("benchmark session0_date must be an exact date")
        if type(self.source_provenance) is not OpaqueSourceProvenance:
            raise TypeError("benchmark selection requires exact opaque source provenance")
        _digest(
            self.identity_projection_sha256,
            field_name="benchmark identity projection",
        )
        if self.ticker != "SPY" or self.security_kind != "ETF" or self.benchmark_only is not True:
            raise ValueError("benchmark selection requires exact SPY ETF benchmark-only evidence")
        if self.identity_projection_sha256 != neutral_benchmark_identity_projection_sha256(
            stable_instrument_id=self.stable_instrument_id,
            session0_date=self.session0_date,
            ticker=self.ticker,
            security_kind=self.security_kind,
            benchmark_only=self.benchmark_only,
        ):
            raise ValueError("benchmark identity projection digest is inconsistent")

    def payload(self) -> dict[str, object]:
        return {
            "benchmark_only": self.benchmark_only,
            "identity_projection_sha256": self.identity_projection_sha256,
            "security_kind": self.security_kind,
            "session0_date": self.session0_date.isoformat(),
            "source_provenance": self.source_provenance.payload(),
            "stable_instrument_id": self.stable_instrument_id,
            "ticker": self.ticker,
        }

    @property
    def digest(self) -> str:
        return _payload_digest(self.payload())


@dataclass(frozen=True, slots=True)
class FrozenUniverse:
    selected_instrument_ids: tuple[str, ...]
    benchmark_instrument_id: str
    session_index: int = 19

    def __post_init__(self) -> None:
        if (
            type(self.selected_instrument_ids) is not tuple
            or len(self.selected_instrument_ids) != 50
        ):
            raise ValueError("the frozen universe must contain exactly 50 selected instruments")
        if len(set(self.selected_instrument_ids)) != 50:
            raise ValueError("the frozen universe must contain unique stable identities")
        for value in self.selected_instrument_ids:
            validate_neutral_stable_instrument_id(value, field_name="selected_instrument_id")
        validate_neutral_stable_instrument_id(
            self.benchmark_instrument_id, field_name="benchmark_instrument_id"
        )
        if self.benchmark_instrument_id in self.selected_instrument_ids:
            raise ValueError("SPY is benchmark-only and cannot enter the selected top 50")
        if self.session_index != 19:
            raise ValueError("the top-50 universe must freeze at session 19")

    def payload(self) -> dict[str, object]:
        return {
            "benchmark_instrument_id": self.benchmark_instrument_id,
            "selected_instrument_ids": list(self.selected_instrument_ids),
            "session_index": self.session_index,
        }

    @property
    def digest(self) -> str:
        return _payload_digest(self.payload())


def freeze_session_19_top_50(observations: tuple[LiquidityObservation, ...]) -> FrozenUniverse:
    if type(observations) is not tuple or not observations:
        raise TypeError("observations must be a non-empty exact tuple")
    by_id: dict[str, list[LiquidityObservation]] = {}
    for value in observations:
        if type(value) is not LiquidityObservation:
            raise TypeError("observations must contain exact LiquidityObservation values")
        by_id.setdefault(value.stable_instrument_id, []).append(value)
    benchmark_ids = {
        stable_id for stable_id, values in by_id.items() if any(v.benchmark_only for v in values)
    }
    spy_ticker_ids = {
        stable_id
        for stable_id, values in by_id.items()
        if any(value.ticker.lower() == "spy" for value in values)
    }
    if len(benchmark_ids) != 1 or benchmark_ids != spy_ticker_ids:
        raise ValueError(
            "exactly one stable benchmark-only identity with authoritative SPY ticker evidence "
            "is required"
        )
    benchmark_id = next(iter(benchmark_ids))
    ranked: list[tuple[Decimal, str]] = []
    for stable_id, values in by_id.items():
        if {v.benchmark_only for v in values} != {stable_id == benchmark_id}:
            raise ValueError("benchmark-only identity is inconsistent across sessions")
        if tuple(sorted(v.session_index for v in values)) != tuple(range(20)):
            raise ValueError("each selection candidate requires sessions 0-19 exactly once")
        if len({v.ticker for v in values}) != 1:
            raise ValueError("ticker changes in the selection window require explicit history")
        if stable_id == benchmark_id and any(v.ticker.lower() != "spy" for v in values):
            raise ValueError("the benchmark-only stable identity requires SPY ticker evidence")
        if stable_id != benchmark_id:
            with localcontext(real_data_decimal_context()):
                median_dollar_volume = median(v.dollar_volume for v in values)
                descending_key = -median_dollar_volume
            ranked.append((descending_key, stable_id))
    if len(ranked) < 50:
        raise ValueError("at least 50 non-benchmark candidates are required")
    with localcontext(real_data_decimal_context()):
        selected = tuple(value for _, value in sorted(ranked)[:50])
    return FrozenUniverse(selected, benchmark_id)


@dataclass(frozen=True, slots=True)
class CorporateActionEvent:
    action_id: str
    stable_instrument_id: str
    session_index: int
    action_type: CorporateActionType
    split_ratio: Decimal | None = None
    cash_amount_per_share: Decimal | None = None
    new_ticker: str | None = None
    exact_economics_reconciled: bool = True
    economics_digest: str | None = None

    def __post_init__(self) -> None:
        _text(self.action_id, field_name="action_id")
        validate_neutral_stable_instrument_id(self.stable_instrument_id)
        if type(self.session_index) is not int or not 0 <= self.session_index < 500:
            raise ValueError("corporate action session is outside the frozen horizon")
        if type(self.action_type) is not CorporateActionType:
            raise TypeError("action_type must be an exact CorporateActionType")
        if type(self.exact_economics_reconciled) is not bool:
            raise TypeError("exact_economics_reconciled must be an exact bool")
        if not self.exact_economics_reconciled:
            raise ValueError("corporate action economics must reconcile exactly")
        if self.economics_digest is None:
            raise ValueError("corporate action requires its exact source artifact digest")
        _digest(self.economics_digest, field_name="economics_digest")
        if self.action_type is CorporateActionType.SPLIT:
            _decimal(self.split_ratio, field_name="split_ratio", positive=True)
            if any(v is not None for v in (self.cash_amount_per_share, self.new_ticker)):
                raise ValueError("a split has only one positive ratio")
        elif self.action_type is CorporateActionType.CASH_DIVIDEND:
            _decimal(
                self.cash_amount_per_share, field_name="cash_amount_per_share", nonnegative=True
            )
            if any(v is not None for v in (self.split_ratio, self.new_ticker)):
                raise ValueError("a cash dividend has only a nonnegative per-share amount")
        elif self.action_type is CorporateActionType.TICKER_CHANGE:
            if self.new_ticker is None:
                raise ValueError("ticker change requires a new ticker")
            _text(self.new_ticker.lower(), field_name="new_ticker")
            if any(v is not None for v in (self.split_ratio, self.cash_amount_per_share)):
                raise ValueError("ticker changes create no economic return")
        else:
            if not self.exact_economics_reconciled or self.economics_digest is None:
                raise ValueError("delisting/cash-in-lieu economics must reconcile exactly")
            _digest(self.economics_digest, field_name="economics_digest")
            if self.cash_amount_per_share is None:
                raise ValueError("delisting/cash-in-lieu requires exact cash economics")
            _decimal(
                self.cash_amount_per_share, field_name="cash_amount_per_share", nonnegative=True
            )
            if self.split_ratio is not None or self.new_ticker is not None:
                raise ValueError("delisting/cash-in-lieu fields are ambiguous")

    def payload(self) -> dict[str, object]:
        return {
            "action_id": self.action_id,
            "action_type": self.action_type.value,
            "cash_amount_per_share": None
            if self.cash_amount_per_share is None
            else _canonical_decimal(self.cash_amount_per_share),
            "economics_digest": self.economics_digest,
            "exact_economics_reconciled": self.exact_economics_reconciled,
            "new_ticker": self.new_ticker,
            "session_index": self.session_index,
            "split_ratio": None
            if self.split_ratio is None
            else _canonical_decimal(self.split_ratio),
            "stable_instrument_id": self.stable_instrument_id,
        }


def canonical_corporate_actions(
    actions: tuple[CorporateActionEvent, ...],
) -> tuple[CorporateActionEvent, ...]:
    if type(actions) is not tuple or any(type(v) is not CorporateActionEvent for v in actions):
        raise TypeError("actions must contain exact CorporateActionEvent values")
    if len({v.action_id for v in actions}) != len(actions):
        raise ValueError("corporate action identifiers must be unique")
    priority = {
        CorporateActionType.SPLIT: 0,
        CorporateActionType.CASH_DIVIDEND: 1,
        CorporateActionType.TICKER_CHANGE: 2,
        CorporateActionType.DELISTING: 3,
        CorporateActionType.CASH_IN_LIEU: 4,
    }
    return tuple(
        sorted(
            actions,
            key=lambda v: (
                v.session_index,
                v.stable_instrument_id,
                priority[v.action_type],
                v.action_id,
            ),
        )
    )


@dataclass(frozen=True, slots=True)
class OrderInstruction:
    decision_id: str
    order_id: str
    stable_instrument_id: str
    session_index: int
    event: ScheduledFillEvent
    side: FillSide
    quantity: int
    base_execution_price: Decimal
    slippage_reference_price: Decimal
    reference_volume: int

    def __post_init__(self) -> None:
        for value, name in (
            (self.decision_id, "decision_id"),
            (self.order_id, "order_id"),
        ):
            _text(value, field_name=name)
        validate_neutral_stable_instrument_id(self.stable_instrument_id)
        if type(self.session_index) is not int or not 0 <= self.session_index < 500:
            raise ValueError("order session is outside the frozen horizon")
        if (self.event, self.side) not in {
            (ScheduledFillEvent.ENTRY, FillSide.BUY),
            (ScheduledFillEvent.EXIT, FillSide.SELL),
        }:
            raise ValueError("only long-only BUY entries and SELL exits are authorized")
        if type(self.quantity) is not int or self.quantity <= 0:
            raise ValueError("order quantity must be positive whole shares")
        _decimal(self.base_execution_price, field_name="base_execution_price", positive=True)
        _decimal(
            self.slippage_reference_price,
            field_name="slippage_reference_price",
            positive=True,
        )
        if type(self.reference_volume) is not int or self.reference_volume <= 0:
            raise ValueError("reference_volume must be positive whole shares")

    def payload(self) -> dict[str, object]:
        return {
            "decision_id": self.decision_id,
            "event": self.event.value,
            "order_id": self.order_id,
            "quantity": self.quantity,
            "base_execution_price": _canonical_decimal(self.base_execution_price),
            "reference_volume": self.reference_volume,
            "session_index": self.session_index,
            "side": self.side.value,
            "slippage_reference_price": _canonical_decimal(self.slippage_reference_price),
            "stable_instrument_id": self.stable_instrument_id,
        }


@dataclass(frozen=True, slots=True)
class ExecutedFill:
    fill_id: str
    order_id: str
    stable_instrument_id: str
    session_index: int
    event: ScheduledFillEvent
    side: FillSide
    quantity: int
    execution_price: Decimal

    def __post_init__(self) -> None:
        for value, name in (
            (self.fill_id, "fill_id"),
            (self.order_id, "order_id"),
        ):
            _text(value, field_name=name)
        validate_neutral_stable_instrument_id(self.stable_instrument_id)
        if type(self.session_index) is not int or not 0 <= self.session_index < 500:
            raise ValueError("fill session is outside the frozen horizon")
        if (self.event, self.side) not in {
            (ScheduledFillEvent.ENTRY, FillSide.BUY),
            (ScheduledFillEvent.EXIT, FillSide.SELL),
        }:
            raise ValueError("fill does not match the long-only event model")
        if type(self.quantity) is not int or self.quantity <= 0:
            raise ValueError("fill quantity must be positive whole shares")
        _decimal(self.execution_price, field_name="execution_price", positive=True)

    def payload(self) -> dict[str, object]:
        return {
            "event": self.event.value,
            "execution_price": _canonical_decimal(self.execution_price),
            "fill_id": self.fill_id,
            "order_id": self.order_id,
            "quantity": self.quantity,
            "session_index": self.session_index,
            "side": self.side.value,
            "stable_instrument_id": self.stable_instrument_id,
        }


@dataclass(frozen=True, slots=True)
class FeeEvent:
    order_id: str
    amount: Decimal

    def __post_init__(self) -> None:
        _text(self.order_id, field_name="fee order_id")
        _decimal(self.amount, field_name="fee amount", nonnegative=True)

    def payload(self) -> dict[str, object]:
        return {"amount": _canonical_decimal(self.amount), "order_id": self.order_id}


@dataclass(frozen=True, slots=True)
class SlippageEvent:
    order_id: str
    amount: Decimal

    def __post_init__(self) -> None:
        _text(self.order_id, field_name="slippage order_id")
        _decimal(self.amount, field_name="slippage amount", nonnegative=True)

    def payload(self) -> dict[str, object]:
        return {"amount": _canonical_decimal(self.amount), "order_id": self.order_id}


@dataclass(frozen=True, slots=True)
class CloseValuation:
    session_index: int
    stable_instrument_id: str
    raw_close: Decimal

    def __post_init__(self) -> None:
        if type(self.session_index) is not int or not 0 <= self.session_index < 500:
            raise ValueError("close valuation session is outside the frozen horizon")
        validate_neutral_stable_instrument_id(
            self.stable_instrument_id, field_name="valuation stable_instrument_id"
        )
        _decimal(self.raw_close, field_name="raw_close", positive=True)

    def payload(self) -> dict[str, object]:
        return {
            "raw_close": _canonical_decimal(self.raw_close),
            "session_index": self.session_index,
            "stable_instrument_id": self.stable_instrument_id,
        }


@dataclass(frozen=True, slots=True)
class AccountingSnapshot:
    session_index: int
    cash: Decimal
    holdings: tuple[tuple[str, int], ...]
    portfolio_equity: Decimal

    def __post_init__(self) -> None:
        if type(self.session_index) is not int or not 0 <= self.session_index < 500:
            raise ValueError("accounting snapshot session is outside the frozen horizon")
        _decimal(self.cash, field_name="cash")
        _decimal(self.portfolio_equity, field_name="portfolio_equity", positive=True)
        if type(self.holdings) is not tuple or any(
            type(v) is not tuple or len(v) != 2 for v in self.holdings
        ):
            raise TypeError("holdings must be exact (stable_id, quantity) tuples")
        if tuple(v[0] for v in self.holdings) != tuple(sorted(v[0] for v in self.holdings)):
            raise ValueError("holdings must be stable-ID sorted")
        for stable_id, quantity in self.holdings:
            validate_neutral_stable_instrument_id(
                stable_id, field_name="holding stable_instrument_id"
            )
            if type(quantity) is not int or quantity <= 0:
                raise ValueError("reported holdings contain positive whole shares only")

    def payload(self) -> dict[str, object]:
        return {
            "cash": _canonical_decimal(self.cash),
            "holdings": [[k, v] for k, v in self.holdings],
            "portfolio_equity": _canonical_decimal(self.portfolio_equity),
            "session_index": self.session_index,
        }


@dataclass(frozen=True, slots=True)
class CompletedRoundTrip:
    stable_instrument_id: str
    entry_order_id: str
    exit_order_id: str

    def __post_init__(self) -> None:
        validate_neutral_stable_instrument_id(
            self.stable_instrument_id, field_name="round-trip stable_instrument_id"
        )
        _text(self.entry_order_id, field_name="entry_order_id")
        _text(self.exit_order_id, field_name="exit_order_id")

    def payload(self) -> dict[str, str]:
        return {
            "entry_order_id": self.entry_order_id,
            "exit_order_id": self.exit_order_id,
            "stable_instrument_id": self.stable_instrument_id,
        }


@dataclass(frozen=True, slots=True)
class PortfolioPrimitiveEvidence:
    evaluation_range: SessionRange
    portfolio_role: PortfolioRole
    frozen_universe_digest: str
    benchmark_instrument_id: str
    orders: tuple[OrderInstruction, ...]
    fills: tuple[ExecutedFill, ...]
    corporate_actions: tuple[CorporateActionEvent, ...]
    close_valuations: tuple[CloseValuation, ...]
    fee_events: tuple[FeeEvent, ...] = ()
    slippage_events: tuple[SlippageEvent, ...] = ()
    reported_snapshots: tuple[AccountingSnapshot, ...] = ()
    reported_round_trips: tuple[CompletedRoundTrip, ...] = ()

    def __post_init__(self) -> None:
        if type(self.evaluation_range) is not SessionRange:
            raise TypeError("evaluation_range must be an exact SessionRange")
        if type(self.portfolio_role) is not PortfolioRole:
            raise TypeError("portfolio_role must be an exact PortfolioRole")
        _digest(self.frozen_universe_digest, field_name="frozen_universe_digest")
        validate_neutral_stable_instrument_id(
            self.benchmark_instrument_id, field_name="benchmark_instrument_id"
        )
        exact = (
            (self.orders, OrderInstruction, "orders"),
            (self.fills, ExecutedFill, "fills"),
            (self.corporate_actions, CorporateActionEvent, "corporate_actions"),
            (self.close_valuations, CloseValuation, "close_valuations"),
            (self.fee_events, FeeEvent, "fee_events"),
            (self.slippage_events, SlippageEvent, "slippage_events"),
            (self.reported_snapshots, AccountingSnapshot, "reported_snapshots"),
            (self.reported_round_trips, CompletedRoundTrip, "reported_round_trips"),
        )
        for values, expected, name in exact:
            if type(values) is not tuple or any(type(v) is not expected for v in values):
                raise TypeError(f"{name} must contain exact typed values")
        if len({v.order_id for v in self.orders}) != len(self.orders):
            raise ValueError("order identities must be unique")
        if len({v.fill_id for v in self.fills}) != len(self.fills):
            raise ValueError("fill identities must be unique")

    def payload(self) -> dict[str, object]:
        return {
            "benchmark_instrument_id": self.benchmark_instrument_id,
            "close_valuations": [v.payload() for v in self.close_valuations],
            "corporate_actions": [v.payload() for v in self.corporate_actions],
            "evaluation_range": self.evaluation_range.payload(),
            "fee_events": [v.payload() for v in self.fee_events],
            "fills": [v.payload() for v in self.fills],
            "orders": [v.payload() for v in self.orders],
            "portfolio_role": self.portfolio_role.value,
            "reported_round_trips": [v.payload() for v in self.reported_round_trips],
            "reported_snapshots": [v.payload() for v in self.reported_snapshots],
            "slippage_events": [v.payload() for v in self.slippage_events],
            "frozen_universe_digest": self.frozen_universe_digest,
        }

    @property
    def digest(self) -> str:
        return _payload_digest(self.payload())


@dataclass(frozen=True, slots=True, init=False)
class PerformanceEvidence:
    starting_equity: Decimal
    ending_equity: Decimal
    net_return: Decimal
    turnover: Decimal
    completed_round_trips: int
    maximum_drawdown: Decimal
    cost_model: str
    primitive_evidence_digest: str

    def _payload(self) -> dict[str, object]:
        return {
            "completed_round_trips": self.completed_round_trips,
            "cost_model": self.cost_model,
            "ending_equity": _canonical_decimal(self.ending_equity),
            "maximum_drawdown": _canonical_decimal(self.maximum_drawdown),
            "net_return": _canonical_decimal(self.net_return),
            "primitive_evidence_digest": self.primitive_evidence_digest,
            "starting_equity": _canonical_decimal(self.starting_equity),
            "turnover": _canonical_decimal(self.turnover),
        }

    @property
    def digest(self) -> str:
        return _payload_digest(self._payload())


def _new_performance(
    *,
    ending: Decimal,
    turnover: Decimal,
    round_trips: int,
    drawdown: Decimal,
    cost_model: CostModel,
    primitive_digest: str,
) -> PerformanceEvidence:
    value = object.__new__(PerformanceEvidence)
    object.__setattr__(value, "starting_equity", STARTING_EQUITY)
    object.__setattr__(value, "ending_equity", ending)
    with localcontext(real_data_decimal_context()):
        object.__setattr__(value, "net_return", ending / STARTING_EQUITY - _ONE)
    object.__setattr__(value, "turnover", turnover)
    object.__setattr__(value, "completed_round_trips", round_trips)
    object.__setattr__(value, "maximum_drawdown", drawdown)
    object.__setattr__(value, "cost_model", cost_model.value)
    object.__setattr__(value, "primitive_evidence_digest", primitive_digest)
    return value


@dataclass(frozen=True, slots=True)
class _ReplayResult:
    performance: PerformanceEvidence
    snapshots: tuple[AccountingSnapshot, ...]
    round_trips: tuple[CompletedRoundTrip, ...]


def _validate_identity_policy(
    evidence: PortfolioPrimitiveEvidence,
    universe: FrozenUniverse,
) -> frozenset[str]:
    if type(universe) is not FrozenUniverse:
        raise TypeError("portfolio replay requires an exact FrozenUniverse")
    if (
        evidence.frozen_universe_digest != universe.digest
        or evidence.benchmark_instrument_id != universe.benchmark_instrument_id
    ):
        raise ValueError("portfolio primitives substituted their frozen universe or SPY identity")
    allowed = (
        frozenset(universe.selected_instrument_ids)
        if evidence.portfolio_role is PortfolioRole.STRATEGY
        else frozenset({universe.benchmark_instrument_id})
    )
    identities = {
        *(value.stable_instrument_id for value in evidence.orders),
        *(value.stable_instrument_id for value in evidence.fills),
        *(value.stable_instrument_id for value in evidence.corporate_actions),
        *(value.stable_instrument_id for value in evidence.close_valuations),
        *(
            stable_id
            for snapshot in evidence.reported_snapshots
            for stable_id, _ in snapshot.holdings
        ),
        *(value.stable_instrument_id for value in evidence.reported_round_trips),
    }
    if not identities <= allowed:
        raise ValueError("portfolio primitives contain an identity outside their issued universe")
    if evidence.portfolio_role is PortfolioRole.BENCHMARK:
        ordered = sorted(evidence.orders, key=lambda value: (value.session_index, value.order_id))
        expected = (
            (
                evidence.evaluation_range.start,
                ScheduledFillEvent.ENTRY,
                FillSide.BUY,
            ),
            (
                evidence.evaluation_range.end,
                ScheduledFillEvent.EXIT,
                FillSide.SELL,
            ),
        )
        actual = tuple((value.session_index, value.event, value.side) for value in ordered)
        if actual != expected or {value.stable_instrument_id for value in ordered} != allowed:
            raise ValueError("SPY requires one real same-window entry-to-exit lifecycle")
    return allowed


def _replay_portfolio(
    evidence: PortfolioPrimitiveEvidence,
    *,
    cost_model: CostModel,
    universe: FrozenUniverse,
) -> _ReplayResult:
    if type(evidence) is not PortfolioPrimitiveEvidence:
        raise TypeError("portfolio replay requires exact primitive evidence")
    allowed = _validate_identity_policy(evidence, universe)
    order_by_id = {v.order_id: v for v in evidence.orders}
    fills_by_order: dict[str, list[ExecutedFill]] = {}
    for fill in evidence.fills:
        order = order_by_id.get(fill.order_id)
        if order is None or (
            fill.stable_instrument_id,
            fill.session_index,
            fill.event,
            fill.side,
        ) != (order.stable_instrument_id, order.session_index, order.event, order.side):
            raise ValueError("fill does not match one authorized order")
        fills_by_order.setdefault(fill.order_id, []).append(fill)
    if set(fills_by_order) != set(order_by_id):
        raise ValueError("every order must have complete fill evidence and no extra fill")
    for order_id, fills in fills_by_order.items():
        if sum(v.quantity for v in fills) != order_by_id[order_id].quantity:
            raise ValueError("partial or residual order quantity fails reconciliation")
        if cost_model is CostModel.CORE and len(fills) != 1:
            raise ValueError("the core model never fabricates partial fill events")
    fee_by_order = {v.order_id: v.amount for v in evidence.fee_events}
    slip_by_order = {v.order_id: v.amount for v in evidence.slippage_events}
    if len(fee_by_order) != len(evidence.fee_events) or len(slip_by_order) != len(
        evidence.slippage_events
    ):
        raise ValueError("fee and slippage events must be unique per order")
    order_ids = set(order_by_id)
    if cost_model is CostModel.CORE:
        if (
            fee_by_order
            or slip_by_order
            or evidence.reported_snapshots
            or evidence.reported_round_trips
        ):
            raise ValueError("core evidence cannot carry engine claims")
    elif set(fee_by_order) != order_ids or set(slip_by_order) != order_ids:
        raise ValueError("LEAN requires one fee and one slippage primitive per order")
    valuation_by_session: dict[int, dict[str, Decimal]] = {}
    for valuation in evidence.close_valuations:
        session_values = valuation_by_session.setdefault(valuation.session_index, {})
        if valuation.stable_instrument_id in session_values:
            raise ValueError("duplicate close valuation")
        session_values[valuation.stable_instrument_id] = valuation.raw_close
    expected_sessions = tuple(
        range(evidence.evaluation_range.start, evidence.evaluation_range.end + 1)
    )
    if tuple(sorted(valuation_by_session)) != expected_sessions:
        raise ValueError("every completed evaluation-session close is required exactly once")
    if evidence.portfolio_role is PortfolioRole.BENCHMARK and any(
        set(values) != allowed for values in valuation_by_session.values()
    ):
        raise ValueError("SPY requires its exact close valuation in every completed session")
    actions_by_session: dict[int, list[CorporateActionEvent]] = {}
    for action in canonical_corporate_actions(evidence.corporate_actions):
        if (
            not evidence.evaluation_range.start
            <= action.session_index
            <= evidence.evaluation_range.end
        ):
            raise ValueError("corporate action lies outside the evaluation window")
        actions_by_session.setdefault(action.session_index, []).append(action)
    orders_by_session: dict[int, list[OrderInstruction]] = {}
    for order in evidence.orders:
        if (
            not evidence.evaluation_range.start
            <= order.session_index
            <= evidence.evaluation_range.end
        ):
            raise ValueError("order lies outside the evaluation window")
        orders_by_session.setdefault(order.session_index, []).append(order)
    with localcontext(real_data_decimal_context()):
        cash = +STARTING_EQUITY
        holdings: dict[str, int] = {}
        entry_order: dict[str, str] = {}
        entry_notional: dict[str, Decimal] = {}
        cumulative_notional = _ZERO
        snapshots: list[AccountingSnapshot] = []
        round_trips: list[CompletedRoundTrip] = []
        equity_path: list[Decimal] = [STARTING_EQUITY]
        for session in expected_sessions:
            fractional_split_quantities: dict[str, Decimal] = {}
            split_identities: set[str] = set()
            for action in actions_by_session.get(session, []):
                quantity = holdings.get(action.stable_instrument_id, 0)
                if action.action_type is CorporateActionType.SPLIT:
                    if action.stable_instrument_id in split_identities:
                        raise ValueError(
                            "multiple same-session splits lack authoritative chronology"
                        )
                    split_identities.add(action.stable_instrument_id)
                    exact_quantity = Decimal(quantity) * cast(Decimal, action.split_ratio)
                    integral = exact_quantity.to_integral_value(rounding=ROUND_FLOOR)
                    fractional_quantity = exact_quantity - integral
                    if fractional_quantity > _ZERO:
                        fractional_split_quantities[action.stable_instrument_id] = (
                            fractional_quantity
                        )
                    holdings[action.stable_instrument_id] = int(integral)
                elif action.action_type is CorporateActionType.CASH_DIVIDEND:
                    cash += Decimal(quantity) * cast(Decimal, action.cash_amount_per_share)
                elif action.action_type is CorporateActionType.CASH_IN_LIEU:
                    cash_fractional_quantity = fractional_split_quantities.get(
                        action.stable_instrument_id
                    )
                    if cash_fractional_quantity is None:
                        raise ValueError("cash-in-lieu requires one same-session fractional split")
                    else:
                        del fractional_split_quantities[action.stable_instrument_id]
                        cash += cash_fractional_quantity * cast(
                            Decimal, action.cash_amount_per_share
                        )
                elif action.action_type is CorporateActionType.DELISTING:
                    if quantity > 0:
                        raise ValueError(
                            "non-scheduled corporate-action closure invalidates the round trip"
                        )
                    cash += Decimal(quantity) * cast(Decimal, action.cash_amount_per_share)
                    holdings[action.stable_instrument_id] = 0
                # ticker changes preserve stable identity and have no cash/holding effect.
            if fractional_split_quantities:
                raise ValueError("fractional split requires sourced cash-in-lieu economics")
            for order in sorted(
                orders_by_session.get(session, []),
                key=lambda value: (
                    0 if value.event is ScheduledFillEvent.ENTRY else 1,
                    value.stable_instrument_id,
                    value.order_id,
                ),
            ):
                fills = sorted(fills_by_order[order.order_id], key=lambda v: v.fill_id)
                quantity = sum(v.quantity for v in fills)
                expected_fee = _ZERO
                if cost_model is CostModel.LEAN:
                    volume_share = min(
                        Decimal(order.quantity) / Decimal(order.reference_volume),
                        Decimal("0.025"),
                    )
                    per_share_slippage = _quantize(
                        order.slippage_reference_price
                        * Decimal("0.1")
                        * volume_share
                        * volume_share
                    )
                    expected_fill_price = _quantize(
                        order.base_execution_price
                        + (
                            per_share_slippage
                            if order.side is FillSide.BUY
                            else -per_share_slippage
                        )
                    )
                    if any(
                        _quantize(value.execution_price) != expected_fill_price for value in fills
                    ):
                        raise ValueError(
                            "LEAN fills do not match independently derived directional slippage"
                        )
                    expected_slippage = _quantize(per_share_slippage * Decimal(order.quantity))
                    fill_value = _quantize(expected_fill_price * Decimal(order.quantity))
                    expected_fee = _quantize(
                        min(
                            max(Decimal(order.quantity) * Decimal("0.005"), Decimal("1")),
                            fill_value * Decimal("0.01"),
                        )
                    )
                    if slip_by_order[order.order_id] != expected_slippage:
                        raise ValueError(
                            "LEAN slippage claim does not match independently derived order total"
                        )
                    if fee_by_order[order.order_id] != expected_fee:
                        raise ValueError(
                            "LEAN fee claim does not match independently derived IB order fee"
                        )
                notional = sum(
                    (Decimal(v.quantity) * v.execution_price for v in fills), start=_ZERO
                )
                cumulative_notional += notional
                prior = holdings.get(order.stable_instrument_id, 0)
                if order.event is ScheduledFillEvent.ENTRY:
                    if prior != 0:
                        raise ValueError("entry must move a stable position from zero to positive")
                    expected_quantity = int(
                        (
                            STARTING_EQUITY * ALLOCATION_PER_INSTRUMENT / order.base_execution_price
                        ).to_integral_value(rounding=ROUND_FLOOR)
                    )
                    if expected_quantity <= 0 or order.quantity != expected_quantity:
                        raise ValueError(
                            "entry quantity must use exact whole-share 0.19 allocation sizing"
                        )
                    sizing_notional = Decimal(order.quantity) * order.base_execution_price
                    if sizing_notional > STARTING_EQUITY * ALLOCATION_PER_INSTRUMENT:
                        raise ValueError("entry exceeds fixed 0.19 allocation")
                    cash -= notional
                    holdings[order.stable_instrument_id] = quantity
                    entry_order[order.stable_instrument_id] = order.order_id
                    entry_notional[order.stable_instrument_id] = sizing_notional
                else:
                    if prior <= 0 or quantity != prior:
                        raise ValueError("exit must return the full stable position to zero")
                    cash += notional
                    holdings[order.stable_instrument_id] = 0
                    round_trips.append(
                        CompletedRoundTrip(
                            order.stable_instrument_id,
                            entry_order.pop(order.stable_instrument_id),
                            order.order_id,
                        )
                    )
                    entry_notional.pop(order.stable_instrument_id)
                if cost_model is CostModel.CORE:
                    cash -= notional * CORE_COST_PER_FILLED_SIDE
                else:
                    cash -= expected_fee
                open_notionals = tuple(entry_notional.values())
                if (
                    len(open_notionals) > MAXIMUM_POSITIONS
                    or sum(open_notionals, start=_ZERO) > STARTING_EQUITY * MAXIMUM_GROSS_EXPOSURE
                ):
                    raise ValueError("portfolio exceeds five positions or 0.95 gross exposure")
                if cash < STARTING_EQUITY * FEE_SLIPPAGE_RESERVE:
                    raise ValueError("portfolio violated the 0.05 cash/fee/slippage reserve")
            held = {k: v for k, v in holdings.items() if v > 0}
            valuations = valuation_by_session[session]
            if set(held) - set(valuations):
                raise ValueError("a held position lacks an unambiguous completed-session valuation")
            equity = cash + sum((Decimal(q) * valuations[k] for k, q in held.items()), start=_ZERO)
            if equity <= _ZERO:
                raise ValueError("portfolio equity must remain positive")
            snapshot = AccountingSnapshot(session, cash, tuple(sorted(held.items())), equity)
            snapshots.append(snapshot)
            equity_path.append(equity)
        if any(v > 0 for v in holdings.values()):
            raise ValueError("incomplete or unclosed positions invalidate performance")
        if cost_model is CostModel.LEAN:
            if evidence.reported_snapshots != tuple(snapshots):
                raise ValueError("LEAN cash/holdings/portfolio claims do not reconstruct")
            if evidence.reported_round_trips != tuple(round_trips):
                raise ValueError("LEAN round-trip claims do not reconstruct")
        peak = equity_path[0]
        drawdown = _ZERO
        for equity in equity_path:
            peak = max(peak, equity)
            drawdown = max(drawdown, _ONE - equity / peak)
        performance = _new_performance(
            ending=equity_path[-1],
            turnover=cumulative_notional / STARTING_EQUITY,
            round_trips=len(round_trips),
            drawdown=drawdown,
            cost_model=cost_model,
            primitive_digest=evidence.digest,
        )
    return _ReplayResult(performance, tuple(snapshots), tuple(round_trips))


def calculate_core_performance(
    evidence: PortfolioPrimitiveEvidence, universe: FrozenUniverse
) -> PerformanceEvidence:
    return _replay_portfolio(evidence, cost_model=CostModel.CORE, universe=universe).performance


def reconcile_lean_performance(
    evidence: PortfolioPrimitiveEvidence, universe: FrozenUniverse
) -> PerformanceEvidence:
    return _replay_portfolio(evidence, cost_model=CostModel.LEAN, universe=universe).performance


def reconcile_lean_fills(evidence: PortfolioPrimitiveEvidence, universe: FrozenUniverse) -> int:
    return _replay_portfolio(
        evidence, cost_model=CostModel.LEAN, universe=universe
    ).performance.completed_round_trips


def spy_relative_return(strategy_net_return: Decimal, spy_net_return: Decimal) -> Decimal:
    with localcontext(real_data_decimal_context()):
        for value, name in (
            (strategy_net_return, "strategy_net_return"),
            (spy_net_return, "spy_net_return"),
        ):
            _decimal(value, field_name=name)
            if value <= -_ONE:
                raise ValueError(f"{name} must be greater than -1")
        return (_ONE + strategy_net_return) / (_ONE + spy_net_return) - _ONE


@dataclass(frozen=True, slots=True)
class FoldEvaluationBinding:
    bundle_identity: str
    bundle_manifest_digest: str
    dataset_identity: str
    frozen_universe_digest: str
    fold_index: int
    train_range: SessionRange
    purge_range: SessionRange
    validation_range: SessionRange
    configuration_id: str
    code_version: str
    cost_version: str
    split_version: str

    def __post_init__(self) -> None:
        for value, name in (
            (self.bundle_identity, "bundle_identity"),
            (self.bundle_manifest_digest, "bundle_manifest_digest"),
            (self.dataset_identity, "dataset_identity"),
            (self.frozen_universe_digest, "frozen_universe_digest"),
        ):
            _digest(value, field_name=name)
        for value, name in (
            (self.configuration_id, "configuration_id"),
            (self.code_version, "code_version"),
            (self.cost_version, "cost_version"),
            (self.split_version, "split_version"),
        ):
            _text(value, field_name=name)
        if (
            self.fold_index not in {0, 1}
            or (self.train_range, self.purge_range, self.validation_range)
            != fixed_real_data_folds()[self.fold_index]
        ):
            raise ValueError("fold binding must contain the exact fixed ranges")

    def payload(self) -> dict[str, object]:
        return {
            "bundle_identity": self.bundle_identity,
            "bundle_manifest_digest": self.bundle_manifest_digest,
            "code_version": self.code_version,
            "configuration_id": self.configuration_id,
            "cost_version": self.cost_version,
            "dataset_identity": self.dataset_identity,
            "fold_index": self.fold_index,
            "frozen_universe_digest": self.frozen_universe_digest,
            "purge_range": self.purge_range.payload(),
            "split_version": self.split_version,
            "train_range": self.train_range.payload(),
            "validation_range": self.validation_range.payload(),
        }


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class FoldPerformance:
    binding: FoldEvaluationBinding
    frozen_universe: FrozenUniverse
    strategy_primitives: PortfolioPrimitiveEvidence
    spy_primitives: PortfolioPrimitiveEvidence
    strategy: PerformanceEvidence
    spy: PerformanceEvidence
    spy_relative_return: Decimal
    evidence_digest: str


def evaluate_fold(
    binding: FoldEvaluationBinding,
    strategy: PortfolioPrimitiveEvidence,
    spy: PortfolioPrimitiveEvidence,
    universe: FrozenUniverse,
) -> FoldPerformance:
    if (
        type(binding) is not FoldEvaluationBinding
        or type(universe) is not FrozenUniverse
        or any(type(value) is not PortfolioPrimitiveEvidence for value in (strategy, spy))
    ):
        raise TypeError("fold evaluation requires exact binding, universe, and primitive evidence")
    if (
        strategy.evaluation_range != binding.validation_range
        or spy.evaluation_range != binding.validation_range
    ):
        raise ValueError("fold primitive evidence must cover the exact validation range")
    if binding.frozen_universe_digest != universe.digest:
        raise ValueError("fold binding substituted its frozen universe")
    if (
        strategy.portfolio_role is not PortfolioRole.STRATEGY
        or spy.portfolio_role is not PortfolioRole.BENCHMARK
    ):
        raise ValueError("fold strategy and SPY roles are not exact")
    strategy_result = calculate_core_performance(strategy, universe)
    spy_result = calculate_core_performance(spy, universe)
    relative = spy_relative_return(strategy_result.net_return, spy_result.net_return)
    payload = {
        "binding": binding.payload(),
        "spy_primitive_digest": spy.digest,
        "spy_result_digest": spy_result.digest,
        "strategy_primitive_digest": strategy.digest,
        "strategy_result_digest": strategy_result.digest,
    }
    value = object.__new__(FoldPerformance)
    for name, item in (
        ("binding", binding),
        ("frozen_universe", universe),
        ("strategy_primitives", strategy),
        ("spy_primitives", spy),
        ("strategy", strategy_result),
        ("spy", spy_result),
        ("spy_relative_return", relative),
        ("evidence_digest", _payload_digest(payload)),
    ):
        object.__setattr__(value, name, item)
    return value


@dataclass(frozen=True, slots=True, weakref_slot=True)
class ConfigurationPerformance:
    configuration_id: str
    folds: tuple[FoldPerformance, ...]

    def __post_init__(self) -> None:
        _text(self.configuration_id, field_name="configuration_id")
        if (
            type(self.folds) is not tuple
            or len(self.folds) != 2
            or any(type(v) is not FoldPerformance for v in self.folds)
        ):
            raise ValueError("configuration evidence requires both derived fixed folds")
        if tuple(v.binding.fold_index for v in self.folds) != (0, 1):
            raise ValueError("configuration folds must be ordered zero then one")
        if any(v.binding.configuration_id != self.configuration_id for v in self.folds):
            raise ValueError("fold configuration identity drifted")
        if any(v.frozen_universe is not self.folds[0].frozen_universe for v in self.folds):
            raise ValueError("configuration folds must share one exact frozen universe object")
        common = {
            (
                v.binding.bundle_identity,
                v.binding.bundle_manifest_digest,
                v.binding.dataset_identity,
                v.binding.frozen_universe_digest,
                v.binding.code_version,
                v.binding.cost_version,
                v.binding.split_version,
            )
            for v in self.folds
        }
        if len(common) != 1:
            raise ValueError("configuration folds substituted bundle or version bindings")

    @property
    def worst_fold_relative_return(self) -> Decimal:
        with localcontext(real_data_decimal_context()):
            return min(v.spy_relative_return for v in self.folds)

    @property
    def aggregate_turnover(self) -> Decimal:
        with localcontext(real_data_decimal_context()):
            return sum((v.strategy.turnover for v in self.folds), start=_ZERO)

    @property
    def accepted_pre_holdout(self) -> bool:
        with localcontext(real_data_decimal_context()):
            return (
                all(v.strategy.net_return > 0 and v.spy_relative_return > 0 for v in self.folds)
                and sum(v.strategy.completed_round_trips for v in self.folds)
                >= PRE_HOLDOUT_MINIMUM_ROUND_TRIPS
                and max(v.strategy.maximum_drawdown for v in self.folds) <= MAXIMUM_DRAWDOWN
            )

    @property
    def evidence_digest(self) -> str:
        return _payload_digest(
            {
                "configuration_id": self.configuration_id,
                "fold_evidence_digests": [v.evidence_digest for v in self.folds],
            }
        )


def select_configuration(
    configurations: tuple[ConfigurationPerformance, ...],
) -> ConfigurationPerformance:
    if (
        type(configurations) is not tuple
        or len(configurations) != 6
        or any(type(v) is not ConfigurationPerformance for v in configurations)
    ):
        raise ValueError("screening requires exactly six derived configuration results")
    if len({v.configuration_id for v in configurations}) != 6:
        raise ValueError("the six configuration identities must be unique")
    common = {
        (
            v.folds[0].binding.bundle_identity,
            v.folds[0].binding.bundle_manifest_digest,
            v.folds[0].binding.dataset_identity,
            v.folds[0].binding.frozen_universe_digest,
            v.folds[0].binding.code_version,
            v.folds[0].binding.cost_version,
            v.folds[0].binding.split_version,
        )
        for v in configurations
    }
    if len(common) != 1:
        raise ValueError("six-case screening evidence substituted a bundle or version")
    ranking: list[tuple[Decimal, Decimal, str, ConfigurationPerformance]] = []
    with localcontext(real_data_decimal_context()):
        for value in configurations:
            ranking.append(
                (
                    -value.worst_fold_relative_return,
                    +value.aggregate_turnover,
                    value.configuration_id,
                    value,
                )
            )
        return sorted(ranking, key=lambda item: item[:3])[0][3]


def selection_artifact_labels() -> tuple[str, ...]:
    return (
        "selection:membership-eligibility:session-000",
        "selection:benchmark:spy:session-000",
        *(f"selection:liquidity:session-{i:03d}" for i in range(20)),
    )


def selected_artifact_labels(universe: FrozenUniverse) -> tuple[str, ...]:
    identities = (*universe.selected_instrument_ids, universe.benchmark_instrument_id)
    return (
        "selected:calendar:500-sessions",
        *(
            f"selected:{kind}:{stable_id}"
            for stable_id in identities
            for kind in ("minutes", "actions", "ticker-events")
        ),
    )


def holdout_artifact_labels(universe: FrozenUniverse) -> tuple[str, ...]:
    """Return exact configuration-independent raw identities for sessions 405-499."""
    identities = (*universe.selected_instrument_ids, universe.benchmark_instrument_id)
    return tuple(
        f"holdout:{kind}:{stable_id}"
        for stable_id in identities
        for kind in ("minutes", "actions", "ticker-events")
    )


@dataclass(frozen=True, slots=True)
class PrivateArtifactManifest:
    phase: BulkArtifactPhase
    semantic_label: str
    canonical_private_path: str
    request_identity: str
    content_sha256: str
    byte_length: int
    sequence: int

    def __post_init__(self) -> None:
        if type(self.phase) is not BulkArtifactPhase:
            raise TypeError("artifact phase must be exact BulkArtifactPhase")
        _semantic_label(self.semantic_label)
        path_parts = (
            self.canonical_private_path.split("/")
            if type(self.canonical_private_path) is str
            else []
        )
        if (
            type(self.canonical_private_path) is not str
            or _PRIVATE_PATH.fullmatch(self.canonical_private_path) is None
            or len(path_parts) < 3
            or path_parts[:2] != ["private", "m7"]
            or any(part in {"", ".", ".."} for part in path_parts)
            or "\\" in self.canonical_private_path
            or "\x00" in self.canonical_private_path
            or PurePosixPath(self.canonical_private_path).as_posix() != self.canonical_private_path
        ):
            raise ValueError("artifact path must be a canonical private M7 path")
        _digest(self.request_identity, field_name="request_identity")
        _digest(self.content_sha256, field_name="content_sha256")
        if (
            type(self.byte_length) is not int
            or self.byte_length <= 0
            or type(self.sequence) is not int
            or self.sequence < 0
        ):
            raise ValueError("artifact size/sequence is invalid")

    def payload(self) -> dict[str, object]:
        return {
            "byte_length": self.byte_length,
            "canonical_private_path": self.canonical_private_path,
            "content_sha256": self.content_sha256,
            "phase": self.phase.value,
            "request_identity": self.request_identity,
            "semantic_label": self.semantic_label,
            "sequence": self.sequence,
        }


@dataclass(frozen=True, slots=True)
class AcquisitionBudget:
    maximum_requests: int = MAXIMUM_REQUESTS
    maximum_raw_bytes: int = MAXIMUM_RAW_BYTES
    maximum_duration_seconds: int = MAXIMUM_DURATION_SECONDS
    private_disk_reserve_bytes: int = PRIVATE_DISK_RESERVE_BYTES

    def __post_init__(self) -> None:
        for value, name in (
            (self.maximum_requests, "maximum_requests"),
            (self.maximum_raw_bytes, "maximum_raw_bytes"),
            (self.maximum_duration_seconds, "maximum_duration_seconds"),
            (self.private_disk_reserve_bytes, "private_disk_reserve_bytes"),
        ):
            if type(value) is not int:
                raise TypeError(f"{name} must be an integer")
            if value <= 0:
                raise ValueError(f"{name} must be positive")
        if self.maximum_requests > MAXIMUM_REQUESTS:
            raise ValueError("maximum_requests cannot relax the 500-request cap")
        if self.maximum_raw_bytes > MAXIMUM_RAW_BYTES:
            raise ValueError("maximum_raw_bytes cannot relax the 5 GiB cap")
        if self.maximum_duration_seconds > MAXIMUM_DURATION_SECONDS:
            raise ValueError("maximum_duration_seconds cannot relax the three-hour cap")
        if self.private_disk_reserve_bytes < PRIVATE_DISK_RESERVE_BYTES:
            raise ValueError("private disk reserve cannot weaken the fixed 2 GiB reserve")

    def payload(self) -> dict[str, int]:
        return {
            "maximum_duration_seconds": self.maximum_duration_seconds,
            "maximum_raw_bytes": self.maximum_raw_bytes,
            "maximum_requests": self.maximum_requests,
            "private_disk_reserve_bytes": self.private_disk_reserve_bytes,
        }

    def required_free_bytes(self, estimated_raw_bytes: int) -> int:
        if type(estimated_raw_bytes) is not int:
            raise TypeError("estimated_raw_bytes must be an integer")
        if estimated_raw_bytes < 0:
            raise ValueError("estimated_raw_bytes must not be negative")
        return 2 * estimated_raw_bytes + self.private_disk_reserve_bytes

    def estimated_duration_seconds(
        self,
        estimated_requests: int,
        minimum_request_interval_seconds: float = MINIMUM_REQUEST_INTERVAL_SECONDS,
        *,
        estimated_raw_bytes: int,
        existing_requests: int = 0,
        existing_raw_bytes: int = 0,
    ) -> int:
        for value, name in (
            (estimated_requests, "estimated_requests"),
            (estimated_raw_bytes, "estimated_raw_bytes"),
            (existing_requests, "existing_requests"),
            (existing_raw_bytes, "existing_raw_bytes"),
        ):
            if type(value) is not int:
                raise TypeError(f"{name} must be an integer")
            if value < 0:
                raise ValueError(f"{name} must not be negative")
        if isinstance(minimum_request_interval_seconds, bool) or not isinstance(
            minimum_request_interval_seconds, (int, float)
        ):
            raise TypeError("minimum_request_interval_seconds must be numeric")
        try:
            interval = float(minimum_request_interval_seconds)
        except OverflowError as error:
            raise ValueError("minimum request interval must be finite") from error
        if not math.isfinite(interval) or interval < MINIMUM_REQUEST_INTERVAL_SECONDS:
            raise ValueError("minimum request interval must be finite and at least 12.5")
        return _acquisition_duration_breakdown(
            estimated_requests=estimated_requests,
            minimum_request_interval_seconds=interval,
            estimated_raw_bytes=estimated_raw_bytes,
            existing_requests=existing_requests,
            existing_raw_bytes=existing_raw_bytes,
        ).total_seconds


@dataclass(frozen=True, slots=True)
class _AcquisitionDurationBreakdown:
    paced_seconds: int
    linear_local_seconds: int
    target_metadata_checks: int
    metadata_local_seconds: int
    target_verification_seconds: int

    @property
    def total_seconds(self) -> int:
        return (
            self.paced_seconds
            + max(self.linear_local_seconds, self.metadata_local_seconds)
            + self.target_verification_seconds
        )


def _ceil_nonnegative_ratio(numerator: int, denominator: int) -> int:
    """Return an exact integer ceiling for one non-negative ratio."""
    return (numerator + denominator - 1) // denominator


def _growth_aware_metadata_checks(estimated_requests: int, existing_requests: int) -> int:
    """Bound guarded metadata work at each request's post-addition target population."""
    base_targets = LOCAL_OPERATIONAL_FIXED_TARGET_FILES + (
        existing_requests * LOCAL_OPERATIONAL_TARGET_FILES_PER_REQUEST
    )
    growing_targets = (
        LOCAL_OPERATIONAL_TARGET_FILES_PER_REQUEST
        * estimated_requests
        * (estimated_requests + 1)
        // 2
    )
    return LOCAL_OPERATIONAL_GUARDED_WRITES_PER_REQUEST * (
        estimated_requests * base_targets + growing_targets
    )


def _acquisition_duration_breakdown(
    *,
    estimated_requests: int,
    minimum_request_interval_seconds: float,
    estimated_raw_bytes: int,
    existing_requests: int,
    existing_raw_bytes: int,
) -> _AcquisitionDurationBreakdown:
    """Expose the validated estimator's integer components for narrow audit tests."""
    paced_seconds = math.ceil(estimated_requests * minimum_request_interval_seconds)
    linear_local_seconds = _ceil_nonnegative_ratio(
        estimated_requests * LOCAL_OPERATIONAL_BENCHMARK_SECONDS,
        LOCAL_OPERATIONAL_BENCHMARK_REQUESTS,
    )
    target_metadata_checks = _growth_aware_metadata_checks(estimated_requests, existing_requests)
    metadata_local_seconds = _ceil_nonnegative_ratio(
        target_metadata_checks * LOCAL_OPERATIONAL_BENCHMARK_SECONDS,
        LOCAL_OPERATIONAL_BENCHMARK_GUARDED_WRITE_CEILING
        * LOCAL_OPERATIONAL_BENCHMARK_TARGET_FILES,
    )
    target_verification_seconds = _ceil_nonnegative_ratio(
        LOCAL_OPERATIONAL_TARGET_RECONSTRUCTION_PASSES
        * (existing_raw_bytes + estimated_raw_bytes + LOCAL_OPERATIONAL_NON_RAW_TARGET_BYTES),
        LOCAL_OPERATIONAL_TARGET_READ_BYTES_PER_SECOND,
    )
    return _AcquisitionDurationBreakdown(
        paced_seconds,
        linear_local_seconds,
        target_metadata_checks,
        metadata_local_seconds,
        target_verification_seconds,
    )


@dataclass(frozen=True, slots=True)
class SelectionAcquisitionPlan:
    generation_id: str
    probe_summary_digest: str
    budget: AcquisitionBudget

    def __post_init__(self) -> None:
        _text(self.generation_id, field_name="generation_id")
        _digest(self.probe_summary_digest, field_name="probe_summary_digest")
        if type(self.budget) is not AcquisitionBudget:
            raise TypeError("budget must be exact AcquisitionBudget")

    @property
    def digest(self) -> str:
        return _payload_digest(
            {
                "budget": self.budget.payload(),
                "expected_labels": list(selection_artifact_labels()),
                "generation_id": self.generation_id,
                "probe_summary_digest": self.probe_summary_digest,
            }
        )

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(
            {
                "budget": self.budget.payload(),
                "generation_id": self.generation_id,
                "probe_summary_digest": self.probe_summary_digest,
            }
        )


@dataclass(frozen=True, slots=True)
class BulkCheckpoint:
    generation_id: str
    phase: BulkArtifactPhase
    plan_digest: str
    completed_artifacts: tuple[PrivateArtifactManifest, ...]
    cumulative_requests: int
    cumulative_raw_bytes: int
    cumulative_duration_seconds: int
    terminal: bool

    def __post_init__(self) -> None:
        _text(self.generation_id, field_name="generation_id")
        _digest(self.plan_digest, field_name="plan_digest")
        if (
            type(self.phase) is not BulkArtifactPhase
            or type(self.completed_artifacts) is not tuple
            or any(type(v) is not PrivateArtifactManifest for v in self.completed_artifacts)
        ):
            raise TypeError("checkpoint phase/artifacts are invalid")
        if tuple(v.sequence for v in self.completed_artifacts) != tuple(
            range(len(self.completed_artifacts))
        ) or any(v.phase is not self.phase for v in self.completed_artifacts):
            raise ValueError("checkpoint must be one exact typed contiguous prefix")
        if len({v.semantic_label for v in self.completed_artifacts}) != len(
            self.completed_artifacts
        ) or len({v.canonical_private_path for v in self.completed_artifacts}) != len(
            self.completed_artifacts
        ):
            raise ValueError("checkpoint labels and paths must be unique")
        if len({v.request_identity for v in self.completed_artifacts}) != len(
            self.completed_artifacts
        ):
            raise ValueError("checkpoint request identities must be unique")
        for value, limit, name in (
            (self.cumulative_requests, MAXIMUM_REQUESTS, "requests"),
            (self.cumulative_raw_bytes, MAXIMUM_RAW_BYTES, "bytes"),
            (self.cumulative_duration_seconds, MAXIMUM_DURATION_SECONDS, "duration"),
        ):
            if type(value) is not int or not 0 <= value <= limit:
                raise ValueError(f"checkpoint {name} is outside its cap")
        if type(self.terminal) is not bool:
            raise TypeError("terminal must be exact bool")
        if self.completed_artifacts and self.cumulative_requests == 0:
            raise ValueError("checkpoint artifacts require provider request evidence")
        if self.cumulative_raw_bytes != sum(
            value.byte_length for value in self.completed_artifacts
        ):
            raise ValueError("checkpoint byte accounting must equal its artifact manifest")

    @property
    def digest(self) -> str:
        return _payload_digest(
            {
                "artifacts": [v.payload() for v in self.completed_artifacts],
                "cumulative_duration_seconds": self.cumulative_duration_seconds,
                "cumulative_raw_bytes": self.cumulative_raw_bytes,
                "cumulative_requests": self.cumulative_requests,
                "generation_id": self.generation_id,
                "phase": self.phase.value,
                "plan_digest": self.plan_digest,
                "terminal": self.terminal,
            }
        )


@dataclass(frozen=True, slots=True)
class SelectionAcquisitionReceipt:
    plan_digest: str
    checkpoint: BulkCheckpoint
    membership_audit: MembershipEligibilityAudit
    benchmark_selection: BenchmarkSelection
    observations: tuple[LiquidityObservation, ...]

    def __post_init__(self) -> None:
        _digest(self.plan_digest, field_name="selection plan_digest")
        if (
            type(self.checkpoint) is not BulkCheckpoint
            or self.checkpoint.phase is not BulkArtifactPhase.SELECTION
            or self.checkpoint.plan_digest != self.plan_digest
            or not self.checkpoint.terminal
        ):
            raise ValueError("selection receipt does not bind one terminal selection checkpoint")
        if (
            tuple(v.semantic_label for v in self.checkpoint.completed_artifacts)
            != selection_artifact_labels()
        ):
            raise ValueError("selection receipt has an incomplete or noncanonical topology")
        if type(self.observations) is not tuple or any(
            type(v) is not LiquidityObservation for v in self.observations
        ):
            raise TypeError("selection observations must be exact typed evidence")
        if (
            type(self.membership_audit) is not MembershipEligibilityAudit
            or type(self.benchmark_selection) is not BenchmarkSelection
            or self.membership_audit.session0_date != self.benchmark_selection.session0_date
            or self.benchmark_selection.stable_instrument_id
            in self.membership_audit.eligible_instrument_ids
        ):
            raise ValueError("selection receipt identity authority is invalid")
        observation_ids = {
            value.stable_instrument_id for value in self.observations if not value.benchmark_only
        }
        if not observation_ids.issubset(set(self.membership_audit.eligible_instrument_ids)):
            raise ValueError("selection observations escaped identity-eligible membership")
        frozen = freeze_session_19_top_50(self.observations)
        if frozen.benchmark_instrument_id != self.benchmark_selection.stable_instrument_id:
            raise ValueError("selection benchmark does not bind the frozen universe")

    @property
    def digest(self) -> str:
        return _payload_digest(
            {
                "checkpoint_digest": self.checkpoint.digest,
                "membership_audit_digest": self.membership_audit.digest,
                "benchmark_selection_digest": self.benchmark_selection.digest,
                "observation_digest": _payload_digest([v.payload() for v in self.observations]),
                "plan_digest": self.plan_digest,
            }
        )

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(
            {
                "checkpoint": _checkpoint_payload(self.checkpoint),
                "membership_audit": self.membership_audit.payload(),
                "benchmark_selection": self.benchmark_selection.payload(),
                "observations": [value.payload() for value in self.observations],
                "plan_digest": self.plan_digest,
                "schema": PRIVATE_SELECTION_SCHEMA,
            }
        )


@dataclass(frozen=True, slots=True)
class BulkAcquisitionPlan:
    generation_id: str
    probe_summary_digest: str
    acquisition_scope_identity: str
    selection_receipt_digest: str
    frozen_universe: FrozenUniverse
    budget: AcquisitionBudget

    def __post_init__(self) -> None:
        _text(self.generation_id, field_name="generation_id")
        _digest(self.probe_summary_digest, field_name="probe_summary_digest")
        _digest(self.acquisition_scope_identity, field_name="acquisition_scope_identity")
        _digest(self.selection_receipt_digest, field_name="selection_receipt_digest")
        if (
            type(self.frozen_universe) is not FrozenUniverse
            or type(self.budget) is not AcquisitionBudget
        ):
            raise TypeError("bulk plan requires exact frozen universe and budget")

    @property
    def digest(self) -> str:
        return _payload_digest(
            {
                "budget": self.budget.payload(),
                "acquisition_scope_identity": self.acquisition_scope_identity,
                "expected_labels": list(selected_artifact_labels(self.frozen_universe)),
                "frozen_universe_digest": self.frozen_universe.digest,
                "generation_id": self.generation_id,
                "probe_summary_digest": self.probe_summary_digest,
                "selection_receipt_digest": self.selection_receipt_digest,
            }
        )

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(
            {
                "budget": self.budget.payload(),
                "acquisition_scope_identity": self.acquisition_scope_identity,
                "frozen_universe": self.frozen_universe.payload(),
                "generation_id": self.generation_id,
                "probe_summary_digest": self.probe_summary_digest,
                "selection_receipt_digest": self.selection_receipt_digest,
            }
        )


@dataclass(frozen=True, slots=True)
class PrivateBundleManifest:
    generation_id: str
    probe_summary_digest: str
    bundle_identity: str
    dataset_identity: str
    frozen_universe_digest: str
    selection_receipt_digest: str
    selection_checkpoint_digest: str
    selected_checkpoint_digest: str
    artifact_manifest_digest: str
    artifact_count: int
    complete_session_count: int = 500

    def __post_init__(self) -> None:
        _text(self.generation_id, field_name="generation_id")
        for value, name in (
            (self.probe_summary_digest, "probe_summary_digest"),
            (self.bundle_identity, "bundle_identity"),
            (self.dataset_identity, "dataset_identity"),
            (self.frozen_universe_digest, "frozen_universe_digest"),
            (self.selection_receipt_digest, "selection_receipt_digest"),
            (self.selection_checkpoint_digest, "selection_checkpoint_digest"),
            (self.selected_checkpoint_digest, "selected_checkpoint_digest"),
            (self.artifact_manifest_digest, "artifact_manifest_digest"),
        ):
            _digest(value, field_name=name)
        if (
            self.artifact_count != len(selection_artifact_labels()) + 154
            or self.complete_session_count != 500
        ):
            raise ValueError("private bundle must contain the complete deterministic topology")

    @property
    def digest(self) -> str:
        return _payload_digest({name: getattr(self, name) for name in self.__dataclass_fields__})


@dataclass(frozen=True, slots=True)
class BulkAcquisitionReceipt:
    manifest: PrivateBundleManifest
    selection_checkpoint: BulkCheckpoint
    selected_checkpoint: BulkCheckpoint

    def __post_init__(self) -> None:
        if (
            any(
                type(v) is not BulkCheckpoint
                for v in (self.selection_checkpoint, self.selected_checkpoint)
            )
            or type(self.manifest) is not PrivateBundleManifest
        ):
            raise TypeError("bulk receipt requires exact manifest/checkpoints")
        if (
            not self.selected_checkpoint.terminal
            or self.selected_checkpoint.phase is not BulkArtifactPhase.SELECTED
        ):
            raise ValueError("selected checkpoint is incomplete")
        if (
            self.manifest.generation_id
            not in {self.selection_checkpoint.generation_id, self.selected_checkpoint.generation_id}
            or self.selection_checkpoint.generation_id != self.selected_checkpoint.generation_id
        ):
            raise ValueError("bulk receipt generation drifted")
        if (
            self.manifest.selection_checkpoint_digest != self.selection_checkpoint.digest
            or self.manifest.selected_checkpoint_digest != self.selected_checkpoint.digest
        ):
            raise ValueError("bundle manifest does not bind both checkpoints")
        all_artifacts = (
            *self.selection_checkpoint.completed_artifacts,
            *self.selected_checkpoint.completed_artifacts,
        )
        if any(
            len({getattr(value, field_name) for value in all_artifacts}) != len(all_artifacts)
            for field_name in (
                "semantic_label",
                "canonical_private_path",
                "request_identity",
            )
        ):
            raise ValueError("complete bundle artifact topology contains a cross-phase alias")
        if self.manifest.artifact_count != len(
            all_artifacts
        ) or self.manifest.artifact_manifest_digest != _payload_digest(
            [v.payload() for v in all_artifacts]
        ):
            raise ValueError("bundle manifest does not bind the exact complete artifact topology")


@dataclass(frozen=True, slots=True, weakref_slot=True)
class PreHoldoutCommitment:
    bundle_identity: str
    bundle_manifest_digest: str
    dataset_identity: str
    frozen_universe_digest: str
    selected_configuration_id: str
    code_version: str
    cost_version: str
    split_version: str
    fixed_ranges_digest: str
    primitive_evidence_digest: str
    derived_results_digest: str
    fold_evidence_digest: str
    holdout_identity: str

    def __post_init__(self) -> None:
        for value, name in (
            (self.bundle_identity, "bundle_identity"),
            (self.bundle_manifest_digest, "bundle_manifest_digest"),
            (self.dataset_identity, "dataset_identity"),
            (self.frozen_universe_digest, "frozen_universe_digest"),
            (self.fixed_ranges_digest, "fixed_ranges_digest"),
            (self.primitive_evidence_digest, "primitive_evidence_digest"),
            (self.derived_results_digest, "derived_results_digest"),
            (self.fold_evidence_digest, "fold_evidence_digest"),
            (self.holdout_identity, "holdout_identity"),
        ):
            _digest(value, field_name=name)
        for value, name in (
            (self.selected_configuration_id, "selected_configuration_id"),
            (self.code_version, "code_version"),
            (self.cost_version, "cost_version"),
            (self.split_version, "split_version"),
        ):
            _text(value, field_name=name)

    @property
    def digest(self) -> str:
        return _payload_digest({name: getattr(self, name) for name in self.__dataclass_fields__})

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes({name: getattr(self, name) for name in self.__dataclass_fields__})


@dataclass(frozen=True, slots=True, weakref_slot=True)
class HoldoutReleaseReceipt:
    commitment_digest: str
    bundle_identity: str
    bundle_manifest_digest: str
    dataset_identity: str
    frozen_universe_digest: str
    holdout_identity: str
    holdout_purge_range: SessionRange
    raw_holdout_digest: str
    session_range: SessionRange
    release_ordinal: int
    release_identity: str

    def __post_init__(self) -> None:
        for value, name in (
            (self.commitment_digest, "commitment_digest"),
            (self.bundle_identity, "bundle_identity"),
            (self.bundle_manifest_digest, "bundle_manifest_digest"),
            (self.dataset_identity, "dataset_identity"),
            (self.frozen_universe_digest, "frozen_universe_digest"),
            (self.holdout_identity, "holdout_identity"),
            (self.raw_holdout_digest, "raw_holdout_digest"),
            (self.release_identity, "release_identity"),
        ):
            _digest(value, field_name=name)
        if (
            self.holdout_purge_range != SessionRange(400, 404)
            or self.session_range != SessionRange(405, 499)
            or type(self.release_ordinal) is not int
            or self.release_ordinal != 1
        ):
            raise ValueError("raw holdout release must be the one sessions-405-499 claim")

    @property
    def digest(self) -> str:
        return _payload_digest(
            {
                name: value.payload() if type(value) is SessionRange else value
                for name, value in (
                    (name, getattr(self, name)) for name in self.__dataclass_fields__
                )
            }
        )

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(
            {
                name: value.payload() if type(value) is SessionRange else value
                for name, value in (
                    (name, getattr(self, name)) for name in self.__dataclass_fields__
                )
            }
        )


@dataclass(frozen=True, slots=True)
class RawArtifactIdentity:
    """Content identity for one sealed raw holdout artifact, without a readable path."""

    semantic_label: str
    content_sha256: str
    byte_length: int

    def __post_init__(self) -> None:
        _semantic_label(self.semantic_label)
        _digest(self.content_sha256, field_name="raw artifact content_sha256")
        if type(self.byte_length) is not int or self.byte_length <= 0:
            raise ValueError("raw artifact byte_length must be positive")

    def payload(self) -> dict[str, object]:
        return {
            "byte_length": self.byte_length,
            "content_sha256": self.content_sha256,
            "semantic_label": self.semantic_label,
        }


@dataclass(frozen=True, slots=True)
class PrivateCorporateActionSource:
    """One action independently decoded from an exact private raw artifact."""

    source_artifact: RawArtifactIdentity
    action_id: str
    stable_instrument_id: str
    session_index: int
    action_type: CorporateActionType
    split_ratio: Decimal | None = None
    cash_amount_per_share: Decimal | None = None
    new_ticker: str | None = None

    def __post_init__(self) -> None:
        if type(self.source_artifact) is not RawArtifactIdentity:
            raise TypeError("private action source requires one exact raw artifact identity")
        _text(self.action_id, field_name="private action source action_id")
        validate_neutral_stable_instrument_id(
            self.stable_instrument_id,
            field_name="private action source stable_instrument_id",
        )
        expected_suffix = f":actions:{self.stable_instrument_id}"
        if not self.source_artifact.semantic_label.endswith(expected_suffix):
            raise ValueError("private action source artifact does not bind its stable identity")
        # Reuse the authoritative action-field invariants while keeping the source record distinct.
        CorporateActionEvent(
            self.action_id,
            self.stable_instrument_id,
            self.session_index,
            self.action_type,
            self.split_ratio,
            self.cash_amount_per_share,
            self.new_ticker,
            True,
            self.source_artifact.content_sha256,
        )

    def payload(self) -> dict[str, object]:
        with localcontext(real_data_decimal_context()):
            return {
                "action_id": self.action_id,
                "action_type": self.action_type.value,
                "cash_amount_per_share": None
                if self.cash_amount_per_share is None
                else _canonical_decimal(+self.cash_amount_per_share),
                "new_ticker": self.new_ticker,
                "session_index": self.session_index,
                "source_artifact": self.source_artifact.payload(),
                "split_ratio": None
                if self.split_ratio is None
                else _canonical_decimal(+self.split_ratio),
                "stable_instrument_id": self.stable_instrument_id,
            }

    @property
    def digest(self) -> str:
        return _payload_digest(self.payload())

    def matches(self, event: CorporateActionEvent) -> bool:
        if type(event) is not CorporateActionEvent:
            return False
        with localcontext(real_data_decimal_context()):
            return (
                event.action_id == self.action_id
                and event.stable_instrument_id == self.stable_instrument_id
                and event.session_index == self.session_index
                and event.action_type is self.action_type
                and event.split_ratio == self.split_ratio
                and event.cash_amount_per_share == self.cash_amount_per_share
                and event.new_ticker == self.new_ticker
                and event.exact_economics_reconciled
                and event.economics_digest == self.source_artifact.content_sha256
            )


@dataclass(frozen=True, slots=True)
class RawHoldoutSeal:
    """Configuration-independent identity of unread sessions 405-499 source content."""

    dataset_identity: str
    frozen_universe_digest: str
    purge_range: SessionRange
    session_range: SessionRange
    artifacts: tuple[RawArtifactIdentity, ...]

    def __post_init__(self) -> None:
        _digest(self.dataset_identity, field_name="raw holdout dataset_identity")
        _digest(self.frozen_universe_digest, field_name="raw holdout frozen_universe_digest")
        if self.purge_range != SessionRange(400, 404):
            raise ValueError("raw holdout purge must be sessions 400-404")
        if self.session_range != SessionRange(405, 499):
            raise ValueError("raw holdout must be sessions 405-499")
        if type(self.artifacts) is not tuple or any(
            type(value) is not RawArtifactIdentity for value in self.artifacts
        ):
            raise TypeError("raw holdout artifacts must be exact identities")
        labels = tuple(value.semantic_label for value in self.artifacts)
        if len(labels) != 153 or len(set(labels)) != len(labels):
            raise ValueError("raw holdout seal must bind exactly 153 unique artifacts")

    def payload(self) -> dict[str, object]:
        return {
            "artifacts": [value.payload() for value in self.artifacts],
            "dataset_identity": self.dataset_identity,
            "frozen_universe_digest": self.frozen_universe_digest,
            "purge_range": self.purge_range.payload(),
            "session_range": self.session_range.payload(),
        }

    @property
    def raw_identity(self) -> str:
        return _payload_digest(self.payload())

    @property
    def artifact_digest(self) -> str:
        return _payload_digest([value.payload() for value in self.artifacts])


@dataclass(frozen=True, slots=True)
class FoldPrimitiveSource:
    """One configuration/fold's raw-derived primitive portfolio inputs."""

    configuration_id: str
    fold_index: int
    strategy: PortfolioPrimitiveEvidence
    benchmark: PortfolioPrimitiveEvidence

    def __post_init__(self) -> None:
        _text(self.configuration_id, field_name="configuration_id")
        if type(self.fold_index) is not int or self.fold_index not in {0, 1}:
            raise ValueError("fold_index must be zero or one")
        if any(
            type(value) is not PortfolioPrimitiveEvidence
            for value in (self.strategy, self.benchmark)
        ):
            raise TypeError("fold source requires exact primitive portfolios")
        validation = fixed_real_data_folds()[self.fold_index][2]
        if (
            self.strategy.evaluation_range != validation
            or self.benchmark.evaluation_range != validation
            or self.strategy.portfolio_role is not PortfolioRole.STRATEGY
            or self.benchmark.portfolio_role is not PortfolioRole.BENCHMARK
        ):
            raise ValueError("fold source roles/range are not canonical")

    def payload(self) -> dict[str, object]:
        return {
            "benchmark": self.benchmark.payload(),
            "configuration_id": self.configuration_id,
            "fold_index": self.fold_index,
            "strategy": self.strategy.payload(),
        }


@dataclass(frozen=True, slots=True)
class PrivateBundleSource:
    """Bounded source record installed after the complete two-phase topology."""

    receipt: BulkAcquisitionReceipt
    frozen_universe: FrozenUniverse
    code_version: str
    cost_version: str
    split_version: str
    fold_sources: tuple[FoldPrimitiveSource, ...]
    action_sources: tuple[PrivateCorporateActionSource, ...]
    raw_holdout: RawHoldoutSeal

    def __post_init__(self) -> None:
        if type(self.receipt) is not BulkAcquisitionReceipt:
            raise TypeError("bundle source requires an exact receipt")
        if type(self.frozen_universe) is not FrozenUniverse:
            raise TypeError("bundle source requires an exact frozen universe")
        for version, name in (
            (self.code_version, "code_version"),
            (self.cost_version, "cost_version"),
            (self.split_version, "split_version"),
        ):
            _text(version, field_name=name)
        if (
            type(self.fold_sources) is not tuple
            or len(self.fold_sources) != 12
            or any(type(value) is not FoldPrimitiveSource for value in self.fold_sources)
        ):
            raise ValueError("bundle source requires exactly six configurations by two folds")
        pairs = tuple((value.configuration_id, value.fold_index) for value in self.fold_sources)
        if len(set(pairs)) != 12:
            raise ValueError("bundle source contains duplicate configuration/fold primitives")
        if type(self.action_sources) is not tuple or any(
            type(value) is not PrivateCorporateActionSource for value in self.action_sources
        ):
            raise TypeError("bundle source action sources must be exact private records")
        action_keys = tuple(
            (value.action_id, value.stable_instrument_id, value.session_index)
            for value in self.action_sources
        )
        if len(set(action_keys)) != len(action_keys):
            raise ValueError("bundle source contains duplicate private action records")
        if type(self.raw_holdout) is not RawHoldoutSeal:
            raise TypeError("bundle source requires one exact raw holdout seal")
        manifest = self.receipt.manifest
        selected_artifacts = self.receipt.selected_checkpoint.completed_artifacts
        if not selected_artifacts or selected_artifacts[0].semantic_label != (
            "selected:calendar:500-sessions"
        ):
            raise ValueError("bundle source lacks the exact selected calendar artifact")
        expected_raw_artifacts = tuple(
            RawArtifactIdentity(
                value.semantic_label.replace("selected:", "holdout:", 1),
                value.content_sha256,
                value.byte_length,
            )
            for value in selected_artifacts[1:]
        )
        selected_action_artifacts = {
            value.semantic_label: RawArtifactIdentity(
                value.semantic_label,
                value.content_sha256,
                value.byte_length,
            )
            for value in selected_artifacts
            if value.semantic_label.startswith("selected:actions:")
        }
        allowed_identities = {
            *self.frozen_universe.selected_instrument_ids,
            self.frozen_universe.benchmark_instrument_id,
        }
        if (
            manifest.frozen_universe_digest != self.frozen_universe.digest
            or self.raw_holdout.dataset_identity != manifest.dataset_identity
            or self.raw_holdout.frozen_universe_digest != self.frozen_universe.digest
            or tuple(value.semantic_label for value in self.raw_holdout.artifacts)
            != holdout_artifact_labels(self.frozen_universe)
            or self.raw_holdout.artifacts != expected_raw_artifacts
        ):
            raise ValueError("bundle source substituted universe, dataset, or holdout topology")
        for source in self.action_sources:
            if (
                source.stable_instrument_id not in allowed_identities
                or source.session_index > 399
                or not source.source_artifact.semantic_label.startswith("selected:actions:")
                or selected_action_artifacts.get(source.source_artifact.semantic_label)
                != source.source_artifact
            ):
                raise ValueError(
                    "bundle private action source is outside pre-holdout scope or does not bind "
                    "an exact selected artifact"
                )
        for fold_source in self.fold_sources:
            if (
                fold_source.strategy.frozen_universe_digest != self.frozen_universe.digest
                or fold_source.benchmark.frozen_universe_digest != self.frozen_universe.digest
                or fold_source.strategy.benchmark_instrument_id
                != self.frozen_universe.benchmark_instrument_id
                or fold_source.benchmark.benchmark_instrument_id
                != self.frozen_universe.benchmark_instrument_id
            ):
                raise ValueError("fold source substituted the frozen universe or SPY identity")

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(
            {
                "code_version": self.code_version,
                "cost_version": self.cost_version,
                "fold_sources": [value.payload() for value in self.fold_sources],
                "action_sources": [value.payload() for value in self.action_sources],
                "frozen_universe": self.frozen_universe.payload(),
                "raw_holdout": self.raw_holdout.payload(),
                "receipt": _bulk_receipt_payload(self.receipt),
                "schema": PRIVATE_BUNDLE_SCHEMA,
                "split_version": self.split_version,
            }
        )

    @property
    def digest(self) -> str:
        return sha256(self.canonical_bytes()).hexdigest()


@dataclass(frozen=True, slots=True)
class PrivateHoldoutSource:
    """Released primitive source; absent from all pre-release application state."""

    receipt: HoldoutReleaseReceipt
    raw_holdout_identity: str
    raw_artifact_digest: str
    action_sources: tuple[PrivateCorporateActionSource, ...]
    strategy: PortfolioPrimitiveEvidence
    benchmark: PortfolioPrimitiveEvidence

    def __post_init__(self) -> None:
        if type(self.receipt) is not HoldoutReleaseReceipt:
            raise TypeError("holdout source requires an exact release receipt")
        _digest(self.raw_holdout_identity, field_name="raw_holdout_identity")
        _digest(self.raw_artifact_digest, field_name="raw_artifact_digest")
        if type(self.action_sources) is not tuple or any(
            type(value) is not PrivateCorporateActionSource for value in self.action_sources
        ):
            raise TypeError("holdout action sources must be exact private records")
        action_keys = tuple(
            (value.action_id, value.stable_instrument_id, value.session_index)
            for value in self.action_sources
        )
        if len(set(action_keys)) != len(action_keys) or any(
            not 405 <= value.session_index <= 499
            or not value.source_artifact.semantic_label.startswith("holdout:actions:")
            for value in self.action_sources
        ):
            raise ValueError("holdout private action records are duplicate or wrongly scoped")
        if any(
            type(value) is not PortfolioPrimitiveEvidence
            for value in (self.strategy, self.benchmark)
        ):
            raise TypeError("holdout source requires exact strategy and SPY primitives")
        if (
            self.receipt.holdout_identity != self.raw_holdout_identity
            or self.receipt.raw_holdout_digest != self.raw_artifact_digest
            or self.strategy.evaluation_range != SessionRange(405, 499)
            or self.benchmark.evaluation_range != SessionRange(405, 499)
            or self.strategy.portfolio_role is not PortfolioRole.STRATEGY
            or self.benchmark.portfolio_role is not PortfolioRole.BENCHMARK
        ):
            raise ValueError("holdout source substituted identity, digest, range, or roles")

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(
            {
                "benchmark": self.benchmark.payload(),
                "action_sources": [value.payload() for value in self.action_sources],
                "raw_artifact_digest": self.raw_artifact_digest,
                "raw_holdout_identity": self.raw_holdout_identity,
                "receipt": _holdout_receipt_payload(self.receipt),
                "schema": PRIVATE_HOLDOUT_SCHEMA,
                "strategy": self.strategy.payload(),
            }
        )

    @property
    def digest(self) -> str:
        return sha256(self.canonical_bytes()).hexdigest()


def _decode_decimal(value: object, *, field_name: str) -> Decimal:
    if type(value) is not str:
        raise ValueError(f"{field_name} must be canonical Decimal text")
    try:
        result = Decimal(value)
    except Exception as error:
        raise ValueError(f"{field_name} must be canonical Decimal text") from error
    if _canonical_decimal(result) != value:
        raise ValueError(f"{field_name} is not canonical Decimal text")
    return result


def _private_action_source_from_payload(value: object) -> PrivateCorporateActionSource:
    if type(value) is not dict or set(value) != {
        "action_id",
        "action_type",
        "cash_amount_per_share",
        "new_ticker",
        "session_index",
        "source_artifact",
        "split_ratio",
        "stable_instrument_id",
    }:
        raise ValueError("private corporate-action source schema is invalid")
    payload = cast(dict[str, Any], value)
    artifact = payload["source_artifact"]
    if type(artifact) is not dict or set(artifact) != {
        "byte_length",
        "content_sha256",
        "semantic_label",
    }:
        raise ValueError("private corporate-action artifact identity is invalid")
    with localcontext(real_data_decimal_context()):
        return PrivateCorporateActionSource(
            RawArtifactIdentity(
                artifact["semantic_label"],
                artifact["content_sha256"],
                artifact["byte_length"],
            ),
            payload["action_id"],
            payload["stable_instrument_id"],
            payload["session_index"],
            CorporateActionType(payload["action_type"]),
            None
            if payload["split_ratio"] is None
            else _decode_decimal(payload["split_ratio"], field_name="private split_ratio"),
            None
            if payload["cash_amount_per_share"] is None
            else _decode_decimal(
                payload["cash_amount_per_share"],
                field_name="private cash_amount_per_share",
            ),
            payload["new_ticker"],
        )


def _primitive_from_payload(payload: object) -> PortfolioPrimitiveEvidence:
    if type(payload) is not dict or set(payload) != {
        "benchmark_instrument_id",
        "close_valuations",
        "corporate_actions",
        "evaluation_range",
        "fee_events",
        "fills",
        "frozen_universe_digest",
        "orders",
        "portfolio_role",
        "reported_round_trips",
        "reported_snapshots",
        "slippage_events",
    }:
        raise ValueError("primitive portfolio schema is incomplete")
    p = cast(dict[str, Any], payload)
    r = p["evaluation_range"]
    if type(r) is not list or len(r) != 2 or any(type(value) is not int for value in r):
        raise ValueError("evaluation range is invalid")

    def exact_items(name: str, keys: frozenset[str]) -> list[dict[str, Any]]:
        values = p[name]
        if type(values) is not list or any(
            type(value) is not dict or set(value) != keys for value in values
        ):
            raise ValueError(f"{name} primitive schema is invalid")
        return cast(list[dict[str, Any]], values)

    order_values = exact_items(
        "orders",
        frozenset(
            {
                "base_execution_price",
                "decision_id",
                "event",
                "order_id",
                "quantity",
                "reference_volume",
                "session_index",
                "side",
                "slippage_reference_price",
                "stable_instrument_id",
            }
        ),
    )
    fill_values = exact_items(
        "fills",
        frozenset(
            {
                "event",
                "execution_price",
                "fill_id",
                "order_id",
                "quantity",
                "session_index",
                "side",
                "stable_instrument_id",
            }
        ),
    )
    action_values = exact_items(
        "corporate_actions",
        frozenset(
            {
                "action_id",
                "action_type",
                "cash_amount_per_share",
                "economics_digest",
                "exact_economics_reconciled",
                "new_ticker",
                "session_index",
                "split_ratio",
                "stable_instrument_id",
            }
        ),
    )
    valuation_values = exact_items(
        "close_valuations", frozenset({"raw_close", "session_index", "stable_instrument_id"})
    )
    fee_values = exact_items("fee_events", frozenset({"amount", "order_id"}))
    slippage_values = exact_items("slippage_events", frozenset({"amount", "order_id"}))
    snapshot_values = exact_items(
        "reported_snapshots",
        frozenset({"cash", "holdings", "portfolio_equity", "session_index"}),
    )
    trip_values = exact_items(
        "reported_round_trips",
        frozenset({"entry_order_id", "exit_order_id", "stable_instrument_id"}),
    )
    orders = tuple(
        OrderInstruction(
            v["decision_id"],
            v["order_id"],
            v["stable_instrument_id"],
            v["session_index"],
            ScheduledFillEvent(v["event"]),
            FillSide(v["side"]),
            v["quantity"],
            _decode_decimal(v["base_execution_price"], field_name="base_execution_price"),
            _decode_decimal(v["slippage_reference_price"], field_name="slippage_reference_price"),
            v["reference_volume"],
        )
        for v in order_values
    )
    fills = tuple(
        ExecutedFill(
            v["fill_id"],
            v["order_id"],
            v["stable_instrument_id"],
            v["session_index"],
            ScheduledFillEvent(v["event"]),
            FillSide(v["side"]),
            v["quantity"],
            _decode_decimal(v["execution_price"], field_name="execution_price"),
        )
        for v in fill_values
    )
    actions = tuple(
        CorporateActionEvent(
            v["action_id"],
            v["stable_instrument_id"],
            v["session_index"],
            CorporateActionType(v["action_type"]),
            None
            if v["split_ratio"] is None
            else _decode_decimal(v["split_ratio"], field_name="split_ratio"),
            None
            if v["cash_amount_per_share"] is None
            else _decode_decimal(v["cash_amount_per_share"], field_name="cash_amount_per_share"),
            v["new_ticker"],
            v["exact_economics_reconciled"],
            v["economics_digest"],
        )
        for v in action_values
    )
    valuations = tuple(
        CloseValuation(
            v["session_index"],
            v["stable_instrument_id"],
            _decode_decimal(v["raw_close"], field_name="raw_close"),
        )
        for v in valuation_values
    )
    fees = tuple(
        FeeEvent(v["order_id"], _decode_decimal(v["amount"], field_name="fee amount"))
        for v in fee_values
    )
    slips = tuple(
        SlippageEvent(v["order_id"], _decode_decimal(v["amount"], field_name="slippage amount"))
        for v in slippage_values
    )
    snapshots = tuple(
        AccountingSnapshot(
            v["session_index"],
            _decode_decimal(v["cash"], field_name="cash"),
            tuple((h[0], h[1]) for h in v["holdings"]),
            _decode_decimal(v["portfolio_equity"], field_name="portfolio_equity"),
        )
        for v in snapshot_values
    )
    trips = tuple(
        CompletedRoundTrip(v["stable_instrument_id"], v["entry_order_id"], v["exit_order_id"])
        for v in trip_values
    )
    return PortfolioPrimitiveEvidence(
        SessionRange(r[0], r[1]),
        PortfolioRole(p["portfolio_role"]),
        p["frozen_universe_digest"],
        p["benchmark_instrument_id"],
        orders,
        fills,
        actions,
        valuations,
        fees,
        slips,
        snapshots,
        trips,
    )


def _range_from_payload(value: object, *, field_name: str) -> SessionRange:
    if type(value) is not list or len(value) != 2 or any(type(item) is not int for item in value):
        raise ValueError(f"{field_name} must be one exact session range")
    return SessionRange(value[0], value[1])


def _artifact_from_payload(value: object) -> PrivateArtifactManifest:
    if type(value) is not dict or set(value) != {
        "byte_length",
        "canonical_private_path",
        "content_sha256",
        "phase",
        "request_identity",
        "semantic_label",
        "sequence",
    }:
        raise ValueError("private artifact schema is invalid")
    p = cast(dict[str, Any], value)
    return PrivateArtifactManifest(
        BulkArtifactPhase(p["phase"]),
        p["semantic_label"],
        p["canonical_private_path"],
        p["request_identity"],
        p["content_sha256"],
        p["byte_length"],
        p["sequence"],
    )


def _checkpoint_payload(value: BulkCheckpoint) -> dict[str, object]:
    return {
        "artifacts": [item.payload() for item in value.completed_artifacts],
        "cumulative_duration_seconds": value.cumulative_duration_seconds,
        "cumulative_raw_bytes": value.cumulative_raw_bytes,
        "cumulative_requests": value.cumulative_requests,
        "generation_id": value.generation_id,
        "phase": value.phase.value,
        "plan_digest": value.plan_digest,
        "terminal": value.terminal,
    }


def _checkpoint_from_payload(value: object) -> BulkCheckpoint:
    if type(value) is not dict or set(value) != {
        "artifacts",
        "cumulative_duration_seconds",
        "cumulative_raw_bytes",
        "cumulative_requests",
        "generation_id",
        "phase",
        "plan_digest",
        "terminal",
    }:
        raise ValueError("bulk checkpoint schema is invalid")
    p = cast(dict[str, Any], value)
    if type(p["artifacts"]) is not list:
        raise ValueError("bulk checkpoint artifacts must be one list")
    return BulkCheckpoint(
        p["generation_id"],
        BulkArtifactPhase(p["phase"]),
        p["plan_digest"],
        tuple(_artifact_from_payload(item) for item in p["artifacts"]),
        p["cumulative_requests"],
        p["cumulative_raw_bytes"],
        p["cumulative_duration_seconds"],
        p["terminal"],
    )


def _universe_from_payload(value: object) -> FrozenUniverse:
    if type(value) is not dict or set(value) != {
        "benchmark_instrument_id",
        "selected_instrument_ids",
        "session_index",
    }:
        raise ValueError("frozen universe schema is invalid")
    p = cast(dict[str, Any], value)
    if type(p["selected_instrument_ids"]) is not list:
        raise ValueError("selected instrument identities must be one list")
    return FrozenUniverse(
        tuple(p["selected_instrument_ids"]),
        p["benchmark_instrument_id"],
        p["session_index"],
    )


def _opaque_source_provenance_from_payload(value: object) -> OpaqueSourceProvenance:
    if type(value) is not dict or set(value) != {"evidence_sha256"}:
        raise ValueError("opaque source provenance schema is invalid")
    return OpaqueSourceProvenance(cast(dict[str, Any], value)["evidence_sha256"])


def _manifest_payload(value: PrivateBundleManifest) -> dict[str, object]:
    return {name: getattr(value, name) for name in value.__dataclass_fields__}


def _manifest_from_payload(value: object) -> PrivateBundleManifest:
    keys = tuple(PrivateBundleManifest.__dataclass_fields__)
    if type(value) is not dict or set(value) != set(keys):
        raise ValueError("private bundle manifest schema is invalid")
    p = cast(dict[str, Any], value)
    return PrivateBundleManifest(*(p[name] for name in keys))


def _bulk_receipt_payload(value: BulkAcquisitionReceipt) -> dict[str, object]:
    return {
        "manifest": _manifest_payload(value.manifest),
        "selected_checkpoint": _checkpoint_payload(value.selected_checkpoint),
        "selection_checkpoint": _checkpoint_payload(value.selection_checkpoint),
    }


def _bulk_receipt_from_payload(value: object) -> BulkAcquisitionReceipt:
    if type(value) is not dict or set(value) != {
        "manifest",
        "selected_checkpoint",
        "selection_checkpoint",
    }:
        raise ValueError("bulk receipt schema is invalid")
    p = cast(dict[str, Any], value)
    return BulkAcquisitionReceipt(
        _manifest_from_payload(p["manifest"]),
        _checkpoint_from_payload(p["selection_checkpoint"]),
        _checkpoint_from_payload(p["selected_checkpoint"]),
    )


def _holdout_receipt_payload(value: HoldoutReleaseReceipt) -> dict[str, object]:
    return {
        name: item.payload() if type(item) is SessionRange else item
        for name, item in ((name, getattr(value, name)) for name in value.__dataclass_fields__)
    }


def _holdout_receipt_from_payload(value: object) -> HoldoutReleaseReceipt:
    keys = tuple(HoldoutReleaseReceipt.__dataclass_fields__)
    if type(value) is not dict or set(value) != set(keys):
        raise ValueError("holdout receipt schema is invalid")
    p = cast(dict[str, Any], value)
    return HoldoutReleaseReceipt(
        p["commitment_digest"],
        p["bundle_identity"],
        p["bundle_manifest_digest"],
        p["dataset_identity"],
        p["frozen_universe_digest"],
        p["holdout_identity"],
        _range_from_payload(p["holdout_purge_range"], field_name="holdout_purge_range"),
        p["raw_holdout_digest"],
        _range_from_payload(p["session_range"], field_name="session_range"),
        p["release_ordinal"],
        p["release_identity"],
    )


def selection_acquisition_plan_from_bytes(raw: bytes) -> SelectionAcquisitionPlan:
    p = _strict_payload(raw, maximum=64 * 1024)
    if set(p) != {"budget", "generation_id", "probe_summary_digest"}:
        raise ValueError("selection plan schema is invalid")
    budget = p["budget"]
    if type(budget) is not dict or set(budget) != set(AcquisitionBudget.__dataclass_fields__):
        raise ValueError("selection plan budget schema is invalid")
    result = SelectionAcquisitionPlan(
        p["generation_id"],
        p["probe_summary_digest"],
        AcquisitionBudget(*(budget[name] for name in AcquisitionBudget.__dataclass_fields__)),
    )
    if result.canonical_bytes() != raw:
        raise ValueError("selection plan is not canonical")
    return result


def selection_acquisition_receipt_from_bytes(raw: bytes) -> SelectionAcquisitionReceipt:
    p = _strict_payload(raw, maximum=PRIVATE_SOURCE_MAX_BYTES)
    if (
        set(p)
        != {
            "benchmark_selection",
            "checkpoint",
            "membership_audit",
            "observations",
            "plan_digest",
            "schema",
        }
        or p["schema"] != PRIVATE_SELECTION_SCHEMA
    ):
        raise ValueError("selection source schema is invalid")
    audit = p["membership_audit"]
    if type(audit) is not dict or set(audit) != {
        "eligibility_projection_sha256",
        "eligible_count",
        "eligible_instrument_ids",
        "excluded_count",
        "excluded_rows",
        "page_count",
        "policy_version",
        "reason_counts",
        "session0_date",
        "source_provenance",
        "total_count",
    }:
        raise ValueError("membership audit schema is invalid")
    eligible_ids = audit["eligible_instrument_ids"]
    excluded_rows = audit["excluded_rows"]
    if type(eligible_ids) is not list or type(excluded_rows) is not list:
        raise ValueError("membership audit identity collections are invalid")
    exclusions: list[MembershipIdentityExclusion] = []
    for value in excluded_rows:
        if type(value) is not dict or set(value) != {"reason", "row_locator", "ticker"}:
            raise ValueError("membership exclusion schema is invalid")
        exclusions.append(
            MembershipIdentityExclusion(value["row_locator"], value["ticker"], value["reason"])
        )
    if (
        audit["eligible_count"] != len(eligible_ids)
        or audit["excluded_count"] != len(exclusions)
        or audit["reason_counts"] != {NEUTRAL_IDENTITY_UNAVAILABLE_REASON: len(exclusions)}
    ):
        raise ValueError("membership audit accounting is invalid")
    try:
        session0_date = date.fromisoformat(audit["session0_date"])
    except (TypeError, ValueError) as error:
        raise ValueError("membership audit session date is invalid") from error
    membership_audit = MembershipEligibilityAudit(
        audit["policy_version"],
        session0_date,
        _opaque_source_provenance_from_payload(audit["source_provenance"]),
        audit["eligibility_projection_sha256"],
        audit["page_count"],
        audit["total_count"],
        tuple(eligible_ids),
        tuple(exclusions),
    )
    benchmark = p["benchmark_selection"]
    if type(benchmark) is not dict or set(benchmark) != {
        "benchmark_only",
        "identity_projection_sha256",
        "security_kind",
        "session0_date",
        "source_provenance",
        "stable_instrument_id",
        "ticker",
    }:
        raise ValueError("benchmark selection schema is invalid")
    try:
        benchmark_date = date.fromisoformat(benchmark["session0_date"])
    except (TypeError, ValueError) as error:
        raise ValueError("benchmark selection session date is invalid") from error
    benchmark_selection = BenchmarkSelection(
        benchmark["stable_instrument_id"],
        benchmark_date,
        _opaque_source_provenance_from_payload(benchmark["source_provenance"]),
        benchmark["identity_projection_sha256"],
        benchmark["ticker"],
        benchmark["security_kind"],
        benchmark["benchmark_only"],
    )
    if type(p["observations"]) is not list:
        raise ValueError("selection observations must be one list")
    observations: list[LiquidityObservation] = []
    for value in p["observations"]:
        if type(value) is not dict or set(value) != {
            "benchmark_only",
            "close",
            "session_index",
            "stable_instrument_id",
            "ticker",
            "volume",
        }:
            raise ValueError("liquidity observation schema is invalid")
        observations.append(
            LiquidityObservation(
                value["stable_instrument_id"],
                value["ticker"],
                value["session_index"],
                _decode_decimal(value["close"], field_name="liquidity close"),
                value["volume"],
                value["benchmark_only"],
            )
        )
    result = SelectionAcquisitionReceipt(
        p["plan_digest"],
        _checkpoint_from_payload(p["checkpoint"]),
        membership_audit,
        benchmark_selection,
        tuple(observations),
    )
    if result.canonical_bytes() != raw:
        raise ValueError("selection source is not canonical")
    return result


def bulk_acquisition_plan_from_bytes(raw: bytes) -> BulkAcquisitionPlan:
    p = _strict_payload(raw, maximum=128 * 1024)
    if set(p) != {
        "acquisition_scope_identity",
        "budget",
        "frozen_universe",
        "generation_id",
        "probe_summary_digest",
        "selection_receipt_digest",
    }:
        raise ValueError("bulk plan schema is invalid")
    budget = p["budget"]
    if type(budget) is not dict or set(budget) != set(AcquisitionBudget.__dataclass_fields__):
        raise ValueError("bulk plan budget schema is invalid")
    result = BulkAcquisitionPlan(
        p["generation_id"],
        p["probe_summary_digest"],
        p["acquisition_scope_identity"],
        p["selection_receipt_digest"],
        _universe_from_payload(p["frozen_universe"]),
        AcquisitionBudget(*(budget[name] for name in AcquisitionBudget.__dataclass_fields__)),
    )
    if result.canonical_bytes() != raw:
        raise ValueError("bulk plan is not canonical")
    return result


def private_bundle_source_from_bytes(raw: bytes) -> PrivateBundleSource:
    p = _strict_payload(raw, maximum=PRIVATE_SOURCE_MAX_BYTES)
    if (
        set(p)
        != {
            "code_version",
            "cost_version",
            "action_sources",
            "fold_sources",
            "frozen_universe",
            "raw_holdout",
            "receipt",
            "schema",
            "split_version",
        }
        or p["schema"] != PRIVATE_BUNDLE_SCHEMA
    ):
        raise ValueError("private bundle source schema is invalid")
    if type(p["fold_sources"]) is not list:
        raise ValueError("fold sources must be one list")
    if type(p["action_sources"]) is not list:
        raise ValueError("private action sources must be one list")
    folds: list[FoldPrimitiveSource] = []
    for value in p["fold_sources"]:
        if type(value) is not dict or set(value) != {
            "benchmark",
            "configuration_id",
            "fold_index",
            "strategy",
        }:
            raise ValueError("fold primitive source schema is invalid")
        folds.append(
            FoldPrimitiveSource(
                value["configuration_id"],
                value["fold_index"],
                _primitive_from_payload(value["strategy"]),
                _primitive_from_payload(value["benchmark"]),
            )
        )
    raw_holdout = p["raw_holdout"]
    if (
        type(raw_holdout) is not dict
        or set(raw_holdout)
        != {
            "artifacts",
            "dataset_identity",
            "frozen_universe_digest",
            "purge_range",
            "session_range",
        }
        or type(raw_holdout["artifacts"]) is not list
    ):
        raise ValueError("raw holdout seal schema is invalid")
    raw_artifacts: list[RawArtifactIdentity] = []
    for value in raw_holdout["artifacts"]:
        if type(value) is not dict or set(value) != {
            "byte_length",
            "content_sha256",
            "semantic_label",
        }:
            raise ValueError("raw artifact identity schema is invalid")
        raw_artifacts.append(
            RawArtifactIdentity(
                value["semantic_label"], value["content_sha256"], value["byte_length"]
            )
        )
    result = PrivateBundleSource(
        _bulk_receipt_from_payload(p["receipt"]),
        _universe_from_payload(p["frozen_universe"]),
        p["code_version"],
        p["cost_version"],
        p["split_version"],
        tuple(folds),
        tuple(_private_action_source_from_payload(value) for value in p["action_sources"]),
        RawHoldoutSeal(
            raw_holdout["dataset_identity"],
            raw_holdout["frozen_universe_digest"],
            _range_from_payload(raw_holdout["purge_range"], field_name="purge_range"),
            _range_from_payload(raw_holdout["session_range"], field_name="session_range"),
            tuple(raw_artifacts),
        ),
    )
    if result.canonical_bytes() != raw:
        raise ValueError("private bundle source is not canonical")
    return result


def pre_holdout_commitment_from_bytes(raw: bytes) -> PreHoldoutCommitment:
    p = _strict_payload(raw, maximum=64 * 1024)
    keys = tuple(PreHoldoutCommitment.__dataclass_fields__)
    if set(p) != set(keys):
        raise ValueError("pre-holdout commitment schema is invalid")
    result = PreHoldoutCommitment(*(p[name] for name in keys))
    if result.canonical_bytes() != raw:
        raise ValueError("pre-holdout commitment is not canonical")
    return result


def private_holdout_source_from_bytes(raw: bytes) -> PrivateHoldoutSource:
    p = _strict_payload(raw, maximum=PRIVATE_SOURCE_MAX_BYTES)
    if (
        set(p)
        != {
            "action_sources",
            "benchmark",
            "raw_artifact_digest",
            "raw_holdout_identity",
            "receipt",
            "schema",
            "strategy",
        }
        or p["schema"] != PRIVATE_HOLDOUT_SCHEMA
    ):
        raise ValueError("private holdout source schema is invalid")
    if type(p["action_sources"]) is not list:
        raise ValueError("holdout action sources must be one list")
    result = PrivateHoldoutSource(
        _holdout_receipt_from_payload(p["receipt"]),
        p["raw_holdout_identity"],
        p["raw_artifact_digest"],
        tuple(_private_action_source_from_payload(value) for value in p["action_sources"]),
        _primitive_from_payload(p["strategy"]),
        _primitive_from_payload(p["benchmark"]),
    )
    if result.canonical_bytes() != raw:
        raise ValueError("private holdout source is not canonical")
    return result


def private_holdout_release_header_from_bytes(
    raw: bytes,
) -> tuple[HoldoutReleaseReceipt, str, str]:
    """Decode only the release binding; terminal primitives remain opaque until consumption."""
    if type(raw) is not bytes or not raw or len(raw) > PRIVATE_SOURCE_MAX_BYTES:
        raise ValueError("canonical payload size is invalid")

    def string_end(start: int) -> int:
        if start >= len(raw) or raw[start] != 0x22:
            raise ValueError("release envelope key is not a JSON string")
        index = start + 1
        while index < len(raw):
            value = raw[index]
            if value == 0x22:
                return index + 1
            if value < 0x20 or value > 0x7F:
                raise ValueError("release envelope string is not canonical ASCII JSON")
            if value == 0x5C:
                index += 1
                if index >= len(raw) or raw[index] not in b'"\\/bfnrtu':
                    raise ValueError("release envelope string escape is invalid")
                if raw[index] == 0x75:
                    digits = raw[index + 1 : index + 5]
                    if len(digits) != 4 or any(
                        character not in b"0123456789abcdefABCDEF" for character in digits
                    ):
                        raise ValueError("release envelope unicode escape is invalid")
                    index += 4
            index += 1
        raise ValueError("release envelope string is unterminated")

    def value_end(start: int) -> int:
        if start >= len(raw):
            raise ValueError("release envelope value is missing")
        if raw[start] == 0x22:
            return string_end(start)
        if raw[start] not in (0x7B, 0x5B):
            index = start
            while index < len(raw) and raw[index] not in (0x2C, 0x7D):
                index += 1
            if index == start:
                raise ValueError("release envelope scalar is missing")
            return index
        stack = [0x7D if raw[start] == 0x7B else 0x5D]
        index = start + 1
        while stack and index < len(raw):
            value = raw[index]
            if value == 0x22:
                index = string_end(index)
                continue
            if value == 0x7B:
                stack.append(0x7D)
            elif value == 0x5B:
                stack.append(0x5D)
            elif value in (0x7D, 0x5D):
                if value != stack.pop():
                    raise ValueError("release envelope nesting is invalid")
            index += 1
        if stack:
            raise ValueError("release envelope value is unterminated")
        return index

    if raw[0] != 0x7B:
        raise ValueError("release envelope must be one JSON object")
    members: dict[str, bytes] = {}
    prior_key: str | None = None
    index = 1
    while index < len(raw) and raw[index] != 0x7D:
        key_start = index
        key_end = string_end(key_start)
        try:
            key = json.loads(raw[key_start:key_end].decode("ascii"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("release envelope key is invalid") from error
        if type(key) is not str or _canonical_bytes(key) != raw[key_start:key_end]:
            raise ValueError("release envelope key is not canonical")
        if key in members or (prior_key is not None and key <= prior_key):
            raise ValueError("release envelope keys are duplicated or unsorted")
        if key_end >= len(raw) or raw[key_end] != 0x3A:
            raise ValueError("release envelope key has no exact value separator")
        start = key_end + 1
        end = value_end(start)
        members[key] = raw[start:end]
        prior_key = key
        index = end
        if index < len(raw) and raw[index] == 0x2C:
            index += 1
            continue
        if index >= len(raw) or raw[index] != 0x7D:
            raise ValueError("release envelope member separator is invalid")
    if index != len(raw) - 1 or raw[index] != 0x7D:
        raise ValueError("release envelope has trailing or incomplete bytes")
    try:
        receipt_bytes = members["receipt"]
        raw_identity_bytes = members["raw_holdout_identity"]
        artifact_digest_bytes = members["raw_artifact_digest"]
    except KeyError as error:
        raise ValueError("private holdout release binding is incomplete") from error
    receipt = _holdout_receipt_from_payload(_strict_payload(receipt_bytes, maximum=64 * 1024))

    def binding_digest(value: bytes, *, field_name: str) -> str:
        try:
            decoded = json.loads(value.decode("ascii"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"{field_name} binding is invalid") from error
        if type(decoded) is not str or _canonical_bytes(decoded) != value:
            raise ValueError(f"{field_name} binding is not canonical")
        return _digest(decoded, field_name=field_name)

    raw_identity = binding_digest(raw_identity_bytes, field_name="raw_holdout_identity")
    artifact_digest = binding_digest(artifact_digest_bytes, field_name="raw_artifact_digest")
    if receipt.holdout_identity != raw_identity or receipt.raw_holdout_digest != artifact_digest:
        raise ValueError("private holdout release envelope substituted its raw binding")
    return receipt, raw_identity, artifact_digest


@dataclass(frozen=True, slots=True)
class RealDataLeanCase:
    commitment_digest: str
    release_receipt_digest: str
    release_identity: str
    holdout_identity: str
    selected_configuration_id: str
    raw_holdout_digest: str
    frozen_universe: FrozenUniverse
    core_strategy: PortfolioPrimitiveEvidence
    core_benchmark: PortfolioPrimitiveEvidence
    decisions_digest: str
    corporate_actions_digest: str

    def __post_init__(self) -> None:
        for value, name in (
            (self.commitment_digest, "commitment_digest"),
            (self.release_receipt_digest, "release_receipt_digest"),
            (self.release_identity, "release_identity"),
            (self.holdout_identity, "holdout_identity"),
            (self.raw_holdout_digest, "raw_holdout_digest"),
            (self.decisions_digest, "decisions_digest"),
            (self.corporate_actions_digest, "corporate_actions_digest"),
        ):
            _digest(value, field_name=name)
        _text(self.selected_configuration_id, field_name="selected_configuration_id")
        if type(self.frozen_universe) is not FrozenUniverse:
            raise TypeError("LEAN case requires exact frozen-universe evidence")
        if any(
            type(v) is not PortfolioPrimitiveEvidence
            for v in (self.core_strategy, self.core_benchmark)
        ):
            raise TypeError("LEAN case requires exact primitive core strategy and benchmark")
        if self.core_strategy.evaluation_range != SessionRange(
            405, 499
        ) or self.core_benchmark.evaluation_range != SessionRange(405, 499):
            raise ValueError("LEAN case must cover the exact holdout range")
        _validate_identity_policy(self.core_strategy, self.frozen_universe)
        _validate_identity_policy(self.core_benchmark, self.frozen_universe)

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(
            {
                "commitment_digest": self.commitment_digest,
                "core_benchmark": self.core_benchmark.payload(),
                "core_strategy": self.core_strategy.payload(),
                "corporate_actions_digest": self.corporate_actions_digest,
                "decisions_digest": self.decisions_digest,
                "frozen_universe": self.frozen_universe.payload(),
                "holdout_identity": self.holdout_identity,
                "raw_holdout_digest": self.raw_holdout_digest,
                "release_identity": self.release_identity,
                "release_receipt_digest": self.release_receipt_digest,
                "schema": REAL_DATA_CASE_SCHEMA,
                "selected_configuration_id": self.selected_configuration_id,
            }
        )

    @property
    def digest(self) -> str:
        return sha256(self.canonical_bytes()).hexdigest()


@dataclass(frozen=True, slots=True)
class RealDataLeanEvidence:
    case_digest: str
    decisions_digest: str
    strategy: PortfolioPrimitiveEvidence
    benchmark: PortfolioPrimitiveEvidence
    unexplained_events: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _digest(self.case_digest, field_name="case_digest")
        _digest(self.decisions_digest, field_name="decisions_digest")
        if any(type(v) is not PortfolioPrimitiveEvidence for v in (self.strategy, self.benchmark)):
            raise TypeError("LEAN evidence requires primitive strategy and benchmark")
        if type(self.unexplained_events) is not tuple or any(
            type(v) is not str or not v for v in self.unexplained_events
        ):
            raise TypeError("unexplained_events must be nonempty strings")

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(
            {
                "benchmark": self.benchmark.payload(),
                "case_digest": self.case_digest,
                "decisions_digest": self.decisions_digest,
                "schema": REAL_DATA_EVIDENCE_SCHEMA,
                "strategy": self.strategy.payload(),
                "unexplained_events": list(self.unexplained_events),
            }
        )


def _strict_payload(raw: bytes, *, maximum: int) -> dict[str, Any]:
    if type(raw) is not bytes or not raw or len(raw) > maximum:
        raise ValueError("canonical payload size is invalid")

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    try:
        payload = json.loads(
            raw.decode("ascii"),
            object_pairs_hook=unique,
            parse_float=lambda _: (_ for _ in ()).throw(ValueError("float prohibited")),
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError("constant prohibited")),
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise ValueError("payload must be bounded canonical ASCII JSON") from error
    if type(payload) is not dict or _canonical_bytes(payload) != raw:
        raise ValueError("payload must be one canonical object")
    return cast(dict[str, Any], payload)


def real_data_lean_case_from_bytes(raw: bytes) -> RealDataLeanCase:
    p = _strict_payload(raw, maximum=REAL_DATA_CASE_MAX_BYTES)
    if (
        set(p)
        != {
            "commitment_digest",
            "core_benchmark",
            "core_strategy",
            "corporate_actions_digest",
            "decisions_digest",
            "frozen_universe",
            "holdout_identity",
            "raw_holdout_digest",
            "release_identity",
            "release_receipt_digest",
            "schema",
            "selected_configuration_id",
        }
        or p["schema"] != REAL_DATA_CASE_SCHEMA
    ):
        raise ValueError("real-data LEAN case schema is invalid")
    universe_payload = p["frozen_universe"]
    if type(universe_payload) is not dict or set(universe_payload) != {
        "benchmark_instrument_id",
        "selected_instrument_ids",
        "session_index",
    }:
        raise ValueError("real-data LEAN case frozen-universe schema is invalid")
    result = RealDataLeanCase(
        p["commitment_digest"],
        p["release_receipt_digest"],
        p["release_identity"],
        p["holdout_identity"],
        p["selected_configuration_id"],
        p["raw_holdout_digest"],
        FrozenUniverse(
            tuple(universe_payload["selected_instrument_ids"]),
            universe_payload["benchmark_instrument_id"],
            universe_payload["session_index"],
        ),
        _primitive_from_payload(p["core_strategy"]),
        _primitive_from_payload(p["core_benchmark"]),
        p["decisions_digest"],
        p["corporate_actions_digest"],
    )
    if result.canonical_bytes() != raw:
        raise ValueError("real-data LEAN case is not canonical")
    return result


def real_data_lean_evidence_from_bytes(raw: bytes) -> RealDataLeanEvidence:
    p = _strict_payload(raw, maximum=REAL_DATA_EVIDENCE_MAX_BYTES)
    if (
        set(p)
        != {
            "benchmark",
            "case_digest",
            "decisions_digest",
            "schema",
            "strategy",
            "unexplained_events",
        }
        or p["schema"] != REAL_DATA_EVIDENCE_SCHEMA
    ):
        raise ValueError("real-data LEAN evidence schema is invalid")
    result = RealDataLeanEvidence(
        p["case_digest"],
        p["decisions_digest"],
        _primitive_from_payload(p["strategy"]),
        _primitive_from_payload(p["benchmark"]),
        tuple(p["unexplained_events"]),
    )
    if result.canonical_bytes() != raw:
        raise ValueError("real-data LEAN evidence is not canonical")
    return result


@dataclass(frozen=True, slots=True, init=False)
class RealDataReconciliation:
    status: RealDataReconciliationStatus
    case_digest: str
    first_run_digest: str | None
    second_run_digest: str | None
    mismatches: tuple[str, ...]

    def _validate(self) -> None:
        _digest(self.case_digest, field_name="case_digest")
        if self.first_run_digest is not None:
            _digest(self.first_run_digest, field_name="first_run_digest")
        if self.second_run_digest is not None:
            _digest(self.second_run_digest, field_name="second_run_digest")
        if self.status is RealDataReconciliationStatus.MATCH and (
            self.first_run_digest != self.second_run_digest
            or self.first_run_digest is None
            or self.mismatches
        ):
            raise ValueError("MATCH requires two byte-identical independently reconciled runs")
        if self.status is RealDataReconciliationStatus.MISMATCH and not self.mismatches:
            raise ValueError("MISMATCH requires concrete reasons")


def _new_reconciliation(
    status: RealDataReconciliationStatus,
    case_digest: str,
    first_run_digest: str | None,
    second_run_digest: str | None,
    mismatches: tuple[str, ...],
) -> RealDataReconciliation:
    value = object.__new__(RealDataReconciliation)
    object.__setattr__(value, "status", status)
    object.__setattr__(value, "case_digest", case_digest)
    object.__setattr__(value, "first_run_digest", first_run_digest)
    object.__setattr__(value, "second_run_digest", second_run_digest)
    object.__setattr__(value, "mismatches", mismatches)
    value._validate()
    return value


def failed_real_data_reconciliation(
    terminal_attempt_digest: str, reason: str
) -> RealDataReconciliation:
    """Create deterministic MISMATCH evidence when no valid LEAN case can be built."""
    _digest(terminal_attempt_digest, field_name="terminal_attempt_digest")
    if type(reason) is not str or not reason:
        raise ValueError("failed reconciliation requires one reason")
    return _new_reconciliation(
        RealDataReconciliationStatus.MISMATCH,
        terminal_attempt_digest,
        None,
        None,
        (reason,),
    )


def reconcile_real_data_lean_runs(
    case: RealDataLeanCase, first_bytes: bytes, second_bytes: bytes
) -> tuple[RealDataReconciliation, tuple[PerformanceEvidence, PerformanceEvidence] | None]:
    mismatches: list[str] = []
    first_digest = sha256(first_bytes).hexdigest() if type(first_bytes) is bytes else None
    second_digest = sha256(second_bytes).hexdigest() if type(second_bytes) is bytes else None
    if (
        type(first_bytes) is not bytes
        or type(second_bytes) is not bytes
        or first_bytes != second_bytes
    ):
        mismatches.append("LEAN runs are not byte-identical")
    evidence: RealDataLeanEvidence | None = None
    try:
        evidence = real_data_lean_evidence_from_bytes(first_bytes)
    except (TypeError, ValueError, KeyError, IndexError):
        mismatches.append("LEAN primitive evidence is malformed or noncanonical")
    performance: tuple[PerformanceEvidence, PerformanceEvidence] | None = None
    if evidence is not None:
        if evidence.case_digest != case.digest:
            mismatches.append("LEAN evidence does not bind the exact case")
        if evidence.decisions_digest != case.decisions_digest:
            mismatches.append("strategy decisions differ")
        if evidence.unexplained_events:
            mismatches.append("LEAN evidence contains unexplained events")
        if (
            evidence.strategy.orders != case.core_strategy.orders
            or evidence.benchmark.orders != case.core_benchmark.orders
        ):
            mismatches.append("order identities, quantities, times, or stable identities differ")
        if (
            evidence.strategy.corporate_actions != case.core_strategy.corporate_actions
            or evidence.benchmark.corporate_actions != case.core_benchmark.corporate_actions
        ):
            mismatches.append("corporate-action semantics differ")
        if (
            evidence.strategy.close_valuations != case.core_strategy.close_valuations
            or evidence.benchmark.close_valuations != case.core_benchmark.close_valuations
        ):
            mismatches.append("completed-session close valuations differ from the case")
        if (
            evidence.strategy.portfolio_role is not PortfolioRole.STRATEGY
            or evidence.benchmark.portfolio_role is not PortfolioRole.BENCHMARK
        ):
            mismatches.append("strategy or SPY portfolio role differs")
        try:
            performance = (
                reconcile_lean_performance(evidence.strategy, case.frozen_universe),
                reconcile_lean_performance(evidence.benchmark, case.frozen_universe),
            )
        except (TypeError, ValueError, ArithmeticError):
            mismatches.append("LEAN primitive accounting does not independently reconcile")
    status = (
        RealDataReconciliationStatus.MATCH
        if not mismatches
        else RealDataReconciliationStatus.MISMATCH
    )
    return _new_reconciliation(
        status, case.digest, first_digest, second_digest, tuple(mismatches)
    ), performance


@dataclass(frozen=True, slots=True)
class TerminalValidationEvidence:
    outcome: PrivateValidationOutcome
    commitment_digest: str
    reconciliation: RealDataReconciliation
    core_holdout: PerformanceEvidence | None
    core_spy_relative_return: Decimal | None
    lean_holdout: PerformanceEvidence | None
    lean_spy_relative_return: Decimal | None
    reasons: tuple[str, ...]
    trading_enabled: bool = False

    def __post_init__(self) -> None:
        if type(self.outcome) is not PrivateValidationOutcome:
            raise TypeError("post-release outcome must be exactly WATCH or REJECT")
        _digest(self.commitment_digest, field_name="commitment_digest")
        if type(self.reconciliation) is not RealDataReconciliation:
            raise TypeError("terminal evidence requires derived reconciliation")
        if self.core_holdout is not None and type(self.core_holdout) is not PerformanceEvidence:
            raise TypeError("core_holdout must be derived PerformanceEvidence")
        if self.core_spy_relative_return is not None:
            _decimal(self.core_spy_relative_return, field_name="core_spy_relative_return")
        if (self.core_holdout is None) != (self.core_spy_relative_return is None):
            raise ValueError("core performance and SPY-relative return must be present together")
        if self.lean_holdout is not None and type(self.lean_holdout) is not PerformanceEvidence:
            raise TypeError("lean_holdout must be derived PerformanceEvidence")
        if self.lean_spy_relative_return is not None:
            _decimal(self.lean_spy_relative_return, field_name="lean_spy_relative_return")
        if type(self.trading_enabled) is not bool or self.trading_enabled:
            raise ValueError("M7 terminal evidence never enables trading")
        with localcontext(real_data_decimal_context()):
            watch = (
                self.reconciliation.status is RealDataReconciliationStatus.MATCH
                and self.core_holdout is not None
                and self.core_spy_relative_return is not None
                and self.lean_holdout is not None
                and self.lean_spy_relative_return is not None
                and self.core_holdout.completed_round_trips >= HOLDOUT_MINIMUM_ROUND_TRIPS
                and self.lean_holdout.completed_round_trips >= HOLDOUT_MINIMUM_ROUND_TRIPS
                and self.core_holdout.net_return > _ZERO
                and self.core_spy_relative_return > _ZERO
                and self.lean_holdout.net_return > _ZERO
                and self.lean_spy_relative_return > _ZERO
                and self.core_holdout.maximum_drawdown <= MAXIMUM_DRAWDOWN
                and self.lean_holdout.maximum_drawdown <= MAXIMUM_DRAWDOWN
            )
        if (
            (self.outcome is PrivateValidationOutcome.WATCH) != watch
            or (watch and self.reasons)
            or (not watch and not self.reasons)
        ):
            raise ValueError("terminal WATCH/REJECT gates do not match the evidence")


def fixed_ranges_digest() -> str:
    return _payload_digest(
        {
            "folds": [
                [a.payload(), b.payload(), c.payload()] for a, b, c in fixed_real_data_folds()
            ],
            "holdout_purge": SessionRange(400, 404).payload(),
            "holdout": SessionRange(405, 499).payload(),
        }
    )
