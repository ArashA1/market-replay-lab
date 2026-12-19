"""Framework-independent contracts for bounded pre-holdout parameter screening."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import (
    ROUND_HALF_EVEN,
    Clamped,
    Context,
    Decimal,
    DecimalException,
    DivisionByZero,
    FloatOperation,
    Inexact,
    InvalidOperation,
    Overflow,
    Rounded,
    Subnormal,
    Underflow,
    localcontext,
)
from hashlib import sha256
from typing import Any, NoReturn, cast

from ai_trading_lab.domain.data import KnowledgeCutoffs
from ai_trading_lab.domain.identifiers import (
    ExperimentId,
    InstrumentId,
    StrategyId,
    VersionRef,
)
from ai_trading_lab.domain.strategies import StrategyRef
from ai_trading_lab.domain.temporal import UtcTimestamp

_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_FOLD_SESSIONS = ((0, tuple(range(30, 35))), (1, tuple(range(40, 45))))
_LOOKBACK = 20
_MINIMUM_CLOSE = Decimal("5")
_MINIMUM_MEDIAN_DOLLAR_VOLUME = Decimal("10000000")
_SCREENING_CASE_SCHEMA_VERSION = "m6-vectorbt-screening-case-v1"
_SCREENING_EVIDENCE_SCHEMA_VERSION = "m6-vectorbt-screening-evidence-v1"
PARAMETER_SCREENING_CASE_MAX_BYTES = 128 * 1024
PARAMETER_SCREENING_EVIDENCE_MAX_BYTES = 64 * 1024
_MAX_JSON_TEXT_CHARACTERS = 256
_MAX_JSON_INTEGER = (1 << 63) - 1
_MAX_WINDOWS_PER_CELL = 128
_MAX_SELECTED_INSTRUMENTS = 128
_MAX_DECIMAL_ABSOLUTE_VALUE = Decimal("1e18")
_CANONICAL_DECIMAL_TEXT = re.compile(r"(?:0|[1-9][0-9]{0,37})e(?:0|-?[1-9][0-9]?)\Z")
_CANONICAL_JSON_INTEGER = re.compile(r"-?(?:0|[1-9][0-9]*)\Z")
_EXACT_LIQUIDITY_PRECISION = 137


def parameter_screening_decimal_context() -> Context:
    """Return the caller-independent Decimal policy for screening arithmetic."""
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


def _exact_liquidity_decimal_context() -> Context:
    """Return a fresh context that cannot round the bounded liquidity comparison.

    A canonical close has an exponent no lower than -99 and, after the magnitude
    cap, an adjusted exponent no higher than 18. A non-negative signed-63-bit
    volume has at most 19 digits and an adjusted exponent no higher than 18.
    Each exact product therefore has an exponent of at least -99 and an adjusted
    exponent of at most 36. Adding the two middle products can have an adjusted
    exponent of at most 37, so 137 digits cover the complete -99..37 span.
    Trapping rounding makes any future transport-bound drift fail closed.
    """
    return Context(
        prec=_EXACT_LIQUIDITY_PRECISION,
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
            Inexact,
            InvalidOperation,
            Overflow,
            Rounded,
            Subnormal,
            Underflow,
        ],
    )


def _finite_authoritative_result(value: Decimal, *, field: str) -> Decimal:
    if not value.is_finite():
        raise ValueError(f"authoritative {field} must remain finite")
    return value


def _text(value: object, *, field: str) -> str:
    if type(value) is not str:
        raise TypeError(f"{field} must be a string")
    if not value or len(value) > _MAX_JSON_TEXT_CHARACTERS:
        raise ValueError(f"{field} has a prohibited transport text length")
    if any(ord(character) < 0x20 or 0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ValueError(f"{field} contains a prohibited transport character")
    if value != value.strip():
        raise ValueError(f"{field} must be non-empty without surrounding whitespace")
    return value


def _digest(value: object, *, field: str) -> str:
    if type(value) is not str:
        raise TypeError(f"{field} must be a string")
    if _DIGEST.fullmatch(value) is None:
        raise ValueError(f"{field} must be a lowercase SHA-256 digest")
    return value


def _integer(value: object, *, field: str, minimum: int = 0) -> int:
    if type(value) is not int:
        raise TypeError(f"{field} must be a built-in integer")
    if not minimum <= value <= _MAX_JSON_INTEGER:
        raise ValueError(f"{field} must be between {minimum} and {_MAX_JSON_INTEGER} for transport")
    return value


def _decimal(value: object, *, field: str, positive: bool = False) -> Decimal:
    if type(value) is not Decimal:
        raise TypeError(f"{field} must be a Decimal")
    if not value.is_finite():
        raise ValueError(f"{field} must be finite")
    if positive and value <= 0:
        raise ValueError(f"{field} must be greater than zero")
    canonical_text = _decimal_text(value)
    if canonical_text != "0" and _CANONICAL_DECIMAL_TEXT.fullmatch(canonical_text) is None:
        raise ValueError(f"{field} is outside the canonical decimal transport exponent bound")
    if value.copy_abs() > _MAX_DECIMAL_ABSOLUTE_VALUE:
        raise ValueError(f"{field} exceeds the decimal transport magnitude bound")
    return value


def _decimal_text(value: Decimal) -> str:
    if value == 0:
        return "0"
    sign, digits, exponent = value.as_tuple()
    finite_exponent = cast(int, exponent)
    canonical_digits = list(digits)
    while canonical_digits[-1] == 0:
        canonical_digits.pop()
        finite_exponent += 1
    coefficient = "".join(str(digit) for digit in canonical_digits)
    return f"{'-' if sign else ''}{coefficient}e{finite_exponent}"


def _identifier_text(
    value: object,
    *,
    expected_type: type[object],
    field: str,
) -> str:
    if type(value) is not expected_type:
        raise TypeError(f"{field} must be an exact {expected_type.__name__}")
    return _text(cast(Any, value).value, field=f"{field}.value")


def _instrument_id(value: object, *, field: str) -> InstrumentId:
    _identifier_text(value, expected_type=InstrumentId, field=field)
    return cast(InstrumentId, value)


def _timestamp_text(value: UtcTimestamp) -> str:
    if type(value) is not UtcTimestamp:
        raise TypeError("cutoff values must be UtcTimestamp values")
    if type(value.value) is not datetime:
        raise TypeError("cutoff timestamp values must be built-in datetime values")
    value.__post_init__()
    return value.value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _cutoffs_payload(value: KnowledgeCutoffs) -> dict[str, str]:
    if type(value) is not KnowledgeCutoffs:
        raise TypeError("knowledge_cutoffs must be KnowledgeCutoffs")
    payload = {
        "local_ingestion": _timestamp_text(value.local_ingestion_cutoff),
        "normalized_parsing": _timestamp_text(value.normalized_parsing_cutoff),
        "recording": _timestamp_text(value.recording_cutoff),
        "revision_availability": _timestamp_text(value.revision_availability_cutoff),
        "source_availability": _timestamp_text(value.source_availability_cutoff),
    }
    value.__post_init__()
    return payload


def _canonical_bytes(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
        "ascii"
    )


def _reject_json_float(_value: str) -> NoReturn:
    raise ValueError("binary floating-point JSON values are prohibited")


def _reject_json_constant(_value: str) -> NoReturn:
    raise ValueError("non-finite JSON values are prohibited")


def _parse_bounded_json_integer(value: str) -> int:
    if _CANONICAL_JSON_INTEGER.fullmatch(value) is None or value == "-0":
        raise ValueError("JSON integer has a prohibited lexical form")
    digits = value.removeprefix("-")
    if len(digits) > 19:
        raise ValueError("JSON integer exceeds the transport bound")
    result = int(value)
    if abs(result) > _MAX_JSON_INTEGER:
        raise ValueError("JSON integer exceeds the transport bound")
    return result


def _strict_json_bytes(content: bytes, *, field: str, maximum_bytes: int) -> object:
    if type(content) is not bytes:
        raise TypeError(f"{field} content must be exact built-in bytes")
    if not content:
        raise ValueError(f"{field} content must not be empty")
    if len(content) > maximum_bytes:
        raise ValueError(f"{field} exceeds its byte limit")

    def exact_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"{field} contains a duplicate object key")
            result[key] = value
        return result

    try:
        text = content.decode("ascii")
        return json.loads(
            text,
            object_pairs_hook=exact_object,
            parse_float=_reject_json_float,
            parse_int=_parse_bounded_json_integer,
            parse_constant=_reject_json_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise ValueError(f"{field} does not contain bounded canonical ASCII JSON") from error


@dataclass(frozen=True, slots=True)
class ScreeningConfiguration:
    """One exact, named point in the approved six-case sensitivity grid."""

    configuration_id: str
    momentum_lookback_sessions: int
    relative_volume_lookback_sessions: int
    momentum_threshold: Decimal
    relative_volume_threshold: Decimal
    minimum_close: Decimal
    minimum_median_dollar_volume: Decimal

    def __post_init__(self) -> None:
        _text(self.configuration_id, field="configuration_id")
        _integer(
            self.momentum_lookback_sessions,
            field="momentum_lookback_sessions",
            minimum=1,
        )
        _integer(
            self.relative_volume_lookback_sessions,
            field="relative_volume_lookback_sessions",
            minimum=1,
        )
        for value, field in (
            (self.momentum_threshold, "momentum_threshold"),
            (self.relative_volume_threshold, "relative_volume_threshold"),
            (self.minimum_close, "minimum_close"),
            (self.minimum_median_dollar_volume, "minimum_median_dollar_volume"),
        ):
            _decimal(value, field=field)
        if self.momentum_lookback_sessions != _LOOKBACK:
            raise ValueError("momentum lookback must be exactly 20 sessions")
        if self.relative_volume_lookback_sessions != _LOOKBACK:
            raise ValueError("relative-volume lookback must be exactly 20 sessions")
        if self.minimum_close != _MINIMUM_CLOSE:
            raise ValueError("minimum close must be exactly Decimal('5')")
        if self.minimum_median_dollar_volume != _MINIMUM_MEDIAN_DOLLAR_VOLUME:
            raise ValueError("minimum median dollar volume must be exactly Decimal('10000000')")

    @property
    def digest(self) -> str:
        return sha256(
            _canonical_bytes(
                {
                    "configuration_id": self.configuration_id,
                    "minimum_close": _decimal_text(self.minimum_close),
                    "minimum_median_dollar_volume": _decimal_text(
                        self.minimum_median_dollar_volume
                    ),
                    "momentum_lookback_sessions": self.momentum_lookback_sessions,
                    "momentum_threshold": _decimal_text(self.momentum_threshold),
                    "relative_volume_lookback_sessions": self.relative_volume_lookback_sessions,
                    "relative_volume_threshold": _decimal_text(self.relative_volume_threshold),
                }
            )
        ).hexdigest()


def canonical_screening_configurations() -> tuple[ScreeningConfiguration, ...]:
    """Return the immutable approved 3-by-2 sensitivity grid in canonical order."""
    return tuple(
        ScreeningConfiguration(
            f"momentum-{momentum_text}-rvol-{rvol_text}",
            _LOOKBACK,
            _LOOKBACK,
            momentum,
            relative_volume,
            _MINIMUM_CLOSE,
            _MINIMUM_MEDIAN_DOLLAR_VOLUME,
        )
        for momentum, momentum_text in (
            (Decimal("0"), "0"),
            (Decimal("0.05"), "0.05"),
            (Decimal("0.10"), "0.10"),
        )
        for relative_volume, rvol_text in (
            (Decimal("1"), "1"),
            (Decimal("1.25"), "1.25"),
        )
    )


@dataclass(frozen=True, slots=True)
class ScreeningObservation:
    """One Decimal close and integer volume in a complete 21-session screening window."""

    session_index: int
    close: Decimal
    volume: int

    def __post_init__(self) -> None:
        _integer(self.session_index, field="session_index")
        _decimal(self.close, field="close", positive=True)
        _integer(self.volume, field="volume")


@dataclass(frozen=True, slots=True)
class ScreeningInstrumentWindow:
    """Raw values required to calculate one instrument's momentum and relative volume."""

    instrument_id: InstrumentId
    observations: tuple[ScreeningObservation, ...]
    split_adjusted_start_close: Decimal

    def __post_init__(self) -> None:
        _instrument_id(self.instrument_id, field="instrument_id")
        if type(self.observations) is not tuple or not all(
            type(value) is ScreeningObservation for value in self.observations
        ):
            raise TypeError("observations must be a tuple of ScreeningObservation values")
        if len(self.observations) != _LOOKBACK + 1:
            raise ValueError("each screening window must contain exactly 21 sessions")
        indices = tuple(value.session_index for value in self.observations)
        if indices != tuple(range(indices[-1] - _LOOKBACK, indices[-1] + 1)):
            raise ValueError("screening observations must be consecutive and ordered")
        for observation in self.observations:
            observation.__post_init__()
        _decimal(self.split_adjusted_start_close, field="split_adjusted_start_close", positive=True)


