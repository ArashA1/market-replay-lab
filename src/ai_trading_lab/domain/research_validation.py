"""Framework-independent reproducible research-validation contracts.

These contracts partition immutable historical observations and seal an untouched holdout.  They
do not calculate strategy results, classify candidates, recommend trades, or enable execution.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from typing import Any, cast

from ai_trading_lab.domain.data import KnowledgeCutoffs
from ai_trading_lab.domain.financial import CurrencyCode
from ai_trading_lab.domain.identifiers import ExperimentId, InstrumentId, VersionRef
from ai_trading_lab.domain.strategies import StrategyRef
from ai_trading_lab.domain.temporal import UtcTimestamp

_SHA256_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
type ConfigurationScalar = str | bool | int | Decimal


def _require_text(value: object, *, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if not value or value != value.strip():
        raise ValueError(f"{field} must be non-empty and contain no surrounding whitespace")
    return value


def _require_digest(value: object, *, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if _SHA256_DIGEST.fullmatch(value) is None:
        raise ValueError(f"{field} must be a lowercase SHA-256 hexadecimal digest")
    return value


def _require_integer(value: object, *, field: str, positive: bool = True) -> int:
    if type(value) is not int:
        raise TypeError(f"{field} must be a built-in integer")
    if positive and value <= 0:
        raise ValueError(f"{field} must be greater than zero")
    if not positive and value < 0:
        raise ValueError(f"{field} must not be negative")
    return value


def _require_decimal(value: object, *, field: str) -> Decimal:
    if not isinstance(value, Decimal):
        raise TypeError(f"{field} must be a Decimal")
    if not value.is_finite():
        raise ValueError(f"{field} must be finite")
    if value < 0:
        raise ValueError(f"{field} must not be negative")
    return value


def _canonical_decimal(value: Decimal) -> str:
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


def _canonical_timestamp(value: UtcTimestamp) -> str:
    return value.value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _cutoffs_payload(cutoffs: KnowledgeCutoffs) -> dict[str, str]:
    return {
        "local_ingestion": _canonical_timestamp(cutoffs.local_ingestion_cutoff),
        "normalized_parsing": _canonical_timestamp(cutoffs.normalized_parsing_cutoff),
        "recording": _canonical_timestamp(cutoffs.recording_cutoff),
        "revision_availability": _canonical_timestamp(cutoffs.revision_availability_cutoff),
        "source_availability": _canonical_timestamp(cutoffs.source_availability_cutoff),
    }


def _canonical_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
        "ascii"
    )


def _digest_payload(payload: dict[str, Any]) -> str:
    return sha256(_canonical_bytes(payload)).hexdigest()


@dataclass(frozen=True, slots=True)
class ConfigurationParameter:
    """One explicitly typed configuration scalar; binary floats are never admitted."""

    name: str
    value: ConfigurationScalar

    def __post_init__(self) -> None:
        _require_text(self.name, field="name")
        if type(self.value) in (str, bool, int):
            return
        if isinstance(self.value, Decimal):
            if not self.value.is_finite():
                raise ValueError("configuration Decimal values must be finite")
            return
        raise TypeError("configuration values must be str, bool, built-in int, or Decimal")

    def canonical_payload(self) -> dict[str, object]:
        """Return a type-tagged payload so distinct scalar types never collide."""
        if type(self.value) is str:
            return {"name": self.name, "type": "string", "value": self.value}
        if type(self.value) is bool:
            return {"name": self.name, "type": "boolean", "value": self.value}
        if type(self.value) is int:
            return {"name": self.name, "type": "integer", "value": self.value}
        if isinstance(self.value, Decimal):
            return {
                "name": self.name,
                "type": "decimal",
                "value": _canonical_decimal(self.value),
            }
        raise TypeError("configuration value changed after construction")


@dataclass(frozen=True, slots=True)
class CanonicalConfiguration:
    """Versioned, sorted, unique, type-preserving research configuration."""

    version: VersionRef
    parameters: tuple[ConfigurationParameter, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.version, VersionRef):
            raise TypeError("version must be a VersionRef")
        if not isinstance(self.parameters, tuple) or not all(
            isinstance(parameter, ConfigurationParameter) for parameter in self.parameters
        ):
            raise TypeError("parameters must be a tuple of ConfigurationParameter values")
        if not self.parameters:
            raise ValueError("parameters must not be empty")
        names = tuple(parameter.name for parameter in self.parameters)
        if len(names) != len(set(names)):
            raise ValueError("configuration parameter names must be unique")
        object.__setattr__(
            self, "parameters", tuple(sorted(self.parameters, key=lambda item: item.name))
        )

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(
            {
                "parameters": [parameter.canonical_payload() for parameter in self.parameters],
                "version": self.version.value,
            }
        )

    @property
    def digest(self) -> str:
        return sha256(self.canonical_bytes()).hexdigest()


@dataclass(frozen=True, slots=True)
class ResearchCostPolicy:
    """Versioned finite Decimal research-cost assumptions, without simulating a fill."""

    version: VersionRef
    currency: CurrencyCode
    proportional_rate: Decimal
    fixed_cost: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.version, VersionRef):
            raise TypeError("version must be a VersionRef")
        if not isinstance(self.currency, CurrencyCode):
            raise TypeError("currency must be a CurrencyCode")
        _require_decimal(self.proportional_rate, field="proportional_rate")
        _require_decimal(self.fixed_cost, field="fixed_cost")

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(
            {
                "currency": self.currency.value,
                "fixed_cost": _canonical_decimal(self.fixed_cost),
                "proportional_rate": _canonical_decimal(self.proportional_rate),
                "version": self.version.value,
            }
        )

    @property
    def digest(self) -> str:
        return sha256(self.canonical_bytes()).hexdigest()


@dataclass(frozen=True, slots=True)
class WalkForwardSplitPolicy:
    """Versioned expanding-window split policy with explicit leakage boundaries."""

    version: VersionRef
    train_sessions: int
    validation_sessions: int
    step_sessions: int
    purge_sessions: int
    embargo_sessions: int
    holdout_sessions: int
    label_horizon_sessions: int

    def __post_init__(self) -> None:
        if not isinstance(self.version, VersionRef):
            raise TypeError("version must be a VersionRef")
        for value, field in (
            (self.train_sessions, "train_sessions"),
            (self.validation_sessions, "validation_sessions"),
            (self.step_sessions, "step_sessions"),
            (self.purge_sessions, "purge_sessions"),
            (self.embargo_sessions, "embargo_sessions"),
            (self.holdout_sessions, "holdout_sessions"),
            (self.label_horizon_sessions, "label_horizon_sessions"),
        ):
            _require_integer(value, field=field)
        if self.purge_sessions < self.label_horizon_sessions:
            raise ValueError("purge_sessions must cover the complete label horizon")
        if self.embargo_sessions < self.label_horizon_sessions:
            raise ValueError("embargo_sessions must cover the complete label horizon")
        if self.step_sessions < self.validation_sessions + self.embargo_sessions:
            raise ValueError("step_sessions must begin the next validation after the embargo")
        if self.step_sessions > self.validation_sessions + self.purge_sessions:
            raise ValueError("step_sessions would leak an earlier embargo into later training")

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(
            {
                "embargo_sessions": self.embargo_sessions,
                "holdout_sessions": self.holdout_sessions,
                "label_horizon_sessions": self.label_horizon_sessions,
                "purge_sessions": self.purge_sessions,
                "step_sessions": self.step_sessions,
                "train_sessions": self.train_sessions,
                "validation_sessions": self.validation_sessions,
                "version": self.version.value,
            }
        )

    @property
    def digest(self) -> str:
        return sha256(self.canonical_bytes()).hexdigest()


@dataclass(frozen=True, slots=True)
class SessionRange:
    """Inclusive indices into one canonical ordered session tuple."""

    start: int
    end: int

    def __post_init__(self) -> None:
        _require_integer(self.start, field="start", positive=False)
        _require_integer(self.end, field="end", positive=False)
        if self.end < self.start:
            raise ValueError("end must not be before start")

    @property
    def length(self) -> int:
        return self.end - self.start + 1


@dataclass(frozen=True, slots=True)
class WalkForwardFold:
    """One expanding train/purge/validation/embargo partition."""

    fold_index: int
    train: SessionRange
    purge: SessionRange
    validation: SessionRange
    embargo: SessionRange

    def __post_init__(self) -> None:
        _require_integer(self.fold_index, field="fold_index", positive=False)
        if not all(
            isinstance(value, SessionRange)
            for value in (self.train, self.purge, self.validation, self.embargo)
        ):
            raise TypeError("fold partitions must be SessionRange values")
        if self.train.end + 1 != self.purge.start:
            raise ValueError("train and purge must be contiguous")
        if self.purge.end + 1 != self.validation.start:
            raise ValueError("purge and validation must be contiguous")
        if self.validation.end + 1 != self.embargo.start:
            raise ValueError("validation and embargo must be contiguous")


@dataclass(frozen=True, slots=True)
class WalkForwardPlan:
    """Complete deterministic walk-forward plan ending in a purged untouched holdout."""

    policy: WalkForwardSplitPolicy
    total_sessions: int
    folds: tuple[WalkForwardFold, ...]
    holdout_purge: SessionRange
    untouched_holdout: SessionRange

    def __post_init__(self) -> None:
        if not isinstance(self.policy, WalkForwardSplitPolicy):
            raise TypeError("policy must be a WalkForwardSplitPolicy")
        _require_integer(self.total_sessions, field="total_sessions")
        if (
            not isinstance(self.folds, tuple)
            or not self.folds
            or not all(isinstance(fold, WalkForwardFold) for fold in self.folds)
        ):
            raise TypeError("folds must be a non-empty tuple of WalkForwardFold values")
        if not isinstance(self.holdout_purge, SessionRange):
            raise TypeError("holdout_purge must be a SessionRange")
        if not isinstance(self.untouched_holdout, SessionRange):
            raise TypeError("untouched_holdout must be a SessionRange")
        if self.untouched_holdout.end != self.total_sessions - 1:
            raise ValueError("untouched holdout must end at the final canonical session")
        if self.holdout_purge.end + 1 != self.untouched_holdout.start:
            raise ValueError("holdout purge must immediately precede the untouched holdout")
        if self.holdout_purge.length != self.policy.purge_sessions:
            raise ValueError("holdout purge length must match the split policy")
        if self.untouched_holdout.length != self.policy.holdout_sessions:
            raise ValueError("untouched holdout length must match the split policy")
        for index, fold in enumerate(self.folds):
            if fold.fold_index != index:
                raise ValueError("fold indices must be consecutive and canonical")
            if fold.train.start != 0:
                raise ValueError("walk-forward training windows must expand from session zero")
            if fold.purge.length != self.policy.purge_sessions:
                raise ValueError("fold purge length must match the split policy")
            if fold.validation.length != self.policy.validation_sessions:
                raise ValueError("validation length must match the split policy")
            if fold.embargo.length != self.policy.embargo_sessions:
                raise ValueError("embargo length must match the split policy")
            if index == 0 and fold.train.length != self.policy.train_sessions:
                raise ValueError("the first train length must match the split policy")
            if index:
                previous = self.folds[index - 1]
                if fold.validation.start - previous.validation.start != self.policy.step_sessions:
                    raise ValueError("validation starts must advance by the configured step")
                if fold.train.end >= previous.embargo.start:
                    raise ValueError("an earlier embargo must never enter later training")
        if self.folds[-1].embargo.end + 1 != self.holdout_purge.start:
            raise ValueError("the final embargo must meet the holdout purge without a gap")

    def canonical_bytes(self) -> bytes:
        def range_payload(value: SessionRange) -> dict[str, int]:
            return {"end": value.end, "start": value.start}

        return _canonical_bytes(
            {
                "folds": [
                    {
                        "embargo": range_payload(fold.embargo),
                        "fold_index": fold.fold_index,
                        "purge": range_payload(fold.purge),
                        "train": range_payload(fold.train),
                        "validation": range_payload(fold.validation),
                    }
                    for fold in self.folds
                ],
                "holdout_purge": range_payload(self.holdout_purge),
                "policy_digest": self.policy.digest,
                "total_sessions": self.total_sessions,
                "untouched_holdout": range_payload(self.untouched_holdout),
            }
        )

    @property
    def digest(self) -> str:
        return sha256(self.canonical_bytes()).hexdigest()


def build_walk_forward_plan(total_sessions: int, policy: WalkForwardSplitPolicy) -> WalkForwardPlan:
    """Build the unique expanding-window plan admitted by *policy*."""
    _require_integer(total_sessions, field="total_sessions")
    if not isinstance(policy, WalkForwardSplitPolicy):
        raise TypeError("policy must be a WalkForwardSplitPolicy")
    holdout_start = total_sessions - policy.holdout_sessions
    holdout_purge_start = holdout_start - policy.purge_sessions
    if holdout_purge_start <= 0:
        raise ValueError("not enough sessions for a purged untouched holdout")
    validation_start = policy.train_sessions + policy.purge_sessions
    folds: list[WalkForwardFold] = []
    while True:
        validation_end = validation_start + policy.validation_sessions - 1
        embargo_end = validation_end + policy.embargo_sessions
        if embargo_end > holdout_purge_start - 1:
            break
        train_end = validation_start - policy.purge_sessions - 1
        folds.append(
            WalkForwardFold(
                len(folds),
                SessionRange(0, train_end),
                SessionRange(train_end + 1, validation_start - 1),
                SessionRange(validation_start, validation_end),
                SessionRange(validation_end + 1, embargo_end),
            )
        )
        validation_start += policy.step_sessions
    if not folds:
        raise ValueError("not enough sessions for one complete walk-forward fold")
    if folds[-1].embargo.end != holdout_purge_start - 1:
        raise ValueError("split policy leaves unpartitioned sessions before the holdout purge")
    return WalkForwardPlan(
        policy,
        total_sessions,
        tuple(folds),
        SessionRange(holdout_purge_start, holdout_start - 1),
        SessionRange(holdout_start, total_sessions - 1),
    )


@dataclass(frozen=True, slots=True)
class ResearchExperimentIntake:
    """Canonical identity and point-in-time envelope for one reproducible experiment."""

    experiment_id: ExperimentId
    snapshot_manifest_id: str
    snapshot_digest: str
    strategy: StrategyRef
    instrument_ids: tuple[InstrumentId, ...]
    configuration: CanonicalConfiguration
    data_version: VersionRef
    code_version: VersionRef
    cost_policy_version: VersionRef
    split_policy_version: VersionRef
    knowledge_cutoffs: KnowledgeCutoffs
    created_at: UtcTimestamp
    trading_enabled: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.experiment_id, ExperimentId):
            raise TypeError("experiment_id must be an ExperimentId")
        _require_text(self.snapshot_manifest_id, field="snapshot_manifest_id")
        _require_digest(self.snapshot_digest, field="snapshot_digest")
        if not isinstance(self.strategy, StrategyRef):
            raise TypeError("strategy must be a StrategyRef")
        if (
            not isinstance(self.instrument_ids, tuple)
            or not self.instrument_ids
            or not all(
                isinstance(instrument_id, InstrumentId) for instrument_id in self.instrument_ids
            )
        ):
            raise TypeError("instrument_ids must be a non-empty tuple of InstrumentId values")
        if len(self.instrument_ids) != len(set(self.instrument_ids)):
            raise ValueError("instrument_ids must be unique")
        object.__setattr__(
            self,
            "instrument_ids",
            tuple(sorted(self.instrument_ids, key=lambda instrument_id: instrument_id.value)),
        )
        if not isinstance(self.configuration, CanonicalConfiguration):
            raise TypeError("configuration must be a CanonicalConfiguration")
        for value, field in (
            (self.data_version, "data_version"),
            (self.code_version, "code_version"),
            (self.cost_policy_version, "cost_policy_version"),
            (self.split_policy_version, "split_policy_version"),
        ):
            if not isinstance(value, VersionRef):
                raise TypeError(f"{field} must be a VersionRef")
        if not isinstance(self.knowledge_cutoffs, KnowledgeCutoffs):
            raise TypeError("knowledge_cutoffs must be a KnowledgeCutoffs")
        if not isinstance(self.created_at, UtcTimestamp):
            raise TypeError("created_at must be a UtcTimestamp")
        if any(
            cutoff > self.created_at
            for cutoff in (
                self.knowledge_cutoffs.source_availability_cutoff,
                self.knowledge_cutoffs.local_ingestion_cutoff,
                self.knowledge_cutoffs.revision_availability_cutoff,
                self.knowledge_cutoffs.normalized_parsing_cutoff,
                self.knowledge_cutoffs.recording_cutoff,
            )
        ):
            raise ValueError("knowledge cutoffs must not be after intake creation")
        if type(self.trading_enabled) is not bool:
            raise TypeError("trading_enabled must be the built-in bool False")
        if self.trading_enabled is not False:
            raise ValueError("research validation requires trading_enabled=False")

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(
            {
                "code_version": self.code_version.value,
                "configuration_digest": self.configuration.digest,
                "configuration_version": self.configuration.version.value,
                "cost_policy_version": self.cost_policy_version.value,
                "created_at": _canonical_timestamp(self.created_at),
                "data_version": self.data_version.value,
                "experiment_id": self.experiment_id.value,
                "instrument_ids": [value.value for value in self.instrument_ids],
                "knowledge_cutoffs": _cutoffs_payload(self.knowledge_cutoffs),
                "snapshot_digest": self.snapshot_digest,
                "snapshot_manifest_id": self.snapshot_manifest_id,
                "split_policy_version": self.split_policy_version.value,
                "strategy_id": self.strategy.strategy_id.value,
                "strategy_version": self.strategy.version.value,
                "trading_enabled": self.trading_enabled,
            }
        )

    @property
    def digest(self) -> str:
        return sha256(self.canonical_bytes()).hexdigest()


@dataclass(frozen=True, slots=True)
class ResearchValidationBinding:
    """Exact content/version binding revalidated before a holdout can be released."""

    intake_digest: str
    snapshot_digest: str
    configuration_digest: str
    code_version: VersionRef
    data_version: VersionRef
    cost_policy_digest: str
    split_policy_digest: str
    split_plan_digest: str

    def __post_init__(self) -> None:
        for value, field in (
            (self.intake_digest, "intake_digest"),
            (self.snapshot_digest, "snapshot_digest"),
            (self.configuration_digest, "configuration_digest"),
            (self.cost_policy_digest, "cost_policy_digest"),
            (self.split_policy_digest, "split_policy_digest"),
            (self.split_plan_digest, "split_plan_digest"),
        ):
            _require_digest(value, field=field)
        if not isinstance(self.code_version, VersionRef):
            raise TypeError("code_version must be a VersionRef")
        if not isinstance(self.data_version, VersionRef):
            raise TypeError("data_version must be a VersionRef")

    @property
    def fingerprint(self) -> str:
        return _digest_payload(
            {
                "code_version": self.code_version.value,
                "configuration_digest": self.configuration_digest,
                "cost_policy_digest": self.cost_policy_digest,
                "data_version": self.data_version.value,
                "intake_digest": self.intake_digest,
                "snapshot_digest": self.snapshot_digest,
                "split_plan_digest": self.split_plan_digest,
                "split_policy_digest": self.split_policy_digest,
            }
        )


@dataclass(frozen=True, slots=True)
class HoldoutSeal:
    """Content identity for an untouched range, without exposing its observations."""

    experiment_fingerprint: str
    snapshot_digest: str
    holdout_range: SessionRange
    instrument_ids: tuple[InstrumentId, ...]
    holdout_identity: str

    def __post_init__(self) -> None:
        _require_digest(self.experiment_fingerprint, field="experiment_fingerprint")
        _require_digest(self.snapshot_digest, field="snapshot_digest")
        if not isinstance(self.holdout_range, SessionRange):
            raise TypeError("holdout_range must be a SessionRange")
        if (
            not isinstance(self.instrument_ids, tuple)
            or not self.instrument_ids
            or not all(isinstance(value, InstrumentId) for value in self.instrument_ids)
        ):
            raise TypeError("instrument_ids must be a non-empty tuple of InstrumentId values")
        if tuple(sorted(self.instrument_ids, key=lambda value: value.value)) != self.instrument_ids:
            raise ValueError("instrument_ids must be canonically sorted")
        _require_digest(self.holdout_identity, field="holdout_identity")

    @property
    def digest(self) -> str:
        return _digest_payload(
            {
                "experiment_fingerprint": self.experiment_fingerprint,
                "holdout_identity": self.holdout_identity,
                "holdout_range": {
                    "end": self.holdout_range.end,
                    "start": self.holdout_range.start,
                },
                "instrument_ids": [value.value for value in self.instrument_ids],
                "snapshot_digest": self.snapshot_digest,
            }
        )


@dataclass(frozen=True, slots=True)
class HoldoutReleaseCommitment:
    """Canonical pre-release commitment retained only by a trusted release ledger."""

    intake_digest: str
    snapshot_manifest_id: str
    snapshot_digest: str
    pre_holdout_identity: str
    pre_holdout_digest: str
    configuration_digest: str
    code_version: VersionRef
    data_version: VersionRef
    cost_policy_version: VersionRef
    cost_policy_digest: str
    split_policy_version: VersionRef
    split_policy_digest: str
    split_plan_digest: str
    knowledge_cutoffs: KnowledgeCutoffs
    holdout_identity: str
    holdout_seal_digest: str
    experiment_fingerprint: str

    def __post_init__(self) -> None:
        for value, field in (
            (self.intake_digest, "intake_digest"),
            (self.snapshot_digest, "snapshot_digest"),
            (self.pre_holdout_identity, "pre_holdout_identity"),
            (self.pre_holdout_digest, "pre_holdout_digest"),
            (self.configuration_digest, "configuration_digest"),
            (self.cost_policy_digest, "cost_policy_digest"),
            (self.split_policy_digest, "split_policy_digest"),
            (self.split_plan_digest, "split_plan_digest"),
            (self.holdout_identity, "holdout_identity"),
            (self.holdout_seal_digest, "holdout_seal_digest"),
            (self.experiment_fingerprint, "experiment_fingerprint"),
        ):
            _require_digest(value, field=field)
        _require_text(self.snapshot_manifest_id, field="snapshot_manifest_id")
        for version, version_field in (
            (self.code_version, "code_version"),
            (self.data_version, "data_version"),
            (self.cost_policy_version, "cost_policy_version"),
            (self.split_policy_version, "split_policy_version"),
        ):
            if not isinstance(version, VersionRef):
                raise TypeError(f"{version_field} must be a VersionRef")
        if not isinstance(self.knowledge_cutoffs, KnowledgeCutoffs):
            raise TypeError("knowledge_cutoffs must be a KnowledgeCutoffs")

    @property
    def digest(self) -> str:
        """Bind every unchanged input without exposing the sealed holdout observations."""
        return _digest_payload(
            {
                "code_version": self.code_version.value,
                "configuration_digest": self.configuration_digest,
                "cost_policy_digest": self.cost_policy_digest,
                "cost_policy_version": self.cost_policy_version.value,
                "data_version": self.data_version.value,
                "experiment_fingerprint": self.experiment_fingerprint,
                "holdout_identity": self.holdout_identity,
                "holdout_seal_digest": self.holdout_seal_digest,
                "intake_digest": self.intake_digest,
                "knowledge_cutoffs": _cutoffs_payload(self.knowledge_cutoffs),
                "pre_holdout_digest": self.pre_holdout_digest,
                "pre_holdout_identity": self.pre_holdout_identity,
                "snapshot_digest": self.snapshot_digest,
                "snapshot_manifest_id": self.snapshot_manifest_id,
                "split_plan_digest": self.split_plan_digest,
                "split_policy_digest": self.split_policy_digest,
                "split_policy_version": self.split_policy_version.value,
            }
        )


@dataclass(frozen=True, slots=True)
class HoldoutReleaseRequest:
    """Explicit request bound to the prepared fingerprint and pre-holdout evidence."""

    experiment_fingerprint: str
    pre_holdout_digest: str
    holdout_seal_digest: str
    requested_at: UtcTimestamp
    trading_enabled: bool = False

    def __post_init__(self) -> None:
        _require_digest(self.experiment_fingerprint, field="experiment_fingerprint")
        _require_digest(self.pre_holdout_digest, field="pre_holdout_digest")
        _require_digest(self.holdout_seal_digest, field="holdout_seal_digest")
        if not isinstance(self.requested_at, UtcTimestamp):
            raise TypeError("requested_at must be a UtcTimestamp")
        if type(self.trading_enabled) is not bool:
            raise TypeError("trading_enabled must be the built-in bool False")
        if self.trading_enabled is not False:
            raise ValueError("holdout release requires trading_enabled=False")


def observation_partition_identity(
    *,
    partition_digest: str,
    session_range: SessionRange,
    instrument_ids: tuple[InstrumentId, ...],
    knowledge_cutoffs: KnowledgeCutoffs,
    purpose: str,
) -> str:
    """Identify exact canonical partition content without revealing its observations.

    Experiment/configuration fingerprints are deliberately excluded so repeated preparation with a
    different configuration cannot disguise reuse of the same raw holdout identity.  The supplied
    digest covers only the canonical partition content, so observations outside the partition do
    not create a new identity for unchanged raw holdout evidence.
    """
    _require_digest(partition_digest, field="partition_digest")
    if not isinstance(session_range, SessionRange):
        raise TypeError("session_range must be a SessionRange")
    if not isinstance(instrument_ids, tuple) or not all(
        isinstance(value, InstrumentId) for value in instrument_ids
    ):
        raise TypeError("instrument_ids must be a tuple of InstrumentId values")
    if not isinstance(knowledge_cutoffs, KnowledgeCutoffs):
        raise TypeError("knowledge_cutoffs must be a KnowledgeCutoffs")
    _require_text(purpose, field="purpose")
    return _digest_payload(
        {
            "instrument_ids": [value.value for value in instrument_ids],
            "knowledge_cutoffs": _cutoffs_payload(knowledge_cutoffs),
            "partition_digest": partition_digest,
            "purpose": purpose,
            "range": {"end": session_range.end, "start": session_range.start},
        }
    )
