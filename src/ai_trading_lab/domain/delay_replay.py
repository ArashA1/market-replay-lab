"""Deterministic, trading-disabled saved-event delay replay contracts.

The replay reports point-in-time reference observations and one-side cost estimates only.  It
does not model transactions, positions, portfolio state, or market-performance evidence.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Context, Decimal, DecimalException, localcontext
from enum import StrEnum
from hashlib import sha256
from typing import Any, cast

from ai_trading_lab.domain.data import (
    Availability,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    RevisionKind,
    RevisionMetadata,
)
from ai_trading_lab.domain.experiments import DataSnapshotRef
from ai_trading_lab.domain.identifiers import (
    DataSnapshotId,
    EvidenceId,
    ExperimentId,
    ObservationLineageId,
    ProvenanceId,
    VersionRef,
)
from ai_trading_lab.domain.provenance import (
    EvidenceRef,
    ProvenanceRef,
    validate_inert_source_reference,
)
from ai_trading_lab.domain.temporal import TimestampQuality, UtcTimestamp

REQUIRED_DELAY_SECONDS = (1, 5, 15, 30, 60)
DELAY_REPLAY_MANIFEST_SCHEMA_VERSION = "delay-replay-manifest-v1"
_DECIMAL_CONTEXT = Context(prec=28, rounding=ROUND_HALF_EVEN)


def _require_nonempty_text(value: object, *, field: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if not value or value != value.strip():
        raise ValueError(f"{field} must be non-empty and contain no surrounding whitespace")


def _validate_identifier(value: object, expected_type: type[Any], *, field: str) -> None:
    if not isinstance(value, expected_type):
        raise TypeError(f"{field} must be a {expected_type.__name__}")
    _require_nonempty_text(value.value, field=field)


def _validate_utc_timestamp(value: object, *, field: str) -> None:
    if not isinstance(value, UtcTimestamp):
        raise TypeError(f"{field} must be a UtcTimestamp")
    if not isinstance(value.value, datetime):
        raise TypeError(f"{field}.value must be a datetime")
    if value.value.tzinfo is not UTC:
        raise ValueError(f"{field} must contain a canonical UTC datetime")


def _validate_availability(value: object) -> None:
    if not isinstance(value, Availability):
        raise TypeError("availability must be an Availability")
    _validate_utc_timestamp(value.source_available_at, field="source_available_at")
    if not isinstance(value.source_availability_quality, TimestampQuality):
        raise TypeError("source_availability_quality must be a TimestampQuality")
    _validate_utc_timestamp(value.ingested_at, field="ingested_at")
    if value.source_availability_quality is TimestampQuality.UNKNOWN:
        raise ValueError(
            "unknown source availability must use ingested_at with inferred timestamp quality"
        )
    if value.source_available_at > value.ingested_at:
        raise ValueError("source_available_at must not be after ingested_at")
    if (
        value.source_availability_quality is TimestampQuality.INFERRED
        and value.source_available_at != value.ingested_at
    ):
        raise ValueError("inferred source availability must equal the local ingestion time")


def _validate_knowledge_timeline(value: object) -> None:
    if not isinstance(value, KnowledgeTimeline):
        raise TypeError("knowledge must be a KnowledgeTimeline")
    _validate_availability(value.availability)
    _validate_utc_timestamp(value.parsed_at, field="parsed_at")
    _validate_utc_timestamp(value.recorded_at, field="recorded_at")
    if value.parsed_at < value.availability.ingested_at:
        raise ValueError("parsed_at must not be before ingested_at")
    if value.recorded_at < value.parsed_at:
        raise ValueError("recorded_at must not be before parsed_at")


def _validate_revision_metadata(value: object) -> None:
    if not isinstance(value, RevisionMetadata):
        raise TypeError("revision must be a RevisionMetadata")
    if not isinstance(value.kind, RevisionKind):
        raise TypeError("kind must be a RevisionKind")
    _validate_identifier(value.version_id, VersionRef, field="version_id")
    if value.predecessor_version_id is not None:
        _validate_identifier(
            value.predecessor_version_id,
            VersionRef,
            field="predecessor_version_id",
        )
    _validate_utc_timestamp(value.revision_available_at, field="revision_available_at")
    if value.kind is RevisionKind.ORIGINAL and value.predecessor_version_id is not None:
        raise ValueError("an original revision must not name a predecessor")
    if value.kind is not RevisionKind.ORIGINAL and value.predecessor_version_id is None:
        raise ValueError("a non-original revision must name a predecessor")
    if value.predecessor_version_id == value.version_id:
        raise ValueError("a revision must not name itself as its predecessor")


def _validate_knowledge_cutoffs(value: object) -> None:
    if not isinstance(value, KnowledgeCutoffs):
        raise TypeError("knowledge_cutoffs must be a KnowledgeCutoffs")
    for cutoff, field_name in (
        (value.source_availability_cutoff, "source_availability_cutoff"),
        (value.local_ingestion_cutoff, "local_ingestion_cutoff"),
        (value.revision_availability_cutoff, "revision_availability_cutoff"),
        (value.normalized_parsing_cutoff, "normalized_parsing_cutoff"),
        (value.recording_cutoff, "recording_cutoff"),
    ):
        _validate_utc_timestamp(cutoff, field=field_name)


def _validate_provenance_ref(value: object) -> None:
    if not isinstance(value, ProvenanceRef):
        raise TypeError("provenance must be a ProvenanceRef")
    _validate_identifier(value.provenance_id, ProvenanceId, field="provenance_id")
    _require_nonempty_text(value.source, field="source")
    validate_inert_source_reference(value.source_reference)


def _validate_evidence_ref(value: object) -> None:
    if not isinstance(value, EvidenceRef):
        raise TypeError("evidence must be an EvidenceRef")
    _validate_identifier(value.evidence_id, EvidenceId, field="evidence_id")
    _validate_provenance_ref(value.provenance)


def _validate_data_snapshot_ref(value: object) -> None:
    if not isinstance(value, DataSnapshotRef):
        raise TypeError("data_snapshot must be a DataSnapshotRef")
    _validate_identifier(value.snapshot_id, DataSnapshotId, field="snapshot_id")
    _validate_identifier(value.data_version, VersionRef, field="data_version")
    _validate_utc_timestamp(value.created_at, field="data_snapshot.created_at")


def _require_delay_second(value: object) -> None:
    if type(value) is not int:
        raise TypeError("delay_seconds must be a built-in integer")
    if value not in REQUIRED_DELAY_SECONDS:
        raise ValueError("delay_seconds must be one of 1, 5, 15, 30, or 60")


def _require_complete_delay_tuple(value: object) -> None:
    if not isinstance(value, tuple) or not all(type(delay) is int for delay in value):
        raise TypeError("delay_seconds must contain only built-in integers")
    if value != REQUIRED_DELAY_SECONDS:
        raise ValueError("delay_seconds must be exactly (1, 5, 15, 30, 60)")


def _require_finite_decimal(
    value: Decimal,
    *,
    field: str,
    strictly_positive: bool = False,
) -> None:
    if not isinstance(value, Decimal):
        raise TypeError(f"{field} must be a Decimal")
    if not value.is_finite():
        raise ValueError(f"{field} must be finite")
    if strictly_positive and value <= 0:
        raise ValueError(f"{field} must be greater than zero")
    if not strictly_positive and value < 0:
        raise ValueError(f"{field} must not be negative")


def _canonical_decimal(value: Decimal) -> str:
    """Return a context-independent representation without insignificant zeroes."""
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


def _cutoff_payload(cutoffs: KnowledgeCutoffs) -> dict[str, str]:
    return {
        "local_ingestion": _canonical_timestamp(cutoffs.local_ingestion_cutoff),
        "normalized_parsing": _canonical_timestamp(cutoffs.normalized_parsing_cutoff),
        "recording": _canonical_timestamp(cutoffs.recording_cutoff),
        "revision_availability": _canonical_timestamp(cutoffs.revision_availability_cutoff),
        "source_availability": _canonical_timestamp(cutoffs.source_availability_cutoff),
    }


def _canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


def _validate_parent_integrity_binding(
    guard: _DelayReplayParentIntegrityGuard | None,
    authoritative_guard: _DelayReplayParentIntegrityGuard | None,
) -> None:
    """Revalidate a result binding while allowing safe standalone domain construction."""
    if guard is None and authoritative_guard is None:
        return
    if (
        not isinstance(authoritative_guard, _DelayReplayParentIntegrityGuard)
        or guard is not authoritative_guard
    ):
        raise ValueError("parent result integrity binding changed after construction")
    guard.validate()


class ReferenceObservationState(StrEnum):
    """Explicit reference-data state; only available records can be eligible."""

    AVAILABLE = "available"
    UNKNOWN = "unknown"
    UNAVAILABLE = "unavailable"
    CONFLICTED = "conflicted"
    INCOMPLETE = "incomplete"


class DelayReplayExclusion(StrEnum):
    """Every fail-closed reason retained by a delay replay decision."""

    AFTER_SOURCE_AVAILABILITY_CUTOFF = "after_source_availability_cutoff"
    AFTER_LOCAL_INGESTION_CUTOFF = "after_local_ingestion_cutoff"
    AFTER_REVISION_AVAILABILITY_CUTOFF = "after_revision_availability_cutoff"
    AFTER_NORMALIZED_PARSING_CUTOFF = "after_normalized_parsing_cutoff"
    AFTER_RECORDING_CUTOFF = "after_recording_cutoff"
    AFTER_REPLAY_AS_OF = "after_replay_as_of"
    OBSERVATION_UNKNOWN = "observation_unknown"
    OBSERVATION_UNAVAILABLE = "observation_unavailable"
    OBSERVATION_CONFLICTED = "observation_conflicted"
    OBSERVATION_INCOMPLETE = "observation_incomplete"
    MISSING_VISIBLE_PREDECESSOR = "missing_visible_predecessor"
    REVISION_TOPOLOGY_CONFLICT = "revision_topology_conflict"
    SUPERSEDED_BY_VISIBLE_REVISION = "superseded_by_visible_revision"


@dataclass(frozen=True, slots=True)
class OneSideCostPolicy:
    """Versioned deterministic cost assumptions for one reference-value side."""

    cost_assumption_version: VersionRef
    proportional_bps: Decimal
    fixed_cost: Decimal

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        """Revalidate every invariant before this policy is used."""
        _validate_identifier(
            self.cost_assumption_version,
            VersionRef,
            field="cost_assumption_version",
        )
        _require_finite_decimal(self.proportional_bps, field="proportional_bps")
        _require_finite_decimal(self.fixed_cost, field="fixed_cost")

    def estimate(self, reference_value: Decimal) -> OneSideCostEstimate:
        """Calculate a deterministic finite cost without using the caller's Decimal context."""
        self.validate()
        _require_finite_decimal(
            reference_value,
            field="reference_value",
            strictly_positive=True,
        )
        try:
            with localcontext(_DECIMAL_CONTEXT):
                proportional_cost = reference_value * self.proportional_bps / Decimal(10_000)
                total_cost = proportional_cost + self.fixed_cost
        except DecimalException as error:
            raise ValueError("derived one-side cost must be finite") from error
        return OneSideCostEstimate(
            reference_value=reference_value,
            proportional_bps=self.proportional_bps,
            proportional_cost=proportional_cost,
            fixed_cost=self.fixed_cost,
            total_cost=total_cost,
            cost_assumption_version=self.cost_assumption_version,
        )