@dataclass(frozen=True, slots=True)
class ScreeningCellInput:
    """All eligible raw windows for one approved fold/session cell."""

    fold_index: int
    session_index: int
    windows: tuple[ScreeningInstrumentWindow, ...]

    def __post_init__(self) -> None:
        _integer(self.fold_index, field="fold_index")
        _integer(self.session_index, field="session_index")
        if type(self.windows) is not tuple or not all(
            type(value) is ScreeningInstrumentWindow for value in self.windows
        ):
            raise TypeError("windows must be a tuple of ScreeningInstrumentWindow values")
        if len(self.windows) > _MAX_WINDOWS_PER_CELL:
            raise ValueError("screening cell exceeds its transport window limit")
        for window in self.windows:
            window.__post_init__()
        ids = tuple(value.instrument_id for value in self.windows)
        if ids != tuple(sorted(ids, key=lambda value: value.value)) or len(ids) != len(set(ids)):
            raise ValueError("screening windows must have unique, ordered instrument IDs")
        if any(
            window.observations[-1].session_index != self.session_index for window in self.windows
        ):
            raise ValueError("every screening window must end at the cell session")


@dataclass(frozen=True, slots=True)
class ScreeningIdentity:
    """All permanent identities bound to the engine-neutral screening case."""

    experiment_id: ExperimentId
    strategy: StrategyRef
    research_intake_digest: str
    research_validation_fingerprint: str
    source_snapshot_digest: str
    source_configuration_digest: str
    cost_policy_version: VersionRef
    cost_policy_digest: str
    split_policy_version: VersionRef
    split_policy_digest: str
    split_plan_digest: str
    pre_holdout_identity: str
    pre_holdout_digest: str
    knowledge_cutoffs: KnowledgeCutoffs

    def __post_init__(self) -> None:
        _identifier_text(
            self.experiment_id,
            expected_type=ExperimentId,
            field="experiment_id",
        )
        if type(self.strategy) is not StrategyRef:
            raise TypeError("strategy must be a StrategyRef")
        _identifier_text(
            self.strategy.strategy_id,
            expected_type=StrategyId,
            field="strategy_id",
        )
        _identifier_text(
            self.strategy.version,
            expected_type=VersionRef,
            field="strategy_version",
        )
        self.strategy.__post_init__()
        for value, field in (
            (self.research_intake_digest, "research_intake_digest"),
            (self.research_validation_fingerprint, "research_validation_fingerprint"),
            (self.source_snapshot_digest, "source_snapshot_digest"),
            (self.source_configuration_digest, "source_configuration_digest"),
            (self.cost_policy_digest, "cost_policy_digest"),
            (self.split_policy_digest, "split_policy_digest"),
            (self.split_plan_digest, "split_plan_digest"),
            (self.pre_holdout_identity, "pre_holdout_identity"),
            (self.pre_holdout_digest, "pre_holdout_digest"),
        ):
            _digest(value, field=field)
        for version, version_field in (
            (self.cost_policy_version, "cost_policy_version"),
            (self.split_policy_version, "split_policy_version"),
        ):
            _identifier_text(
                version,
                expected_type=VersionRef,
                field=version_field,
            )
        _cutoffs_payload(self.knowledge_cutoffs)

    def canonical_payload(self) -> dict[str, object]:
        return {
            "cost_policy_digest": self.cost_policy_digest,
            "cost_policy_version": self.cost_policy_version.value,
            "experiment_id": self.experiment_id.value,
            "knowledge_cutoffs": _cutoffs_payload(self.knowledge_cutoffs),
            "pre_holdout_digest": self.pre_holdout_digest,
            "pre_holdout_identity": self.pre_holdout_identity,
            "research_intake_digest": self.research_intake_digest,
            "research_validation_fingerprint": self.research_validation_fingerprint,
            "source_configuration_digest": self.source_configuration_digest,
            "source_snapshot_digest": self.source_snapshot_digest,
            "split_plan_digest": self.split_plan_digest,
            "split_policy_digest": self.split_policy_digest,
            "split_policy_version": self.split_policy_version.value,
            "strategy_id": self.strategy.strategy_id.value,
            "strategy_version": self.strategy.version.value,
        }


