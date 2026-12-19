"""Application-owned authority boundary for deferred M7 Slice 2 validation."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, fields, is_dataclass
from decimal import Decimal, localcontext
from enum import Enum
from hashlib import sha256
from threading import Lock
from typing import cast
from weakref import ReferenceType, ref

from ai_trading_lab.application.empirical_failure_closure import (
    _CONTROL_OPERATION,
    _SELECTED_FINALIZATION_OPERATION,
    _SELECTION_FINALIZATION_OPERATION,
    _EmpiricalFailureClosureCoordinator,
)
from ai_trading_lab.application.ports.real_data_probe import FrozenProbeHorizon
from ai_trading_lab.application.ports.real_data_validation import (
    DurableEmpiricalAuthorityPort,
    PrivateBulkAcquisitionPort,
    PrivateHoldoutReleasePort,
    RealDataLeanValidationPort,
)
from ai_trading_lab.domain.parameter_screening import canonical_screening_configurations
from ai_trading_lab.domain.real_data_validation_evidence import (
    HOLDOUT_MINIMUM_ROUND_TRIPS,
    MAXIMUM_DRAWDOWN,
    BulkAcquisitionPlan,
    ConfigurationPerformance,
    FoldEvaluationBinding,
    FoldPerformance,
    FrozenUniverse,
    HoldoutReleaseReceipt,
    PerformanceEvidence,
    PortfolioPrimitiveEvidence,
    PreHoldoutCommitment,
    PrivateArtifactManifest,
    PrivateBundleManifest,
    PrivateBundleSource,
    PrivateCorporateActionSource,
    PrivateValidationOutcome,
    RawArtifactIdentity,
    RealDataLeanCase,
    RealDataReconciliationStatus,
    SelectionAcquisitionPlan,
    SelectionAcquisitionReceipt,
    TerminalValidationEvidence,
    calculate_core_performance,
    canonical_real_data_decimal,
    evaluate_fold,
    failed_real_data_reconciliation,
    fixed_ranges_digest,
    fixed_real_data_folds,
    freeze_session_19_top_50,
    private_bundle_source_from_bytes,
    private_holdout_release_header_from_bytes,
    private_holdout_source_from_bytes,
    real_data_decimal_context,
    reconcile_real_data_lean_runs,
    select_configuration,
    selected_artifact_labels,
    selection_acquisition_plan_from_bytes,
    selection_acquisition_receipt_from_bytes,
    selection_artifact_labels,
    spy_relative_return,
)


class DeferredRealDataValidationFailure(RuntimeError):
    """The private M7 boundary failed closed."""

    def __init__(self, message: str, observation: object = None) -> None:
        self.observation = observation
        super().__init__(message)


class _ClosedAcquisitionFailure(RuntimeError):
    """Fixed-text failure carrying only optional already-observed safe evidence."""

    def __init__(self, observation: object) -> None:
        self.observation = observation
        super().__init__("empirical acquisition failed closed")


@dataclass(frozen=True, slots=True)
class _BoundaryFailure:
    """Non-sensitive marker returned after a private traceback has been destroyed."""


def _capture_private_boundary[BoundaryResult](
    operation: Callable[[], BoundaryResult],
) -> BoundaryResult | _BoundaryFailure:
    """Never let an exception traceback retain private application-ledger frames."""
    try:
        return operation()
    except BaseException:
        return _BoundaryFailure()


def _run_acquisition_application_operation[OperationResult](
    coordinator: _EmpiricalFailureClosureCoordinator,
    operation_token: object,
    operation: Callable[[], OperationResult],
) -> OperationResult:
    """Run application work inside the same coordinator-owned raw-failure boundary."""
    with coordinator._operation(operation_token):
        return operation()


@dataclass(frozen=True, slots=True)
class _OutwardBundleReceipt:
    """Non-locating public bundle evidence; path-bearing checkpoints remain private."""

    manifest: PrivateBundleManifest

    def __post_init__(self) -> None:
        if type(self.manifest) is not PrivateBundleManifest:
            raise TypeError("outward bundle receipt requires an exact private manifest summary")


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class AcquiredPrivateBundle:
    """Public evidence copy; eligibility exists only in private application state."""

    receipt: _OutwardBundleReceipt
    frozen_universe: FrozenUniverse


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class PreHoldoutSelection:
    """Public evidence copy; construction or copying never creates eligibility."""

    bundle: AcquiredPrivateBundle
    manifest: PrivateBundleManifest
    frozen_universe: FrozenUniverse
    configurations: tuple[ConfigurationPerformance, ...]
    selected: ConfigurationPerformance
    commitment: PreHoldoutCommitment


@dataclass(frozen=True, slots=True)
class _ScalarAnchor:
    values: tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class _BundleRecord:
    outward_ref: ReferenceType[AcquiredPrivateBundle]
    service_ref: ReferenceType[DeferredRealDataValidation]
    outward_graph: tuple[object, ...]
    outward_scalar_digest: str
    source: PrivateBundleSource
    source_digest: str
    plan_digest: str
    acquisition_scope_identity: str
    anchor: _ScalarAnchor


@dataclass(frozen=True, slots=True)
class _SelectionRecord:
    outward_ref: ReferenceType[PreHoldoutSelection]
    service_ref: ReferenceType[DeferredRealDataValidation]
    bundle_ref: ReferenceType[AcquiredPrivateBundle]
    outward_graph: tuple[object, ...]
    outward_scalar_digest: str
    source: PrivateBundleSource
    configurations: tuple[ConfigurationPerformance, ...]
    selected: ConfigurationPerformance
    commitment: PreHoldoutCommitment
    outward_digest: str
    raw_identity: str
    anchor: _ScalarAnchor


@dataclass(frozen=True, slots=True)
class _ReleaseRecord:
    outward_ref: ReferenceType[HoldoutReleaseReceipt]
    selection_ref: ReferenceType[PreHoldoutSelection]
    service_ref: ReferenceType[DeferredRealDataValidation]
    outward_graph: tuple[object, ...]
    outward_scalar_digest: str
    source_bytes: bytes
    source_digest: str
    receipt: HoldoutReleaseReceipt
    raw_identity: str
    raw_artifact_digest: str
    outward_digest: str
    anchor: _ScalarAnchor


@dataclass(slots=True)
class _RawLifecycle:
    stage: str
    acquisition_scope_identity: str
    plan_digest: str
    commitment_digest: str
    selection_identity: int
    release_identity: str | None = None


@dataclass(slots=True)
class _AcquisitionReservation:
    stage: str
    raw_identity: str | None = None
    durable_authority: DurableEmpiricalAuthorityPort | None = None
    failure_coordinator: _EmpiricalFailureClosureCoordinator | None = None


@dataclass(frozen=True, slots=True)
class _ServiceScopeRecord:
    service_ref: ReferenceType[DeferredRealDataValidation]
    bulk: PrivateBulkAcquisitionPort
    holdout: PrivateHoldoutReleasePort
    lean: RealDataLeanValidationPort
    durable_authority: DurableEmpiricalAuthorityPort | None
    failure_coordinator: _EmpiricalFailureClosureCoordinator
    acquisition_scope_identity: str
    issued_generation_id: str
    issued_probe_summary_digest: str
    anchor: _ScalarAnchor


_ATOMIC_GRAPH_TYPES = (str, bytes, int, bool, type(None), Decimal, Enum)


def _graph_objects(value: object) -> tuple[object, ...]:
    """Retain every structural identity and its traversal edge order."""
    walked: set[int] = set()
    structural: list[object] = []

    def visit(item: object) -> None:
        if isinstance(item, _ATOMIC_GRAPH_TYPES) or isinstance(item, ReferenceType):
            return
        identity = id(item)
        if identity in walked:
            return
        walked.add(identity)
        if isinstance(item, (tuple, frozenset)):
            if item:
                structural.append(item)
            children = item if isinstance(item, tuple) else sorted(item, key=id)
            for child in children:
                visit(child)
            return
        structural.append(item)
        if is_dataclass(item) and not isinstance(item, type):
            for field_value in fields(item):
                visit(getattr(item, field_value.name))
        elif isinstance(item, dict):
            for key, child in item.items():
                visit(key)
                visit(child)
        elif isinstance(item, (list, set)):
            for child in item:
                visit(child)

    visit(value)
    return tuple(structural)


def _graph_ids(value: object) -> set[int]:
    return {id(item) for item in _graph_objects(value)}


def _same_graph(left: tuple[object, ...], right: tuple[object, ...]) -> bool:
    return len(left) == len(right) and all(a is b for a, b in zip(left, right, strict=True))


def _graph_scalar_digest(value: object) -> str:
    """Hash every live scalar recursively without trusting cached domain digests."""

    def node_digest(item: object, active: frozenset[int]) -> bytes:
        digest = sha256()

        def feed(blob: bytes) -> None:
            digest.update(len(blob).to_bytes(8, "big"))
            digest.update(blob)

        if item is None:
            feed(b"none")
        elif type(item) is bool:
            feed(b"bool")
            feed(b"true" if item else b"false")
        elif type(item) is int:
            feed(b"int")
            feed(str(item).encode("ascii"))
        elif type(item) is str:
            feed(b"str")
            feed(item.encode("utf-8"))
        elif type(item) is bytes:
            feed(b"bytes")
            feed(item)
        elif type(item) is Decimal:
            feed(b"decimal")
            feed(canonical_real_data_decimal(item).encode("ascii"))
        elif isinstance(item, Enum):
            feed(b"enum")
            feed(f"{type(item).__module__}.{type(item).__qualname__}".encode())
            feed(str(item.value).encode("utf-8"))
        else:
            identity = id(item)
            if identity in active:
                raise DeferredRealDataValidationFailure("outward evidence graph contains a cycle")
            nested = active | {identity}
            if is_dataclass(item) and not isinstance(item, type):
                feed(b"dataclass")
                feed(f"{type(item).__module__}.{type(item).__qualname__}".encode())
                for field_value in fields(item):
                    feed(field_value.name.encode("utf-8"))
                    feed(node_digest(getattr(item, field_value.name), nested))
            elif type(item) in (tuple, list):
                feed(b"tuple" if type(item) is tuple else b"list")
                sequence = cast(tuple[object, ...] | list[object], item)
                feed(str(len(sequence)).encode("ascii"))
                for child in sequence:
                    feed(node_digest(child, nested))
            elif type(item) in (set, frozenset):
                feed(b"set" if type(item) is set else b"frozenset")
                values = cast(set[object] | frozenset[object], item)
                unordered_digests = sorted(node_digest(child, nested) for child in values)
                feed(str(len(unordered_digests)).encode("ascii"))
                for child in unordered_digests:
                    feed(child)
            elif type(item) is dict:
                feed(b"dict")
                mapping = cast(dict[object, object], item)
                mapping_digests = sorted(
                    (node_digest(key, nested), node_digest(child, nested))
                    for key, child in mapping.items()
                )
                feed(str(len(mapping_digests)).encode("ascii"))
                for key_digest, child_digest in mapping_digests:
                    feed(key_digest)
                    feed(child_digest)
            else:
                raise DeferredRealDataValidationFailure(
                    "outward evidence graph contains an unsupported value"
                )
        return digest.digest()

    return node_digest(value, frozenset()).hex()


def _require_graph_disjoint(*graphs: object) -> None:
    identities = [_graph_ids(value) for value in graphs]
    for index, left in enumerate(identities):
        for right in identities[index + 1 :]:
            if left.intersection(right):
                raise DeferredRealDataValidationFailure(
                    "authority, outward evidence, and ledger graphs must be identity-disjoint"
                )


def _copy_bytes(value: bytes) -> bytes:
    if type(value) is not bytes:
        raise DeferredRealDataValidationFailure("outward boundary must return exact bytes")
    return memoryview(value).tobytes()


def _digest_payload(value: object) -> str:
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")
    ).hexdigest()


_AUTHORIZED_PROVIDER_SOURCE_IDENTITY = "massive-stocks-basic"
_AUTHORIZED_DATASET_SCHEMA_VERSION = "m7-private-dataset-v1"
_PRIVATE_ROOT_SOURCE_CONTRACT = "m7-private-root-source-contract-v5"


def _owned_frozen_horizon(frozen_horizon: FrozenProbeHorizon) -> FrozenProbeHorizon:
    """Reconstruct the live probe horizon before retaining any application authority."""
    if type(frozen_horizon) is not FrozenProbeHorizon:
        raise TypeError("acquisition scope requires an exact frozen probe horizon")
    horizon_bytes = _copy_bytes(frozen_horizon.canonical_bytes())
    owned_horizon = FrozenProbeHorizon.from_dict(json.loads(horizon_bytes))
    if owned_horizon.canonical_bytes() != horizon_bytes:
        raise DeferredRealDataValidationFailure(
            "frozen probe horizon failed exact canonical reconstruction"
        )
    owned_horizon.validate_exact_semantics()
    return owned_horizon


def _authorized_acquisition_scope_identity(frozen_horizon: FrozenProbeHorizon) -> str:
    """Derive the one pre-I/O scope from immutable, strategy-independent facts."""
    horizon_identity = _digest_payload(
        {
            "calendar_version": frozen_horizon.calendar_version,
            "sessions": [
                {
                    "closes_at": value.closes_at.value.isoformat(),
                    "early_close": value.early_close,
                    "index": value.index,
                    "opens_at": value.opens_at.value.isoformat(),
                    "session_date": value.session_date.isoformat(),
                }
                for value in frozen_horizon.sessions
            ],
        }
    )
    return _digest_payload(
        {
            "dataset_schema_version": _AUTHORIZED_DATASET_SCHEMA_VERSION,
            "frozen_horizon_identity": horizon_identity,
            "fixed_horizon": [0, 499],
            "fixed_topology": {
                "benchmark_count": 1,
                "complete_session_count": 500,
                "selected_artifact_kinds": ["minutes", "actions", "ticker-events"],
                "selected_instrument_count": 50,
                "selection_labels": list(selection_artifact_labels()),
            },
            "private_root_source_contract": _PRIVATE_ROOT_SOURCE_CONTRACT,
            "provider_source_identity": _AUTHORIZED_PROVIDER_SOURCE_IDENTITY,
        }
    )


def _selection_digest(selection: PreHoldoutSelection) -> str:
    chosen = tuple(value for value in selection.configurations if value is selection.selected)
    if len(chosen) != 1 or select_configuration(selection.configurations) is not selection.selected:
        raise DeferredRealDataValidationFailure("selection no longer binds its derived winner")
    return _digest_payload(
        {
            "bundle": selection.bundle.receipt.manifest.digest,
            "commitment": selection.commitment.digest,
            "configurations": [value.evidence_digest for value in selection.configurations],
            "selected": selection.selected.evidence_digest,
            "universe": selection.frozen_universe.digest,
        }
    )


def _derive_configurations(source: PrivateBundleSource) -> tuple[ConfigurationPerformance, ...]:
    expected = tuple(value.configuration_id for value in canonical_screening_configurations())
    pairs = {(value.configuration_id, value.fold_index): value for value in source.fold_sources}
    if set(pairs) != {(configuration_id, fold) for configuration_id in expected for fold in (0, 1)}:
        raise DeferredRealDataValidationFailure(
            "source must contain the canonical six configurations and two fixed folds"
        )
    manifest = source.receipt.manifest
    configurations: list[ConfigurationPerformance] = []
    for configuration_id in expected:
        folds: list[FoldPerformance] = []
        for fold_index, (train, purge, validation) in enumerate(fixed_real_data_folds()):
            primitive = pairs[(configuration_id, fold_index)]
            _validate_action_sources(
                primitive.strategy,
                source.action_sources,
                source.receipt.selected_checkpoint.completed_artifacts,
                prefix="selected",
            )
            _validate_action_sources(
                primitive.benchmark,
                source.action_sources,
                source.receipt.selected_checkpoint.completed_artifacts,
                prefix="selected",
            )
            folds.append(
                evaluate_fold(
                    FoldEvaluationBinding(
                        manifest.bundle_identity,
                        manifest.digest,
                        manifest.dataset_identity,
                        source.frozen_universe.digest,
                        fold_index,
                        train,
                        purge,
                        validation,
                        configuration_id,
                        source.code_version,
                        source.cost_version,
                        source.split_version,
                    ),
                    primitive.strategy,
                    primitive.benchmark,
                    source.frozen_universe,
                )
            )
        configurations.append(ConfigurationPerformance(configuration_id, tuple(folds)))
    return tuple(configurations)


def _validate_action_sources(
    evidence: PortfolioPrimitiveEvidence,
    action_sources: tuple[PrivateCorporateActionSource, ...],
    artifacts: tuple[PrivateArtifactManifest, ...] | tuple[RawArtifactIdentity, ...],
    *,
    prefix: str,
) -> None:
    by_label = {value.semantic_label: value for value in artifacts}
    traded_identities = {value.stable_instrument_id for value in evidence.orders}
    expected_sources: dict[tuple[str, str, int], PrivateCorporateActionSource] = {}
    for source in action_sources:
        if (
            not evidence.evaluation_range.start
            <= source.session_index
            <= evidence.evaluation_range.end
        ):
            continue
        label = f"{prefix}:actions:{source.stable_instrument_id}"
        artifact = by_label.get(label)
        if (
            artifact is None
            or source.source_artifact.semantic_label != label
            or source.source_artifact.content_sha256 != artifact.content_sha256
            or source.source_artifact.byte_length != artifact.byte_length
        ):
            raise DeferredRealDataValidationFailure(
                "private corporate-action source does not bind its exact issued artifact"
            )
        if source.stable_instrument_id not in traded_identities:
            continue
        expected_sources[(source.action_id, source.stable_instrument_id, source.session_index)] = (
            source
        )
    events_by_key = {
        (value.action_id, value.stable_instrument_id, value.session_index): value
        for value in evidence.corporate_actions
    }
    if len(events_by_key) != len(evidence.corporate_actions) or set(events_by_key) != set(
        expected_sources
    ):
        raise DeferredRealDataValidationFailure(
            "corporate-action evidence lacks complete independently decoded source coverage"
        )
    for key, action in events_by_key.items():
        if not expected_sources[key].matches(action):
            raise DeferredRealDataValidationFailure(
                "corporate action does not match its independently decoded private source"
            )


def _validate_terminal_action_source_coverage(
    action_sources: tuple[PrivateCorporateActionSource, ...],
    strategy: PortfolioPrimitiveEvidence,
    benchmark: PortfolioPrimitiveEvidence,
) -> None:
    source_keys = {
        (value.action_id, value.stable_instrument_id, value.session_index)
        for value in action_sources
    }
    evidence_keys = {
        (value.action_id, value.stable_instrument_id, value.session_index)
        for evidence in (strategy, benchmark)
        for value in evidence.corporate_actions
    }
    # The released source deliberately retains every decoded corporate action for
    # the selected universe.  Portfolio evidence contains only actions that can
    # affect a traded position, so a verified source for an untraded identity is
    # legitimate and must not be invented into the accounting evidence.  The
    # per-portfolio checks above still bind every source to its exact issued raw
    # artifact and require exact economics for every action that does appear.
    if not evidence_keys.issubset(source_keys):
        raise DeferredRealDataValidationFailure(
            "released corporate-action evidence contains a record without its source"
        )


def _commitment(
    source: PrivateBundleSource,
    configurations: tuple[ConfigurationPerformance, ...],
    selected: ConfigurationPerformance,
) -> PreHoldoutCommitment:
    primitive_digest = _digest_payload(
        [
            [fold.strategy_primitives.digest, fold.spy_primitives.digest]
            for value in configurations
            for fold in value.folds
        ]
    )
    result_digest = _digest_payload(
        [
            [
                fold.strategy.digest,
                fold.spy.digest,
                canonical_real_data_decimal(fold.spy_relative_return),
            ]
            for value in configurations
            for fold in value.folds
        ]
    )
    manifest = source.receipt.manifest
    return PreHoldoutCommitment(
        manifest.bundle_identity,
        manifest.digest,
        manifest.dataset_identity,
        source.frozen_universe.digest,
        selected.configuration_id,
        source.code_version,
        source.cost_version,
        source.split_version,
        fixed_ranges_digest(),
        primitive_digest,
        result_digest,
        _digest_payload([value.evidence_digest for value in configurations]),
        source.raw_holdout.raw_identity,
    )


class _IssuanceBoundary:
    """Private application state; public values are only matched evidence."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._services: dict[int, _ServiceScopeRecord] = {}
        self._bundles: dict[int, _BundleRecord] = {}
        self._selections: dict[int, _SelectionRecord] = {}
        self._releases: dict[int, _ReleaseRecord] = {}
        self._acquisition_scopes: dict[str, _AcquisitionReservation] = {}
        self._raw_to_scope: dict[str, str] = {}
        self._raw: dict[str, _RawLifecycle] = {}

    def install_service_scope(
        self,
        service: DeferredRealDataValidation,
        bulk: PrivateBulkAcquisitionPort,
        holdout: PrivateHoldoutReleasePort,
        lean: RealDataLeanValidationPort,
        durable_authority: DurableEmpiricalAuthorityPort | None,
        failure_coordinator: _EmpiricalFailureClosureCoordinator,
        *,
        frozen_horizon: FrozenProbeHorizon,
        probe_summary_digest: str,
    ) -> None:
        """Privately anchor one service to its application-composition acquisition scope."""
        owned_horizon = _owned_frozen_horizon(frozen_horizon)
        if (
            type(probe_summary_digest) is not str
            or len(probe_summary_digest) != 64
            or any(value not in "0123456789abcdef" for value in probe_summary_digest)
        ):
            raise ValueError("issued probe summary digest must be lowercase SHA-256 hexadecimal")
        acquisition_scope_identity = _authorized_acquisition_scope_identity(owned_horizon)
        anchor = _ScalarAnchor(
            (
                _AUTHORIZED_PROVIDER_SOURCE_IDENTITY,
                _AUTHORIZED_DATASET_SCHEMA_VERSION,
                _PRIVATE_ROOT_SOURCE_CONTRACT,
                acquisition_scope_identity,
                owned_horizon.generation_id,
                probe_summary_digest,
            )
        )
        record = _ServiceScopeRecord(
            ref(service),
            bulk,
            holdout,
            lean,
            durable_authority,
            failure_coordinator,
            acquisition_scope_identity,
            owned_horizon.generation_id,
            probe_summary_digest,
            anchor,
        )
        with self._lock:
            existing = self._services.get(id(service))
            if existing is not None and existing.service_ref() is not None:
                raise DeferredRealDataValidationFailure("service scope was already installed")
            self._services[id(service)] = record

    def require_service(self, service: DeferredRealDataValidation) -> _ServiceScopeRecord:
        with self._lock:
            record = self._services.get(id(service))
            if type(record) is not _ServiceScopeRecord or record.service_ref() is not service:
                raise DeferredRealDataValidationFailure(
                    "service has no exact application-issued acquisition scope"
                )
            return record

    def reserve_acquisition(
        self,
        service: DeferredRealDataValidation,
        *,
        generation_id: str,
        probe_summary_digest: str,
    ) -> tuple[
        str,
        PrivateBulkAcquisitionPort,
        _EmpiricalFailureClosureCoordinator,
    ]:
        """Resolve and permanently consume the privately anchored scope before I/O."""
        with self._lock:
            record = self._services.get(id(service))
            if type(record) is not _ServiceScopeRecord or record.service_ref() is not service:
                raise DeferredRealDataValidationFailure(
                    "service has no exact application-issued acquisition scope"
                )
            acquisition_scope_identity = record.acquisition_scope_identity
            if acquisition_scope_identity in self._acquisition_scopes:
                raise DeferredRealDataValidationFailure(
                    "acquisition scope was already reserved or consumed"
                )
            if (
                generation_id != record.issued_generation_id
                or probe_summary_digest != record.issued_probe_summary_digest
            ):
                raise DeferredRealDataValidationFailure(
                    "acquisition plan does not match the issued live probe authority"
                )
            durable_authority = record.durable_authority
            failure_coordinator = record.failure_coordinator
        failure_coordinator._reserve_application_failure(acquisition_scope_identity)
        if durable_authority is not None:
            durable_authority.reserve_acquisition(
                acquisition_scope_identity,
                generation_id=generation_id,
                probe_summary_digest=probe_summary_digest,
            )
        with self._lock:
            if acquisition_scope_identity in self._acquisition_scopes:
                raise DeferredRealDataValidationFailure(
                    "acquisition scope was already reserved or consumed"
                )
            self._acquisition_scopes[acquisition_scope_identity] = _AcquisitionReservation(
                "reserved",
                durable_authority=durable_authority,
                failure_coordinator=failure_coordinator,
            )
            return acquisition_scope_identity, record.bulk, failure_coordinator

    def install_bundle(
        self,
        outward: AcquiredPrivateBundle,
        service: DeferredRealDataValidation,
        source: PrivateBundleSource,
        plan_digest: str,
        acquisition_scope_identity: str,
    ) -> None:
        anchor = _ScalarAnchor(
            (
                source.digest,
                plan_digest,
                acquisition_scope_identity,
                source.receipt.manifest.bundle_identity,
                source.receipt.manifest.dataset_identity,
                source.raw_holdout.raw_identity,
            )
        )
        _require_graph_disjoint(source, outward, anchor)
        record = _BundleRecord(
            ref(outward),
            ref(service),
            _graph_objects(outward),
            _graph_scalar_digest(outward),
            source,
            source.digest,
            plan_digest,
            acquisition_scope_identity,
            anchor,
        )
        with self._lock:
            reservation = self._acquisition_scopes.get(acquisition_scope_identity)
            bound_scope = self._raw_to_scope.get(source.raw_holdout.raw_identity)
            if (
                reservation is None
                or reservation.stage != "reserved"
                or reservation.failure_coordinator is None
                or not reservation.failure_coordinator._application_reservation_is_live(
                    acquisition_scope_identity
                )
            ):
                raise DeferredRealDataValidationFailure("acquisition scope reservation is not live")
            if bound_scope is not None:
                raise DeferredRealDataValidationFailure(
                    "raw holdout identity is already bound to an acquisition scope"
                )
            durable_authority = reservation.durable_authority
        if durable_authority is not None:
            durable_authority.bind_raw_holdout(
                acquisition_scope_identity,
                source.raw_holdout.raw_identity,
                plan_digest=plan_digest,
                bundle_digest=source.digest,
            )
        with self._lock:
            reservation = self._acquisition_scopes.get(acquisition_scope_identity)
            if (
                reservation is None
                or reservation.stage != "reserved"
                or reservation.failure_coordinator is None
                or not reservation.failure_coordinator._application_reservation_is_live(
                    acquisition_scope_identity
                )
                or self._raw_to_scope.get(source.raw_holdout.raw_identity) is not None
            ):
                raise DeferredRealDataValidationFailure(
                    "durably bound acquisition scope is no longer installable"
                )
            reservation.stage = "bound"
            reservation.raw_identity = source.raw_holdout.raw_identity
            self._raw_to_scope[source.raw_holdout.raw_identity] = acquisition_scope_identity
            self._bundles[id(outward)] = record

    def require_bundle(
        self, outward: AcquiredPrivateBundle, service: DeferredRealDataValidation
    ) -> _BundleRecord:
        if type(outward) is not AcquiredPrivateBundle:
            raise TypeError("bundle must be exact application-issued evidence")
        with self._lock:
            record = self._bundles.get(id(outward))
        if (
            type(record) is not _BundleRecord
            or record.outward_ref() is not outward
            or record.service_ref() is not service
            or not _same_graph(record.outward_graph, _graph_objects(outward))
            or record.outward_scalar_digest != _graph_scalar_digest(outward)
            or record.source_digest != record.source.digest
            or outward.receipt.manifest.digest != record.source.receipt.manifest.digest
            or outward.frozen_universe.digest != record.source.frozen_universe.digest
        ):
            raise DeferredRealDataValidationFailure(
                "bundle was not issued by this exact application service"
            )
        _require_graph_disjoint(record.source, outward, record.anchor)
        return record

    def install_selection(
        self,
        outward: PreHoldoutSelection,
        service: DeferredRealDataValidation,
        bundle: AcquiredPrivateBundle,
        source: PrivateBundleSource,
        configurations: tuple[ConfigurationPerformance, ...],
        selected: ConfigurationPerformance,
        commitment: PreHoldoutCommitment,
    ) -> None:
        raw_identity = source.raw_holdout.raw_identity
        digest = _selection_digest(outward)
        anchor = _ScalarAnchor(
            (
                source.digest,
                digest,
                commitment.digest,
                raw_identity,
                selected.configuration_id,
            )
        )
        authority_graph = (source, configurations, selected, commitment)
        _require_graph_disjoint(authority_graph, outward, anchor)
        record = _SelectionRecord(
            ref(outward),
            ref(service),
            ref(bundle),
            _graph_objects(outward),
            _graph_scalar_digest(outward),
            source,
            configurations,
            selected,
            commitment,
            digest,
            raw_identity,
            anchor,
        )
        bundle_record = self.require_bundle(bundle, service)
        with self._lock:
            reservation = self._acquisition_scopes.get(bundle_record.acquisition_scope_identity)
            if raw_identity in self._raw:
                raise DeferredRealDataValidationFailure(
                    "raw holdout already has an application preparation"
                )
            if (
                reservation is None
                or reservation.stage != "bound"
                or reservation.raw_identity != raw_identity
                or self._raw_to_scope.get(raw_identity) != bundle_record.acquisition_scope_identity
            ):
                raise DeferredRealDataValidationFailure(
                    "bundle is not bound to one live acquisition scope"
                )
            reservation.stage = "prepared"
            self._raw[raw_identity] = _RawLifecycle(
                "prepared",
                bundle_record.acquisition_scope_identity,
                bundle_record.plan_digest,
                commitment.digest,
                id(outward),
            )
            self._selections[id(outward)] = record

    def require_selection(
        self, outward: PreHoldoutSelection, service: DeferredRealDataValidation
    ) -> _SelectionRecord:
        if type(outward) is not PreHoldoutSelection:
            raise TypeError("selection must be exact application-issued evidence")
        self.require_bundle(outward.bundle, service)
        with self._lock:
            record = self._selections.get(id(outward))
        if (
            type(record) is not _SelectionRecord
            or record.outward_ref() is not outward
            or record.service_ref() is not service
            or record.bundle_ref() is not outward.bundle
            or not _same_graph(record.outward_graph, _graph_objects(outward))
            or record.outward_scalar_digest != _graph_scalar_digest(outward)
            or record.outward_digest != _selection_digest(outward)
            or record.commitment.digest != outward.commitment.digest
            or record.raw_identity != outward.commitment.holdout_identity
        ):
            raise DeferredRealDataValidationFailure(
                "selection was not issued by this exact application service"
            )
        _require_graph_disjoint(
            (record.source, record.configurations, record.selected, record.commitment),
            outward,
            record.anchor,
        )
        return record

    def claim_release(
        self, outward: PreHoldoutSelection, service: DeferredRealDataValidation
    ) -> _SelectionRecord:
        record = self.require_selection(outward, service)
        with self._lock:
            lifecycle = self._raw.get(record.raw_identity)
            if (
                lifecycle is None
                or lifecycle.stage != "prepared"
                or lifecycle.selection_identity != id(outward)
                or lifecycle.commitment_digest != record.commitment.digest
            ):
                raise DeferredRealDataValidationFailure("raw holdout was already claimed")
            reservation = self._acquisition_scopes[lifecycle.acquisition_scope_identity]
            durable_authority = reservation.durable_authority
        if durable_authority is not None:
            durable_authority.claim_release(
                record.raw_identity,
                commitment_digest=record.commitment.digest,
            )
        with self._lock:
            lifecycle = self._raw.get(record.raw_identity)
            if (
                lifecycle is None
                or lifecycle.stage != "prepared"
                or lifecycle.selection_identity != id(outward)
                or lifecycle.commitment_digest != record.commitment.digest
            ):
                raise DeferredRealDataValidationFailure("durable release claim lost live binding")
            lifecycle.stage = "claimed"
            self._acquisition_scopes[lifecycle.acquisition_scope_identity].stage = "claimed"
        return record

    def install_release(
        self,
        outward: HoldoutReleaseReceipt,
        selection: PreHoldoutSelection,
        service: DeferredRealDataValidation,
        source_bytes: bytes,
        receipt: HoldoutReleaseReceipt,
        raw_identity: str,
        raw_artifact_digest: str,
    ) -> None:
        selection_record = self.require_selection(selection, service)
        source_digest = sha256(source_bytes).hexdigest()
        anchor = _ScalarAnchor(
            (
                source_digest,
                receipt.digest,
                raw_identity,
                raw_artifact_digest,
                receipt.release_identity,
            )
        )
        _require_graph_disjoint(receipt, outward, anchor)
        record = _ReleaseRecord(
            ref(outward),
            ref(selection),
            ref(service),
            _graph_objects(outward),
            _graph_scalar_digest(outward),
            source_bytes,
            source_digest,
            receipt,
            raw_identity,
            raw_artifact_digest,
            outward.digest,
            anchor,
        )
        with self._lock:
            lifecycle = self._raw.get(selection_record.raw_identity)
            if lifecycle is None or lifecycle.stage != "claimed":
                raise DeferredRealDataValidationFailure("raw holdout claim is not live")
            lifecycle.stage = "released"
            self._acquisition_scopes[lifecycle.acquisition_scope_identity].stage = "released"
            lifecycle.release_identity = receipt.release_identity
            self._releases[id(outward)] = record

    def consume_terminal(
        self,
        release: HoldoutReleaseReceipt,
        selection: PreHoldoutSelection,
        service: DeferredRealDataValidation,
    ) -> _ReleaseRecord:
        if type(release) is not HoldoutReleaseReceipt or type(selection) is not PreHoldoutSelection:
            raise TypeError("terminal evidence must be exact application-issued values")
        with self._lock:
            selection_record = self._selections.get(id(selection))
            record = self._releases.get(id(release))
            lifecycle = (
                self._raw.get(selection_record.raw_identity)
                if type(selection_record) is _SelectionRecord
                else None
            )
            if (
                type(selection_record) is not _SelectionRecord
                or selection_record.outward_ref() is not selection
                or selection_record.service_ref() is not service
                or type(record) is not _ReleaseRecord
                or record.outward_ref() is not release
                or record.selection_ref() is not selection
                or record.service_ref() is not service
                or record.raw_identity != selection_record.raw_identity
                or lifecycle is None
                or lifecycle.stage != "released"
                or lifecycle.release_identity != record.receipt.release_identity
            ):
                raise DeferredRealDataValidationFailure(
                    "release was not issued for this exact application preparation"
                )
            reservation = self._acquisition_scopes[lifecycle.acquisition_scope_identity]
            durable_authority = reservation.durable_authority
        if durable_authority is not None:
            durable_authority.claim_terminal_attempt(
                record.raw_identity,
                release_identity=record.receipt.release_identity,
                release_receipt_digest=record.receipt.digest,
            )
        with self._lock:
            lifecycle = self._raw.get(record.raw_identity)
            if (
                lifecycle is None
                or lifecycle.stage != "released"
                or lifecycle.release_identity != record.receipt.release_identity
            ):
                raise DeferredRealDataValidationFailure(
                    "durable terminal claim lost its exact live release binding"
                )
            lifecycle.stage = "terminal-consumed"
            self._acquisition_scopes[
                lifecycle.acquisition_scope_identity
            ].stage = "terminal-consumed"
        self.require_selection(selection, service)
        if (
            not _same_graph(record.outward_graph, _graph_objects(release))
            or record.outward_scalar_digest != _graph_scalar_digest(release)
            or record.outward_digest != release.digest
            or record.receipt.release_identity != release.release_identity
        ):
            raise DeferredRealDataValidationFailure(
                "release was not issued for this exact application preparation"
            )
        _require_graph_disjoint(record.receipt, release, record.anchor)
        return record