@dataclass(frozen=True, slots=True)
class OneSideCostEstimate:
    """A derived cost for one eligible reference observation, not a transaction record."""

    reference_value: Decimal
    proportional_bps: Decimal
    proportional_cost: Decimal
    fixed_cost: Decimal
    total_cost: Decimal
    cost_assumption_version: VersionRef

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        """Revalidate the complete derived-cost identity."""
        for value, field_name in (
            (self.reference_value, "reference_value"),
            (self.proportional_bps, "proportional_bps"),
            (self.proportional_cost, "proportional_cost"),
            (self.fixed_cost, "fixed_cost"),
            (self.total_cost, "total_cost"),
        ):
            _require_finite_decimal(
                value,
                field=field_name,
                strictly_positive=field_name == "reference_value",
            )
        _validate_identifier(
            self.cost_assumption_version,
            VersionRef,
            field="cost_assumption_version",
        )
        try:
            with localcontext(_DECIMAL_CONTEXT):
                expected_proportional = (
                    self.reference_value * self.proportional_bps / Decimal(10_000)
                )
                expected_total = expected_proportional + self.fixed_cost
        except DecimalException as error:
            raise ValueError("derived one-side cost must be finite") from error
        if self.proportional_cost != expected_proportional:
            raise ValueError("proportional_cost must match reference_value and proportional_bps")
        if self.total_cost != expected_total:
            raise ValueError("total_cost must equal proportional_cost plus fixed_cost")


@dataclass(frozen=True, slots=True)
class SavedReferenceObservation:
    """One immutable revision of a fictitious saved-event reference observation."""

    delay_seconds: int
    observed_at: UtcTimestamp
    lineage_id: ObservationLineageId
    evidence: EvidenceRef
    state: ReferenceObservationState
    reference_value: Decimal | None
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        """Revalidate the complete saved-observation contract."""
        _require_delay_second(self.delay_seconds)
        _validate_utc_timestamp(self.observed_at, field="observed_at")
        _validate_identifier(self.lineage_id, ObservationLineageId, field="lineage_id")
        _validate_evidence_ref(self.evidence)
        if not isinstance(self.state, ReferenceObservationState):
            raise TypeError("state must be a ReferenceObservationState")
        _validate_knowledge_timeline(self.knowledge)
        _validate_revision_metadata(self.revision)
        if self.state is ReferenceObservationState.AVAILABLE:
            if self.reference_value is None:
                raise ValueError("an available observation requires reference_value")
            _require_finite_decimal(
                self.reference_value,
                field="reference_value",
                strictly_positive=True,
            )
            if self.revision.kind is RevisionKind.RETRACTION:
                raise ValueError("a retraction cannot be an available observation")
        elif self.reference_value is not None:
            raise ValueError("a non-available observation must not carry reference_value")
        if self.observed_at > self.knowledge.availability.source_available_at:
            raise ValueError("observed_at must not be after source_available_at")
        if self.revision.revision_available_at < self.knowledge.availability.source_available_at:
            raise ValueError("revision_available_at must not predate source_available_at")
        if self.revision.revision_available_at > self.knowledge.recorded_at:
            raise ValueError("revision_available_at must not be after recorded_at")


def _observation_order_key(observation: SavedReferenceObservation) -> tuple[int, object, str]:
    return (
        observation.delay_seconds,
        observation.revision.revision_available_at,
        observation.revision.version_id.value,
    )