@dataclass(frozen=True, slots=True)
class ParameterScreeningCase:
    """Digest-bound sessions 0-44 input with exactly ten evaluation cells."""

    identity: ScreeningIdentity
    exported_session_indices: tuple[int, ...]
    configurations: tuple[ScreeningConfiguration, ...]
    cells: tuple[ScreeningCellInput, ...]

    def __post_init__(self) -> None:
        if type(self.identity) is not ScreeningIdentity:
            raise TypeError("identity must be a ScreeningIdentity")
        self.identity.__post_init__()
        if type(self.exported_session_indices) is not tuple or not all(
            type(value) is int for value in self.exported_session_indices
        ):
            raise TypeError("exported_session_indices must be a tuple of built-in integers")
        if self.exported_session_indices != tuple(range(45)):
            raise ValueError("screening may export exactly sessions 0-44 only")
        if type(self.configurations) is not tuple or not all(
            type(value) is ScreeningConfiguration for value in self.configurations
        ):
            raise TypeError("configurations must contain exact ScreeningConfiguration values")
        for configuration in self.configurations:
            configuration.__post_init__()
        if self.configurations != canonical_screening_configurations():
            raise ValueError("screening configurations must equal the exact six-case grid")
        if type(self.cells) is not tuple or not all(
            type(value) is ScreeningCellInput for value in self.cells
        ):
            raise TypeError("cells must be a tuple of ScreeningCellInput values")
        for cell in self.cells:
            cell.__post_init__()
        expected = tuple(
            (fold_index, session_index)
            for fold_index, sessions in _FOLD_SESSIONS
            for session_index in sessions
        )
        actual = tuple((value.fold_index, value.session_index) for value in self.cells)
        if actual != expected:
            raise ValueError("screening cells must cover folds 30-34 and 40-44 exactly once")

    def canonical_payload(self) -> dict[str, object]:
        self.__post_init__()
        return {
            "cells": [
                {
                    "fold_index": cell.fold_index,
                    "session_index": cell.session_index,
                    "windows": [
                        {
                            "instrument_id": window.instrument_id.value,
                            "observations": [
                                {
                                    "close": _decimal_text(observation.close),
                                    "session_index": observation.session_index,
                                    "volume": observation.volume,
                                }
                                for observation in window.observations
                            ],
                            "split_adjusted_start_close": _decimal_text(
                                window.split_adjusted_start_close
                            ),
                        }
                        for window in cell.windows
                    ],
                }
                for cell in self.cells
            ],
            "configuration_digests": [value.digest for value in self.configurations],
            "exported_session_indices": list(self.exported_session_indices),
            "identity": self.identity.canonical_payload(),
            "schema_version": _SCREENING_CASE_SCHEMA_VERSION,
        }

    @property
    def digest(self) -> str:
        return sha256(_canonical_bytes(self.canonical_payload())).hexdigest()