_ISSUANCE = _IssuanceBoundary()


def _outward_bundle(source_bytes: bytes) -> AcquiredPrivateBundle:
    copy = private_bundle_source_from_bytes(_copy_bytes(source_bytes))
    outward = object.__new__(AcquiredPrivateBundle)
    object.__setattr__(outward, "receipt", _OutwardBundleReceipt(copy.receipt.manifest))
    object.__setattr__(outward, "frozen_universe", copy.frozen_universe)
    return outward


def _outward_selection(bundle: AcquiredPrivateBundle, source_bytes: bytes) -> PreHoldoutSelection:
    source = private_bundle_source_from_bytes(_copy_bytes(source_bytes))
    configurations = _derive_configurations(source)
    selected = select_configuration(configurations)
    commitment = _commitment(source, configurations, selected)
    outward = object.__new__(PreHoldoutSelection)
    for name, value in (
        ("bundle", bundle),
        ("manifest", bundle.receipt.manifest),
        ("frozen_universe", bundle.frozen_universe),
        ("configurations", configurations),
        ("selected", selected),
        ("commitment", commitment),
    ):
        object.__setattr__(outward, name, value)
    return outward


class DeferredRealDataValidation:
    """Coordinate only application-issued, source-bound deferred validation."""

    __slots__ = ("__weakref__",)

    def __init__(self, *_: object, **__: object) -> None:
        raise TypeError("DeferredRealDataValidation must be issued by application composition")

    def acquire_bulk_after_probe(self, plan: SelectionAcquisitionPlan) -> AcquiredPrivateBundle:
        if type(plan) is not SelectionAcquisitionPlan:
            raise TypeError("plan must be an exact SelectionAcquisitionPlan")
        try:
            return self._acquire_bulk_after_probe(plan)
        except _ClosedAcquisitionFailure as failure:
            try:
                observation = object.__getattribute__(failure, "observation")
            except BaseException:
                observation = None
        except BaseException:
            observation = None
        raise DeferredRealDataValidationFailure(
            "bulk acquisition failed closed", observation
        ) from None

    def _acquire_bulk_after_probe(self, plan: SelectionAcquisitionPlan) -> AcquiredPrivateBundle:
        def control() -> tuple[
            bytes,
            SelectionAcquisitionPlan,
            str,
            PrivateBulkAcquisitionPort,
            _EmpiricalFailureClosureCoordinator,
        ]:
            plan_bytes = _copy_bytes(plan.canonical_bytes())
            owned_plan = selection_acquisition_plan_from_bytes(plan_bytes)
            acquisition_scope_identity, bulk, failure_coordinator = _ISSUANCE.reserve_acquisition(
                self,
                generation_id=owned_plan.generation_id,
                probe_summary_digest=owned_plan.probe_summary_digest,
            )
            return (
                plan_bytes,
                owned_plan,
                acquisition_scope_identity,
                bulk,
                failure_coordinator,
            )

        try:
            (
                plan_bytes,
                owned_plan,
                acquisition_scope_identity,
                bulk,
                failure_coordinator,
            ) = control()
        except BaseException:
            # No current reserved scope exists, so no generic tombstone can close this attempt.
            raise _ClosedAcquisitionFailure(None) from None

        try:
            with failure_coordinator._operation(_CONTROL_OPERATION):

                def finalize_selection() -> tuple[
                    SelectionAcquisitionReceipt, FrozenUniverse, BulkAcquisitionPlan
                ]:
                    selection_bytes = _copy_bytes(bulk.acquire_selection_inputs(plan_bytes))
                    selection = selection_acquisition_receipt_from_bytes(selection_bytes)
                    if (
                        selection.plan_digest != owned_plan.digest
                        or selection.checkpoint.generation_id != owned_plan.generation_id
                        or tuple(
                            value.semantic_label
                            for value in selection.checkpoint.completed_artifacts
                        )
                        != selection_artifact_labels()
                    ):
                        raise DeferredRealDataValidationFailure(
                            "selection source substituted its generation, plan, or topology"
                        )
                    frozen = freeze_session_19_top_50(selection.observations)
                    selected_plan = BulkAcquisitionPlan(
                        owned_plan.generation_id,
                        owned_plan.probe_summary_digest,
                        acquisition_scope_identity,
                        selection.digest,
                        frozen,
                        owned_plan.budget,
                    )
                    return selection, frozen, selected_plan

                selection, frozen, selected_plan = _run_acquisition_application_operation(
                    failure_coordinator,
                    _SELECTION_FINALIZATION_OPERATION,
                    finalize_selection,
                )

                def finalize_selected() -> AcquiredPrivateBundle:
                    source_bytes = _copy_bytes(
                        bulk.acquire_selected_data(selected_plan.canonical_bytes())
                    )
                    authority_source = private_bundle_source_from_bytes(_copy_bytes(source_bytes))
                    receipt = authority_source.receipt
                    manifest = receipt.manifest
                    if (
                        authority_source.frozen_universe != frozen
                        or manifest.generation_id != owned_plan.generation_id
                        or manifest.probe_summary_digest != owned_plan.probe_summary_digest
                        or manifest.selection_receipt_digest != selection.digest
                        or receipt.selection_checkpoint != selection.checkpoint
                        or receipt.selected_checkpoint.plan_digest != selected_plan.digest
                        or tuple(
                            value.semantic_label
                            for value in receipt.selected_checkpoint.completed_artifacts
                        )
                        != selected_artifact_labels(frozen)
                    ):
                        raise DeferredRealDataValidationFailure(
                            "bundle source substituted its issued selection, universe, or topology"
                        )
                    with localcontext(real_data_decimal_context()):
                        requests = (
                            receipt.selection_checkpoint.cumulative_requests
                            + receipt.selected_checkpoint.cumulative_requests
                        )
                        raw_bytes = (
                            receipt.selection_checkpoint.cumulative_raw_bytes
                            + receipt.selected_checkpoint.cumulative_raw_bytes
                        )
                        duration = (
                            receipt.selection_checkpoint.cumulative_duration_seconds
                            + receipt.selected_checkpoint.cumulative_duration_seconds
                        )
                        if (
                            requests > owned_plan.budget.maximum_requests
                            or raw_bytes > owned_plan.budget.maximum_raw_bytes
                            or duration > owned_plan.budget.maximum_duration_seconds
                        ):
                            raise DeferredRealDataValidationFailure(
                                "bulk source exceeded its fixed budget"
                            )
                    outward = _outward_bundle(source_bytes)
                    _ISSUANCE.install_bundle(
                        outward,
                        self,
                        authority_source,
                        owned_plan.digest,
                        acquisition_scope_identity,
                    )
                    return outward

                return _run_acquisition_application_operation(
                    failure_coordinator,
                    _SELECTED_FINALIZATION_OPERATION,
                    finalize_selected,
                )
        except BaseException:
            observation = failure_coordinator._close_failure(
                failure_digest=_digest_payload(
                    {
                        "acquisition_scope_identity": acquisition_scope_identity,
                        "failure": "bulk-acquisition-failed-closed",
                    }
                )
            )
            raise _ClosedAcquisitionFailure(observation) from None

    def prepare_pre_holdout_selection(
        self, *, bundle: AcquiredPrivateBundle
    ) -> PreHoldoutSelection:
        result = _capture_private_boundary(
            lambda: self._prepare_pre_holdout_selection(bundle=bundle)
        )
        if isinstance(result, _BoundaryFailure):
            raise DeferredRealDataValidationFailure("pre-holdout preparation failed closed")
        return result

    def _prepare_pre_holdout_selection(
        self, *, bundle: AcquiredPrivateBundle
    ) -> PreHoldoutSelection:
        record = _ISSUANCE.require_bundle(bundle, self)
        configurations = _derive_configurations(record.source)
        selected = select_configuration(configurations)
        if not selected.accepted_pre_holdout:
            raise DeferredRealDataValidationFailure(
                "selected configuration failed the authoritative pre-holdout gates"
            )
        commitment = _commitment(record.source, configurations, selected)
        outward = _outward_selection(bundle, record.source.canonical_bytes())
        if outward.commitment.digest != commitment.digest:
            raise DeferredRealDataValidationFailure("outward preparation reconstruction drifted")
        commitment_bytes = commitment.canonical_bytes()
        holdout = _ISSUANCE.require_service(self).holdout
        registered = _copy_bytes(holdout.register_pre_holdout(commitment_bytes))
        if registered != commitment_bytes:
            raise DeferredRealDataValidationFailure(
                "holdout registration did not bind the exact issued commitment"
            )
        _ISSUANCE.install_selection(
            outward,
            self,
            bundle,
            record.source,
            configurations,
            selected,
            commitment,
        )
        return outward

    def release_holdout_once(self, selection: PreHoldoutSelection) -> HoldoutReleaseReceipt:
        result = _capture_private_boundary(lambda: self._release_holdout_once(selection))
        if isinstance(result, _BoundaryFailure):
            raise DeferredRealDataValidationFailure("holdout release failed closed")
        return result

    def _release_holdout_once(self, selection: PreHoldoutSelection) -> HoldoutReleaseReceipt:
        record = _ISSUANCE.claim_release(selection, self)
        holdout = _ISSUANCE.require_service(self).holdout
        raw = _copy_bytes(holdout.claim_holdout_once(record.commitment.canonical_bytes()))
        receipt, raw_identity, raw_artifact_digest = private_holdout_release_header_from_bytes(
            _copy_bytes(raw)
        )
        expected_release_identity = _digest_payload(
            {
                "commitment_digest": record.commitment.digest,
                "holdout_identity": record.raw_identity,
                "release_ordinal": 1,
            }
        )
        if (
            receipt.commitment_digest != record.commitment.digest
            or receipt.bundle_identity != record.commitment.bundle_identity
            or receipt.bundle_manifest_digest != record.commitment.bundle_manifest_digest
            or receipt.dataset_identity != record.commitment.dataset_identity
            or receipt.frozen_universe_digest != record.commitment.frozen_universe_digest
            or raw_identity != record.raw_identity
            or raw_artifact_digest != record.source.raw_holdout.artifact_digest
            or receipt.release_identity != expected_release_identity
        ):
            raise DeferredRealDataValidationFailure(
                "released source substituted the issued commitment or sealed raw holdout"
            )
        outward, outward_raw_identity, outward_artifact_digest = (
            private_holdout_release_header_from_bytes(_copy_bytes(raw))
        )
        if outward_raw_identity != raw_identity or outward_artifact_digest != raw_artifact_digest:
            raise DeferredRealDataValidationFailure(
                "outward release reconstruction changed the raw binding"
            )
        _ISSUANCE.install_release(
            outward,
            selection,
            self,
            _copy_bytes(raw),
            receipt,
            raw_identity,
            raw_artifact_digest,
        )
        return outward

    def validate_released_holdout(
        self, *, selection: PreHoldoutSelection, release: HoldoutReleaseReceipt
    ) -> TerminalValidationEvidence:
        result = _capture_private_boundary(
            lambda: self._validate_released_holdout(selection=selection, release=release)
        )
        if isinstance(result, _BoundaryFailure):
            raise DeferredRealDataValidationFailure("terminal validation eligibility failed closed")
        return result

    def _validate_released_holdout(
        self, *, selection: PreHoldoutSelection, release: HoldoutReleaseReceipt
    ) -> TerminalValidationEvidence:
        record = _ISSUANCE.consume_terminal(release, selection, self)
        commitment_digest = record.receipt.commitment_digest
        terminal_attempt_digest = _digest_payload(
            {
                "commitment_digest": commitment_digest,
                "raw_holdout_identity": record.raw_identity,
                "release_identity": record.receipt.release_identity,
                "release_receipt_digest": record.receipt.digest,
            }
        )
        core_holdout: PerformanceEvidence | None = None
        core_relative: Decimal | None = None
        try:
            selection_record = _ISSUANCE.require_selection(selection, self)
            if sha256(record.source_bytes).hexdigest() != record.source_digest:
                raise DeferredRealDataValidationFailure(
                    "released terminal source bytes changed after issuance"
                )
            source = private_holdout_source_from_bytes(_copy_bytes(record.source_bytes))
            if (
                source.receipt != record.receipt
                or source.raw_holdout_identity != record.raw_identity
                or source.raw_artifact_digest != record.raw_artifact_digest
            ):
                raise DeferredRealDataValidationFailure(
                    "terminal source substituted the issued release binding"
                )
            strategy = source.strategy
            benchmark = source.benchmark
            _validate_action_sources(
                strategy,
                source.action_sources,
                selection_record.source.raw_holdout.artifacts,
                prefix="holdout",
            )
            _validate_action_sources(
                benchmark,
                source.action_sources,
                selection_record.source.raw_holdout.artifacts,
                prefix="holdout",
            )
            _validate_terminal_action_source_coverage(
                source.action_sources,
                strategy,
                benchmark,
            )
            universe = selection_record.source.frozen_universe
            if (
                strategy.frozen_universe_digest != universe.digest
                or benchmark.frozen_universe_digest != universe.digest
                or strategy.benchmark_instrument_id != universe.benchmark_instrument_id
                or benchmark.benchmark_instrument_id != universe.benchmark_instrument_id
            ):
                raise DeferredRealDataValidationFailure(
                    "terminal source substituted the frozen universe or SPY identity"
                )
            core_holdout = calculate_core_performance(strategy, universe)
            core_spy = calculate_core_performance(benchmark, universe)
            core_relative = spy_relative_return(core_holdout.net_return, core_spy.net_return)
            decisions_digest = _digest_payload(
                {
                    "benchmark_orders": [value.payload() for value in benchmark.orders],
                    "strategy_orders": [value.payload() for value in strategy.orders],
                }
            )
            corporate_actions_digest = _digest_payload(
                {
                    "benchmark": [value.payload() for value in benchmark.corporate_actions],
                    "strategy": [value.payload() for value in strategy.corporate_actions],
                }
            )
            case = RealDataLeanCase(
                selection_record.commitment.digest,
                record.receipt.digest,
                record.receipt.release_identity,
                record.raw_identity,
                selection_record.selected.configuration_id,
                record.receipt.raw_holdout_digest,
                universe,
                strategy,
                benchmark,
                decisions_digest,
                corporate_actions_digest,
            )
            terminal_attempt_digest = case.digest
            case_bytes = case.canonical_bytes()
            lean = _ISSUANCE.require_service(self).lean
            first = _copy_bytes(lean.execute(case_bytes))
            second = _copy_bytes(lean.execute(case_bytes))
            reconciliation, lean_performance = reconcile_real_data_lean_runs(case, first, second)
            lean_holdout: PerformanceEvidence | None = None
            lean_relative: Decimal | None = None
            reasons = list(reconciliation.mismatches)
            with localcontext(real_data_decimal_context()):
                if lean_performance is not None:
                    lean_holdout, lean_spy = lean_performance
                    lean_relative = spy_relative_return(
                        lean_holdout.net_return, lean_spy.net_return
                    )
                    if lean_holdout.completed_round_trips < HOLDOUT_MINIMUM_ROUND_TRIPS:
                        reasons.append("LEAN holdout has fewer than 20 completed round trips")
                    if lean_holdout.net_return <= 0 or lean_relative <= 0:
                        reasons.append("LEAN holdout is not positive absolute and SPY-relative")
                    if lean_holdout.maximum_drawdown > MAXIMUM_DRAWDOWN:
                        reasons.append("LEAN holdout maximum drawdown exceeds 12 percent")
                if core_holdout.completed_round_trips < HOLDOUT_MINIMUM_ROUND_TRIPS:
                    reasons.append("core holdout has fewer than 20 completed round trips")
                if core_holdout.net_return <= 0 or core_relative <= 0:
                    reasons.append("core holdout is not positive absolute and SPY-relative")
                if core_holdout.maximum_drawdown > MAXIMUM_DRAWDOWN:
                    reasons.append("core holdout maximum drawdown exceeds 12 percent")
            watch = reconciliation.status is RealDataReconciliationStatus.MATCH and not reasons
            return TerminalValidationEvidence(
                PrivateValidationOutcome.WATCH if watch else PrivateValidationOutcome.REJECT,
                commitment_digest,
                reconciliation,
                core_holdout,
                core_relative,
                lean_holdout,
                lean_relative,
                tuple(reasons),
            )
        except BaseException as error:
            reason = f"terminal validation failed closed: {type(error).__name__}"
            if (core_holdout is None) != (core_relative is None):
                core_holdout = None
                core_relative = None
            return TerminalValidationEvidence(
                PrivateValidationOutcome.REJECT,
                commitment_digest,
                failed_real_data_reconciliation(terminal_attempt_digest, reason),
                core_holdout,
                core_relative,
                None,
                None,
                (reason,),
            )