@dataclass(frozen=True, slots=True)
class SavedEventReferenceSet:
    """Canonical five-delay reference histories for one saved fictitious event."""

    event_id: EvidenceId
    event_as_of: UtcTimestamp
    observations: tuple[SavedReferenceObservation, ...]

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        """Revalidate all five complete, canonical revision histories."""
        _validate_identifier(self.event_id, EvidenceId, field="event_id")
        _validate_utc_timestamp(self.event_as_of, field="event_as_of")
        if not isinstance(self.observations, tuple) or not all(
            isinstance(observation, SavedReferenceObservation) for observation in self.observations
        ):
            raise TypeError("observations must contain only SavedReferenceObservation values")
        if not self.observations:
            raise ValueError("observations must not be empty")
        for observation in self.observations:
            observation.validate()
        if self.observations != tuple(sorted(self.observations, key=_observation_order_key)):
            raise ValueError("observations must be in canonical delay and revision order")
        delays = {observation.delay_seconds for observation in self.observations}
        if delays != set(REQUIRED_DELAY_SECONDS):
            raise ValueError("observations must retain all five required delay buckets")
        version_ids = tuple(observation.revision.version_id for observation in self.observations)
        if len(version_ids) != len(set(version_ids)):
            raise ValueError("revision version identifiers must be unique across the event")
        lineage_delays: dict[ObservationLineageId, int] = {}
        for observation in self.observations:
            existing_delay = lineage_delays.setdefault(
                observation.lineage_id,
                observation.delay_seconds,
            )
            if existing_delay != observation.delay_seconds:
                raise ValueError("each revision lineage must belong to exactly one delay bucket")
        for delay_seconds in REQUIRED_DELAY_SECONDS:
            history = tuple(
                observation
                for observation in self.observations
                if observation.delay_seconds == delay_seconds
            )
            expected_observed_at = UtcTimestamp(
                self.event_as_of.value + timedelta(seconds=delay_seconds)
            )
            if any(observation.observed_at != expected_observed_at for observation in history):
                raise ValueError("observed_at must equal event_as_of plus delay_seconds")
            if len({observation.lineage_id for observation in history}) != 1:
                raise ValueError("each delay bucket must retain exactly one revision lineage")
            previous: SavedReferenceObservation | None = None
            for observation in history:
                if previous is None:
                    if observation.revision.kind is not RevisionKind.ORIGINAL:
                        raise ValueError("each delay lineage must begin with an original revision")
                else:
                    if observation.revision.kind is RevisionKind.ORIGINAL:
                        raise ValueError("a delay lineage must contain only one original revision")
                    if observation.revision.predecessor_version_id != previous.revision.version_id:
                        raise ValueError(
                            "each revision must name the immediately preceding version"
                        )
                    if (
                        observation.revision.revision_available_at
                        <= previous.revision.revision_available_at
                    ):
                        raise ValueError("revision availability must increase within a lineage")
                previous = observation


@dataclass(frozen=True, slots=True)
class DelayReplayManifest:
    """Canonical, reproducible configuration for one local saved-event replay."""

    experiment_id: ExperimentId
    event_id: EvidenceId
    event_as_of: UtcTimestamp
    replay_as_of: UtcTimestamp
    knowledge_cutoffs: KnowledgeCutoffs
    data_snapshot: DataSnapshotRef
    configuration_version: VersionRef
    code_version: VersionRef
    cost_policy: OneSideCostPolicy
    delay_seconds: tuple[int, ...] = REQUIRED_DELAY_SECONDS
    schema_version: str = DELAY_REPLAY_MANIFEST_SCHEMA_VERSION
    trading_enabled: bool = False

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        """Revalidate the complete trading-disabled replay identity."""
        _validate_identifier(self.experiment_id, ExperimentId, field="experiment_id")
        _validate_identifier(self.event_id, EvidenceId, field="event_id")
        _validate_utc_timestamp(self.event_as_of, field="event_as_of")
        _validate_utc_timestamp(self.replay_as_of, field="replay_as_of")
        if self.replay_as_of < self.event_as_of:
            raise ValueError("replay_as_of must not be before event_as_of")
        _validate_knowledge_cutoffs(self.knowledge_cutoffs)
        cutoff_values = (
            self.knowledge_cutoffs.source_availability_cutoff,
            self.knowledge_cutoffs.local_ingestion_cutoff,
            self.knowledge_cutoffs.revision_availability_cutoff,
            self.knowledge_cutoffs.normalized_parsing_cutoff,
            self.knowledge_cutoffs.recording_cutoff,
        )
        if any(cutoff > self.replay_as_of for cutoff in cutoff_values):
            raise ValueError("all knowledge cutoffs must be no later than replay_as_of")
        _validate_data_snapshot_ref(self.data_snapshot)
        _validate_identifier(
            self.configuration_version,
            VersionRef,
            field="configuration_version",
        )
        _validate_identifier(self.code_version, VersionRef, field="code_version")
        if not isinstance(self.cost_policy, OneSideCostPolicy):
            raise TypeError("cost_policy must be a OneSideCostPolicy")
        self.cost_policy.validate()
        _require_complete_delay_tuple(self.delay_seconds)
        if self.schema_version != DELAY_REPLAY_MANIFEST_SCHEMA_VERSION:
            raise ValueError("schema_version must be the supported delay replay manifest version")
        if not isinstance(self.trading_enabled, bool):
            raise TypeError("trading_enabled must be a bool")
        if self.trading_enabled:
            raise ValueError("saved-event delay replay is trading-disabled")

    def _canonical_payload_unchecked(self) -> dict[str, Any]:
        return {
            "code_version": self.code_version.value,
            "configuration_version": self.configuration_version.value,
            "cost_policy": {
                "cost_assumption_version": self.cost_policy.cost_assumption_version.value,
                "fixed_cost": _canonical_decimal(self.cost_policy.fixed_cost),
                "proportional_bps": _canonical_decimal(self.cost_policy.proportional_bps),
            },
            "data_snapshot": {
                "data_version": self.data_snapshot.data_version.value,
                "snapshot_id": self.data_snapshot.snapshot_id.value,
            },
            "delay_seconds": list(self.delay_seconds),
            "event_as_of": _canonical_timestamp(self.event_as_of),
            "event_id": self.event_id.value,
            "experiment_id": self.experiment_id.value,
            "knowledge_cutoffs": _cutoff_payload(self.knowledge_cutoffs),
            "replay_as_of": _canonical_timestamp(self.replay_as_of),
            "schema_version": self.schema_version,
            "trading_enabled": self.trading_enabled,
        }

    def _structural_content_digest(self) -> str:
        """Bind complete manifest content without changing canonical experiment identity."""
        payload = self._canonical_payload_unchecked()
        payload["data_snapshot"]["created_at"] = _canonical_timestamp(self.data_snapshot.created_at)
        return sha256(_canonical_json(payload).encode("utf-8")).hexdigest()

    def canonical_payload(self) -> dict[str, Any]:
        """Return the complete stable identity payload for this replay configuration."""
        self.validate()
        return self._canonical_payload_unchecked()

    @property
    def canonical_manifest(self) -> str:
        return _canonical_json(self.canonical_payload())

    @property
    def manifest_digest(self) -> str:
        return sha256(self.canonical_manifest.encode("utf-8")).hexdigest()


