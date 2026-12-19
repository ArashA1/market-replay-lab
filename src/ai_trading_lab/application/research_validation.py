"""Pure local orchestration for reproducible walk-forward research validation."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, fields, is_dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from hashlib import sha256
from threading import Lock
from typing import Any, cast
from weakref import ReferenceType, ref

from ai_trading_lab.application.historical_snapshot_codec import (
    canonical_snapshot_bytes,
    snapshot_from_canonical_bytes,
)
from ai_trading_lab.application.ports.research_validation import (
    HoldoutReleaseClaim,
    HoldoutReleaseLedger,
)
from ai_trading_lab.domain.data import (
    Availability,
    ConflictStatus,
    ContentHash,
    ContentHashAlgorithm,
    ContentIdentity,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    NormalizedProvenance,
    ObservationConflict,
    ObservationConflictEvidence,
    PointInTimeQuery,
    QualityAssessment,
    QualityFinding,
    QualitySeverity,
    QualityStatus,
    RawArtifactReference,
    RevisionKind,
    RevisionMetadata,
)
from ai_trading_lab.domain.financial import CurrencyCode
from ai_trading_lab.domain.historical import (
    ConflictCriticality,
    CorporateAction,
    CorporateActionKind,
    CriticalInstrumentConflict,
    DailyBar,
    HistoricalDatasetManifest,
    HistoricalSnapshot,
    PriceBasis,
    TradingSession,
    UniverseMembership,
    select_corporate_actions_at,
    select_daily_bars_at,
    select_universe_memberships_at,
)
from ai_trading_lab.domain.identifiers import (
    ConflictId,
    ExperimentId,
    IdentityAssignmentId,
    InstrumentId,
    ListingId,
    NormalizedObservationId,
    ObservationLineageId,
    ProvenanceId,
    RawArtifactId,
    StrategyId,
    UniverseMembershipLineageId,
    VersionRef,
)
from ai_trading_lab.domain.instruments import (
    AssetClass,
    IdentityAssignmentMetadata,
    InstrumentRef,
    ListingAssignment,
    SymbolAssignment,
)
from ai_trading_lab.domain.research_validation import (
    CanonicalConfiguration,
    ConfigurationParameter,
    HoldoutReleaseCommitment,
    HoldoutReleaseRequest,
    HoldoutSeal,
    ResearchCostPolicy,
    ResearchExperimentIntake,
    ResearchValidationBinding,
    SessionRange,
    WalkForwardFold,
    WalkForwardPlan,
    WalkForwardSplitPolicy,
    build_walk_forward_plan,
    observation_partition_identity,
)
from ai_trading_lab.domain.snapshots import select_observation_conflicts_at
from ai_trading_lab.domain.strategies import StrategyRef
from ai_trading_lab.domain.temporal import EffectiveTimeRange, TimestampQuality, UtcTimestamp

_SHA256_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def _require_digest(value: object, *, field_name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a string")
    if _SHA256_DIGEST.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a lowercase SHA-256 digest")
    return value


def _snapshot_digest(snapshot: HistoricalSnapshot) -> str:
    return sha256(canonical_snapshot_bytes(snapshot)).hexdigest()


def _partition_content_digest(snapshot: HistoricalSnapshot) -> str:
    """Hash exact retained partition evidence without complete-snapshot manifest metadata."""
    decoded: object = json.loads(canonical_snapshot_bytes(snapshot))
    if not isinstance(decoded, dict) or not isinstance(decoded.get("manifest"), dict):
        raise ValueError("canonical snapshot bytes must contain a manifest object")
    partition_payload = dict(decoded)
    del partition_payload["manifest"]
    canonical = json.dumps(
        partition_payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True
    ).encode("ascii")
    return sha256(canonical).hexdigest()


@dataclass(frozen=True, slots=True, weakref_slot=True)
class _SourceSnapshotAttestation:
    """Scalar proof derived while the complete caller source exists transiently.

    The screening authority deliberately retains no complete source snapshot and no canonical
    source bytes.  This attestation is sufficient to bind the authority-owned sessions 0-54
    projection to the source that was exact-validated during preparation without retaining any
    session, bar, action, or date from the untouched holdout.
    """

    source_digest: str
    source_manifest_id: str
    source_data_version: str
    source_session_count: int
    holdout_identity: str
    holdout_seal_digest: str

    def __post_init__(self) -> None:
        _require_digest(self.source_digest, field_name="attested source snapshot digest")
        if type(self.source_manifest_id) is not str or not self.source_manifest_id:
            raise TypeError("attested source manifest identity must be a non-empty string")
        if type(self.source_data_version) is not str or not self.source_data_version:
            raise TypeError("attested source data version must be a non-empty string")
        if type(self.source_session_count) is not int:
            raise TypeError("attested source session count must be a built-in integer")
        if self.source_session_count <= 0:
            raise ValueError("attested source session count must be positive")
        _require_digest(self.holdout_identity, field_name="attested holdout identity")
        _require_digest(self.holdout_seal_digest, field_name="attested holdout seal digest")


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class PreHoldoutResearchValidation:
    """A complete audit-unit projection that contains no untouched-holdout observation."""

    intake: ResearchExperimentIntake
    cost_policy: ResearchCostPolicy
    split_plan: WalkForwardPlan
    binding: ResearchValidationBinding
    holdout_seal: HoldoutSeal
    pre_holdout_identity: str
    pre_holdout_digest: str
    _pre_holdout_snapshot: HistoricalSnapshot = field(repr=False)

    def __init__(
        self,
        intake: ResearchExperimentIntake,
        cost_policy: ResearchCostPolicy,
        split_plan: WalkForwardPlan,
        binding: ResearchValidationBinding,
        holdout_seal: HoldoutSeal,
        pre_holdout_identity: str,
        pre_holdout_digest: str,
        _pre_holdout_snapshot: HistoricalSnapshot,
    ) -> None:
        object.__setattr__(self, "intake", intake)
        object.__setattr__(self, "cost_policy", cost_policy)
        object.__setattr__(self, "split_plan", split_plan)
        object.__setattr__(self, "binding", binding)
        object.__setattr__(self, "holdout_seal", holdout_seal)
        object.__setattr__(self, "pre_holdout_identity", pre_holdout_identity)
        object.__setattr__(self, "pre_holdout_digest", pre_holdout_digest)
        object.__setattr__(self, "_pre_holdout_snapshot", _pre_holdout_snapshot)
        self.__post_init__()

    def __post_init__(self) -> None:
        if type(self.intake) is not ResearchExperimentIntake:
            raise TypeError("intake must be a ResearchExperimentIntake")
        if type(self.cost_policy) is not ResearchCostPolicy:
            raise TypeError("cost_policy must be a ResearchCostPolicy")
        if type(self.split_plan) is not WalkForwardPlan:
            raise TypeError("split_plan must be a WalkForwardPlan")
        if type(self.binding) is not ResearchValidationBinding:
            raise TypeError("binding must be a ResearchValidationBinding")
        if type(self.holdout_seal) is not HoldoutSeal:
            raise TypeError("holdout_seal must be a HoldoutSeal")
        if type(self._pre_holdout_snapshot) is not HistoricalSnapshot:
            raise TypeError("pre-holdout snapshot must be a HistoricalSnapshot")
        _require_digest(self.pre_holdout_identity, field_name="pre_holdout_identity")
        _require_digest(self.pre_holdout_digest, field_name="pre_holdout_digest")
        if _snapshot_digest(self._pre_holdout_snapshot) != self.pre_holdout_digest:
            raise ValueError("pre-holdout digest must bind the retained projection")
        if self.holdout_seal.holdout_range != self.split_plan.untouched_holdout:
            raise ValueError("holdout seal range must match the split plan")
        if self.holdout_seal.instrument_ids != self.intake.instrument_ids:
            raise ValueError("holdout seal instruments must match the intake")
        if self.holdout_seal.experiment_fingerprint != self.binding.fingerprint:
            raise ValueError("holdout seal must match the experiment fingerprint")
        if self.holdout_seal.snapshot_digest != self.binding.snapshot_digest:
            raise ValueError("holdout seal must match the source snapshot digest")

    def _validate_integrity(self) -> None:
        _rederive_pre_holdout_projection(self)

    @property
    def pre_holdout_snapshot(self) -> HistoricalSnapshot:
        """Return the retained projection after authority-backed attestation revalidation."""
        return _rederive_pre_holdout_projection(self)

    def release_request(self, requested_at: UtcTimestamp) -> HoldoutReleaseRequest:
        """Bind a release request to this exact prepared fingerprint and audit unit."""
        self._validate_integrity()
        if not isinstance(requested_at, UtcTimestamp):
            raise TypeError("requested_at must be a UtcTimestamp")
        if requested_at < self.intake.created_at:
            raise ValueError("requested_at must not be before intake creation")
        return HoldoutReleaseRequest(
            self.binding.fingerprint,
            self.pre_holdout_digest,
            self.holdout_seal.digest,
            requested_at,
            False,
        )


@dataclass(frozen=True, slots=True)
class _IssuedPreparationRecord:
    """Module-owned screening issuance retained only for one exact live preparation."""

    preparation_ref: ReferenceType[PreHoldoutResearchValidation] = field(repr=False)
    generation: int
    source_attestation: _SourceSnapshotAttestation = field(repr=False)
    source_digest: str
    pre_holdout_snapshot: HistoricalSnapshot = field(repr=False)
    returned_pre_holdout_snapshot: HistoricalSnapshot = field(repr=False)
    pre_holdout_digest: str


@dataclass(frozen=True, slots=True)
class _IssuedPreparationIdentityAnchor:
    """Independent exact-identity anchor outside every replaceable installed field."""

    record: _IssuedPreparationRecord = field(repr=False)
    preparation_ref: ReferenceType[PreHoldoutResearchValidation] = field(repr=False)
    generation: int
    source_attestation_ref: ReferenceType[_SourceSnapshotAttestation] = field(repr=False)
    pre_holdout_snapshot: HistoricalSnapshot = field(repr=False)
    returned_pre_holdout_snapshot: HistoricalSnapshot = field(repr=False)
    source_digest: str
    pre_holdout_digest: str
    issuance_scalar_digest: str


@dataclass(frozen=True, slots=True)
class _PreparedIssuanceCandidate:
    """Graph-disjoint authority material awaiting one non-validating installation."""

    prepared: PreHoldoutResearchValidation = field(repr=False)
    preparation_id: int
    source_attestation: _SourceSnapshotAttestation = field(repr=False)
    source_digest: str
    pre_holdout_snapshot: HistoricalSnapshot = field(repr=False)
    returned_pre_holdout_snapshot: HistoricalSnapshot = field(repr=False)
    pre_holdout_digest: str
    issuance_scalar_digest: str
    commitment: HoldoutReleaseCommitment = field(repr=False)


def _fresh_cutoffs(cutoffs: KnowledgeCutoffs) -> KnowledgeCutoffs:
    """Reconstruct one knowledge-cutoff graph without retaining caller value objects."""
    return KnowledgeCutoffs(
        UtcTimestamp(cutoffs.source_availability_cutoff.value),
        UtcTimestamp(cutoffs.local_ingestion_cutoff.value),
        UtcTimestamp(cutoffs.revision_availability_cutoff.value),
        UtcTimestamp(cutoffs.normalized_parsing_cutoff.value),
        UtcTimestamp(cutoffs.recording_cutoff.value),
    )


def _fresh_intake(intake: ResearchExperimentIntake) -> ResearchExperimentIntake:
    """Reconstruct the complete intake graph from immutable scalar values."""
    configuration = CanonicalConfiguration(
        VersionRef(intake.configuration.version.value),
        tuple(
            ConfigurationParameter(parameter.name, parameter.value)
            for parameter in intake.configuration.parameters
        ),
    )
    return ResearchExperimentIntake(
        ExperimentId(intake.experiment_id.value),
        intake.snapshot_manifest_id,
        intake.snapshot_digest,
        StrategyRef(
            StrategyId(intake.strategy.strategy_id.value),
            VersionRef(intake.strategy.version.value),
        ),
        tuple(InstrumentId(value.value) for value in intake.instrument_ids),
        configuration,
        VersionRef(intake.data_version.value),
        VersionRef(intake.code_version.value),
        VersionRef(intake.cost_policy_version.value),
        VersionRef(intake.split_policy_version.value),
        _fresh_cutoffs(intake.knowledge_cutoffs),
        UtcTimestamp(intake.created_at.value),
        False,
    )


def _fresh_cost_policy(cost_policy: ResearchCostPolicy) -> ResearchCostPolicy:
    return ResearchCostPolicy(
        VersionRef(cost_policy.version.value),
        CurrencyCode(cost_policy.currency.value),
        cost_policy.proportional_rate,
        cost_policy.fixed_cost,
    )


def _fresh_split_plan(split_plan: WalkForwardPlan) -> WalkForwardPlan:
    policy = split_plan.policy
    fresh_policy = WalkForwardSplitPolicy(
        VersionRef(policy.version.value),
        policy.train_sessions,
        policy.validation_sessions,
        policy.step_sessions,
        policy.purge_sessions,
        policy.embargo_sessions,
        policy.holdout_sessions,
        policy.label_horizon_sessions,
    )
    fresh_plan = build_walk_forward_plan(split_plan.total_sessions, fresh_policy)
    if fresh_plan.digest != split_plan.digest:
        raise ValueError("reconstructed walk-forward plan changed during issuance preflight")
    return fresh_plan


def _fresh_binding(binding: ResearchValidationBinding) -> ResearchValidationBinding:
    return ResearchValidationBinding(
        binding.intake_digest,
        binding.snapshot_digest,
        binding.configuration_digest,
        VersionRef(binding.code_version.value),
        VersionRef(binding.data_version.value),
        binding.cost_policy_digest,
        binding.split_policy_digest,
        binding.split_plan_digest,
    )


def _fresh_holdout_seal(seal: HoldoutSeal) -> HoldoutSeal:
    return HoldoutSeal(
        seal.experiment_fingerprint,
        seal.snapshot_digest,
        SessionRange(seal.holdout_range.start, seal.holdout_range.end),
        tuple(InstrumentId(value.value) for value in seal.instrument_ids),
        seal.holdout_identity,
    )


def _fresh_release_commitment(
    commitment: HoldoutReleaseCommitment,
) -> HoldoutReleaseCommitment:
    """Reconstruct the outward ledger graph independently from all authority graphs."""
    return HoldoutReleaseCommitment(
        intake_digest=commitment.intake_digest,
        snapshot_manifest_id=commitment.snapshot_manifest_id,
        snapshot_digest=commitment.snapshot_digest,
        pre_holdout_identity=commitment.pre_holdout_identity,
        pre_holdout_digest=commitment.pre_holdout_digest,
        configuration_digest=commitment.configuration_digest,
        code_version=VersionRef(commitment.code_version.value),
        data_version=VersionRef(commitment.data_version.value),
        cost_policy_version=VersionRef(commitment.cost_policy_version.value),
        cost_policy_digest=commitment.cost_policy_digest,
        split_policy_version=VersionRef(commitment.split_policy_version.value),
        split_policy_digest=commitment.split_policy_digest,
        split_plan_digest=commitment.split_plan_digest,
        knowledge_cutoffs=_fresh_cutoffs(commitment.knowledge_cutoffs),
        holdout_identity=commitment.holdout_identity,
        holdout_seal_digest=commitment.holdout_seal_digest,
        experiment_fingerprint=commitment.experiment_fingerprint,
    )


def _identity_bearing_graph(value: object) -> tuple[object, ...]:
    """Retain every non-scalar graph node for exact preflight disjointness checks."""
    nodes: list[object] = []
    seen: dict[int, object] = {}

    def visit(item: object) -> None:
        if item is None:
            return
        item_type = type(item)
        if item_type in {str, bool, int, Decimal, date, datetime, bytes} or isinstance(item, Enum):
            return
        identity = id(item)
        if seen.get(identity) is item:
            return
        seen[identity] = item
        if item_type is tuple:
            values = cast(tuple[object, ...], item)
            # CPython intentionally interns the one exact empty tuple.  It has no owned content
            # and therefore cannot act as a cross-graph mutation or identity channel.
            if values:
                nodes.append(values)
            for nested in values:
                visit(nested)
            return
        if not is_dataclass(item):
            raise TypeError("issuance graph contains an unsupported identity-bearing object")
        nodes.append(item)
        for record_field in fields(cast(Any, item)):
            visit(getattr(item, record_field.name))

    visit(value)
    return tuple(nodes)


def _require_graph_disjoint(*values: object) -> None:
    """Require every supplied graph to own its complete non-scalar node set."""
    inventories = tuple(_identity_bearing_graph(value) for value in values)
    for index, inventory in enumerate(inventories):
        identities = {id(value): value for value in inventory}
        for other in inventories[index + 1 :]:
            if any(identities.get(id(value)) is value for value in other):
                raise ValueError("issuance preflight graphs must be identity-disjoint")


class _PreparationIssuanceAuthority:
    """Fixed application authority that cannot be selected or carried by a caller."""

    __slots__ = ("_identity_anchors", "_lock", "_next_generation", "_records")

    def __init__(self) -> None:
        self._lock = Lock()
        self._next_generation = 0
        self._records: dict[int, _IssuedPreparationRecord] = {}
        self._identity_anchors: dict[int, _IssuedPreparationIdentityAnchor] = {}

    def install(self, candidate: _PreparedIssuanceCandidate) -> None:
        """Publish one already validated candidate without rereading fallible content."""
        if type(candidate) is not _PreparedIssuanceCandidate:
            raise TypeError("only an exact prepared issuance candidate can be installed")
        prepared = candidate.prepared
        if type(prepared) is not PreHoldoutResearchValidation:
            raise TypeError("issuance candidate must retain an exact preparation")
        preparation_id = id(prepared)
        if preparation_id != candidate.preparation_id:
            raise ValueError("issuance candidate preparation identity changed")
        with self._lock:
            current_anchor = self._identity_anchors.get(preparation_id)
            if current_anchor is not None and current_anchor.preparation_ref() is not None:
                raise ValueError("preparation identity is already registered")
            self._next_generation += 1
            generation = self._next_generation

            def remove_dead_preparation(
                dead_ref: ReferenceType[PreHoldoutResearchValidation],
            ) -> None:
                self._remove_if_current(preparation_id, generation, dead_ref)

            preparation_ref = ref(prepared, remove_dead_preparation)
            record = _IssuedPreparationRecord(
                preparation_ref,
                generation,
                candidate.source_attestation,
                candidate.source_digest,
                candidate.pre_holdout_snapshot,
                candidate.returned_pre_holdout_snapshot,
                candidate.pre_holdout_digest,
            )
            anchor = _IssuedPreparationIdentityAnchor(
                record,
                preparation_ref,
                generation,
                ref(candidate.source_attestation),
                candidate.pre_holdout_snapshot,
                candidate.returned_pre_holdout_snapshot,
                candidate.source_digest,
                candidate.pre_holdout_digest,
                candidate.issuance_scalar_digest,
            )
            self._records[preparation_id] = record
            self._identity_anchors[preparation_id] = anchor

    def preflight(
        self,
        prepared: PreHoldoutResearchValidation,
        source_snapshot: HistoricalSnapshot,
    ) -> _PreparedIssuanceCandidate:
        """Build graph-disjoint A/B/C authority, return, and ledger graphs."""
        if type(prepared) is not PreHoldoutResearchValidation:
            raise TypeError("only an exact PreHoldoutResearchValidation can be issued")
        if type(source_snapshot) is not HistoricalSnapshot:
            raise TypeError("issued source snapshot must be an exact HistoricalSnapshot")
        _validate_exact_prepared_graph(prepared)
        _validate_exact_source_snapshot(source_snapshot)
        source_bytes = canonical_snapshot_bytes(source_snapshot)
        owned_source_snapshot = snapshot_from_canonical_bytes(source_bytes)
        _validate_exact_source_snapshot(owned_source_snapshot)
        owned_source_bytes = canonical_snapshot_bytes(owned_source_snapshot)
        if owned_source_bytes != source_bytes:
            raise ValueError("canonical source clone changed during issuance preflight")
        source_digest = sha256(owned_source_bytes).hexdigest()
        if source_digest != prepared.binding.snapshot_digest:
            raise ValueError("issued source snapshot must match the sealed binding")

        validated_digest, sessions = _validate_inputs(
            owned_source_snapshot,
            prepared.intake,
            prepared.cost_policy,
            prepared.split_plan.policy,
        )
        if validated_digest != source_digest:
            raise ValueError("canonical source clone digest changed during issuance preflight")
        pre_range = SessionRange(0, prepared.split_plan.untouched_holdout.start - 1)
        projected_snapshot = _research_projection(
            owned_source_snapshot,
            sessions,
            pre_range,
            prepared.intake,
            source_digest,
        )
        _validate_exact_source_snapshot(projected_snapshot)
        pre_holdout_bytes = canonical_snapshot_bytes(projected_snapshot)
        pre_holdout_digest = sha256(pre_holdout_bytes).hexdigest()
        if pre_holdout_digest != prepared.pre_holdout_digest:
            raise ValueError("issued projection must match the sealed pre-holdout digest")
        if pre_holdout_bytes != canonical_snapshot_bytes(prepared._pre_holdout_snapshot):
            raise ValueError("canonical source clone must reproduce the prepared projection")

        holdout_snapshot = _research_projection(
            owned_source_snapshot,
            sessions,
            prepared.split_plan.untouched_holdout,
            prepared.intake,
            source_digest,
        )
        expected_seal = _holdout_seal(
            prepared.binding,
            prepared.split_plan,
            prepared.intake,
            holdout_snapshot,
        )
        if expected_seal != prepared.holdout_seal:
            raise ValueError("issued source snapshot must reproduce the sealed holdout identity")
        source_attestation = _SourceSnapshotAttestation(
            source_digest,
            owned_source_snapshot.manifest.manifest_id,
            owned_source_snapshot.manifest.data_version.value,
            len(sessions),
            expected_seal.holdout_identity,
            expected_seal.digest,
        )

        # A is the authority-only canonical sessions 0-54 graph.  B is reconstructed from the
        # same exact bytes in a separate decode and receives independently reconstructed metadata.
        authority_pre_holdout_snapshot = snapshot_from_canonical_bytes(pre_holdout_bytes)
        returned_pre_holdout_snapshot = snapshot_from_canonical_bytes(pre_holdout_bytes)
        owned_prepared = PreHoldoutResearchValidation(
            _fresh_intake(prepared.intake),
            _fresh_cost_policy(prepared.cost_policy),
            _fresh_split_plan(prepared.split_plan),
            _fresh_binding(prepared.binding),
            _fresh_holdout_seal(prepared.holdout_seal),
            prepared.pre_holdout_identity,
            prepared.pre_holdout_digest,
            returned_pre_holdout_snapshot,
        )
        commitment = _fresh_release_commitment(
            _release_commitment(
                intake=prepared.intake,
                cost_policy=prepared.cost_policy,
                split_policy=prepared.split_plan.policy,
                split_plan=prepared.split_plan,
                binding=prepared.binding,
                pre_holdout_identity=prepared.pre_holdout_identity,
                pre_holdout_digest=prepared.pre_holdout_digest,
                holdout_seal=prepared.holdout_seal,
            )
        )
        _require_graph_disjoint(
            authority_pre_holdout_snapshot,
            owned_prepared,
            commitment,
            (source_snapshot, prepared),
        )
        issuance_scalar_digest = _issuance_scalar_anchor_digest(
            owned_prepared,
            source_attestation,
            source_digest=source_digest,
            pre_holdout_digest=pre_holdout_digest,
        )
        return _PreparedIssuanceCandidate(
            owned_prepared,
            id(owned_prepared),
            source_attestation,
            source_digest,
            authority_pre_holdout_snapshot,
            returned_pre_holdout_snapshot,
            pre_holdout_digest,
            issuance_scalar_digest,
            commitment,
        )

    def _remove_if_current(
        self,
        preparation_id: int,
        generation: int,
        dead_ref: ReferenceType[PreHoldoutResearchValidation],
    ) -> None:
        """Remove only the dead generation, never a later object reusing the same id."""
        with self._lock:
            anchor = self._identity_anchors.get(preparation_id)
            if (
                anchor is not None
                and anchor.generation == generation
                and anchor.preparation_ref is dead_ref
            ):
                self._records.pop(preparation_id, None)
                del self._identity_anchors[preparation_id]

    def require_issued(
        self,
        prepared: PreHoldoutResearchValidation,
    ) -> _IssuedPreparationRecord:
        """Return the fixed issuance only when every registered identity still matches."""
        if type(prepared) is not PreHoldoutResearchValidation:
            raise TypeError("only an exact PreHoldoutResearchValidation can be validated")
        with self._lock:
            record = self._records.get(id(prepared))
            anchor = self._identity_anchors.get(id(prepared))
            if (
                type(record) is not _IssuedPreparationRecord
                or type(anchor) is not _IssuedPreparationIdentityAnchor
                or anchor.record is not record
                or anchor.preparation_ref() is not prepared
                or record.preparation_ref is not anchor.preparation_ref
                or record.generation != anchor.generation
            ):
                raise ValueError(
                    "preparation was not issued by the application-owned source authority"
                )
        if anchor.source_attestation_ref() is not record.source_attestation:
            raise ValueError("application-issued source attestation identity changed")
        if record.pre_holdout_snapshot is not anchor.pre_holdout_snapshot:
            raise ValueError("application-issued authority projection identity changed")
        if record.returned_pre_holdout_snapshot is not anchor.returned_pre_holdout_snapshot:
            raise ValueError("application-issued returned projection anchor changed")
        if prepared._pre_holdout_snapshot is not anchor.returned_pre_holdout_snapshot:
            raise ValueError("application-issued pre-holdout projection identity changed")
        if record.source_digest != anchor.source_digest:
            raise ValueError("application-issued source digest anchor changed")
        if record.pre_holdout_digest != anchor.pre_holdout_digest:
            raise ValueError("application-issued pre-holdout digest anchor changed")
        if (
            _issuance_scalar_anchor_digest(
                prepared,
                record.source_attestation,
                source_digest=record.source_digest,
                pre_holdout_digest=record.pre_holdout_digest,
            )
            != anchor.issuance_scalar_digest
        ):
            raise ValueError("application-issued screening scalar anchor changed")
        if type(record.source_attestation) is not _SourceSnapshotAttestation:
            raise TypeError("application-issued source attestation type changed")
        record.source_attestation.__post_init__()
        if record.source_attestation.source_digest != record.source_digest:
            raise ValueError("application-issued source attestation digest changed")
        _validate_exact_source_snapshot(record.pre_holdout_snapshot)
        _validate_exact_source_snapshot(record.returned_pre_holdout_snapshot)
        authority_bytes = canonical_snapshot_bytes(record.pre_holdout_snapshot)
        returned_bytes = canonical_snapshot_bytes(record.returned_pre_holdout_snapshot)
        if authority_bytes != returned_bytes:
            raise ValueError("application-issued authority and returned projections diverged")
        if sha256(authority_bytes).hexdigest() != record.pre_holdout_digest:
            raise ValueError("application-issued pre-holdout projection digest changed")
        return record


_PREPARATION_ISSUANCE_AUTHORITY = _PreparationIssuanceAuthority()


_EXACT_PREPARED_RECORD_TYPES = frozenset(
    {
        PreHoldoutResearchValidation,
        ResearchExperimentIntake,
        CanonicalConfiguration,
        ConfigurationParameter,
        ResearchCostPolicy,
        WalkForwardSplitPolicy,
        SessionRange,
        WalkForwardFold,
        WalkForwardPlan,
        ResearchValidationBinding,
        HoldoutSeal,
        HistoricalSnapshot,
        HistoricalDatasetManifest,
        TradingSession,
        DailyBar,
        CorporateAction,
        UniverseMembership,
        ListingAssignment,
        SymbolAssignment,
        IdentityAssignmentMetadata,
        InstrumentRef,
        ObservationConflict,
        ObservationConflictEvidence,
        CriticalInstrumentConflict,
        ContentHash,
        ContentIdentity,
        RawArtifactReference,
        NormalizedProvenance,
        KnowledgeCutoffs,
        Availability,
        KnowledgeTimeline,
        RevisionMetadata,
        QualityAssessment,
        QualityFinding,
        EffectiveTimeRange,
        UtcTimestamp,
        CurrencyCode,
        StrategyRef,
        ExperimentId,
        StrategyId,
        InstrumentId,
        ListingId,
        IdentityAssignmentId,
        UniverseMembershipLineageId,
        ConflictId,
        NormalizedObservationId,
        ObservationLineageId,
        ProvenanceId,
        RawArtifactId,
        VersionRef,
    }
)
_EXACT_PREPARED_ENUM_TYPES = frozenset(
    {
        ContentHashAlgorithm,
        TimestampQuality,
        RevisionKind,
        QualitySeverity,
        QualityStatus,
        ConflictStatus,
        AssetClass,
        PriceBasis,
        CorporateActionKind,
        ConflictCriticality,
    }
)
_EXACT_PREPARED_SCALAR_TYPES = frozenset({str, bool, int, Decimal, date, datetime})


def _validate_exact_owned_value(value: object, *, path: str, seen: set[int]) -> None:
    """Reject every subclass, lookalike, and non-built-in container before behavior is used."""
    if value is None:
        return
    value_type = type(value)
    if value_type in _EXACT_PREPARED_SCALAR_TYPES:
        return
    if value_type in _EXACT_PREPARED_ENUM_TYPES:
        assert isinstance(value, Enum)
        return
    if value_type is tuple:
        for index, item in enumerate(cast(tuple[object, ...], value)):
            _validate_exact_owned_value(item, path=f"{path}[{index}]", seen=seen)
        return
    if value_type not in _EXACT_PREPARED_RECORD_TYPES:
        raise TypeError(f"{path} must use an exact application-owned frozen/slotted type")
    identity = id(value)
    if identity in seen:
        return
    seen.add(identity)
    for record_field in fields(cast(Any, value)):
        _validate_exact_owned_value(
            getattr(value, record_field.name),
            path=f"{path}.{record_field.name}",
            seen=seen,
        )
    value.__post_init__()  # type: ignore[attr-defined]


def _validate_exact_prepared_graph(prepared: PreHoldoutResearchValidation) -> None:
    _validate_exact_owned_value(prepared, path="prepared", seen=set())


def _issuance_scalar_anchor_payload(value: object, *, path: str) -> object:
    """Copy exact application-owned values into an immutable canonical scalar tree."""
    value_type = type(value)
    type_name = f"{value_type.__module__}.{value_type.__qualname__}"
    if value is None:
        return ["none"]
    if value_type is str:
        return ["str", value]
    if value_type is bool:
        return ["bool", value]
    if value_type is int:
        return ["int", value]
    if value_type is Decimal:
        decimal_value = cast(Decimal, value)
        if not decimal_value.is_finite():
            raise ValueError(f"{path} must be a finite Decimal")
        sign, digits, exponent = decimal_value.as_tuple()
        if type(exponent) is not int:
            raise ValueError(f"{path} must have a finite Decimal exponent")
        return ["decimal", sign, list(digits), exponent]
    if value_type is date:
        return ["date", cast(date, value).isoformat()]
    if value_type is datetime:
        datetime_value = cast(datetime, value)
        return [
            "datetime",
            datetime_value.isoformat(timespec="microseconds"),
            datetime_value.fold,
        ]
    if value_type in _EXACT_PREPARED_ENUM_TYPES:
        enum_value = cast(Enum, value)
        return [
            "enum",
            type_name,
            _issuance_scalar_anchor_payload(enum_value.value, path=f"{path}.value"),
        ]
    if value_type is tuple:
        return [
            "tuple",
            [
                _issuance_scalar_anchor_payload(item, path=f"{path}[{index}]")
                for index, item in enumerate(cast(tuple[object, ...], value))
            ],
        ]
    if value_type not in _EXACT_PREPARED_RECORD_TYPES | {_SourceSnapshotAttestation}:
        raise TypeError(f"{path} must use an exact application-owned scalar-bearing type")
    return [
        "record",
        type_name,
        [
            [
                record_field.name,
                _issuance_scalar_anchor_payload(
                    getattr(value, record_field.name),
                    path=f"{path}.{record_field.name}",
                ),
            ]
            for record_field in fields(cast(Any, value))
        ],
    ]


def _issuance_scalar_anchor_digest(
    prepared: PreHoldoutResearchValidation,
    source_attestation: _SourceSnapshotAttestation,
    *,
    source_digest: str,
    pre_holdout_digest: str,
) -> str:
    """Bind every issuance-time scalar that can authorize a screening case."""
    if type(prepared) is not PreHoldoutResearchValidation:
        raise TypeError("scalar anchor requires an exact issued preparation")
    if type(source_attestation) is not _SourceSnapshotAttestation:
        raise TypeError("scalar anchor requires an exact source attestation")
    _require_digest(source_digest, field_name="anchored source digest")
    _require_digest(pre_holdout_digest, field_name="anchored pre-holdout digest")
    payload = {
        "binding": _issuance_scalar_anchor_payload(prepared.binding, path="binding"),
        "binding_fingerprint": prepared.binding.fingerprint,
        "cost_policy": _issuance_scalar_anchor_payload(
            prepared.cost_policy,
            path="cost_policy",
        ),
        "holdout_seal": _issuance_scalar_anchor_payload(
            prepared.holdout_seal,
            path="holdout_seal",
        ),
        "holdout_seal_digest": prepared.holdout_seal.digest,
        "intake": _issuance_scalar_anchor_payload(prepared.intake, path="intake"),
        "pre_holdout_digest": prepared.pre_holdout_digest,
        "pre_holdout_identity": prepared.pre_holdout_identity,
        "record_pre_holdout_digest": pre_holdout_digest,
        "record_source_digest": source_digest,
        "source_attestation": _issuance_scalar_anchor_payload(
            source_attestation,
            path="source_attestation",
        ),
        "split_plan": _issuance_scalar_anchor_payload(
            prepared.split_plan,
            path="split_plan",
        ),
        "split_plan_digest": prepared.split_plan.digest,
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("ascii")
    return sha256(canonical).hexdigest()


def _validate_exact_source_snapshot(source_snapshot: HistoricalSnapshot) -> None:
    _validate_exact_owned_value(
        source_snapshot,
        path="authority.source_snapshot",
        seen=set(),
    )


def _rederive_pre_holdout_projection(
    prepared: PreHoldoutResearchValidation,
) -> HistoricalSnapshot:
    """Reproduce the sealed preparation from authority-owned sessions 0-54 and scalars."""
    _validate_exact_prepared_graph(prepared)
    issuance = _PREPARATION_ISSUANCE_AUTHORITY.require_issued(prepared)
    attestation = issuance.source_attestation
    authority_snapshot = issuance.pre_holdout_snapshot
    source_digest = attestation.source_digest
    sessions = _canonical_sessions(authority_snapshot)
    expected_plan = build_walk_forward_plan(
        attestation.source_session_count,
        prepared.split_plan.policy,
    )
    if prepared.split_plan != expected_plan:
        raise ValueError("walk-forward split policy and plan binding changed")
    if len(sessions) != expected_plan.untouched_holdout.start:
        raise ValueError("authority projection must exactly cover sessions 0-54")
    if prepared.intake.cost_policy_version != prepared.cost_policy.version:
        raise ValueError("cost policy version no longer matches the research intake")
    if prepared.intake.split_policy_version != prepared.split_plan.policy.version:
        raise ValueError("split policy version no longer matches the research intake")
    if prepared.intake.snapshot_digest != source_digest:
        raise ValueError("research intake no longer matches the attested full source digest")
    if prepared.intake.snapshot_manifest_id != attestation.source_manifest_id:
        raise ValueError("research intake no longer matches the attested source manifest")
    if prepared.intake.data_version.value != attestation.source_data_version:
        raise ValueError("research intake no longer matches the attested source data version")
    expected_binding = _binding(
        prepared.intake,
        source_digest,
        prepared.cost_policy,
        prepared.split_plan.policy,
        prepared.split_plan,
    )
    if prepared.binding != expected_binding:
        raise ValueError("sealed research-validation binding changed before screening")
    pre_range = SessionRange(0, prepared.split_plan.untouched_holdout.start - 1)
    expected_manifest_id = _projection_manifest_id(source_digest, pre_range, prepared.intake)
    if authority_snapshot.manifest.manifest_id != expected_manifest_id:
        raise ValueError("pre-holdout projection manifest changed after preparation")
    if authority_snapshot.manifest.data_version != prepared.intake.data_version:
        raise ValueError("pre-holdout projection data version changed after preparation")
    if _snapshot_digest(authority_snapshot) != prepared.pre_holdout_digest:
        raise ValueError("pre-holdout digest changed after preparation")
    if canonical_snapshot_bytes(authority_snapshot) != canonical_snapshot_bytes(
        prepared._pre_holdout_snapshot
    ):
        raise ValueError("retained pre-holdout projection changed after preparation")
    expected_identity = observation_partition_identity(
        partition_digest=_partition_content_digest(authority_snapshot),
        session_range=pre_range,
        instrument_ids=prepared.intake.instrument_ids,
        knowledge_cutoffs=prepared.intake.knowledge_cutoffs,
        purpose="pre-holdout",
    )
    if expected_identity != prepared.pre_holdout_identity:
        raise ValueError("pre-holdout partition identity changed after preparation")
    if prepared.holdout_seal.experiment_fingerprint != expected_binding.fingerprint:
        raise ValueError("holdout seal no longer matches the research-validation binding")
    if prepared.holdout_seal.snapshot_digest != source_digest:
        raise ValueError("holdout seal no longer matches the exact source snapshot")
    if prepared.holdout_seal.holdout_range != prepared.split_plan.untouched_holdout:
        raise ValueError("holdout seal range no longer matches the split plan")
    if prepared.holdout_seal.instrument_ids != prepared.intake.instrument_ids:
        raise ValueError("holdout seal instruments no longer match the research intake")
    expected_seal = HoldoutSeal(
        expected_binding.fingerprint,
        source_digest,
        prepared.split_plan.untouched_holdout,
        prepared.intake.instrument_ids,
        attestation.holdout_identity,
    )
    if (
        expected_seal.digest != attestation.holdout_seal_digest
        or prepared.holdout_seal != expected_seal
    ):
        raise ValueError("holdout seal no longer matches the attested full source")
    _PREPARATION_ISSUANCE_AUTHORITY.require_issued(prepared)
    return prepared._pre_holdout_snapshot


def validate_pre_holdout_screening_preparation(
    prepared: PreHoldoutResearchValidation,
) -> HistoricalSnapshot:
    """Revalidate exact authority projection/attestation before screening consumes it."""
    if type(prepared) is not PreHoldoutResearchValidation:
        raise TypeError("builder accepts only an exact PreHoldoutResearchValidation")
    return _rederive_pre_holdout_projection(prepared)


@dataclass(frozen=True, slots=True)
class ReleasedUntouchedHoldout:
    """A one-time released holdout retained as a complete point-in-time audit unit."""

    binding: ResearchValidationBinding
    seal: HoldoutSeal
    intake: ResearchExperimentIntake
    holdout_digest: str
    released_at: UtcTimestamp
    _holdout_snapshot: HistoricalSnapshot = field(repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.binding, ResearchValidationBinding):
            raise TypeError("binding must be a ResearchValidationBinding")
        if not isinstance(self.seal, HoldoutSeal):
            raise TypeError("seal must be a HoldoutSeal")
        if not isinstance(self.intake, ResearchExperimentIntake):
            raise TypeError("intake must be a ResearchExperimentIntake")
        if not isinstance(self._holdout_snapshot, HistoricalSnapshot):
            raise TypeError("holdout snapshot must be a HistoricalSnapshot")
        _require_digest(self.holdout_digest, field_name="holdout_digest")
        if not isinstance(self.released_at, UtcTimestamp):
            raise TypeError("released_at must be a UtcTimestamp")
        if self.seal.experiment_fingerprint != self.binding.fingerprint:
            raise ValueError("released seal must match the experiment fingerprint")
        if self.seal.instrument_ids != self.intake.instrument_ids:
            raise ValueError("released seal instruments must match the intake")
        if len(self._holdout_snapshot.sessions) != self.seal.holdout_range.length:
            raise ValueError("released snapshot must exactly cover the sealed holdout range")
        if _snapshot_digest(self._holdout_snapshot) != self.holdout_digest:
            raise ValueError("holdout digest must bind the complete released snapshot")

    @property
    def holdout_snapshot(self) -> HistoricalSnapshot:
        """Return the complete released audit unit after revalidating current content."""
        self.__post_init__()
        self.binding.__post_init__()
        self.seal.__post_init__()
        self.intake.__post_init__()
        self.intake.configuration.__post_init__()
        self._holdout_snapshot.__post_init__()
        return self._holdout_snapshot


def _canonical_sessions(snapshot: HistoricalSnapshot) -> tuple[TradingSession, ...]:
    sessions = tuple(sorted(snapshot.sessions, key=lambda value: value.session_date))
    if len(sessions) != len({session.session_date for session in sessions}):
        raise ValueError("snapshot sessions must have unique dates")
    return sessions


def _validate_inputs(
    snapshot: HistoricalSnapshot,
    intake: ResearchExperimentIntake,
    cost_policy: ResearchCostPolicy,
    split_policy: WalkForwardSplitPolicy,
) -> tuple[str, tuple[TradingSession, ...]]:
    if not isinstance(snapshot, HistoricalSnapshot):
        raise TypeError("snapshot must be a HistoricalSnapshot")
    if not isinstance(intake, ResearchExperimentIntake):
        raise TypeError("intake must be a ResearchExperimentIntake")
    if not isinstance(cost_policy, ResearchCostPolicy):
        raise TypeError("cost_policy must be a ResearchCostPolicy")
    if not isinstance(split_policy, WalkForwardSplitPolicy):
        raise TypeError("split_policy must be a WalkForwardSplitPolicy")
    snapshot.__post_init__()
    intake.__post_init__()
    intake.configuration.__post_init__()
    cost_policy.__post_init__()
    split_policy.__post_init__()
    snapshot_digest = _snapshot_digest(snapshot)
    if snapshot_digest != intake.snapshot_digest:
        raise ValueError("intake snapshot digest does not match exact canonical snapshot content")
    if snapshot.manifest.manifest_id != intake.snapshot_manifest_id:
        raise ValueError("intake snapshot manifest identity changed")
    if snapshot.manifest.data_version != intake.data_version:
        raise ValueError("intake data version does not match the historical snapshot")
    if cost_policy.version != intake.cost_policy_version:
        raise ValueError("cost policy version does not match the intake")
    if split_policy.version != intake.split_policy_version:
        raise ValueError("split policy version does not match the intake")
    sessions = _canonical_sessions(snapshot)
    if not sessions:
        raise ValueError("snapshot must contain completed trading sessions")
    if any(
        not intake.knowledge_cutoffs.includes(session.knowledge, session.revision)
        for session in sessions
    ):
        raise ValueError("snapshot sessions must be visible under all five intake cutoffs")
    requested = frozenset(intake.instrument_ids)
    available = frozenset(bar.instrument.instrument_id for bar in snapshot.bars)
    if not requested <= available:
        raise ValueError("every intake instrument must have a stable identity in the snapshot")
    query = PointInTimeQuery(intake.knowledge_cutoffs, sessions[-1].closes_at)
    action_ids = {
        action.action_id
        for action in snapshot.actions
        if action.instrument.instrument_id in requested
    }
    visible_action_ids = {
        action.action_id
        for action in snapshot.actions
        if action.instrument.instrument_id in requested and action.is_knowledge_eligible(query)
    }
    if action_ids - visible_action_ids:
        raise ValueError("every requested corporate-action history needs a cutoff-visible version")
    return snapshot_digest, sessions


def _binding(
    intake: ResearchExperimentIntake,
    snapshot_digest: str,
    cost_policy: ResearchCostPolicy,
    split_policy: WalkForwardSplitPolicy,
    split_plan: WalkForwardPlan,
) -> ResearchValidationBinding:
    return ResearchValidationBinding(
        intake.digest,
        snapshot_digest,
        intake.configuration.digest,
        intake.code_version,
        intake.data_version,
        cost_policy.digest,
        split_policy.digest,
        split_plan.digest,
    )


def _holdout_seal(
    binding: ResearchValidationBinding,
    split_plan: WalkForwardPlan,
    intake: ResearchExperimentIntake,
    holdout_snapshot: HistoricalSnapshot,
) -> HoldoutSeal:
    holdout_identity = observation_partition_identity(
        partition_digest=_partition_content_digest(holdout_snapshot),
        session_range=split_plan.untouched_holdout,
        instrument_ids=intake.instrument_ids,
        knowledge_cutoffs=intake.knowledge_cutoffs,
        purpose="untouched-holdout",
    )
    return HoldoutSeal(
        binding.fingerprint,
        binding.snapshot_digest,
        split_plan.untouched_holdout,
        intake.instrument_ids,
        holdout_identity,
    )


def _release_commitment(
    *,
    intake: ResearchExperimentIntake,
    cost_policy: ResearchCostPolicy,
    split_policy: WalkForwardSplitPolicy,
    split_plan: WalkForwardPlan,
    binding: ResearchValidationBinding,
    pre_holdout_identity: str,
    pre_holdout_digest: str,
    holdout_seal: HoldoutSeal,
) -> HoldoutReleaseCommitment:
    return HoldoutReleaseCommitment(
        intake_digest=intake.digest,
        snapshot_manifest_id=intake.snapshot_manifest_id,
        snapshot_digest=binding.snapshot_digest,
        pre_holdout_identity=pre_holdout_identity,
        pre_holdout_digest=pre_holdout_digest,
        configuration_digest=intake.configuration.digest,
        code_version=intake.code_version,
        data_version=intake.data_version,
        cost_policy_version=cost_policy.version,
        cost_policy_digest=cost_policy.digest,
        split_policy_version=split_policy.version,
        split_policy_digest=split_policy.digest,
        split_plan_digest=split_plan.digest,
        knowledge_cutoffs=intake.knowledge_cutoffs,
        holdout_identity=holdout_seal.holdout_identity,
        holdout_seal_digest=holdout_seal.digest,
        experiment_fingerprint=binding.fingerprint,
    )


def _require_canonical_release_ledger(
    release_ledger: HoldoutReleaseLedger,
) -> HoldoutReleaseLedger:
    for method_name in ("register_canonical_commitment", "claim_matching_release"):
        if not callable(getattr(release_ledger, method_name, None)):
            raise TypeError(
                "release_ledger must implement immutable commitment registration and "
                "atomic matching release"
            )
    return release_ledger


def _projection_manifest_id(
    source_digest: str,
    session_range: SessionRange,
    intake: ResearchExperimentIntake,
) -> str:
    identity = "|".join(
        (
            source_digest,
            str(session_range.start),
            str(session_range.end),
            *(instrument_id.value for instrument_id in intake.instrument_ids),
        )
    )
    return f"research-partition-{sha256(identity.encode('ascii')).hexdigest()}"


def _research_projection(
    snapshot: HistoricalSnapshot,
    sessions: tuple[TradingSession, ...],
    session_range: SessionRange,
    intake: ResearchExperimentIntake,
    source_digest: str,
) -> HistoricalSnapshot:
    partition_sessions = sessions[session_range.start : session_range.end + 1]
    partition_dates = frozenset(session.session_date for session in partition_sessions)
    requested = frozenset(intake.instrument_ids)
    query = PointInTimeQuery(intake.knowledge_cutoffs, partition_sessions[-1].closes_at)

    bar_selection = select_daily_bars_at(snapshot.bars, query)
    if any(conflict.instrument_id in requested for conflict in bar_selection.unresolved_conflicts):
        raise ValueError("requested bars contain a visible revision-topology conflict")
    bars = tuple(
        bar
        for bar in snapshot.bars
        if bar.instrument.instrument_id in requested
        and bar.session_date in partition_dates
        and bar.is_knowledge_eligible(query)
    )

    action_selection = select_corporate_actions_at(snapshot.actions, query)
    if any(
        conflict.instrument_id in requested for conflict in action_selection.unresolved_conflicts
    ):
        raise ValueError("requested corporate actions contain a revision-topology conflict")
    actions = tuple(
        action
        for action in snapshot.actions
        if action.instrument.instrument_id in requested
        and action.effective_session in partition_dates
        and action.is_knowledge_eligible(query)
    )

    membership_selection = select_universe_memberships_at(
        snapshot.memberships, query, partition_sessions[-1].session_date
    )
    if any(
        ambiguity.instrument_id in requested for ambiguity in membership_selection.ambiguities
    ) or any(
        conflict.instrument_id in requested for conflict in membership_selection.topology_conflicts
    ):
        raise ValueError("requested universe membership is ambiguous or revision-conflicted")
    memberships = tuple(
        membership
        for membership in snapshot.memberships
        if membership.instrument.instrument_id in requested
        and membership.is_knowledge_eligible(query)
    )

    all_visible_conflicts = select_observation_conflicts_at(snapshot.observation_conflicts, query)
    requested_visible_conflicts = tuple(
        conflict
        for conflict in all_visible_conflicts
        if requested & frozenset(conflict.affected_instrument_ids)
    )
    requested_visible_conflict_ids = frozenset(
        conflict.conflict_id for conflict in requested_visible_conflicts
    )
    if requested & snapshot.unresolved_critical_instruments(query):
        raise ValueError("requested instruments contain an unresolved critical data conflict")

    # Preserve audit-only identity, membership, and conflict facts for every visible critical
    # exclusion. Bars and corporate actions remain strictly limited to the intake instruments.
    # This lets an independent scanner prove that a conflicted security was excluded without
    # exporting its observations or weakening the existing fail-closed requested-input gate.
    visible_critical_ids = frozenset(
        conflict.conflict_id
        for conflict in snapshot.critical_conflicts
        if conflict.conflict_id in {value.conflict_id for value in all_visible_conflicts}
    )
    visible_conflicts = tuple(
        conflict
        for conflict in all_visible_conflicts
        if conflict.conflict_id in visible_critical_ids
        or conflict.conflict_id in requested_visible_conflict_ids
    )
    visible_conflict_ids = frozenset(conflict.conflict_id for conflict in visible_conflicts)
    critical_conflicts = tuple(
        conflict
        for conflict in snapshot.critical_conflicts
        if conflict.conflict_id in visible_conflict_ids
    )
    audit_instrument_ids = requested | frozenset(
        conflict.instrument_id for conflict in critical_conflicts
    )
    memberships = tuple(
        membership
        for membership in snapshot.memberships
        if membership.instrument.instrument_id in audit_instrument_ids
        and membership.is_knowledge_eligible(query)
    )

    listing_assignments = tuple(
        assignment
        for assignment in snapshot.identity_assignments
        if isinstance(assignment, ListingAssignment)
        and assignment.instrument_id in audit_instrument_ids
        and assignment.metadata.is_knowledge_eligible(query)
    )
    listing_ids = frozenset(assignment.listing_id for assignment in listing_assignments)
    symbol_assignments = tuple(
        assignment
        for assignment in snapshot.identity_assignments
        if isinstance(assignment, SymbolAssignment)
        and assignment.listing_id in listing_ids
        and assignment.metadata.is_knowledge_eligible(query)
    )
    if any(
        snapshot.display_symbol(instrument_id, query) is None
        for instrument_id in audit_instrument_ids
    ):
        raise ValueError("every requested instrument needs an exact point-in-time symbol identity")
    identity_assignments: tuple[ListingAssignment | SymbolAssignment, ...] = (
        *listing_assignments,
        *symbol_assignments,
    )

    manifest = replace(
        snapshot.manifest,
        manifest_id=_projection_manifest_id(source_digest, session_range, intake),
        bar_count=len(bars),
        session_count=len(partition_sessions),
    )
    projection = HistoricalSnapshot(
        manifest,
        partition_sessions,
        bars,
        actions,
        memberships,
        identity_assignments,
        visible_conflicts,
        critical_conflicts,
    )
    # Projection equality is a content gate in both preparation and release.  Reconstruct through
    # the application-owned codec so every order-insensitive top-level collection uses the same
    # canonical ordering before the exact dataclass comparison; the independent digest, identity,
    # seal, and rederived projection checks remain required alongside it.
    return snapshot_from_canonical_bytes(canonical_snapshot_bytes(projection))


def _prepare_research_validation(
    snapshot: HistoricalSnapshot,
    intake: ResearchExperimentIntake,
    cost_policy: ResearchCostPolicy,
    split_policy: WalkForwardSplitPolicy,
    release_ledger: HoldoutReleaseLedger,
) -> PreHoldoutResearchValidation:
    """Prepare a complete pre-holdout audit unit while keeping the final range sealed."""
    snapshot_digest, sessions = _validate_inputs(snapshot, intake, cost_policy, split_policy)
    split_plan = build_walk_forward_plan(len(sessions), split_policy)
    binding = _binding(intake, snapshot_digest, cost_policy, split_policy, split_plan)
    pre_range = SessionRange(0, split_plan.untouched_holdout.start - 1)
    pre_snapshot = _research_projection(snapshot, sessions, pre_range, intake, snapshot_digest)
    holdout_snapshot = _research_projection(
        snapshot, sessions, split_plan.untouched_holdout, intake, snapshot_digest
    )
    seal = _holdout_seal(binding, split_plan, intake, holdout_snapshot)
    pre_holdout_identity = observation_partition_identity(
        partition_digest=_partition_content_digest(pre_snapshot),
        session_range=pre_range,
        instrument_ids=intake.instrument_ids,
        knowledge_cutoffs=intake.knowledge_cutoffs,
        purpose="pre-holdout",
    )
    pre_holdout_digest = _snapshot_digest(pre_snapshot)
    prepared = PreHoldoutResearchValidation(
        intake,
        cost_policy,
        split_plan,
        binding,
        seal,
        pre_holdout_identity,
        pre_holdout_digest,
        pre_snapshot,
    )
    candidate = _PREPARATION_ISSUANCE_AUTHORITY.preflight(prepared, snapshot)
    prepared = candidate.prepared
    ledger = _require_canonical_release_ledger(release_ledger)
    registered = ledger.register_canonical_commitment(candidate.commitment)
    if type(registered) is not bool:
        raise TypeError("release ledger commitment registration must return a built-in bool")
    if not registered:
        raise ValueError("a conflicting canonical holdout release commitment already exists")
    _PREPARATION_ISSUANCE_AUTHORITY.install(candidate)
    return prepared


def _release_untouched_holdout(
    prepared: PreHoldoutResearchValidation,
    request: HoldoutReleaseRequest,
    snapshot: HistoricalSnapshot,
    intake: ResearchExperimentIntake,
    cost_policy: ResearchCostPolicy,
    split_policy: WalkForwardSplitPolicy,
    release_ledger: HoldoutReleaseLedger,
) -> ReleasedUntouchedHoldout:
    """Atomically release once only when every original binding remains exact."""
    if not isinstance(prepared, PreHoldoutResearchValidation):
        raise TypeError("prepared must be a PreHoldoutResearchValidation")
    if not isinstance(request, HoldoutReleaseRequest):
        raise TypeError("request must be a HoldoutReleaseRequest")
    prepared._validate_integrity()
    request.__post_init__()
    snapshot_digest, sessions = _validate_inputs(snapshot, intake, cost_policy, split_policy)
    split_plan = build_walk_forward_plan(len(sessions), split_policy)
    binding = _binding(intake, snapshot_digest, cost_policy, split_policy, split_plan)
    pre_range = SessionRange(0, split_plan.untouched_holdout.start - 1)
    expected_pre_snapshot = _research_projection(
        snapshot, sessions, pre_range, intake, snapshot_digest
    )
    expected_pre_digest = _snapshot_digest(expected_pre_snapshot)
    expected_pre_identity = observation_partition_identity(
        partition_digest=_partition_content_digest(expected_pre_snapshot),
        session_range=pre_range,
        instrument_ids=intake.instrument_ids,
        knowledge_cutoffs=intake.knowledge_cutoffs,
        purpose="pre-holdout",
    )
    holdout_snapshot = _research_projection(
        snapshot,
        sessions,
        split_plan.untouched_holdout,
        intake,
        snapshot_digest,
    )
    expected_seal = _holdout_seal(binding, split_plan, intake, holdout_snapshot)
    if intake != prepared.intake:
        raise ValueError("research intake changed after holdout sealing")
    if cost_policy != prepared.cost_policy:
        raise ValueError("research cost policy changed after holdout sealing")
    if split_plan != prepared.split_plan:
        raise ValueError("walk-forward split policy or plan changed after holdout sealing")
    if binding != prepared.binding:
        raise ValueError("experiment fingerprint inputs changed after holdout sealing")
    if expected_pre_digest != prepared.pre_holdout_digest:
        raise ValueError("pre-holdout digest changed after holdout sealing")
    if expected_pre_identity != prepared.pre_holdout_identity:
        raise ValueError("pre-holdout partition identity changed after holdout sealing")
    if expected_pre_snapshot != prepared.pre_holdout_snapshot:
        raise ValueError("pre-holdout audit-unit content changed after sealing")
    if expected_seal != prepared.holdout_seal:
        raise ValueError("untouched holdout identity changed after sealing")
    if request.experiment_fingerprint != binding.fingerprint:
        raise ValueError("release request experiment fingerprint does not match")
    if request.pre_holdout_digest != expected_pre_digest:
        raise ValueError("release request pre-holdout digest does not match")
    if request.holdout_seal_digest != expected_seal.digest:
        raise ValueError("release request holdout seal does not match")
    if request.requested_at < intake.created_at:
        raise ValueError("release request must not predate the intake")
    commitment = _release_commitment(
        intake=intake,
        cost_policy=cost_policy,
        split_policy=split_policy,
        split_plan=split_plan,
        binding=binding,
        pre_holdout_identity=expected_pre_identity,
        pre_holdout_digest=expected_pre_digest,
        holdout_seal=expected_seal,
    )
    claim = HoldoutReleaseClaim(
        expected_seal.holdout_identity,
        binding.fingerprint,
        request.requested_at,
    )
    ledger = _require_canonical_release_ledger(release_ledger)
    claimed = ledger.claim_matching_release(commitment, claim)
    if type(claimed) is not bool:
        raise TypeError("release ledger must return a built-in bool")
    if not claimed:
        raise ValueError(
            "the canonical holdout release commitment is missing, mismatched, or already released"
        )
    return ReleasedUntouchedHoldout(
        binding,
        expected_seal,
        intake,
        _snapshot_digest(holdout_snapshot),
        request.requested_at,
        holdout_snapshot,
    )


class ResearchValidationService:
    """Application-owned authority for preparation and one-time holdout release.

    The authoritative ledger is selected once at application composition.  Neither public
    operation accepts a ledger, so a caller cannot substitute release authority between
    commitment registration and the atomic sealed-to-released transition.
    """

    __slots__ = ("__release_ledger",)

    def __init__(self, release_ledger: HoldoutReleaseLedger) -> None:
        self.__release_ledger = _require_canonical_release_ledger(release_ledger)

    def prepare_research_validation(
        self,
        snapshot: HistoricalSnapshot,
        intake: ResearchExperimentIntake,
        cost_policy: ResearchCostPolicy,
        split_policy: WalkForwardSplitPolicy,
    ) -> PreHoldoutResearchValidation:
        """Prepare and register the canonical commitment before any holdout is released."""
        return _prepare_research_validation(
            snapshot,
            intake,
            cost_policy,
            split_policy,
            self.__release_ledger,
        )

    def release_untouched_holdout(
        self,
        prepared: PreHoldoutResearchValidation,
        request: HoldoutReleaseRequest,
        snapshot: HistoricalSnapshot,
        intake: ResearchExperimentIntake,
        cost_policy: ResearchCostPolicy,
        split_policy: WalkForwardSplitPolicy,
    ) -> ReleasedUntouchedHoldout:
        """Atomically release only the commitment registered by this authority."""
        return _release_untouched_holdout(
            prepared,
            request,
            snapshot,
            intake,
            cost_policy,
            split_policy,
            self.__release_ledger,
        )