def parameter_screening_case_bytes(screening_case: ParameterScreeningCase) -> bytes:
    """Encode one exact case as bounded canonical ASCII JSON for the outward port."""
    if type(screening_case) is not ParameterScreeningCase:
        raise TypeError("screening_case must be an exact ParameterScreeningCase")
    content = _canonical_bytes(screening_case.canonical_payload())
    if len(content) > PARAMETER_SCREENING_CASE_MAX_BYTES:
        raise ValueError("screening case exceeds its byte limit")
    return content


@dataclass(frozen=True, slots=True)
class ScreeningCellEvidence:
    """Selected stable identities for one configuration/fold/session cell."""

    configuration_id: str
    fold_index: int
    session_index: int
    selected_instrument_ids: tuple[InstrumentId, ...]
    selected_count: int
    digest: str

    def __post_init__(self) -> None:
        _text(self.configuration_id, field="configuration_id")
        _integer(self.fold_index, field="fold_index")
        _integer(self.session_index, field="session_index")
        if type(self.selected_instrument_ids) is not tuple or not all(
            type(value) is InstrumentId for value in self.selected_instrument_ids
        ):
            raise TypeError("selected_instrument_ids must be a tuple of InstrumentId values")
        if len(self.selected_instrument_ids) > _MAX_SELECTED_INSTRUMENTS:
            raise ValueError("screening evidence exceeds its selected-instrument transport limit")
        for index, value in enumerate(self.selected_instrument_ids):
            _instrument_id(value, field=f"selected_instrument_ids[{index}]")
        if self.selected_instrument_ids != tuple(
            sorted(self.selected_instrument_ids, key=lambda value: value.value)
        ) or len(self.selected_instrument_ids) != len(set(self.selected_instrument_ids)):
            raise ValueError("selected instrument IDs must be unique and ordered")
        _integer(self.selected_count, field="selected_count")
        if self.selected_count != len(self.selected_instrument_ids):
            raise ValueError("selected_count must equal the selected ID count")
        _digest(self.digest, field="digest")
        if self.digest != _screening_cell_digest(
            self.configuration_id,
            self.fold_index,
            self.session_index,
            self.selected_instrument_ids,
        ):
            raise ValueError("screening cell digest does not match its selected identities")


@dataclass(frozen=True, slots=True)
class ScreeningSensitivityEvidence:
    """Integer all-grid intersection and union counts for one fold/session."""

    fold_index: int
    session_index: int
    intersection_count: int
    union_count: int
    digest: str

    def __post_init__(self) -> None:
        _integer(self.fold_index, field="fold_index")
        _integer(self.session_index, field="session_index")
        _integer(self.intersection_count, field="intersection_count")
        _integer(self.union_count, field="union_count")
        if self.intersection_count > _MAX_SELECTED_INSTRUMENTS:
            raise ValueError("intersection_count exceeds its screening evidence transport limit")
        if self.union_count > _MAX_SELECTED_INSTRUMENTS:
            raise ValueError("union_count exceeds its screening evidence transport limit")
        if self.intersection_count > self.union_count:
            raise ValueError("intersection_count must not exceed union_count")
        _digest(self.digest, field="digest")
        expected = sha256(
            _canonical_bytes(
                {
                    "fold_index": self.fold_index,
                    "intersection_count": self.intersection_count,
                    "session_index": self.session_index,
                    "union_count": self.union_count,
                }
            )
        ).hexdigest()
        if self.digest != expected:
            raise ValueError("sensitivity digest does not match its integer counts")