def _selection_observation_payload(observation: SavedReferenceObservation) -> dict[str, Any]:
    revision = observation.revision
    knowledge = observation.knowledge
    return {
        "delay_seconds": observation.delay_seconds,
        "evidence": {
            "evidence_id": observation.evidence.evidence_id.value,
            "provenance_id": observation.evidence.provenance.provenance_id.value,
            "source": observation.evidence.provenance.source,
            "source_reference": observation.evidence.provenance.source_reference,
        },
        "knowledge": {
            "ingested_at": _canonical_timestamp(knowledge.availability.ingested_at),
            "parsed_at": _canonical_timestamp(knowledge.parsed_at),
            "recorded_at": _canonical_timestamp(knowledge.recorded_at),
            "source_availability_quality": (
                knowledge.availability.source_availability_quality.value
            ),
            "source_available_at": _canonical_timestamp(knowledge.availability.source_available_at),
        },
        "lineage_id": observation.lineage_id.value,
        "observed_at": _canonical_timestamp(observation.observed_at),
        "reference_value": (
            None
            if observation.reference_value is None
            else _canonical_decimal(observation.reference_value)
        ),
        "revision": {
            "kind": revision.kind.value,
            "predecessor_version_id": (
                None
                if revision.predecessor_version_id is None
                else revision.predecessor_version_id.value
            ),
            "revision_available_at": _canonical_timestamp(revision.revision_available_at),
            "version_id": revision.version_id.value,
        },
        "state": observation.state.value,
    }