class _UnavailableDurableEmpiricalAuthority:
    """Fail closed when a test-only composition supplies no durable authority."""

    def tombstone_acquisition(self, *_: object, **__: object) -> None:
        raise DeferredRealDataValidationFailure("durable empirical authority is unavailable")

    def abort_failed_generation(self) -> None:
        raise DeferredRealDataValidationFailure("durable empirical authority is unavailable")


def _compose_deferred_real_data_validation(
    bulk: PrivateBulkAcquisitionPort,
    holdout: PrivateHoldoutReleasePort,
    lean: RealDataLeanValidationPort,
    durable_authority: DurableEmpiricalAuthorityPort | None = None,
    failure_coordinator: _EmpiricalFailureClosureCoordinator | None = None,
    *,
    frozen_horizon: FrozenProbeHorizon,
    probe_summary_digest: str,
) -> DeferredRealDataValidation:
    """Application-private composition seam; no transferable scope object is exposed."""
    if failure_coordinator is None:
        if durable_authority is None:
            durable_for_failure = cast(
                DurableEmpiricalAuthorityPort,
                _UnavailableDurableEmpiricalAuthority(),
            )
        else:
            durable_for_failure = durable_authority
        failure_coordinator = _EmpiricalFailureClosureCoordinator(
            durable_for_failure,
            lambda _error, _operation: None,
        )
    service = object.__new__(DeferredRealDataValidation)
    _ISSUANCE.install_service_scope(
        service,
        bulk,
        holdout,
        lean,
        durable_authority,
        failure_coordinator,
        frozen_horizon=frozen_horizon,
        probe_summary_digest=probe_summary_digest,
    )
    return service