@dataclass(frozen=True, slots=True)
class ParameterScreeningEvidence:
    """Canonical screening evidence containing no financial-performance fields."""

    case_digest: str
    cells: tuple[ScreeningCellEvidence, ...]
    sensitivity: tuple[ScreeningSensitivityEvidence, ...]
    digest: str

    def __post_init__(self) -> None:
        _digest(self.case_digest, field="case_digest")
        if type(self.cells) is not tuple or not all(
            type(value) is ScreeningCellEvidence for value in self.cells
        ):
            raise TypeError("cells must be a tuple of ScreeningCellEvidence values")
        for cell in self.cells:
            cell.__post_init__()
        expected_cells = tuple(
            (configuration.configuration_id, fold_index, session_index)
            for configuration in canonical_screening_configurations()
            for fold_index, sessions in _FOLD_SESSIONS
            for session_index in sessions
        )
        actual_cells = tuple(
            (value.configuration_id, value.fold_index, value.session_index) for value in self.cells
        )
        if actual_cells != expected_cells:
            raise ValueError("evidence must contain every configuration/fold/session cell once")
        if type(self.sensitivity) is not tuple or not all(
            type(value) is ScreeningSensitivityEvidence for value in self.sensitivity
        ):
            raise TypeError("sensitivity must contain ScreeningSensitivityEvidence values")
        for value in self.sensitivity:
            value.__post_init__()
        expected_sensitivity = tuple(
            (fold_index, session_index)
            for fold_index, sessions in _FOLD_SESSIONS
            for session_index in sessions
        )
        if (
            tuple((value.fold_index, value.session_index) for value in self.sensitivity)
            != expected_sensitivity
        ):
            raise ValueError("sensitivity must contain every fold/session cell once")
        _digest(self.digest, field="digest")
        if self.digest != _screening_evidence_digest(
            self.case_digest, self.cells, self.sensitivity
        ):
            raise ValueError("screening evidence digest changed")


def _screening_cell_digest(
    configuration_id: str,
    fold_index: int,
    session_index: int,
    selected_ids: tuple[InstrumentId, ...],
) -> str:
    if type(selected_ids) is not tuple:
        raise TypeError("selected_ids must be an exact tuple")
    for index, value in enumerate(selected_ids):
        _instrument_id(value, field=f"selected_ids[{index}]")
    return sha256(
        _canonical_bytes(
            {
                "configuration_id": configuration_id,
                "fold_index": fold_index,
                "selected_count": len(selected_ids),
                "selected_instrument_ids": [value.value for value in selected_ids],
                "session_index": session_index,
            }
        )
    ).hexdigest()


def make_screening_cell_evidence(
    configuration_id: str,
    fold_index: int,
    session_index: int,
    selected_ids: tuple[InstrumentId, ...],
) -> ScreeningCellEvidence:
    """Construct one canonical output cell from already ordered stable identities."""
    if type(selected_ids) is not tuple or not all(
        type(value) is InstrumentId for value in selected_ids
    ):
        raise TypeError("selected_ids must contain exact InstrumentId values")
    for index, value in enumerate(selected_ids):
        _instrument_id(value, field=f"selected_ids[{index}]")
    return ScreeningCellEvidence(
        configuration_id,
        fold_index,
        session_index,
        selected_ids,
        len(selected_ids),
        _screening_cell_digest(configuration_id, fold_index, session_index, selected_ids),
    )


def _screening_evidence_payload(
    case_digest: str,
    cells: tuple[ScreeningCellEvidence, ...],
    sensitivity: tuple[ScreeningSensitivityEvidence, ...],
) -> dict[str, Any]:
    return {
        "case_digest": case_digest,
        "cells": [
            {
                "configuration_id": cell.configuration_id,
                "digest": cell.digest,
                "fold_index": cell.fold_index,
                "selected_count": cell.selected_count,
                "selected_instrument_ids": [value.value for value in cell.selected_instrument_ids],
                "session_index": cell.session_index,
            }
            for cell in cells
        ],
        "schema_version": _SCREENING_EVIDENCE_SCHEMA_VERSION,
        "sensitivity": [
            {
                "digest": value.digest,
                "fold_index": value.fold_index,
                "intersection_count": value.intersection_count,
                "session_index": value.session_index,
                "union_count": value.union_count,
            }
            for value in sensitivity
        ],
    }


def _screening_evidence_digest(
    case_digest: str,
    cells: tuple[ScreeningCellEvidence, ...],
    sensitivity: tuple[ScreeningSensitivityEvidence, ...],
) -> str:
    return sha256(
        _canonical_bytes(_screening_evidence_payload(case_digest, cells, sensitivity))
    ).hexdigest()


def make_parameter_screening_evidence(
    case_digest: str,
    cells: tuple[ScreeningCellEvidence, ...],
) -> ParameterScreeningEvidence:
    """Add only integer intersection/union sensitivity counts and canonical digests."""
    if type(cells) is not tuple or not all(type(value) is ScreeningCellEvidence for value in cells):
        raise TypeError("cells must contain exact ScreeningCellEvidence values")
    for cell in cells:
        if type(cell.selected_instrument_ids) is not tuple:
            raise TypeError("selected_instrument_ids must be an exact tuple")
        cell.__post_init__()
    sensitivity: list[ScreeningSensitivityEvidence] = []
    for fold_index, sessions in _FOLD_SESSIONS:
        for session_index in sessions:
            matching = tuple(
                frozenset(cell.selected_instrument_ids)
                for cell in cells
                if cell.fold_index == fold_index and cell.session_index == session_index
            )
            if len(matching) != len(canonical_screening_configurations()):
                raise ValueError("cannot calculate sensitivity from incomplete screening cells")
            intersection = set(matching[0])
            union: set[InstrumentId] = set()
            for selected in matching:
                intersection.intersection_update(selected)
                union.update(selected)
            payload = {
                "fold_index": fold_index,
                "intersection_count": len(intersection),
                "session_index": session_index,
                "union_count": len(union),
            }
            sensitivity.append(
                ScreeningSensitivityEvidence(
                    fold_index,
                    session_index,
                    len(intersection),
                    len(union),
                    sha256(_canonical_bytes(payload)).hexdigest(),
                )
            )
    sensitivity_tuple = tuple(sensitivity)
    return ParameterScreeningEvidence(
        case_digest,
        cells,
        sensitivity_tuple,
        _screening_evidence_digest(case_digest, cells, sensitivity_tuple),
    )