@dataclass(frozen=True, slots=True)
class DelayReplaySelectionContext:
    """Manifest-bound immutable history used by every public selection accessor."""

    manifest: DelayReplayManifest
    observations: tuple[SavedReferenceObservation, ...]
    _authoritative_manifest: DelayReplayManifest = field(init=False, repr=False, compare=False)
    _content_digest: str = field(init=False, repr=False, compare=False)
    _parent_integrity_guard: _DelayReplayParentIntegrityGuard | None = field(
        init=False,
        default=None,
        repr=False,
        compare=False,
    )
    _authoritative_parent_integrity_guard: _DelayReplayParentIntegrityGuard | None = field(
        init=False,
        default=None,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        self._validate_inputs()
        object.__setattr__(self, "_authoritative_manifest", self.manifest)
        object.__setattr__(self, "_content_digest", self._current_content_digest())

    def _validate_inputs(self) -> None:
        if not isinstance(self.manifest, DelayReplayManifest):
            raise TypeError("manifest must be a DelayReplayManifest")
        self.manifest.validate()
        if (
            not isinstance(self.observations, tuple)
            or not self.observations
            or not all(
                isinstance(observation, SavedReferenceObservation)
                for observation in self.observations
            )
        ):
            raise TypeError("observations must contain SavedReferenceObservation values")
        for observation in self.observations:
            observation.validate()
        if len({observation.delay_seconds for observation in self.observations}) != 1:
            raise ValueError("observations must belong to one delay bucket")
        if len({observation.lineage_id for observation in self.observations}) != 1:
            raise ValueError("selection context must retain exactly one revision lineage")
        version_ids = tuple(observation.revision.version_id for observation in self.observations)
        if len(version_ids) != len(set(version_ids)):
            raise ValueError("selection context revision identifiers must be unique")
        if self.observations != tuple(sorted(self.observations, key=_observation_order_key)):
            raise ValueError("selection context observations must be in canonical revision order")
        delay_seconds = self.observations[0].delay_seconds
        expected_observed_at = UtcTimestamp(
            self.manifest.event_as_of.value + timedelta(seconds=delay_seconds)
        )
        if any(
            observation.observed_at != expected_observed_at for observation in self.observations
        ):
            raise ValueError("observed_at must equal manifest event_as_of plus delay_seconds")

    def _current_content_digest(self) -> str:
        payload = {
            "manifest_content_digest": self.manifest._structural_content_digest(),
            "observations": [
                _selection_observation_payload(observation) for observation in self.observations
            ],
        }
        return sha256(_canonical_json(payload).encode("utf-8")).hexdigest()

    def _bind_parent_integrity_guard(self, guard: _DelayReplayParentIntegrityGuard) -> None:
        if (
            self._parent_integrity_guard is not None
            or self._authoritative_parent_integrity_guard is not None
        ):
            raise ValueError("selection context already belongs to a result")
        object.__setattr__(self, "_parent_integrity_guard", guard)
        object.__setattr__(self, "_authoritative_parent_integrity_guard", guard)

    def _validate_local_integrity(self) -> None:
        if (
            not isinstance(self._authoritative_manifest, DelayReplayManifest)
            or self.manifest is not self._authoritative_manifest
        ):
            raise ValueError("selection context manifest identity changed after construction")
        self._validate_inputs()
        if not isinstance(self._content_digest, str) or len(self._content_digest) != 64:
            raise ValueError("selection context content digest must be a SHA-256 digest")
        if self._content_digest != self._current_content_digest():
            raise ValueError("selection context changed after construction")

    def validate(self) -> None:
        """Reject mutation of local inputs or a containing result graph."""
        self._validate_local_integrity()
        _validate_parent_integrity_binding(
            self._parent_integrity_guard,
            self._authoritative_parent_integrity_guard,
        )


@dataclass(frozen=True, slots=True, init=False)
class DelayReplayDecision:
    """One retained revision decision, including every applicable exclusion."""

    observation: SavedReferenceObservation
    exclusions: tuple[DelayReplayExclusion, ...]
    _cost_estimate: OneSideCostEstimate | None = field(repr=False)
    selection_context: DelayReplaySelectionContext
    _parent_integrity_guard: _DelayReplayParentIntegrityGuard | None = field(
        init=False,
        default=None,
        repr=False,
        compare=False,
    )
    _authoritative_parent_integrity_guard: _DelayReplayParentIntegrityGuard | None = field(
        init=False,
        default=None,
        repr=False,
        compare=False,
    )

    def __init__(
        self,
        observation: SavedReferenceObservation,
        exclusions: tuple[DelayReplayExclusion, ...],
        cost_estimate: OneSideCostEstimate | None,
        selection_context: DelayReplaySelectionContext,
    ) -> None:
        object.__setattr__(self, "observation", observation)
        object.__setattr__(self, "exclusions", exclusions)
        object.__setattr__(self, "_cost_estimate", cost_estimate)
        object.__setattr__(self, "selection_context", selection_context)
        object.__setattr__(self, "_parent_integrity_guard", None)
        object.__setattr__(self, "_authoritative_parent_integrity_guard", None)
        self.validate()

    def _bind_parent_integrity_guard(self, guard: _DelayReplayParentIntegrityGuard) -> None:
        if (
            self._parent_integrity_guard is not None
            or self._authoritative_parent_integrity_guard is not None
        ):
            raise ValueError("decision already belongs to a result")
        object.__setattr__(self, "_parent_integrity_guard", guard)
        object.__setattr__(self, "_authoritative_parent_integrity_guard", guard)

    def _validate_local_integrity(self) -> None:
        if not isinstance(self.observation, SavedReferenceObservation):
            raise TypeError("observation must be a SavedReferenceObservation")
        self.observation.validate()
        if not isinstance(self.selection_context, DelayReplaySelectionContext):
            raise TypeError("selection_context must be a DelayReplaySelectionContext")
        self.selection_context._validate_local_integrity()
        matching_indexes = tuple(
            index
            for index, observation in enumerate(self.selection_context.observations)
            if observation is self.observation
        )
        if len(matching_indexes) != 1:
            raise ValueError("decision observation must be the exact retained context observation")
        if not isinstance(self.exclusions, tuple) or not all(
            isinstance(reason, DelayReplayExclusion) for reason in self.exclusions
        ):
            raise TypeError("exclusions must contain only DelayReplayExclusion values")
        canonical = tuple(reason for reason in DelayReplayExclusion if reason in self.exclusions)
        if self.exclusions != canonical:
            raise ValueError("exclusions must be unique and in canonical order")
        expected_exclusions = observation_history_exclusions(
            self.selection_context.observations,
            self.selection_context.manifest,
        )[matching_indexes[0]]
        if self.exclusions != expected_exclusions:
            raise ValueError("decision must retain the exact manifest-derived exclusions")
        if self.exclusions:
            if self._cost_estimate is not None:
                raise ValueError("an excluded observation must not carry a cost estimate")
        else:
            if self.observation.state is not ReferenceObservationState.AVAILABLE:
                raise ValueError("only an available observation can be eligible")
            if not isinstance(self._cost_estimate, OneSideCostEstimate):
                raise TypeError("an eligible observation requires a OneSideCostEstimate")
            self._cost_estimate.validate()
            if self._cost_estimate.reference_value != self.observation.reference_value:
                raise ValueError("cost estimate must retain the observation reference value")
            if self.observation.reference_value is None:
                raise ValueError("an eligible observation must retain reference_value")
            expected_estimate = self.selection_context.manifest.cost_policy.estimate(
                self.observation.reference_value
            )
            if self._cost_estimate != expected_estimate:
                raise ValueError("eligible cost estimate must match the manifest policy")

    def validate(self) -> None:
        """Revalidate one retained revision decision and its containing result."""
        self._validate_local_integrity()
        _validate_parent_integrity_binding(
            self._parent_integrity_guard,
            self._authoritative_parent_integrity_guard,
        )

    @property
    def eligible(self) -> bool:
        self.validate()
        return not self.exclusions

    @property
    def cost_estimate(self) -> OneSideCostEstimate | None:
        """Return a cost only after revalidating the complete selection safety gate."""
        self.validate()
        return self._cost_estimate


def observation_history_exclusions(
    observations: tuple[SavedReferenceObservation, ...],
    manifest: DelayReplayManifest,
) -> tuple[tuple[DelayReplayExclusion, ...], ...]:
    """Derive exact cutoff, state, and visible-revision exclusions for one delay lineage."""
    if (
        not isinstance(observations, tuple)
        or not observations
        or not all(
            isinstance(observation, SavedReferenceObservation) for observation in observations
        )
    ):
        raise TypeError("observations must contain SavedReferenceObservation values")
    if not isinstance(manifest, DelayReplayManifest):
        raise TypeError("manifest must be a DelayReplayManifest")
    manifest.validate()
    for observation in observations:
        observation.validate()
    if len({observation.delay_seconds for observation in observations}) != 1:
        raise ValueError("observations must belong to one delay bucket")
    if len({observation.lineage_id for observation in observations}) != 1:
        raise ValueError("observations must belong to one revision lineage")
    delay_seconds = observations[0].delay_seconds
    expected_observed_at = UtcTimestamp(
        manifest.event_as_of.value + timedelta(seconds=delay_seconds)
    )
    if any(observation.observed_at != expected_observed_at for observation in observations):
        raise ValueError("observed_at must equal manifest event_as_of plus delay_seconds")

    temporal_reasons = {
        DelayReplayExclusion.AFTER_SOURCE_AVAILABILITY_CUTOFF,
        DelayReplayExclusion.AFTER_LOCAL_INGESTION_CUTOFF,
        DelayReplayExclusion.AFTER_REVISION_AVAILABILITY_CUTOFF,
        DelayReplayExclusion.AFTER_NORMALIZED_PARSING_CUTOFF,
        DelayReplayExclusion.AFTER_RECORDING_CUTOFF,
        DelayReplayExclusion.AFTER_REPLAY_AS_OF,
    }
    reasons_by_observation: list[set[DelayReplayExclusion]] = []
    cutoffs = manifest.knowledge_cutoffs
    for observation in observations:
        reasons: set[DelayReplayExclusion] = set()
        knowledge = observation.knowledge
        revision = observation.revision
        if knowledge.availability.source_available_at > cutoffs.source_availability_cutoff:
            reasons.add(DelayReplayExclusion.AFTER_SOURCE_AVAILABILITY_CUTOFF)
        if knowledge.availability.ingested_at > cutoffs.local_ingestion_cutoff:
            reasons.add(DelayReplayExclusion.AFTER_LOCAL_INGESTION_CUTOFF)
        if revision.revision_available_at > cutoffs.revision_availability_cutoff:
            reasons.add(DelayReplayExclusion.AFTER_REVISION_AVAILABILITY_CUTOFF)
        if knowledge.parsed_at > cutoffs.normalized_parsing_cutoff:
            reasons.add(DelayReplayExclusion.AFTER_NORMALIZED_PARSING_CUTOFF)
        if knowledge.recorded_at > cutoffs.recording_cutoff:
            reasons.add(DelayReplayExclusion.AFTER_RECORDING_CUTOFF)
        if observation.observed_at > manifest.replay_as_of:
            reasons.add(DelayReplayExclusion.AFTER_REPLAY_AS_OF)
        state_reason = {
            ReferenceObservationState.AVAILABLE: None,
            ReferenceObservationState.UNKNOWN: DelayReplayExclusion.OBSERVATION_UNKNOWN,
            ReferenceObservationState.UNAVAILABLE: DelayReplayExclusion.OBSERVATION_UNAVAILABLE,
            ReferenceObservationState.CONFLICTED: DelayReplayExclusion.OBSERVATION_CONFLICTED,
            ReferenceObservationState.INCOMPLETE: DelayReplayExclusion.OBSERVATION_INCOMPLETE,
        }[observation.state]
        if state_reason is not None:
            reasons.add(state_reason)
        reasons_by_observation.append(reasons)

    visible_indexes = tuple(
        index
        for index, reasons in enumerate(reasons_by_observation)
        if not (reasons & temporal_reasons)
    )
    visible_indexes_by_version: dict[VersionRef, list[int]] = {}
    for index in visible_indexes:
        version_id = observations[index].revision.version_id
        visible_indexes_by_version.setdefault(version_id, []).append(index)

    topology_conflict = any(len(indexes) != 1 for indexes in visible_indexes_by_version.values())
    visible_originals = tuple(
        index
        for index in visible_indexes
        if observations[index].revision.kind is RevisionKind.ORIGINAL
    )
    if len(visible_originals) > 1:
        topology_conflict = True

    visible_children: dict[VersionRef, list[int]] = {
        version_id: [] for version_id in visible_indexes_by_version
    }
    if not topology_conflict:
        for index in visible_indexes:
            predecessor_id = observations[index].revision.predecessor_version_id
            if predecessor_id in visible_children:
                visible_children[predecessor_id].append(index)
        if any(len(children) > 1 for children in visible_children.values()):
            topology_conflict = True

    if not topology_conflict:
        for start_index in visible_indexes:
            visited_versions: set[VersionRef] = set()
            current = observations[start_index]
            while current.revision.predecessor_version_id in visible_indexes_by_version:
                current_id = current.revision.version_id
                if current_id in visited_versions:
                    topology_conflict = True
                    break
                visited_versions.add(current_id)
                cycle_predecessor_indexes = visible_indexes_by_version[
                    current.revision.predecessor_version_id
                ]
                current = observations[cycle_predecessor_indexes[0]]
            if topology_conflict:
                break

    visible_missing_predecessor = False
    for index, observation in enumerate(observations):
        if observation.revision.kind is RevisionKind.ORIGINAL:
            continue
        current = observation
        visited_versions = {current.revision.version_id}
        while current.revision.kind is not RevisionKind.ORIGINAL:
            predecessor_id = current.revision.predecessor_version_id
            predecessor_indexes = (
                ()
                if predecessor_id is None
                else tuple(visible_indexes_by_version.get(predecessor_id, ()))
            )
            if len(predecessor_indexes) != 1:
                reasons_by_observation[index].add(DelayReplayExclusion.MISSING_VISIBLE_PREDECESSOR)
                if index in visible_indexes:
                    visible_missing_predecessor = True
                break
            predecessor_index = predecessor_indexes[0]
            predecessor = observations[predecessor_index]
            if (
                predecessor.revision.version_id in visited_versions
                or predecessor.delay_seconds != observation.delay_seconds
                or predecessor.lineage_id != observation.lineage_id
                or predecessor.revision.revision_available_at
                >= current.revision.revision_available_at
            ):
                reasons_by_observation[index].add(DelayReplayExclusion.MISSING_VISIBLE_PREDECESSOR)
                if index in visible_indexes:
                    visible_missing_predecessor = True
                break
            visited_versions.add(predecessor.revision.version_id)
            current = predecessor

    if visible_missing_predecessor:
        topology_conflict = True
    if topology_conflict:
        for index in visible_indexes:
            reasons_by_observation[index].add(DelayReplayExclusion.REVISION_TOPOLOGY_CONFLICT)

    if visible_indexes and not topology_conflict:
        terminal_visible_index = max(
            visible_indexes,
            key=lambda index: _observation_order_key(observations[index]),
        )
        for index in visible_indexes:
            if index != terminal_visible_index:
                reasons_by_observation[index].add(
                    DelayReplayExclusion.SUPERSEDED_BY_VISIBLE_REVISION
                )
    return tuple(
        tuple(reason for reason in DelayReplayExclusion if reason in reasons)
        for reasons in reasons_by_observation
    )


@dataclass(frozen=True, slots=True)
class DelayReplayOffsetResult:
    """All immutable revision decisions for one required delay."""

    delay_seconds: int
    decisions: tuple[DelayReplayDecision, ...]
    selection_context: DelayReplaySelectionContext
    _parent_integrity_guard: _DelayReplayParentIntegrityGuard | None = field(
        init=False,
        default=None,
        repr=False,
        compare=False,
    )
    _authoritative_parent_integrity_guard: _DelayReplayParentIntegrityGuard | None = field(
        init=False,
        default=None,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        self.validate()

    def _bind_parent_integrity_guard(self, guard: _DelayReplayParentIntegrityGuard) -> None:
        if (
            self._parent_integrity_guard is not None
            or self._authoritative_parent_integrity_guard is not None
        ):
            raise ValueError("offset already belongs to a result")
        object.__setattr__(self, "_parent_integrity_guard", guard)
        object.__setattr__(self, "_authoritative_parent_integrity_guard", guard)

    def _validate_local_integrity(self) -> None:
        _require_delay_second(self.delay_seconds)
        if not isinstance(self.selection_context, DelayReplaySelectionContext):
            raise TypeError("selection_context must be a DelayReplaySelectionContext")
        self.selection_context._validate_local_integrity()
        if (
            not isinstance(self.decisions, tuple)
            or not self.decisions
            or not all(isinstance(decision, DelayReplayDecision) for decision in self.decisions)
        ):
            raise TypeError("decisions must contain DelayReplayDecision values")
        for decision in self.decisions:
            decision._validate_local_integrity()
            if decision.selection_context is not self.selection_context:
                raise ValueError("decisions must share the offset selection context")
        if any(
            decision.observation.delay_seconds != self.delay_seconds for decision in self.decisions
        ):
            raise ValueError("decisions must match the offset delay")
        if tuple(decision.observation for decision in self.decisions) != (
            self.selection_context.observations
        ):
            raise ValueError("decisions must retain the complete selection context history")
        if sum(not decision.exclusions for decision in self.decisions) > 1:
            raise ValueError("an offset result may have at most one eligible revision")

    def validate(self) -> None:
        """Revalidate one complete delay bucket and its containing result."""
        self._validate_local_integrity()
        _validate_parent_integrity_binding(
            self._parent_integrity_guard,
            self._authoritative_parent_integrity_guard,
        )

    @property
    def eligible_observation(self) -> SavedReferenceObservation | None:
        self.validate()
        return next(
            (decision.observation for decision in self.decisions if decision.eligible),
            None,
        )

    @property
    def one_side_cost_estimate(self) -> OneSideCostEstimate | None:
        self.validate()
        return next(
            (decision._cost_estimate for decision in self.decisions if decision.eligible),
            None,
        )


def _cost_estimate_payload(estimate: OneSideCostEstimate | None) -> dict[str, str] | None:
    if estimate is None:
        return None
    return {
        "cost_assumption_version": estimate.cost_assumption_version.value,
        "fixed_cost": _canonical_decimal(estimate.fixed_cost),
        "proportional_bps": _canonical_decimal(estimate.proportional_bps),
        "proportional_cost": _canonical_decimal(estimate.proportional_cost),
        "reference_value": _canonical_decimal(estimate.reference_value),
        "total_cost": _canonical_decimal(estimate.total_cost),
    }


def _offset_result_payload(offset: DelayReplayOffsetResult) -> dict[str, Any]:
    decisions: list[dict[str, Any]] = []
    for decision in offset.decisions:
        observation = decision.observation
        decisions.append(
            {
                "cost_estimate": _cost_estimate_payload(decision._cost_estimate),
                "evidence_id": observation.evidence.evidence_id.value,
                "evidence_provenance": {
                    "provenance_id": observation.evidence.provenance.provenance_id.value,
                    "source": observation.evidence.provenance.source,
                    "source_reference": observation.evidence.provenance.source_reference,
                },
                "exclusions": [reason.value for reason in decision.exclusions],
                "lineage_id": observation.lineage_id.value,
                "knowledge": {
                    "ingested_at": _canonical_timestamp(
                        observation.knowledge.availability.ingested_at
                    ),
                    "parsed_at": _canonical_timestamp(observation.knowledge.parsed_at),
                    "recorded_at": _canonical_timestamp(observation.knowledge.recorded_at),
                    "source_availability_quality": (
                        observation.knowledge.availability.source_availability_quality.value
                    ),
                    "source_available_at": _canonical_timestamp(
                        observation.knowledge.availability.source_available_at
                    ),
                },
                "observed_at": _canonical_timestamp(observation.observed_at),
                "reference_value": (
                    None
                    if observation.reference_value is None
                    else _canonical_decimal(observation.reference_value)
                ),
                "revision_kind": observation.revision.kind.value,
                "revision_available_at": _canonical_timestamp(
                    observation.revision.revision_available_at
                ),
                "revision_predecessor": (
                    None
                    if observation.revision.predecessor_version_id is None
                    else observation.revision.predecessor_version_id.value
                ),
                "state": observation.state.value,
                "version_id": observation.revision.version_id.value,
            }
        )
    return {"decisions": decisions, "delay_seconds": offset.delay_seconds}


def _reference_set_content_digest(reference_set: SavedEventReferenceSet) -> str:
    payload = {
        "event_as_of": _canonical_timestamp(reference_set.event_as_of),
        "event_id": reference_set.event_id.value,
        "observations": [
            _selection_observation_payload(observation)
            for observation in reference_set.observations
        ],
    }
    return sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _offsets_content_digest(offsets: tuple[DelayReplayOffsetResult, ...]) -> str:
    payload = {"offsets": [_offset_result_payload(offset) for offset in offsets]}
    return sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class _DelayReplayOffsetGraphBinding:
    """Exact identities for one result-owned offset graph, without recursive validation."""

    _offset: DelayReplayOffsetResult = field(repr=False)
    _selection_context: DelayReplaySelectionContext = field(repr=False)
    _context_observations: tuple[SavedReferenceObservation, ...] = field(repr=False)
    _decisions: tuple[DelayReplayDecision, ...] = field(repr=False)
    _decision_observations: tuple[SavedReferenceObservation, ...] = field(repr=False)
    _decision_exclusions: tuple[tuple[DelayReplayExclusion, ...], ...] = field(repr=False)
    _cost_estimates: tuple[OneSideCostEstimate | None, ...] = field(repr=False)

    @classmethod
    def capture(cls, offset: DelayReplayOffsetResult) -> _DelayReplayOffsetGraphBinding:
        decisions = offset.decisions
        return cls(
            offset,
            offset.selection_context,
            offset.selection_context.observations,
            decisions,
            tuple(decision.observation for decision in decisions),
            tuple(decision.exclusions for decision in decisions),
            tuple(decision._cost_estimate for decision in decisions),
        )

    def validate_identities(self) -> None:
        if (
            self._offset.selection_context is not self._selection_context
            or self._offset.decisions is not self._decisions
            or self._selection_context.observations is not self._context_observations
        ):
            raise ValueError("parent result nested graph identity changed after construction")
        for current, captured in zip(
            self._selection_context.observations,
            self._context_observations,
            strict=True,
        ):
            if current is not captured:
                raise ValueError("parent result observation identity changed after construction")
        for decision, observation, exclusions, estimate in zip(
            self._decisions,
            self._decision_observations,
            self._decision_exclusions,
            self._cost_estimates,
            strict=True,
        ):
            if (
                decision.observation is not observation
                or decision.selection_context is not self._selection_context
                or decision.exclusions is not exclusions
                or decision._cost_estimate is not estimate
            ):
                raise ValueError("parent result nested graph identity changed after construction")


@dataclass(frozen=True, slots=True)
class _DelayReplayParentIntegrityGuard:
    """Result-owned immutable seal shared by every child public-value accessor."""

    _result: DelayReplayResult = field(repr=False)
    _manifest: DelayReplayManifest = field(repr=False)
    _reference_set: SavedEventReferenceSet = field(repr=False)
    _reference_observations: tuple[SavedReferenceObservation, ...] = field(repr=False)
    _offsets: tuple[DelayReplayOffsetResult, ...] = field(repr=False)
    _offset_bindings: tuple[_DelayReplayOffsetGraphBinding, ...] = field(repr=False)
    _manifest_content_digest: str = field(repr=False)
    _reference_set_content_digest: str = field(repr=False)
    _offsets_content_digest: str = field(repr=False)

    @classmethod
    def capture(cls, result: DelayReplayResult) -> _DelayReplayParentIntegrityGuard:
        return cls(
            result,
            result._manifest,
            result._reference_set,
            result._reference_set.observations,
            result._offsets,
            tuple(_DelayReplayOffsetGraphBinding.capture(offset) for offset in result._offsets),
            result._manifest_content_digest,
            result._reference_set_content_digest,
            result._offsets_content_digest,
        )

    def validate(self) -> None:
        """Check exact parent/nested identities and content without invoking child validation."""
        if (
            self._result._parent_integrity_guard is not self
            or self._result._authoritative_parent_integrity_guard is not self
        ):
            raise ValueError("parent result integrity binding changed after construction")
        if self._result._manifest is not self._manifest:
            raise ValueError("result manifest identity changed after construction")
        if self._result._reference_set is not self._reference_set:
            raise ValueError("result reference_set identity changed after construction")
        if self._result._offsets is not self._offsets:
            raise ValueError("result offsets identity changed after construction")
        for digest, field_name in (
            (self._manifest_content_digest, "manifest"),
            (self._reference_set_content_digest, "reference_set"),
            (self._offsets_content_digest, "offsets"),
        ):
            if not isinstance(digest, str) or len(digest) != 64:
                raise ValueError(f"parent result {field_name} digest must be a SHA-256 digest")
        if self._manifest_content_digest != self._manifest._structural_content_digest():
            raise ValueError(
                "result manifest changed after construction: "
                "parent result manifest content changed after construction"
            )
        if self._reference_set_content_digest != _reference_set_content_digest(self._reference_set):
            raise ValueError(
                "result reference_set changed after construction: "
                "parent result reference_set content changed after construction"
            )
        if self._offsets_content_digest != _offsets_content_digest(self._offsets):
            raise ValueError(
                "result offsets changed after construction: "
                "parent result offsets content changed after construction"
            )
        if self._reference_set.observations is not self._reference_observations:
            raise ValueError("parent result nested graph identity changed after construction")
        for current, captured in zip(
            self._reference_set.observations,
            self._reference_observations,
            strict=True,
        ):
            if current is not captured:
                raise ValueError("parent result observation identity changed after construction")
        for offset, binding in zip(self._offsets, self._offset_bindings, strict=True):
            if offset is not binding._offset:
                raise ValueError("parent result offset identity changed after construction")
            binding.validate_identities()


@dataclass(frozen=True, slots=True, init=False)
class DelayReplayResult:
    """A deterministic five-delay report containing reference and cost evidence only."""

    _manifest: DelayReplayManifest = field(repr=False)
    _reference_set: SavedEventReferenceSet = field(repr=False)
    _offsets: tuple[DelayReplayOffsetResult, ...] = field(repr=False)
    _authoritative_manifest: DelayReplayManifest = field(
        init=False,
        repr=False,
        compare=False,
    )
    _authoritative_reference_set: SavedEventReferenceSet = field(
        init=False,
        repr=False,
        compare=False,
    )
    _authoritative_offsets: tuple[DelayReplayOffsetResult, ...] = field(
        init=False,
        repr=False,
        compare=False,
    )
    _manifest_content_digest: str = field(init=False, repr=False, compare=False)
    _reference_set_content_digest: str = field(init=False, repr=False, compare=False)
    _offsets_content_digest: str = field(init=False, repr=False, compare=False)
    _parent_integrity_guard: _DelayReplayParentIntegrityGuard = field(
        init=False,
        repr=False,
        compare=False,
    )
    _authoritative_parent_integrity_guard: _DelayReplayParentIntegrityGuard = field(
        init=False,
        repr=False,
        compare=False,
    )

    def __init__(
        self,
        manifest: DelayReplayManifest,
        reference_set: SavedEventReferenceSet,
        offsets: tuple[DelayReplayOffsetResult, ...],
    ) -> None:
        if not isinstance(manifest, DelayReplayManifest):
            raise TypeError("manifest must be a DelayReplayManifest")
        manifest.validate()
        object.__setattr__(self, "_manifest", manifest)
        object.__setattr__(self, "_reference_set", reference_set)
        object.__setattr__(self, "_offsets", offsets)
        object.__setattr__(self, "_authoritative_manifest", manifest)
        object.__setattr__(self, "_authoritative_reference_set", reference_set)
        object.__setattr__(self, "_authoritative_offsets", offsets)
        object.__setattr__(
            self,
            "_manifest_content_digest",
            manifest._structural_content_digest(),
        )
        self._validate_manifest_binding()
        self._validate_inputs()
        self._preflight_child_ownership()
        object.__setattr__(
            self,
            "_reference_set_content_digest",
            self._current_reference_set_content_digest(),
        )
        object.__setattr__(
            self,
            "_offsets_content_digest",
            self._current_offsets_content_digest(),
        )
        parent_integrity_guard = _DelayReplayParentIntegrityGuard.capture(self)
        object.__setattr__(self, "_parent_integrity_guard", parent_integrity_guard)
        object.__setattr__(
            self,
            "_authoritative_parent_integrity_guard",
            parent_integrity_guard,
        )
        for offset in self._offsets:
            offset.selection_context._bind_parent_integrity_guard(parent_integrity_guard)
            for decision in offset.decisions:
                decision._bind_parent_integrity_guard(parent_integrity_guard)
            offset._bind_parent_integrity_guard(parent_integrity_guard)
        self.validate()

    def _preflight_child_ownership(self) -> None:
        for offset in self._offsets:
            selection_context = offset.selection_context
            if (
                selection_context._parent_integrity_guard is not None
                or selection_context._authoritative_parent_integrity_guard is not None
            ):
                raise ValueError("selection context already belongs to a result")
            for decision in offset.decisions:
                if (
                    decision._parent_integrity_guard is not None
                    or decision._authoritative_parent_integrity_guard is not None
                ):
                    raise ValueError("decision already belongs to a result")
            if (
                offset._parent_integrity_guard is not None
                or offset._authoritative_parent_integrity_guard is not None
            ):
                raise ValueError("offset already belongs to a result")

    def _validate_manifest_binding(self) -> None:
        if (
            not isinstance(self._authoritative_manifest, DelayReplayManifest)
            or self._manifest is not self._authoritative_manifest
        ):
            raise ValueError("result manifest identity changed after construction")
        self._manifest.validate()
        if (
            not isinstance(self._manifest_content_digest, str)
            or len(self._manifest_content_digest) != 64
        ):
            raise ValueError("result manifest content digest must be a SHA-256 digest")
        if self._manifest_content_digest != self._manifest._structural_content_digest():
            raise ValueError("result manifest changed after construction")

    def _validate_inputs(self) -> None:
        if not isinstance(self._reference_set, SavedEventReferenceSet):
            raise TypeError("reference_set must be a SavedEventReferenceSet")
        self._reference_set.validate()
        if self._reference_set.event_id != self._manifest.event_id:
            raise ValueError("reference_set and manifest must identify the same event")
        if self._reference_set.event_as_of != self._manifest.event_as_of:
            raise ValueError("reference_set and manifest must retain the same event_as_of")
        if not isinstance(self._offsets, tuple) or not all(
            isinstance(offset, DelayReplayOffsetResult) for offset in self._offsets
        ):
            raise TypeError("offsets must contain only DelayReplayOffsetResult values")
        if tuple(offset.delay_seconds for offset in self._offsets) != REQUIRED_DELAY_SECONDS:
            raise ValueError("offsets must contain the five required delays in deterministic order")
        for offset in self._offsets:
            offset.validate()
            if offset.selection_context.manifest is not self._manifest:
                raise ValueError("offset selection contexts must bind the result manifest")
        retained = tuple(
            decision.observation for offset in self._offsets for decision in offset.decisions
        )
        if retained != self._reference_set.observations:
            raise ValueError("offset decisions must retain every canonical reference revision")
        if any(
            retained_observation is not reference_observation
            for retained_observation, reference_observation in zip(
                retained,
                self._reference_set.observations,
                strict=True,
            )
        ):
            raise ValueError("offset decisions must retain the exact reference-set revisions")
        for offset in self._offsets:
            observations = tuple(decision.observation for decision in offset.decisions)
            expected_exclusions = observation_history_exclusions(observations, self._manifest)
            if tuple(decision.exclusions for decision in offset.decisions) != expected_exclusions:
                raise ValueError("offset decisions must retain the exact derived exclusions")
            for decision in offset.decisions:
                if not decision.exclusions:
                    if decision.observation.reference_value is None:
                        raise ValueError("an eligible observation must retain reference_value")
                    expected_estimate = self._manifest.cost_policy.estimate(
                        decision.observation.reference_value
                    )
                    if decision._cost_estimate != expected_estimate:
                        raise ValueError("eligible cost estimate must match the manifest policy")

    def _current_reference_set_content_digest(self) -> str:
        return _reference_set_content_digest(self._reference_set)

    def _current_offsets_content_digest(self) -> str:
        return _offsets_content_digest(self._offsets)

    def _validate_result_binding(self) -> None:
        if (
            not isinstance(self._authoritative_reference_set, SavedEventReferenceSet)
            or self._reference_set is not self._authoritative_reference_set
        ):
            raise ValueError("result reference_set identity changed after construction")
        if (
            not isinstance(self._authoritative_offsets, tuple)
            or self._offsets is not self._authoritative_offsets
        ):
            raise ValueError("result offsets identity changed after construction")
        for digest, field_name in (
            (self._reference_set_content_digest, "reference_set"),
            (self._offsets_content_digest, "offsets"),
        ):
            if not isinstance(digest, str) or len(digest) != 64:
                raise ValueError(f"result {field_name} content digest must be a SHA-256 digest")
        if self._reference_set_content_digest != self._current_reference_set_content_digest():
            raise ValueError("result reference_set changed after construction")
        if self._offsets_content_digest != self._current_offsets_content_digest():
            raise ValueError("result offsets changed after construction")
        _validate_parent_integrity_binding(
            self._parent_integrity_guard,
            self._authoritative_parent_integrity_guard,
        )

    def validate(self) -> None:
        """Revalidate the complete manifest, histories, decisions, and offsets."""
        self._validate_manifest_binding()
        self._validate_inputs()
        self._validate_result_binding()

    @property
    def manifest(self) -> DelayReplayManifest:
        """Return manifest metadata only after revalidating the complete result binding."""
        self.validate()
        return self._manifest

    @property
    def reference_set(self) -> SavedEventReferenceSet:
        """Return source history only after revalidating the complete result."""
        self.validate()
        return self._reference_set

    @property
    def offsets(self) -> tuple[DelayReplayOffsetResult, ...]:
        """Return result offsets only after revalidating the complete result binding."""
        self.validate()
        return self._offsets

    def canonical_payload(self) -> dict[str, Any]:
        """Return deterministic result identity while preserving exclusions and revisions."""
        self.validate()
        return {
            "manifest_digest": self._manifest.manifest_digest,
            "offsets": [_offset_result_payload(offset) for offset in self._offsets],
        }

    @property
    def result_digest(self) -> str:
        return sha256(_canonical_json(self.canonical_payload()).encode("utf-8")).hexdigest()


def delay_replay_contract_field_names() -> frozenset[str]:
    """Expose domain record fields for focused safety-contract introspection."""
    record_types = (
        OneSideCostPolicy,
        OneSideCostEstimate,
        SavedReferenceObservation,
        SavedEventReferenceSet,
        DelayReplayManifest,
        DelayReplaySelectionContext,
        DelayReplayDecision,
        DelayReplayOffsetResult,
        DelayReplayResult,
    )
    return frozenset(field.name for record_type in record_types for field in fields(record_type))