def parameter_screening_evidence_bytes(evidence: ParameterScreeningEvidence) -> bytes:
    """Return the only canonical outward screening-evidence representation."""
    if type(evidence) is not ParameterScreeningEvidence:
        raise TypeError("evidence must be an exact ParameterScreeningEvidence")
    evidence.__post_init__()
    content = _canonical_bytes(
        _screening_evidence_payload(evidence.case_digest, evidence.cells, evidence.sensitivity)
    )
    if len(content) > PARAMETER_SCREENING_EVIDENCE_MAX_BYTES:
        raise ValueError("screening evidence exceeds its byte limit")
    return content


def _json_object(
    value: object,
    *,
    field: str,
    keys: frozenset[str],
) -> dict[str, object]:
    if type(value) is not dict:
        raise TypeError(f"{field} must be a built-in JSON object")
    payload = cast(dict[object, object], value)
    if any(type(key) is not str for key in payload):
        raise TypeError(f"{field} keys must be built-in strings")
    if frozenset(cast(str, key) for key in payload) != keys:
        raise ValueError(f"{field} has missing or unexpected fields")
    return cast(dict[str, object], payload)


def _json_list(
    value: object,
    *,
    field: str,
    maximum_items: int | None = None,
    exact_items: int | None = None,
) -> list[object]:
    if type(value) is not list:
        raise TypeError(f"{field} must be a built-in JSON list")
    result = cast(list[object], value)
    if maximum_items is not None and len(result) > maximum_items:
        raise ValueError(f"{field} exceeds its item limit")
    if exact_items is not None and len(result) != exact_items:
        raise ValueError(f"{field} must contain exactly {exact_items} items")
    return result


def _json_string(value: object, *, field: str) -> str:
    if type(value) is not str:
        raise TypeError(f"{field} must be a built-in JSON string")
    result = value
    if not result or len(result) > _MAX_JSON_TEXT_CHARACTERS:
        raise ValueError(f"{field} has a prohibited text length")
    if any(ord(character) < 0x20 or 0xD800 <= ord(character) <= 0xDFFF for character in result):
        raise ValueError(f"{field} contains a prohibited character")
    return result


def _json_integer(
    value: object,
    *,
    field: str,
    minimum: int = 0,
    maximum: int = _MAX_JSON_INTEGER,
) -> int:
    if type(value) is not int:
        raise TypeError(f"{field} must be a built-in JSON integer")
    if not minimum <= value <= maximum:
        raise ValueError(f"{field} is outside its integer bound")
    return value


def _json_decimal(value: object, *, field: str, positive: bool = True) -> Decimal:
    text = _json_string(value, field=field)
    if _CANONICAL_DECIMAL_TEXT.fullmatch(text) is None:
        raise ValueError(f"{field} is not a bounded canonical decimal")
    result = Decimal(text)
    if _decimal_text(result) != text:
        raise ValueError(f"{field} is not a canonical decimal")
    if positive and result <= 0:
        raise ValueError(f"{field} must be greater than zero")
    if result.copy_abs() > _MAX_DECIMAL_ABSOLUTE_VALUE:
        raise ValueError(f"{field} exceeds its decimal bound")
    return result


def _json_timestamp(value: object, *, field: str) -> UtcTimestamp:
    text = _json_string(value, field=field)
    if not text.endswith("Z"):
        raise ValueError(f"{field} must use canonical UTC notation")
    try:
        parsed = datetime.fromisoformat(f"{text[:-1]}+00:00")
    except ValueError as error:
        raise ValueError(f"{field} is not a valid UTC timestamp") from error
    result = UtcTimestamp(parsed)
    if _timestamp_text(result) != text:
        raise ValueError(f"{field} is not a canonical UTC timestamp")
    return result


def parameter_screening_case_from_bytes(content: bytes) -> ParameterScreeningCase:
    """Strictly reconstruct one bounded canonical port input without permissive coercion."""
    decoded = _strict_json_bytes(
        content,
        field="screening case",
        maximum_bytes=PARAMETER_SCREENING_CASE_MAX_BYTES,
    )
    try:
        payload = _json_object(
            decoded,
            field="screening case",
            keys=frozenset(
                {
                    "cells",
                    "configuration_digests",
                    "exported_session_indices",
                    "identity",
                    "schema_version",
                }
            ),
        )
        if _json_string(payload["schema_version"], field="schema_version") != (
            _SCREENING_CASE_SCHEMA_VERSION
        ):
            raise ValueError("screening case has an unsupported schema version")

        identity_payload = _json_object(
            payload["identity"],
            field="identity",
            keys=frozenset(
                {
                    "cost_policy_digest",
                    "cost_policy_version",
                    "experiment_id",
                    "knowledge_cutoffs",
                    "pre_holdout_digest",
                    "pre_holdout_identity",
                    "research_intake_digest",
                    "research_validation_fingerprint",
                    "source_configuration_digest",
                    "source_snapshot_digest",
                    "split_plan_digest",
                    "split_policy_digest",
                    "split_policy_version",
                    "strategy_id",
                    "strategy_version",
                }
            ),
        )
        cutoff_payload = _json_object(
            identity_payload["knowledge_cutoffs"],
            field="identity.knowledge_cutoffs",
            keys=frozenset(
                {
                    "local_ingestion",
                    "normalized_parsing",
                    "recording",
                    "revision_availability",
                    "source_availability",
                }
            ),
        )
        identity = ScreeningIdentity(
            ExperimentId(_json_string(identity_payload["experiment_id"], field="experiment_id")),
            StrategyRef(
                StrategyId(_json_string(identity_payload["strategy_id"], field="strategy_id")),
                VersionRef(
                    _json_string(identity_payload["strategy_version"], field="strategy_version")
                ),
            ),
            _json_string(
                identity_payload["research_intake_digest"], field="research_intake_digest"
            ),
            _json_string(
                identity_payload["research_validation_fingerprint"],
                field="research_validation_fingerprint",
            ),
            _json_string(
                identity_payload["source_snapshot_digest"], field="source_snapshot_digest"
            ),
            _json_string(
                identity_payload["source_configuration_digest"],
                field="source_configuration_digest",
            ),
            VersionRef(
                _json_string(identity_payload["cost_policy_version"], field="cost_policy_version")
            ),
            _json_string(identity_payload["cost_policy_digest"], field="cost_policy_digest"),
            VersionRef(
                _json_string(identity_payload["split_policy_version"], field="split_policy_version")
            ),
            _json_string(identity_payload["split_policy_digest"], field="split_policy_digest"),
            _json_string(identity_payload["split_plan_digest"], field="split_plan_digest"),
            _json_string(identity_payload["pre_holdout_identity"], field="pre_holdout_identity"),
            _json_string(identity_payload["pre_holdout_digest"], field="pre_holdout_digest"),
            KnowledgeCutoffs(
                _json_timestamp(
                    cutoff_payload["source_availability"],
                    field="knowledge_cutoffs.source_availability",
                ),
                _json_timestamp(
                    cutoff_payload["local_ingestion"],
                    field="knowledge_cutoffs.local_ingestion",
                ),
                _json_timestamp(
                    cutoff_payload["revision_availability"],
                    field="knowledge_cutoffs.revision_availability",
                ),
                _json_timestamp(
                    cutoff_payload["normalized_parsing"],
                    field="knowledge_cutoffs.normalized_parsing",
                ),
                _json_timestamp(
                    cutoff_payload["recording"],
                    field="knowledge_cutoffs.recording",
                ),
            ),
        )

        configuration_digests = tuple(
            _json_string(value, field=f"configuration_digests[{index}]")
            for index, value in enumerate(
                _json_list(
                    payload["configuration_digests"],
                    field="configuration_digests",
                    exact_items=6,
                )
            )
        )
        configurations = canonical_screening_configurations()
        if configuration_digests != tuple(value.digest for value in configurations):
            raise ValueError("screening case configuration digests do not match the exact grid")
        exported_session_indices = tuple(
            _json_integer(value, field=f"exported_session_indices[{index}]", maximum=44)
            for index, value in enumerate(
                _json_list(
                    payload["exported_session_indices"],
                    field="exported_session_indices",
                    exact_items=45,
                )
            )
        )

        cells: list[ScreeningCellInput] = []
        for cell_index, cell_value in enumerate(
            _json_list(payload["cells"], field="cells", exact_items=10)
        ):
            cell_payload = _json_object(
                cell_value,
                field=f"cells[{cell_index}]",
                keys=frozenset({"fold_index", "session_index", "windows"}),
            )
            fold_index = _json_integer(
                cell_payload["fold_index"], field=f"cells[{cell_index}].fold_index", maximum=1
            )
            session_index = _json_integer(
                cell_payload["session_index"],
                field=f"cells[{cell_index}].session_index",
                maximum=44,
            )
            windows: list[ScreeningInstrumentWindow] = []
            for window_index, window_value in enumerate(
                _json_list(
                    cell_payload["windows"],
                    field=f"cells[{cell_index}].windows",
                    maximum_items=_MAX_WINDOWS_PER_CELL,
                )
            ):
                window_payload = _json_object(
                    window_value,
                    field=f"cells[{cell_index}].windows[{window_index}]",
                    keys=frozenset({"instrument_id", "observations", "split_adjusted_start_close"}),
                )
                observations: list[ScreeningObservation] = []
                for observation_index, observation_value in enumerate(
                    _json_list(
                        window_payload["observations"],
                        field=(f"cells[{cell_index}].windows[{window_index}].observations"),
                        exact_items=21,
                    )
                ):
                    observation_payload = _json_object(
                        observation_value,
                        field=(
                            f"cells[{cell_index}].windows[{window_index}]"
                            f".observations[{observation_index}]"
                        ),
                        keys=frozenset({"close", "session_index", "volume"}),
                    )
                    observations.append(
                        ScreeningObservation(
                            _json_integer(
                                observation_payload["session_index"],
                                field="observation.session_index",
                                maximum=44,
                            ),
                            _json_decimal(observation_payload["close"], field="observation.close"),
                            _json_integer(
                                observation_payload["volume"], field="observation.volume"
                            ),
                        )
                    )
                windows.append(
                    ScreeningInstrumentWindow(
                        InstrumentId(
                            _json_string(
                                window_payload["instrument_id"], field="window.instrument_id"
                            )
                        ),
                        tuple(observations),
                        _json_decimal(
                            window_payload["split_adjusted_start_close"],
                            field="window.split_adjusted_start_close",
                        ),
                    )
                )
            cells.append(ScreeningCellInput(fold_index, session_index, tuple(windows)))

        screening_case = ParameterScreeningCase(
            identity,
            exported_session_indices,
            configurations,
            tuple(cells),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("screening case fails exact typed reconstruction") from error
    if parameter_screening_case_bytes(screening_case) != content:
        raise ValueError("screening case is not canonical")
    return screening_case


def parameter_screening_evidence_from_bytes(content: bytes) -> ParameterScreeningEvidence:
    """Strictly decode the exact canonical immutable screening-evidence boundary."""
    decoded = _strict_json_bytes(
        content,
        field="screening evidence",
        maximum_bytes=PARAMETER_SCREENING_EVIDENCE_MAX_BYTES,
    )

    try:
        payload = _json_object(
            decoded,
            field="screening evidence",
            keys=frozenset({"case_digest", "cells", "schema_version", "sensitivity"}),
        )
        schema_version = _json_string(payload["schema_version"], field="schema_version")
        if schema_version != _SCREENING_EVIDENCE_SCHEMA_VERSION:
            raise ValueError("screening evidence has an unsupported schema version")
        case_digest = _json_string(payload["case_digest"], field="case_digest")

        cells = tuple(
            ScreeningCellEvidence(
                _json_string(cell["configuration_id"], field=f"cells[{index}].configuration_id"),
                _json_integer(cell["fold_index"], field=f"cells[{index}].fold_index", maximum=1),
                _json_integer(
                    cell["session_index"], field=f"cells[{index}].session_index", maximum=44
                ),
                tuple(
                    InstrumentId(
                        _json_string(
                            instrument_id,
                            field=f"cells[{index}].selected_instrument_ids[{id_index}]",
                        )
                    )
                    for id_index, instrument_id in enumerate(
                        _json_list(
                            cell["selected_instrument_ids"],
                            field=f"cells[{index}].selected_instrument_ids",
                            maximum_items=_MAX_SELECTED_INSTRUMENTS,
                        )
                    )
                ),
                _json_integer(
                    cell["selected_count"],
                    field=f"cells[{index}].selected_count",
                    maximum=_MAX_SELECTED_INSTRUMENTS,
                ),
                _json_string(cell["digest"], field=f"cells[{index}].digest"),
            )
            for index, value in enumerate(
                _json_list(payload["cells"], field="cells", exact_items=60)
            )
            for cell in (
                _json_object(
                    value,
                    field=f"cells[{index}]",
                    keys=frozenset(
                        {
                            "configuration_id",
                            "digest",
                            "fold_index",
                            "selected_count",
                            "selected_instrument_ids",
                            "session_index",
                        }
                    ),
                ),
            )
        )
        sensitivity = tuple(
            ScreeningSensitivityEvidence(
                _json_integer(
                    value_payload["fold_index"],
                    field=f"sensitivity[{index}].fold_index",
                    maximum=1,
                ),
                _json_integer(
                    value_payload["session_index"],
                    field=f"sensitivity[{index}].session_index",
                    maximum=44,
                ),
                _json_integer(
                    value_payload["intersection_count"],
                    field=f"sensitivity[{index}].intersection_count",
                    maximum=_MAX_SELECTED_INSTRUMENTS,
                ),
                _json_integer(
                    value_payload["union_count"],
                    field=f"sensitivity[{index}].union_count",
                    maximum=_MAX_SELECTED_INSTRUMENTS,
                ),
                _json_string(value_payload["digest"], field=f"sensitivity[{index}].digest"),
            )
            for index, value in enumerate(
                _json_list(payload["sensitivity"], field="sensitivity", exact_items=10)
            )
            for value_payload in (
                _json_object(
                    value,
                    field=f"sensitivity[{index}]",
                    keys=frozenset(
                        {
                            "digest",
                            "fold_index",
                            "intersection_count",
                            "session_index",
                            "union_count",
                        }
                    ),
                ),
            )
        )
        evidence = ParameterScreeningEvidence(
            case_digest,
            cells,
            sensitivity,
            _screening_evidence_digest(case_digest, cells, sensitivity),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("screening evidence fails exact typed reconstruction") from error
    if parameter_screening_evidence_bytes(evidence) != content:
        raise ValueError("screening evidence is not canonical")
    return evidence


def _median_decimal(values: tuple[Decimal, ...]) -> Decimal:
    if not values:
        raise ValueError("median input must not be empty")
    ordered = tuple(sorted(values))
    midpoint = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[midpoint]
    return (ordered[midpoint - 1] + ordered[midpoint]) / Decimal(2)


def _median_dollar_volume_at_least(
    observations: tuple[ScreeningObservation, ...],
    threshold: Decimal,
) -> bool:
    """Compare the exact median dollar volume without a rounding-prone division."""
    if not observations:
        raise ValueError("median dollar-volume input must not be empty")
    with localcontext(_exact_liquidity_decimal_context()):
        ordered = tuple(
            sorted(
                _finite_authoritative_result(
                    observation.close * Decimal(observation.volume),
                    field="dollar-volume observation",
                )
                for observation in observations
            )
        )
        midpoint = len(ordered) // 2
        if len(ordered) % 2:
            return ordered[midpoint] >= threshold
        median_numerator = _finite_authoritative_result(
            ordered[midpoint - 1] + ordered[midpoint],
            field="median dollar-volume numerator",
        )
        doubled_threshold = _finite_authoritative_result(
            threshold * Decimal(2),
            field="doubled median dollar-volume threshold",
        )
        return median_numerator >= doubled_threshold


def decimal_parameter_screening(case: ParameterScreeningCase) -> ParameterScreeningEvidence:
    """Independently calculate every selection using Decimal-only core arithmetic."""
    if type(case) is not ParameterScreeningCase:
        raise TypeError("case must be an exact ParameterScreeningCase")
    case.__post_init__()
    case_digest = case.digest
    cells: list[ScreeningCellEvidence] = []
    by_key = {(cell.fold_index, cell.session_index): cell for cell in case.cells}
    try:
        with localcontext(parameter_screening_decimal_context()):
            for configuration in case.configurations:
                for fold_index, sessions in _FOLD_SESSIONS:
                    for session_index in sessions:
                        selected: list[InstrumentId] = []
                        for window in by_key[(fold_index, session_index)].windows:
                            prior = window.observations[:-1]
                            current = window.observations[-1]
                            median_volume = _finite_authoritative_result(
                                _median_decimal(tuple(Decimal(value.volume) for value in prior)),
                                field="median volume",
                            )
                            passes_liquidity_gate = _median_dollar_volume_at_least(
                                prior,
                                configuration.minimum_median_dollar_volume,
                            )
                            if median_volume <= 0:
                                continue
                            momentum = _finite_authoritative_result(
                                _finite_authoritative_result(
                                    current.close / window.split_adjusted_start_close,
                                    field="momentum ratio",
                                )
                                - Decimal(1),
                                field="momentum",
                            )
                            relative_volume = _finite_authoritative_result(
                                Decimal(current.volume) / median_volume,
                                field="relative volume",
                            )
                            if (
                                current.close >= configuration.minimum_close
                                and passes_liquidity_gate
                                and momentum >= configuration.momentum_threshold
                                and relative_volume >= configuration.relative_volume_threshold
                            ):
                                selected.append(InstrumentId(window.instrument_id.value))
                        selected_ids = tuple(sorted(selected, key=lambda value: value.value))
                        cells.append(
                            make_screening_cell_evidence(
                                configuration.configuration_id,
                                fold_index,
                                session_index,
                                selected_ids,
                            )
                        )
    except DecimalException as error:
        raise ValueError(
            "authoritative screening arithmetic must remain finite and valid"
        ) from error
    if case.digest != case_digest:
        raise ValueError("screening case changed during Decimal calculation")
    return make_parameter_screening_evidence(case_digest, tuple(cells))
