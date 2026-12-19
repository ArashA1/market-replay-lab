"""Standard-library HTTPS adapter for private, read-only Massive historical acquisition."""

from __future__ import annotations

import fcntl
import json
import math
import os
import posixpath
import re
import ssl
import stat
import time
import unicodedata
from base64 import b64decode, urlsafe_b64decode
from binascii import Error as Base64Error
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email.message import Message
from email.utils import parsedate_to_datetime
from hashlib import sha256
from http.client import HTTPException, HTTPMessage
from pathlib import Path
from threading import Lock, RLock, local
from typing import IO, NoReturn, Protocol, Self, TypeVar, cast
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote, unquote, unquote_to_bytes, urlencode, urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    HTTPSHandler,
    OpenerDirector,
    Request,
    build_opener,
)
from uuid import uuid4
from zoneinfo import ZoneInfo

from ai_trading_lab.adapters.massive_membership import (
    MAXIMUM_MEMBERSHIP_PAGES,
    MassiveMembershipContractError,
    dated_spy_benchmark_request,
    dated_xnys_common_stock_membership_request,
    membership_page_label,
    project_massive_membership_and_benchmark,
    valid_composite_figi,
    validate_common_stock_membership,
    validate_spy_benchmark,
)
from ai_trading_lab.application.ports.market_data_acquisition import (
    AcquiredArtifact,
    AcquiredPayload,
    HistoricalDataRequest,
)
from ai_trading_lab.application.ports.real_data_probe import (
    FrozenProbeHorizon,
    PrivateProbeReport,
    ProbeCheckCategory,
    ProbeFailureClass,
    ProbeFailureDiagnostic,
    ProbeFailurePhase,
    ProviderProbeCheck,
    ProviderProbeEvidence,
    ProviderProbeProgress,
    probe_failure_class_literal,
    probe_failure_phase_literal,
)
from ai_trading_lab.domain.data import (
    Availability,
    ContentIdentity,
    QualityAssessment,
    QualityFinding,
    QualitySeverity,
    QualityStatus,
    RawArtifact,
    SourceReference,
)
from ai_trading_lab.domain.identifiers import ProvenanceId, RawArtifactId, SourceId
from ai_trading_lab.domain.real_data_validation import (
    MAXIMUM_DURATION_SECONDS,
    AcquisitionBudget,
    XnysSession,
    minute_sample_xnys_sessions,
)
from ai_trading_lab.domain.temporal import TimestampQuality, UtcTimestamp

_HOST = "api.massive.com"
_USER_AGENT = "ai-trading-lab/1"
_SYSTEM_CA_BUNDLE = Path("/etc/ssl/cert.pem")
_FALLBACK_CA_BUNDLES: tuple[Path, ...] = (
    _SYSTEM_CA_BUNDLE,
    Path("/etc/ssl/certs/ca-certificates.crt"),
    Path("/etc/pki/tls/certs/ca-bundle.crt"),
)
_MAX_RESPONSE_BYTES = 256 * 1024 * 1024
# One provider page remains bounded by the independent 256 MiB response cap. A 16 MiB durable
# reservation keeps interrupted-read accounting conservative while avoiding receipt amplification
# for legitimate scoped pages (including one full 50,000-row minute page).
_RESPONSE_READ_CHUNK_BYTES = 16 * 1024 * 1024
_SAMPLE_TICKERS = ("IBM", "JPM", "KO")
_SAFE_TICKER = re.compile(r"[A-Z0-9][A-Z0-9.-]{0,31}\Z")
_SECURITY_IDENTITY_FIELD = "composite_figi"
_NEW_YORK = ZoneInfo("America/New_York")
_INACTIVE_IDENTITY_CANDIDATE_LIMIT = 5
_INACTIVE_DETAIL_LABELS = tuple(
    f"inactive_ticker_session0_detail_{index:02d}"
    for index in range(1, _INACTIVE_IDENTITY_CANDIDATE_LIMIT + 1)
)
_TICKER_EVENT_WITNESS_HISTORICAL_TICKER = "SQ"
_TICKER_EVENT_WITNESS_CURRENT_TICKER = "XYZ"
_TICKER_EVENT_WITNESS_EFFECTIVE_DATE = date(2025, 1, 21)
_TICKER_EVENT_WITNESS_DETAIL_LABEL = "ticker_event_witness_detail"
_CHECKPOINT_SCHEMA_VERSION = 12
_METRICS_SCHEMA_VERSION = 8
_AUTHORITY_GUARD_SCHEMA_VERSION = 3
_DEADLINE_LINEAGE_SCHEMA_VERSION = 1
_AUTHORITY_GUARD_PATH = "state/authority-write-guard.json"
_AUTHORITY_RECEIPT_ROOT = "state/authority-receipts"
_GENERATION_TOMBSTONE_PATH = "state/generation-tombstone.json"
_GENERATION_INVALIDATION_INTENT_PATH = "state/generation-invalidation-intent.json"
_PROBE_FAILURE_DIAGNOSTIC_PATH = "state/probe-failure-diagnostic.json"
_FAILED_PROBE_TRANSACTION_REASON = "provider control transaction failed after pending commit"
_PENDING_FAILURE_CLASSES = frozenset(
    {
        "credential-response-rejection",
        "deadline-cap-or-policy",
        "local-accounting-persistence",
        "local-artifact-persistence-or-integrity",
        "provider-http-status-rejection",
        "response-contract-validation",
        "retryable-provider-http-status-exhausted",
        "transport-failure",
        "unexpected-internal-failure",
    }
)
_DEADLINE_LINEAGE_ROOT = "state/deadline-lineage"
_DEADLINE_GENESIS_PATH = f"{_DEADLINE_LINEAGE_ROOT}/genesis.json"
_DEADLINE_HEAD_PATH = f"{_DEADLINE_LINEAGE_ROOT}/head.json"
_BUNDLE_LOCK_PATH = "state/exclusive-bundle.lock"
_EMPIRICAL_AUTHORITY_ROOT = "m7-empirical-authority-v1"
_EMPIRICAL_AUTHORITY_ID = re.compile(r"[0-9a-f]{64}\Z")
_SAFE_QUERY_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}\Z")
_BASE64_TOKEN = re.compile(r"[A-Za-z0-9+/_-]{2,}={0,2}\Z")
_BASE64_BYTES_TOKEN = re.compile(rb"[A-Za-z0-9+/_-]{2,}={0,2}")
_PLAIN_CREDENTIAL = re.compile(
    r"(?i)(?:[^:/?#@\s]{1,128}:[^/?#@\s]{1,256}|(?:authorization\s*:\s*)?"
    r"(?:basic|bearer)\s+\S+|(?:api[_-]?key|token|secret|password|credential|signature)"
    r"\s*[:=]\s*\S+)\Z"
)
_SENSITIVE_ASSIGNMENT = re.compile(
    r"(?i)(?:^|[?&#;\s])(?:api[_-]?key|apikey|authorization|credential|password|secret|"
    r"signature|token)\s*[:=]"
)
_AUTHORIZATION_TERM = re.compile(
    r"(?i)(?<![A-Za-z0-9_.-])(?:authorization|basic|bearer)(?![A-Za-z0-9_.-])"
)
_FULL_UTC_TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)\Z"
)
_LeaseResultT = TypeVar("_LeaseResultT")
_GROUPED_PATH = re.compile(r"/v2/aggs/grouped/locale/us/market/stocks/\d{4}-\d{2}-\d{2}\Z")
_TICKER_DETAIL_PATH = re.compile(r"/v3/reference/tickers/[A-Z0-9][A-Z0-9.-]{0,31}\Z")
_MINUTE_PATH = re.compile(
    r"/v2/aggs/ticker/[A-Z0-9][A-Z0-9.-]{0,31}/range/1/minute/"
    r"\d{4}-\d{2}-\d{2}/\d{4}-\d{2}-\d{2}\Z"
)
_TICKER_EVENTS_PATH = re.compile(r"/vX/reference/tickers/[A-Z0-9][A-Z0-9.-]{0,31}/events\Z")
_MEMBERSHIP_PAGE_LABELS = tuple(
    membership_page_label(index) for index in range(1, MAXIMUM_MEMBERSHIP_PAGES + 1)
)
_SPY_BENCHMARK_DETAIL_LABEL = "dated_spy_benchmark_detail"
_PROBE_ARTIFACT_SUFFIX = (
    _SPY_BENCHMARK_DETAIL_LABEL,
    "inactive_xnys_common_stocks",
    *_INACTIVE_DETAIL_LABELS,
    "minute_sample_IBM",
    "minute_sample_JPM",
    "minute_sample_KO",
    "splits_sample",
    "dividends_sample",
    _TICKER_EVENT_WITNESS_DETAIL_LABEL,
    "ticker_events_sample",
)
# Maximum topology only. Completed probes use one-to-five consecutive membership page labels.
_PROBE_ARTIFACT_ORDER = (
    "grouped_daily_canary",
    *_MEMBERSHIP_PAGE_LABELS,
    *_PROBE_ARTIFACT_SUFFIX,
)
_PROBE_ARTIFACT_LABELS = frozenset(_PROBE_ARTIFACT_ORDER)
_PROBE_ARTIFACT_CATEGORIES = {
    "grouped_daily_canary": ProbeCheckCategory.COMPLETED_SESSIONS_CALENDAR_COMPATIBILITY,
    **{
        label: ProbeCheckCategory.SESSION0_XNYS_COMMON_STOCK_MEMBERSHIP
        for label in _MEMBERSHIP_PAGE_LABELS
    },
    _SPY_BENCHMARK_DETAIL_LABEL: ProbeCheckCategory.SESSION0_SPY_BENCHMARK_IDENTITY,
    "inactive_xnys_common_stocks": ProbeCheckCategory.INACTIVE_DELISTED_ACCESS,
    **{
        label: ProbeCheckCategory.STABLE_SECURITY_IDENTITY_CONTINUITY
        for label in _INACTIVE_DETAIL_LABELS
    },
    "minute_sample_IBM": ProbeCheckCategory.UNADJUSTED_MINUTE_SAMPLE_AND_PAGINATION,
    "minute_sample_JPM": ProbeCheckCategory.UNADJUSTED_MINUTE_SAMPLE_AND_PAGINATION,
    "minute_sample_KO": ProbeCheckCategory.UNADJUSTED_MINUTE_SAMPLE_AND_PAGINATION,
    "splits_sample": ProbeCheckCategory.SPLITS,
    "dividends_sample": ProbeCheckCategory.DIVIDENDS,
    _TICKER_EVENT_WITNESS_DETAIL_LABEL: ProbeCheckCategory.TICKER_EVENTS,
    "ticker_events_sample": ProbeCheckCategory.TICKER_EVENTS,
}


def _probe_artifact_order(membership_page_count: int) -> tuple[str, ...]:
    if not 1 <= membership_page_count <= MAXIMUM_MEMBERSHIP_PAGES:
        raise MassiveResponseDriftError("probe membership page topology is outside its bound")
    return (
        "grouped_daily_canary",
        *_MEMBERSHIP_PAGE_LABELS[:membership_page_count],
        *_PROBE_ARTIFACT_SUFFIX,
    )


def _ordered_probe_artifact_labels(labels: Sequence[object]) -> tuple[str, ...]:
    """Validate and canonicalize one dynamic artifact-prefix label set."""
    label_set = set(labels)
    if len(label_set) != len(labels) or any(type(label) is not str for label in labels):
        raise MassiveResponseDriftError("private provider checkpoint labels are invalid")
    if not label_set:
        return ()
    membership_count = sum(label in label_set for label in _MEMBERSHIP_PAGE_LABELS)
    order: tuple[str, ...]
    if membership_count == 0:
        order = ("grouped_daily_canary",)
    else:
        if not set(_MEMBERSHIP_PAGE_LABELS[:membership_count]).issubset(label_set):
            raise MassiveResponseDriftError("membership page labels are not consecutive")
        order = _probe_artifact_order(membership_count)
    expected = order[: len(label_set)]
    if label_set != set(expected):
        raise MassiveResponseDriftError("private provider checkpoint artifact sequence is invalid")
    return expected


def _allowed_next_probe_labels(labels: Sequence[object]) -> frozenset[str]:
    ordered = _ordered_probe_artifact_labels(labels)
    if not ordered:
        return frozenset({"grouped_daily_canary"})
    label_set = set(ordered)
    membership_count = sum(label in label_set for label in _MEMBERSHIP_PAGE_LABELS)
    suffix_started = any(label in label_set for label in _PROBE_ARTIFACT_SUFFIX)
    if not suffix_started:
        if membership_count == 0:
            return frozenset({_MEMBERSHIP_PAGE_LABELS[0]})
        choices = {_SPY_BENCHMARK_DETAIL_LABEL}
        if membership_count < MAXIMUM_MEMBERSHIP_PAGES:
            choices.add(_MEMBERSHIP_PAGE_LABELS[membership_count])
        return frozenset(choices)
    order = _probe_artifact_order(membership_count)
    return frozenset({order[len(ordered)]}) if len(ordered) < len(order) else frozenset()


def _require_complete_probe_labels(labels: Sequence[object]) -> tuple[str, ...]:
    ordered = _ordered_probe_artifact_labels(labels)
    membership_count = sum(label in set(ordered) for label in _MEMBERSHIP_PAGE_LABELS)
    if membership_count == 0 or ordered != _probe_artifact_order(membership_count):
        raise MassiveResponseDriftError("completed probe topology is incomplete")
    return ordered


@dataclass(frozen=True, slots=True)
class _MinuteSampleStatistics:
    """Provider-returned minute counts classified by the frozen XNYS calendar."""

    returned_bars: int
    regular_bars: int
    premarket_bars: int
    after_hours_bars: int
    regular_capacity: int
    regular_bars_by_session: tuple[int, ...]

    @property
    def extended_hours_bars(self) -> int:
        return self.premarket_bars + self.after_hours_bars


class _ParentBundleLock:
    """One reentrant parent-inode flock and monotonic pacing domain."""

    def __init__(self) -> None:
        self.process_id = os.getpid()
        self.thread_lock = RLock()
        self.local = local()
        self.active_anchor_descriptor: int | None = None
        self.last_request_started_by_clock: dict[int, float] = {}

    def reset_after_fork_in_child(self) -> None:
        """Drop inherited process authority without unlocking the parent's shared OFD."""
        anchor_descriptor = self.active_anchor_descriptor
        self.active_anchor_descriptor = None
        if anchor_descriptor is not None:
            try:
                # An inherited descriptor shares the parent's open-file description. Closing the
                # child duplicate is safe; LOCK_UN here would release the parent's bundle lock.
                os.close(anchor_descriptor)
            except OSError:
                pass
        self.process_id = os.getpid()
        # A lock may have been owned by a thread that does not survive fork. Replace both local
        # synchronization objects instead of attempting to acquire or release inherited state.
        # The child must also start without pacing credit inherited from the parent process.
        self.thread_lock = RLock()
        self.local = local()
        self.last_request_started_by_clock = {}


class _RootBundleLock:
    """One root-specific reentrant gate and verified directory descriptor."""

    def __init__(self) -> None:
        self.process_id = os.getpid()
        self.thread_lock = RLock()
        self.local = local()
        self.active_descriptor: int | None = None

    def reset_after_fork_in_child(self) -> None:
        """Drop the inherited root descriptor and synchronization authority."""
        descriptor = self.active_descriptor
        self.active_descriptor = None
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass
        self.process_id = os.getpid()
        self.thread_lock = RLock()
        self.local = local()


_PARENT_BUNDLE_LOCKS: dict[Path, _ParentBundleLock] = {}
_ROOT_BUNDLE_LOCKS: dict[Path, _RootBundleLock] = {}
_BUNDLE_LOCKS_GUARD = Lock()
_BUNDLE_LOCKS_PROCESS_ID = os.getpid()


def _reset_root_bundle_locks_after_fork() -> None:
    global _BUNDLE_LOCKS_GUARD, _BUNDLE_LOCKS_PROCESS_ID
    for root_state in tuple(_ROOT_BUNDLE_LOCKS.values()):
        root_state.reset_after_fork_in_child()
    for parent_state in tuple(_PARENT_BUNDLE_LOCKS.values()):
        parent_state.reset_after_fork_in_child()
    _BUNDLE_LOCKS_GUARD = Lock()
    _BUNDLE_LOCKS_PROCESS_ID = os.getpid()


def _ensure_root_bundle_locks_process() -> None:
    if _BUNDLE_LOCKS_PROCESS_ID != os.getpid():
        # Defensive fallback for runtimes or embedding paths that bypass the registered hook.
        _reset_root_bundle_locks_after_fork()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_root_bundle_locks_after_fork)


def _root_bundle_lock(root: Path) -> _RootBundleLock:
    _ensure_root_bundle_locks_process()
    with _BUNDLE_LOCKS_GUARD:
        return _ROOT_BUNDLE_LOCKS.setdefault(root, _RootBundleLock())


def _parent_bundle_lock(parent: Path) -> _ParentBundleLock:
    _ensure_root_bundle_locks_process()
    with _BUNDLE_LOCKS_GUARD:
        return _PARENT_BUNDLE_LOCKS.setdefault(parent, _ParentBundleLock())


@dataclass(frozen=True, slots=True)
class _MetricsState:
    generation: str
    sequence: int
    network_requests: int
    network_bytes: int
    last_request_started_at: datetime | None
    duration_started_at: datetime
    duration_deadline_at: datetime
    duration_observed_at: datetime
    duration_elapsed_floor_microseconds: int
    schema_version: int
    deadline_lineage_head: str
    deadline_effective_at: datetime


@dataclass(frozen=True, slots=True)
class _AuthorityReceipt:
    generation: str
    control_sequence: int
    predecessor_sha256: str
    receipt_sha256: str
    request_id: str
    semantic_label: str
    sequence: int
    target: str | None
    state_sha256: str


@dataclass(frozen=True, slots=True)
class _AuthorityControl:
    phase: str
    receipt_count: int
    pending: _AuthorityReceipt | None
    head_sha256: str


@dataclass(frozen=True, slots=True)
class _AuthorityTargetFingerprint:
    device: int
    inode: int
    mode: int
    link_count: int
    owner: int
    group: int
    size: int
    modified_ns: int
    changed_ns: int


@dataclass(frozen=True, slots=True)
class _AuthorityAncestryBinding:
    parent: _AuthorityTargetFingerprint
    root: _AuthorityTargetFingerprint
    components: tuple[tuple[str, _AuthorityTargetFingerprint], ...]


@dataclass(frozen=True, slots=True)
class _EmpiricalClaimBinding:
    components: tuple[str, ...]
    ancestry: tuple[tuple[str, _AuthorityTargetFingerprint], ...]
    directory: _AuthorityTargetFingerprint
    record: _AuthorityTargetFingerprint
    content: bytes
    entries: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _AuthorityFilesystemSnapshot:
    ancestry: _AuthorityAncestryBinding
    directories: tuple[tuple[str, _AuthorityTargetFingerprint, tuple[str, ...]], ...]
    targets: tuple[tuple[str, _AuthorityTargetFingerprint], ...]
    reserved: tuple[tuple[str, _AuthorityTargetFingerprint], ...]

    def target_map(self) -> dict[str, _AuthorityTargetFingerprint]:
        return dict(self.targets)

    def directory_map(
        self,
    ) -> dict[str, tuple[_AuthorityTargetFingerprint, tuple[str, ...]]]:
        return {relative: (fingerprint, names) for relative, fingerprint, names in self.directories}

    def reserved_map(self) -> dict[str, _AuthorityTargetFingerprint]:
        return dict(self.reserved)


@dataclass(frozen=True, slots=True)
class _PrivateFileRead:
    content: bytes
    fingerprint: _AuthorityTargetFingerprint
    parent_binding: tuple[tuple[str, _AuthorityTargetFingerprint], ...]


@dataclass(frozen=True, slots=True)
class _AuthorityValidationResult:
    control: _AuthorityControl
    control_binding: _AuthorityTargetFingerprint | None
    reconstructed_receipts: tuple[_AuthorityReceipt, ...] | None
    latest: tuple[tuple[str, _AuthorityReceipt], ...]
    targets: tuple[tuple[str, _AuthorityTargetFingerprint], ...]
    snapshot: _AuthorityFilesystemSnapshot


@dataclass(frozen=True, slots=True)
class _FinalBoundaryFileExpectation:
    root_kind: str
    parent_components: tuple[str, ...]
    name: str
    fingerprint: _AuthorityTargetFingerprint
    content_sha256: str
    label: str


@dataclass(frozen=True, slots=True)
class _FinalBoundaryLeaseSpec:
    validate_authority: bool
    authority: _AuthorityValidationResult | None
    require_generation_open: bool
    journal_anchor_descriptor: int | None = None
    files: tuple[_FinalBoundaryFileExpectation, ...] = ()
    empirical_claims: tuple[_EmpiricalClaimBinding, ...] = ()


@dataclass(frozen=True, slots=True)
class _FinalBoundaryLeaseBinding:
    ancestry: _AuthorityAncestryBinding
    generation_state: tuple[_AuthorityTargetFingerprint, tuple[str, ...]]
    authority_snapshot: _AuthorityFilesystemSnapshot | None
    journal: _AuthorityTargetFingerprint | None
    directories: tuple[
        tuple[
            str,
            tuple[str, ...],
            tuple[tuple[str, _AuthorityTargetFingerprint], ...],
        ],
        ...,
    ]
    files: tuple[tuple[str, tuple[str, ...], str, _AuthorityTargetFingerprint, str], ...]
    empirical_claims: tuple[_EmpiricalClaimBinding, ...]


@dataclass(slots=True)
class _FinalBoundaryLeaseCapture:
    binding: _FinalBoundaryLeaseBinding
    descriptors: tuple[int, ...]

    def close(self) -> None:
        for descriptor in reversed(self.descriptors):
            try:
                os.close(descriptor)
            except OSError:
                pass


@dataclass(slots=True)
class _PreparedAuthorityCache:
    replacement_receipts: list[_AuthorityReceipt] | None
    appended_receipts: tuple[_AuthorityReceipt, ...]
    latest: dict[str, _AuthorityReceipt]
    targets: dict[str, _AuthorityTargetFingerprint]
    control: _AuthorityControl
    control_binding: _AuthorityTargetFingerprint | None
    snapshot: _AuthorityFilesystemSnapshot


@dataclass(frozen=True, slots=True)
class _PreparedCheckpointArtifactBinding:
    """Exact cached receipt and file bindings for one prepared artifact."""

    label: str
    request_id: str
    content_sha256: str
    raw_target: str
    raw_receipt: _AuthorityReceipt
    raw_fingerprint: _AuthorityTargetFingerprint
    manifest_target: str
    manifest_receipt: _AuthorityReceipt
    manifest_fingerprint: _AuthorityTargetFingerprint


@dataclass(frozen=True, slots=True)
class _PreparedCheckpointDirectoryBinding:
    """One bounded directory identity captured before the final checkpoint CAS."""

    relative_path: str
    fingerprint: _AuthorityTargetFingerprint
    entries: tuple[str, ...] | None


@dataclass(frozen=True, slots=True)
class _PreparedCheckpointTargetBinding:
    """Exact small durable target consumed while preparing one checkpoint."""

    relative_path: str
    content_sha256: str
    fingerprint: _AuthorityTargetFingerprint


@dataclass(frozen=True, slots=True)
class _PinnedCheckpointTarget:
    """One predecessor inode retained until the guarded checkpoint CAS is complete."""

    relative_path: str
    parent_descriptor: int
    descriptor: int
    fingerprint: _AuthorityTargetFingerprint
    expected_content_sha256: str | None


@dataclass(frozen=True, slots=True)
class _PreparedCheckpointTransition:
    """Immutable, process-local authority proposal prepared before the final CAS."""

    generation: str
    process_id: int
    semantic_label: str
    semantic_sequence: int
    request_id: str
    expected_control: _AuthorityControl
    expected_control_binding: _AuthorityTargetFingerprint
    prior_checkpoint_content: bytes | None
    prior_checkpoint_content_sha256: str | None
    prior_checkpoint_state_sha256: str | None
    prior_checkpoint_fingerprint: _AuthorityTargetFingerprint | None
    prior_checkpoint_receipt: _AuthorityReceipt | None
    artifact_bindings: tuple[_PreparedCheckpointArtifactBinding, ...]
    directory_bindings: tuple[_PreparedCheckpointDirectoryBinding, ...]
    consumed_target_bindings: tuple[_PreparedCheckpointTargetBinding, ...]
    deadline_lineage_head: str
    deadline_effective_at: str
    candidate_content: bytes
    candidate_content_sha256: str
    candidate_state_sha256: str
    predecessor_snapshot: _AuthorityFilesystemSnapshot


@dataclass(frozen=True, slots=True)
class _DeadlineRatchet:
    sequence: int
    deadline_at: datetime
    predecessor_sha256: str
    entry_sha256: str


@dataclass(frozen=True, slots=True)
class _DeadlineLineage:
    started_at: datetime
    global_deadline_at: datetime
    effective_deadline_at: datetime
    genesis_sha256: str
    head_sha256: str
    ratchets: tuple[_DeadlineRatchet, ...]


@dataclass(frozen=True, slots=True)
class _CompletedProbe:
    generation: str
    bundle_id: str
    horizon_sha256: str
    checkpoint_sha256: str
    evidence: ProviderProbeEvidence
    budget: AcquisitionBudget


@dataclass(frozen=True, slots=True)
class _EmpiricalProbeBinding:
    horizon: FrozenProbeHorizon
    summary_digest: str
    budget: AcquisitionBudget


@dataclass(frozen=True, slots=True)
class _FailedProbeProgress:
    generation: str
    process_id: int
    bundle_id: str
    checkpoint_sha256: str
    metrics_sha256: str


class MassiveAcquisitionError(RuntimeError):
    """Sanitized fail-closed provider-boundary error."""


class MassiveAuthorizationError(MassiveAcquisitionError):
    """The configured credential is missing or rejected; no retry is allowed."""


class MassiveRateLimitError(MassiveAcquisitionError):
    """Bounded rate-limit recovery was exhausted."""


class MassiveResponseDriftError(MassiveAcquisitionError):
    """A canary or immutable artifact no longer matches its frozen content."""


class _MassiveMetricsPersistenceError(MassiveAcquisitionError):
    """Private accounting failed; transport recovery must never retry this error."""


class _MassiveProviderStatusError(MassiveAcquisitionError):
    """A non-retryable provider HTTP status was rejected."""

    def __init__(
        self,
        message: str,
        status: int,
        *,
        request_attempt: int = 1,
        final_destination: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.request_attempt = request_attempt
        self.final_destination = final_destination


class _MassiveRetryableProviderStatusError(MassiveRateLimitError):
    """Bounded recovery exhausted an allowlisted retryable provider HTTP status."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


class _MassiveCredentialResponseError(MassiveAuthorizationError):
    """The provider response rejected or returned configured credential material."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class _MassiveTransportError(MassiveAcquisitionError):
    """Bounded transport recovery failed without exposing its exception detail."""


class _MassiveResponseContractError(MassiveResponseDriftError):
    """The HTTP response violated the fixed response-envelope contract."""


class _MassiveLocalArtifactIntegrityError(MassiveResponseDriftError):
    """Raw or manifest publication violated local immutable-artifact integrity."""


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise MassiveResponseDriftError("provider JSON contains a duplicate object key")
        result[key] = value
    return result


def _reject_duplicate_private_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise MassiveResponseDriftError("private checkpoint contains a duplicate object key")
        result[key] = value
    return result


def _reject_nonfinite_private_number(value: str) -> object:
    raise MassiveResponseDriftError(
        f"private checkpoint contains a non-finite numeric token ({value})"
    )


def _reject_nonfinite_provider_number(value: str) -> object:
    raise MassiveResponseDriftError(f"provider JSON contains a non-finite numeric token ({value})")


def _json_payload(body: bytes) -> dict[str, object]:
    try:
        value = json.loads(
            body,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_nonfinite_provider_number,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise MassiveResponseDriftError("provider response is not strict JSON") from error
    if not isinstance(value, dict):
        raise MassiveResponseDriftError("provider response must be a JSON object")
    return cast(dict[str, object], value)


def _results(payload: Mapping[str, object], *, label: str) -> list[dict[str, object]]:
    value = payload.get("results")
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise MassiveResponseDriftError(f"{label} response has no object results array")
    return cast(list[dict[str, object]], value)


def _semantic_digest(payload: Mapping[str, object]) -> str:
    stable = {key: value for key, value in payload.items() if key != "request_id"}
    content = json.dumps(stable, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
        "ascii"
    )
    return sha256(content).hexdigest()


def _strict_metric_counter(value: object, *, field_name: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{field_name} must be a non-negative built-in integer")
    return value


def _strict_metrics_timestamp(value: object, *, field_name: str) -> datetime:
    if type(value) is not str:
        raise ValueError(f"{field_name} must be a timestamp string")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return parsed.astimezone(UTC)


def _strict_metrics_state(value: object, *, expected_generation: str) -> _MetricsState:
    if type(value) is not dict or type(value.get("schema_version")) is not int:
        raise ValueError("metrics state must be a versioned built-in object")
    schema_version = value["schema_version"]
    if schema_version != _METRICS_SCHEMA_VERSION:
        raise ValueError("metrics schema version is unsupported")
    expected_keys = {
        "deadline_effective_at",
        "deadline_lineage_head",
        "duration_deadline_at",
        "duration_elapsed_floor_microseconds",
        "duration_observed_at",
        "duration_started_at",
        "generation",
        "last_request_started_at",
        "network_bytes",
        "network_requests",
        "schema_version",
        "sequence",
    }
    if set(value) != expected_keys:
        raise ValueError("metrics state fields are invalid")
    if value.get("generation") != expected_generation:
        raise ValueError("metrics generation is invalid")
    if type(value.get("sequence")) is not int or value["sequence"] < 0:
        raise ValueError("metrics sequence is invalid")
    floor_value = value.get("duration_elapsed_floor_microseconds")
    if type(floor_value) is not int or floor_value < 0:
        raise ValueError(
            "duration_elapsed_floor_microseconds must be a non-negative built-in integer"
        )
    deadline_lineage_head = _strict_sha256(
        value.get("deadline_lineage_head"), field_name="deadline_lineage_head"
    )
    requests = _strict_metric_counter(value["network_requests"], field_name="network_requests")
    response_bytes = _strict_metric_counter(value["network_bytes"], field_name="network_bytes")
    last_value = value["last_request_started_at"]
    last_started = (
        None
        if last_value is None
        else _strict_metrics_timestamp(last_value, field_name="last_request_started_at")
    )
    started_at = _strict_metrics_timestamp(
        value["duration_started_at"], field_name="duration_started_at"
    )
    deadline_at = _strict_metrics_timestamp(
        value["duration_deadline_at"], field_name="duration_deadline_at"
    )
    observed_at = _strict_metrics_timestamp(
        value["duration_observed_at"], field_name="duration_observed_at"
    )
    if deadline_at <= started_at:
        raise ValueError("duration deadline must follow its start")
    if observed_at < started_at:
        raise ValueError("duration observation cannot precede its start")
    if last_started is not None and last_started > observed_at:
        raise ValueError("last request start is later than the duration observation")
    return _MetricsState(
        cast(str, value["generation"]),
        cast(int, value["sequence"]),
        requests,
        response_bytes,
        last_started,
        started_at,
        deadline_at,
        observed_at,
        floor_value,
        schema_version,
        deadline_lineage_head,
        _strict_metrics_timestamp(
            value["deadline_effective_at"], field_name="deadline_effective_at"
        ),
    )


def _strict_sha256(value: object, *, field_name: str) -> str:
    if (
        type(value) is not str
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise ValueError(f"{field_name} must be a lowercase SHA-256 value")
    return value


def _authority_receipt_payload(receipt: _AuthorityReceipt) -> dict[str, object]:
    return {
        "generation": receipt.generation,
        "control_sequence": receipt.control_sequence,
        "predecessor_sha256": receipt.predecessor_sha256,
        "request_id": receipt.request_id,
        "semantic_label": receipt.semantic_label,
        "sequence": receipt.sequence,
        "state_sha256": receipt.state_sha256,
        "target": receipt.target,
    }


def _authority_receipt_sha256(receipt: _AuthorityReceipt) -> str:
    return sha256(
        json.dumps(
            _authority_receipt_payload(receipt),
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
    ).hexdigest()


def _strict_authority_receipt(value: object, *, expected_generation: str) -> _AuthorityReceipt:
    expected = {
        "generation",
        "control_sequence",
        "predecessor_sha256",
        "receipt_sha256",
        "request_id",
        "semantic_label",
        "sequence",
        "state_sha256",
        "target",
    }
    if type(value) is not dict or set(value) != expected:
        raise ValueError("authority receipt fields are invalid")
    control_sequence = value.get("control_sequence")
    sequence = value.get("sequence")
    semantic_label = value.get("semantic_label")
    target = value.get("target")
    if type(control_sequence) is not int or control_sequence < 1:
        raise ValueError("authority receipt control sequence is invalid")
    if type(sequence) is not int or sequence < 0:
        raise ValueError("authority receipt semantic sequence is invalid")
    if (
        type(semantic_label) is not str
        or not semantic_label
        or len(semantic_label) > 128
        or re.fullmatch(r"[A-Za-z0-9_.:-]+", semantic_label) is None
    ):
        raise ValueError("authority receipt semantic label is invalid")
    if target is not None and (
        type(target) is not str
        or not target
        or len(target) > 4096
        or target.startswith("/")
        or "\\" in target
        or any(component in ("", ".", "..") for component in target.split("/"))
    ):
        raise ValueError("authority receipt target is invalid")
    receipt = _AuthorityReceipt(
        expected_generation,
        control_sequence,
        _strict_sha256(value.get("predecessor_sha256"), field_name="predecessor_sha256"),
        _strict_sha256(value.get("receipt_sha256"), field_name="receipt_sha256"),
        _strict_sha256(value.get("request_id"), field_name="request_id"),
        semantic_label,
        sequence,
        target,
        _strict_sha256(value.get("state_sha256"), field_name="state_sha256"),
    )
    if value.get("generation") != expected_generation:
        raise ValueError("authority receipt generation is invalid")
    if receipt.receipt_sha256 != _authority_receipt_sha256(receipt):
        raise ValueError("authority receipt hash is inconsistent")
    return receipt


def _authority_receipt_dict(receipt: _AuthorityReceipt) -> dict[str, object]:
    return {**_authority_receipt_payload(receipt), "receipt_sha256": receipt.receipt_sha256}


def _strict_authority_control(value: object, *, expected_generation: str) -> _AuthorityControl:
    expected = {
        "generation",
        "head_sha256",
        "pending",
        "phase",
        "receipt_count",
        "schema_version",
    }
    if type(value) is not dict or set(value) != expected:
        raise ValueError("authority control fields are invalid")
    if (
        value.get("schema_version") != _AUTHORITY_GUARD_SCHEMA_VERSION
        or value.get("generation") != expected_generation
        or value.get("phase") not in ("DIRTY", "RECEIPT")
        or type(value.get("receipt_count")) is not int
        or cast(int, value["receipt_count"]) < 0
    ):
        raise ValueError("authority control envelope is invalid")
    receipt_count = cast(int, value["receipt_count"])
    head_sha256 = _strict_sha256(value.get("head_sha256"), field_name="head_sha256")
    if (
        receipt_count == 0
        and head_sha256 != sha256(f"{expected_generation}:authority-genesis".encode()).hexdigest()
    ):
        raise ValueError("empty authority control head is inconsistent")
    pending_value = value.get("pending")
    pending = (
        None
        if pending_value is None
        else _strict_authority_receipt(pending_value, expected_generation=expected_generation)
    )
    phase = cast(str, value["phase"])
    if phase == "RECEIPT" and pending is not None:
        raise ValueError("clean authority control cannot have pending state")
    if phase == "DIRTY":
        if (
            pending is None
            or pending.control_sequence != receipt_count + 1
            or pending.predecessor_sha256 != head_sha256
        ):
            raise ValueError("dirty authority control pending state is inconsistent")
    return _AuthorityControl(phase, receipt_count, pending, head_sha256)


class _Response(Protocol):
    status: int
    headers: Mapping[str, str]

    def read(self, amount: int = -1) -> bytes: ...

    def read1(self, amount: int = -1) -> bytes: ...

    def geturl(self) -> str: ...

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: object | None,
    ) -> bool | None: ...


class _Open(Protocol):
    def open(self, request: Request, timeout: float | None = None) -> _Response: ...


class _RejectRedirects(HTTPRedirectHandler):
    """Reject redirects; pagination is followed only from validated response fields."""

    def redirect_request(
        self,
        req: Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> None:
        return None


class MassiveHttpsClient:
    """Allowlisted GET-only adapter with throttling, retries, and immutable raw storage."""

    def __init__(
        self,
        *,
        api_key: str,
        private_root: Path,
        repository_root: Path,
        minimum_interval_seconds: float = 12.5,
        timeout_seconds: float = 60.0,
        maximum_attempts: int = 4,
        maximum_retry_after_seconds: int = 60,
        opener: _Open | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        if (
            not isinstance(api_key, str)
            or not api_key
            or not api_key.isascii()
            or any(ord(character) < 33 or ord(character) > 126 for character in api_key)
        ):
            raise MassiveAuthorizationError("MASSIVE_API_KEY is missing or unsafe")
        if isinstance(minimum_interval_seconds, bool) or not isinstance(
            minimum_interval_seconds, (int, float)
        ):
            raise TypeError("minimum_interval_seconds must be numeric")
        try:
            normalized_minimum_interval = float(minimum_interval_seconds)
        except OverflowError as error:
            raise ValueError("minimum_interval_seconds must be finite") from error
        if not math.isfinite(normalized_minimum_interval):
            raise ValueError("minimum_interval_seconds must be finite")
        if normalized_minimum_interval < 12.5:
            raise ValueError("Massive requests must be separated by at least 12.5 seconds")
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)):
            raise TypeError("timeout_seconds must be numeric")
        try:
            normalized_timeout = float(timeout_seconds)
        except OverflowError as error:
            raise ValueError("timeout_seconds must be finite") from error
        if not math.isfinite(normalized_timeout):
            raise ValueError("timeout_seconds must be finite")
        if normalized_timeout <= 0 or normalized_timeout > 120:
            raise ValueError("timeout_seconds must be between 0 and 120")
        if isinstance(maximum_attempts, bool) or not isinstance(maximum_attempts, int):
            raise TypeError("maximum_attempts must be an integer")
        if maximum_attempts < 1 or maximum_attempts > 5:
            raise ValueError("maximum_attempts must be between 1 and 5")
        if isinstance(maximum_retry_after_seconds, bool) or not isinstance(
            maximum_retry_after_seconds, int
        ):
            raise TypeError("maximum_retry_after_seconds must be an integer")
        if maximum_retry_after_seconds < 1 or maximum_retry_after_seconds > 120:
            raise ValueError("maximum_retry_after_seconds must be between 1 and 120")
        self._storage_root = self._verify_private_root(private_root, repository_root)
        self._generation_id = uuid4().hex
        self._private_root = self._storage_root / "generations" / self._generation_id
        self._api_key = api_key
        self._minimum_interval_seconds = normalized_minimum_interval
        self._timeout_seconds = normalized_timeout
        self._maximum_attempts = maximum_attempts
        self._maximum_retry_after_seconds = maximum_retry_after_seconds
        if opener is None:
            self._opener: _Open = cast(_Open, self._default_opener())
        else:
            self._opener = opener
        self._monotonic = monotonic
        clock_owner = getattr(monotonic, "__self__", None)
        self._pacing_clock_key = 0 if clock_owner is None else id(clock_owner)
        self._sleep = sleep
        self._now = now if now is not None else lambda: datetime.now(UTC)
        self._process_id = os.getpid()
        self._parent_bundle_lock_state = _parent_bundle_lock(self._storage_root.parent)
        self._bundle_lock_state = _root_bundle_lock(self._storage_root)
        self._global_metrics_request_id = sha256(
            f"{self._generation_id}:acquisition-metrics".encode("ascii")
        ).hexdigest()
        self._startup_validation_request_id = sha256(
            f"{self._generation_id}:startup-validation".encode("ascii")
        ).hexdigest()
        self._last_request_started: float | None = None
        self._last_request_started_at: datetime | None = None
        self._network_requests = 0
        self._network_bytes = 0
        self._duration_started_at: datetime | None = None
        self._duration_deadline_at: datetime | None = None
        self._duration_observed_at: datetime | None = None
        self._duration_elapsed_floor_microseconds = 0
        self._duration_expired = False
        self._remaining_duration_seconds = 0.0
        self._monotonic_deadline: float | None = None
        self._monotonic_observed = self._monotonic_sample()
        self._process_cooldown_deadline: float | None = None
        self._metrics_lock_state = local()
        self._authority_lock_state = local()
        self._pending_failure_state = local()
        self._active_authority_transaction: str | None = None
        self._verified_authority_receipts: list[_AuthorityReceipt] = []
        self._verified_authority_latest: dict[str, _AuthorityReceipt] = {}
        self._verified_authority_targets: dict[str, _AuthorityTargetFingerprint] = {}
        self._verified_authority_control: _AuthorityControl | None = None
        self._verified_authority_control_binding: _AuthorityTargetFingerprint | None = None
        self._verified_authority_snapshot: _AuthorityFilesystemSnapshot | None = None
        self._issued_checkpoint_transition: _PreparedCheckpointTransition | None = None
        self._issued_checkpoint_transition_binding: _PreparedCheckpointTransition | None = None
        self._pending_authority_validation: _AuthorityValidationResult | None = None
        self._deadline_lineage: _DeadlineLineage | None = None
        self._needs_initial_authority_persistence = False
        self._completed_probe: _CompletedProbe | None = None
        self._failed_probe_progress: _FailedProbeProgress | None = None
        with self.exclusive_bundle():
            self._create_generation_root()
            self._ensure_directory(self._private_root / "state")
            self._require_generation_open()
            try:
                control, pending = self._begin_authority_transaction(
                    request_id=self._startup_validation_request_id,
                    semantic_label="startup_validation",
                    sequence=0,
                    target=None,
                    state_sha256=self._startup_validation_request_id,
                )
                self._load_deadline_lineage()
                self._load_metrics()
                self._validate_new_generation_storage()
                if not self._needs_initial_authority_persistence:
                    self._invalidate_authority_generation(
                        "new generation unexpectedly contains prior control authority"
                    )
                self._commit_initial_authority_transaction(control, pending)
            except BaseException as error:
                self._duration_expired = True
                self._persist_generation_tombstone(
                    "private acquisition startup control transaction failed"
                )
                raise error

    @classmethod
    def from_environment(
        cls,
        *,
        private_root: Path,
        repository_root: Path,
        **kwargs: object,
    ) -> MassiveHttpsClient:
        """Read the one credential without logging, serializing, hashing, or URL encoding it."""
        value = os.environ.get("MASSIVE_API_KEY")
        if value is None or not value:
            raise MassiveAuthorizationError("MASSIVE_API_KEY is missing or empty")
        return cls(
            api_key=value,
            private_root=private_root,
            repository_root=repository_root,
            **kwargs,  # type: ignore[arg-type]
        )

    def __repr__(self) -> str:
        return (
            "MassiveHttpsClient(host='api.massive.com', method='GET', "
            f"private_root={self._storage_root!r}, generation={self._generation_id!r}, "
            "credential='<redacted>')"
        )

    @property
    def generation_id(self) -> str:
        """Return the opaque identity of this process-local private generation."""
        return self._generation_id

    @staticmethod
    def _default_tls_context() -> ssl.SSLContext:
        """Build one verified context, repairing empty framework-Python trust only."""
        context = ssl.create_default_context()
        if context.get_ca_certs():
            return context
        for ca_bundle in _FALLBACK_CA_BUNDLES:
            try:
                context.load_verify_locations(cafile=str(ca_bundle))
            except (OSError, ssl.SSLError):
                continue
            if context.get_ca_certs():
                return context
        raise _MassiveTransportError("system TLS trust anchors are unavailable") from None

    @staticmethod
    def _default_opener() -> OpenerDirector:
        context = MassiveHttpsClient._default_tls_context()
        return build_opener(_RejectRedirects(), HTTPSHandler(context=context))

    @staticmethod
    def _verify_private_root(private_root: Path, repository_root: Path) -> Path:
        if not isinstance(private_root, Path) or not private_root.is_absolute():
            raise TypeError("private_root must be an absolute Path")
        if not isinstance(repository_root, Path) or not repository_root.is_absolute():
            raise TypeError("repository_root must be an absolute Path")
        if not private_root.is_dir():
            raise ValueError("private_root must already exist as a directory")
        absolute = Path(os.path.abspath(private_root))
        resolved = private_root.resolve(strict=True)
        if absolute != resolved:
            raise ValueError("private_root must not contain symlink components")
        repository = repository_root.resolve(strict=True)
        if resolved == repository or repository in resolved.parents:
            raise ValueError("private_root must be outside the Git repository")
        if not os.access(resolved, os.W_OK | os.X_OK):
            raise PermissionError("private_root is not writable")
        return resolved

    def _create_generation_root(self) -> None:
        """Create this invocation's unique inert-by-default generation under the root lock."""
        if not self._authority_lock_held():
            raise MassiveAcquisitionError(
                "private generation creation requires the exclusive root lock"
            )
        root_descriptor = getattr(self._bundle_lock_state.local, "descriptor", None)
        if type(root_descriptor) is not int:
            raise MassiveAcquisitionError("private generation root lock descriptor is missing")
        try:
            os.mkdir("generations", mode=0o700, dir_fd=root_descriptor)
        except FileExistsError:
            pass
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        generations_descriptor = os.open("generations", flags, dir_fd=root_descriptor)
        try:
            os.fchmod(generations_descriptor, 0o700)
            try:
                os.mkdir(self._generation_id, mode=0o700, dir_fd=generations_descriptor)
            except FileExistsError as error:
                raise MassiveAcquisitionError(
                    "private generation identity already exists"
                ) from error
            generation_descriptor = os.open(
                self._generation_id, flags, dir_fd=generations_descriptor
            )
            try:
                os.fchmod(generation_descriptor, 0o700)
                os.fsync(generation_descriptor)
            finally:
                os.close(generation_descriptor)
            os.fsync(generations_descriptor)
            os.fsync(root_descriptor)
        finally:
            os.close(generations_descriptor)

    @property
    def network_requests(self) -> int:
        return self._network_requests

    @property
    def network_bytes(self) -> int:
        return self._network_bytes

    @property
    def elapsed_seconds(self) -> float:
        if self._duration_started_at is None:
            return 0.0
        wall_elapsed = max(
            0.0,
            (self._wall_clock_sample() - self._duration_started_at).total_seconds(),
        )
        elapsed = self._conservative_duration_elapsed(wall_elapsed)
        if self._duration_expired and self._duration_deadline_at is not None:
            return max(
                elapsed,
                (self._duration_deadline_at - self._duration_started_at).total_seconds(),
            )
        return elapsed

    def _conservative_duration_elapsed(self, wall_elapsed: float) -> float:
        if not math.isfinite(wall_elapsed) or wall_elapsed < 0.0:
            raise MassiveResponseDriftError(
                "private acquisition duration elapsed sample is invalid"
            )
        try:
            monotonic_floor = self._duration_elapsed_floor_microseconds / 1_000_000
        except OverflowError as error:
            raise MassiveResponseDriftError(
                "private acquisition monotonic duration floor is invalid"
            ) from error
        elapsed = max(wall_elapsed, monotonic_floor)
        if not math.isfinite(elapsed) or elapsed < 0.0:
            raise MassiveResponseDriftError(
                "private acquisition duration elapsed sample is invalid"
            )
        return elapsed

    @property
    def minimum_request_interval_seconds(self) -> float:
        return self._minimum_interval_seconds

    @staticmethod
    def _reversible_url_text_variants(value: str) -> tuple[str, ...]:
        pending = [value]
        variants: list[str] = []
        seen: set[str] = set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            if len(seen) >= 256:
                raise MassiveAuthorizationError(
                    "historical data request has excessive reversible encoding"
                )
            seen.add(current)
            variants.append(current)
            unquoted = unquote(current)
            if unquoted != current:
                pending.append(unquoted)
            compacted = "".join(current.split())
            candidates = {current, compacted}
            candidates.update(re.findall(r"[A-Za-z0-9+/_-]{2,}={0,2}", current))
            candidates.update(re.findall(r"[A-Za-z0-9+/_-]{2,}={0,2}", compacted))
            for candidate in candidates:
                if (
                    _BASE64_TOKEN.fullmatch(candidate) is None
                    or len(candidate.rstrip("=")) % 4 == 1
                ):
                    continue
                padded = candidate + "=" * (-len(candidate) % 4)
                encoded = padded.encode("ascii")
                for use_urlsafe_decoder in (False, True):
                    try:
                        decoded_bytes = (
                            urlsafe_b64decode(encoded)
                            if use_urlsafe_decoder
                            else b64decode(encoded, validate=True)
                        )
                        decoded = decoded_bytes.decode("utf-8", errors="ignore")
                    except (Base64Error, ValueError):
                        continue
                    if decoded not in seen:
                        pending.append(decoded)
        return tuple(variants)

    @staticmethod
    def _contains_reversible_credential(value: str) -> bool:
        for variant in MassiveHttpsClient._reversible_url_text_variants(value):
            if _PLAIN_CREDENTIAL.fullmatch(variant) is not None:
                return True
            if _SENSITIVE_ASSIGNMENT.search(variant) is not None:
                return True
            if _AUTHORIZATION_TERM.search(variant) is not None:
                return True
            if "://" not in variant and not variant.startswith("//"):
                continue
            try:
                parsed = urlsplit(variant)
                if parsed.username is not None or parsed.password is not None:
                    return True
            except ValueError:
                return True
        return False

    @staticmethod
    def _allowed_query_names(path: str) -> frozenset[str] | None:
        if _GROUPED_PATH.fullmatch(path) is not None:
            return frozenset({"adjusted", "include_otc"})
        if path == "/v3/reference/tickers":
            return frozenset(
                {
                    "active",
                    "cursor",
                    "date",
                    "exchange",
                    "limit",
                    "market",
                    "order",
                    "sort",
                    "type",
                }
            )
        if _TICKER_DETAIL_PATH.fullmatch(path) is not None:
            return frozenset({"date"})
        if _MINUTE_PATH.fullmatch(path) is not None:
            return frozenset({"adjusted", "cursor", "limit", "sort"})
        if path == "/v3/reference/splits":
            return frozenset(
                {"cursor", "execution_date.gte", "execution_date.lte", "limit", "order", "sort"}
            )
        if path == "/v3/reference/dividends":
            return frozenset(
                {
                    "cursor",
                    "ex_dividend_date.gte",
                    "ex_dividend_date.lte",
                    "limit",
                    "order",
                    "sort",
                }
            )
        if _TICKER_EVENTS_PATH.fullmatch(path) is not None:
            return frozenset({"cursor", "types"})
        return None

    @staticmethod
    def _validate_request_target(request: HistoricalDataRequest) -> None:
        if type(request) is not HistoricalDataRequest:
            raise TypeError("request must be an exact HistoricalDataRequest")
        allowed_names = MassiveHttpsClient._allowed_query_names(request.path)
        if allowed_names is None:
            raise MassiveAcquisitionError("historical data request path is not allowlisted")
        for name, value in request.query:
            if _SAFE_QUERY_NAME.fullmatch(name) is None or name not in allowed_names:
                raise MassiveAcquisitionError(
                    "historical data request query parameter is not allowlisted"
                )
            if MassiveHttpsClient._contains_reversible_credential(name) or (
                MassiveHttpsClient._contains_reversible_credential(value)
            ):
                raise MassiveAuthorizationError(
                    "historical data request contains prohibited authorization material"
                )
        values = dict(request.query)
        if "limit" in values and (
            not values["limit"].isdigit() or not 1 <= int(values["limit"]) <= 50000
        ):
            raise MassiveAcquisitionError("historical data request limit is invalid")
        for date_name in (
            "date",
            "execution_date.gte",
            "execution_date.lte",
            "ex_dividend_date.gte",
            "ex_dividend_date.lte",
        ):
            if date_name in values:
                try:
                    if date.fromisoformat(values[date_name]).isoformat() != values[date_name]:
                        raise ValueError
                except ValueError as error:
                    raise MassiveAcquisitionError(
                        "historical data request date is invalid"
                    ) from error
        enum_values = {
            "active": frozenset({"false", "true"}),
            "adjusted": frozenset({"false"}),
            "exchange": frozenset({"XNYS"}),
            "include_otc": frozenset({"false"}),
            "market": frozenset({"stocks"}),
            "order": frozenset({"asc", "desc"}),
            "sort": frozenset({"asc", "execution_date", "ex_dividend_date", "ticker"}),
            "type": frozenset({"CS"}),
            "types": frozenset({"ticker_change"}),
        }
        for name, allowed_values in enum_values.items():
            if name in values and values[name] not in allowed_values:
                raise MassiveAcquisitionError(
                    "historical data request query value is not allowlisted"
                )
        cursor = values.get("cursor")
        if cursor is not None and (
            not cursor.isascii()
            or not cursor
            or len(cursor) > 4096
            or any(ord(character) < 33 or ord(character) > 126 for character in cursor)
        ):
            raise MassiveAcquisitionError("historical data pagination cursor is invalid")

    @staticmethod
    def _massive_url(request: HistoricalDataRequest) -> str:
        MassiveHttpsClient._validate_request_target(request)
        encoded_path = quote(request.path, safe="/-._~")
        query = urlencode(request.query)
        suffix = f"?{query}" if query else ""
        return f"https://{_HOST}{encoded_path}{suffix}"

    def _request_from_url(self, value: str) -> HistoricalDataRequest:
        if not isinstance(value, str) or not value or value != value.strip():
            raise MassiveAcquisitionError("provider pagination URL is invalid")
        if self._contains_configured_credential(value):
            raise MassiveAuthorizationError(
                "provider pagination URL contains prohibited credential material"
            )
        if self._contains_reversible_credential(value):
            raise MassiveAuthorizationError(
                "provider pagination URL contains prohibited authorization material"
            )
        if "\\" in value or any(
            ord(character) < 32 or ord(character) == 127 for character in value
        ):
            raise MassiveAcquisitionError("provider pagination URL is invalid")
        if "#" in value:
            raise MassiveAcquisitionError("provider pagination URL has an unsafe authority")
        try:
            parsed = urlsplit(value)
            hostname = parsed.hostname
            username = parsed.username
            password = parsed.password
            port = parsed.port
        except ValueError:
            raise MassiveAcquisitionError("provider pagination URL is invalid") from None
        if parsed.scheme != "https" or hostname != _HOST:
            raise MassiveAcquisitionError("provider pagination left the allowlisted HTTPS host")
        if username is not None or password is not None or port not in (None, 443):
            raise MassiveAcquisitionError("provider pagination URL has an unsafe authority")
        try:
            query = tuple(parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True))
            if self._contains_configured_credential(parsed.path) or any(
                self._contains_configured_credential(name)
                or self._contains_configured_credential(query_value)
                for name, query_value in query
            ):
                raise MassiveAuthorizationError(
                    "provider pagination URL contains prohibited credential material"
                )
            request = HistoricalDataRequest(
                parsed.path,
                query,
            )
            MassiveHttpsClient._validate_request_target(request)
            return request
        except (TypeError, ValueError):
            raise MassiveAcquisitionError("provider pagination URL has an unsafe query") from None

    @staticmethod
    def _canonical_json_bytes(value: object) -> bytes:
        return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
            "ascii"
        )

    @staticmethod
    def _deadline_timestamp(value: datetime) -> str:
        return value.isoformat().replace("+00:00", "Z")

    def _deadline_genesis_dict(self, lineage: _DeadlineLineage) -> dict[str, object]:
        return {
            "generation": self._generation_id,
            "global_deadline_at": self._deadline_timestamp(lineage.global_deadline_at),
            "schema_version": _DEADLINE_LINEAGE_SCHEMA_VERSION,
            "started_at": self._deadline_timestamp(lineage.started_at),
        }

    def _deadline_ratchet_dict(self, ratchet: _DeadlineRatchet) -> dict[str, object]:
        return {
            "deadline_at": self._deadline_timestamp(ratchet.deadline_at),
            "entry_sha256": ratchet.entry_sha256,
            "generation": self._generation_id,
            "predecessor_sha256": ratchet.predecessor_sha256,
            "schema_version": _DEADLINE_LINEAGE_SCHEMA_VERSION,
            "sequence": ratchet.sequence,
        }

    def _deadline_head_dict(self, lineage: _DeadlineLineage) -> dict[str, object]:
        return {
            "effective_deadline_at": self._deadline_timestamp(lineage.effective_deadline_at),
            "generation": self._generation_id,
            "genesis_sha256": lineage.genesis_sha256,
            "global_deadline_at": self._deadline_timestamp(lineage.global_deadline_at),
            "head_sha256": lineage.head_sha256,
            "ratchet_count": len(lineage.ratchets),
            "schema_version": _DEADLINE_LINEAGE_SCHEMA_VERSION,
            "started_at": self._deadline_timestamp(lineage.started_at),
        }

    def _deadline_ratchet_payload(self, ratchet: _DeadlineRatchet) -> dict[str, object]:
        return {
            key: value
            for key, value in self._deadline_ratchet_dict(ratchet).items()
            if key != "entry_sha256"
        }

    def _decode_deadline_lineage(self, private_root: Path) -> _DeadlineLineage | None:
        del private_root
        entries = self._bound_private_directory_entries(_DEADLINE_LINEAGE_ROOT)
        if entries is None:
            return None

        def load_exact(relative_path: str) -> tuple[object, bytes]:
            try:
                content = self._read_private_bytes(relative_path)
                value = json.loads(
                    content,
                    object_pairs_hook=_reject_duplicate_private_keys,
                    parse_constant=_reject_nonfinite_private_number,
                )
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
                raise MassiveResponseDriftError("deadline lineage is malformed") from error
            if content != self._canonical_json_bytes(value):
                raise MassiveResponseDriftError("deadline lineage is not canonical")
            return value, content

        genesis_name = Path(_DEADLINE_GENESIS_PATH).name
        head_name = Path(_DEADLINE_HEAD_PATH).name
        if genesis_name not in entries or head_name not in entries:
            raise MassiveResponseDriftError("deadline lineage is incomplete")
        genesis_value, genesis_content = load_exact(_DEADLINE_GENESIS_PATH)
        genesis_fields = {"generation", "global_deadline_at", "schema_version", "started_at"}
        if (
            type(genesis_value) is not dict
            or set(genesis_value) != genesis_fields
            or genesis_value.get("generation") != self._generation_id
            or genesis_value.get("schema_version") != _DEADLINE_LINEAGE_SCHEMA_VERSION
        ):
            raise MassiveResponseDriftError("deadline lineage genesis is invalid")
        try:
            started_at = _strict_metrics_timestamp(
                genesis_value["started_at"], field_name="started_at"
            )
            global_deadline_at = _strict_metrics_timestamp(
                genesis_value["global_deadline_at"], field_name="global_deadline_at"
            )
        except (KeyError, TypeError, ValueError) as error:
            raise MassiveResponseDriftError("deadline lineage genesis is invalid") from error
        if global_deadline_at != started_at + timedelta(seconds=MAXIMUM_DURATION_SECONDS):
            raise MassiveResponseDriftError("deadline lineage global ceiling is inconsistent")
        genesis_sha256 = sha256(genesis_content).hexdigest()

        ratchet_names = sorted(
            name for name in entries if name.startswith("ratchet-") and name.endswith(".json")
        )
        allowed_paths = {genesis_name, head_name, *ratchet_names}
        if set(entries) != allowed_paths:
            raise MassiveResponseDriftError("deadline lineage contains an unexpected entry")
        ratchets: list[_DeadlineRatchet] = []
        predecessor = genesis_sha256
        prior_deadline = global_deadline_at
        for sequence, name in enumerate(ratchet_names, start=1):
            value, content = load_exact(f"{_DEADLINE_LINEAGE_ROOT}/{name}")
            expected_fields = {
                "deadline_at",
                "entry_sha256",
                "generation",
                "predecessor_sha256",
                "schema_version",
                "sequence",
            }
            if (
                type(value) is not dict
                or set(value) != expected_fields
                or value.get("generation") != self._generation_id
                or value.get("schema_version") != _DEADLINE_LINEAGE_SCHEMA_VERSION
                or value.get("sequence") != sequence
                or value.get("predecessor_sha256") != predecessor
            ):
                raise MassiveResponseDriftError("deadline ratchet chain is inconsistent")
            try:
                deadline_at = _strict_metrics_timestamp(
                    value["deadline_at"], field_name="deadline_at"
                )
                entry_sha256 = _strict_sha256(value["entry_sha256"], field_name="entry_sha256")
            except (KeyError, TypeError, ValueError) as error:
                raise MassiveResponseDriftError("deadline ratchet is invalid") from error
            candidate = _DeadlineRatchet(sequence, deadline_at, predecessor, entry_sha256)
            expected_digest = sha256(
                self._canonical_json_bytes(self._deadline_ratchet_payload(candidate))
            ).hexdigest()
            expected_name = f"ratchet-{sequence:06d}-{entry_sha256}.json"
            if (
                entry_sha256 != expected_digest
                or name != expected_name
                or not started_at < deadline_at < prior_deadline
                or content != self._canonical_json_bytes(self._deadline_ratchet_dict(candidate))
            ):
                raise MassiveResponseDriftError("deadline ratchet attempts an extension or rewrite")
            ratchets.append(candidate)
            predecessor = entry_sha256
            prior_deadline = deadline_at

        head_value, _ = load_exact(_DEADLINE_HEAD_PATH)
        lineage = _DeadlineLineage(
            started_at,
            global_deadline_at,
            prior_deadline,
            genesis_sha256,
            predecessor,
            tuple(ratchets),
        )
        if head_value != self._deadline_head_dict(lineage):
            raise MassiveResponseDriftError("deadline lineage head is inconsistent")
        if self._bound_private_directory_entries(_DEADLINE_LINEAGE_ROOT) != entries:
            raise MassiveResponseDriftError(
                "deadline lineage changed during descriptor-bound reconstruction"
            )
        return lineage

    def _load_deadline_lineage(self) -> None:
        try:
            lineage = self._decode_deadline_lineage(self._private_root)
        except MassiveResponseDriftError as error:
            self._invalidate_authority_generation(
                "private acquisition deadline lineage is malformed or inconsistent", error
            )
        if lineage is not None:
            self._invalidate_authority_generation(
                "new generation cannot adopt a preexisting deadline lineage"
            )
        if self._read_optional_private_file("state/acquisition-metrics.json") is not None:
            self._invalidate_authority_generation(
                "new generation cannot adopt preexisting acquisition metrics"
            )
        self._establish_duration_authority()
        self._needs_initial_authority_persistence = True

    def _persist_deadline_lineage(self, *, initial: bool) -> None:
        lineage = cast(_DeadlineLineage, self._deadline_lineage)
        if initial:
            genesis_content = self._canonical_json_bytes(self._deadline_genesis_dict(lineage))
            self._publish_guarded_authority(
                self._private_path(_DEADLINE_GENESIS_PATH),
                genesis_content,
                immutable=True,
                request_id=lineage.genesis_sha256,
                semantic_label="deadline_genesis",
                sequence=0,
            )
        for ratchet in lineage.ratchets:
            path = (
                f"{_DEADLINE_LINEAGE_ROOT}/ratchet-{ratchet.sequence:06d}-"
                f"{ratchet.entry_sha256}.json"
            )
            target = self._private_path(path)
            if self._read_optional_private_file(path) is None:
                self._publish_guarded_authority(
                    target,
                    self._canonical_json_bytes(self._deadline_ratchet_dict(ratchet)),
                    immutable=True,
                    request_id=ratchet.entry_sha256,
                    semantic_label="deadline_ratchet",
                    sequence=ratchet.sequence,
                )
        head_content = self._canonical_json_bytes(self._deadline_head_dict(lineage))
        self._publish_guarded_authority(
            self._private_path(_DEADLINE_HEAD_PATH),
            head_content,
            immutable=False,
            request_id=lineage.head_sha256,
            semantic_label="deadline_head",
            sequence=len(lineage.ratchets),
        )

    def _append_deadline_ratchet(self, deadline_at: datetime) -> None:
        lineage = cast(_DeadlineLineage, self._deadline_lineage)
        if deadline_at >= lineage.effective_deadline_at:
            return
        if deadline_at <= lineage.started_at:
            self._invalidate_authority_generation(
                "private acquisition deadline ratchet is already expired"
            )
        sequence = len(lineage.ratchets) + 1
        candidate = _DeadlineRatchet(sequence, deadline_at, lineage.head_sha256, "0" * 64)
        entry_sha256 = sha256(
            self._canonical_json_bytes(self._deadline_ratchet_payload(candidate))
        ).hexdigest()
        ratchet = _DeadlineRatchet(sequence, deadline_at, lineage.head_sha256, entry_sha256)
        self._deadline_lineage = _DeadlineLineage(
            lineage.started_at,
            lineage.global_deadline_at,
            deadline_at,
            lineage.genesis_sha256,
            entry_sha256,
            (*lineage.ratchets, ratchet),
        )
        self._duration_deadline_at = deadline_at
        self._persist_deadline_lineage(initial=False)

    def _refresh_deadline_lineage(self) -> None:
        try:
            persisted = self._decode_deadline_lineage(self._private_root)
        except MassiveResponseDriftError as error:
            self._invalidate_authority_generation(
                "private acquisition deadline lineage is malformed or inconsistent", error
            )
        if persisted is None:
            self._invalidate_authority_generation("private acquisition deadline lineage is missing")
        current = cast(_DeadlineLineage, self._deadline_lineage)
        if (
            persisted.genesis_sha256 != current.genesis_sha256
            or len(persisted.ratchets) < len(current.ratchets)
            or persisted.ratchets[: len(current.ratchets)] != current.ratchets
            or persisted.effective_deadline_at > current.effective_deadline_at
        ):
            self._invalidate_authority_generation(
                "private acquisition deadline lineage rolled back, branched, or extended"
            )
        self._deadline_lineage = persisted
        self._duration_started_at = persisted.started_at
        self._duration_deadline_at = persisted.effective_deadline_at

    def _load_metrics(self) -> None:
        if self._read_optional_private_file("state/acquisition-metrics.json") is not None:
            self._invalidate_authority_generation(
                "new generation cannot adopt preexisting acquisition metrics"
            )
        try:
            value = self.read_private_json("state/acquisition-metrics.json")
        except MassiveResponseDriftError as error:
            self._invalidate_authority_generation(
                "private acquisition metrics are invalid: malformed or inconsistent", error
            )
        if value is None:
            if self._deadline_lineage is None:
                self._establish_duration_authority()
            self._needs_initial_authority_persistence = True
            return
        try:
            state = _strict_metrics_state(value, expected_generation=self._generation_id)
        except (KeyError, TypeError, ValueError) as error:
            self._invalidate_authority_generation(
                "private acquisition metrics are invalid: malformed or inconsistent", error
            )
        if state.generation != self._generation_id or state.sequence != (
            state.network_requests + state.network_bytes
        ):
            self._invalidate_authority_generation(
                "private acquisition metrics generation or sequence is inconsistent"
            )
        lineage = cast(_DeadlineLineage, self._deadline_lineage)
        if (
            state.deadline_lineage_head != lineage.head_sha256
            or state.deadline_effective_at != lineage.effective_deadline_at
            or state.duration_started_at != lineage.started_at
            or state.duration_deadline_at != lineage.effective_deadline_at
        ):
            self._invalidate_authority_generation(
                "private acquisition metrics do not bind the exact deadline lineage"
            )
        wall_floor_microseconds = math.ceil(
            (state.duration_observed_at - lineage.started_at).total_seconds() * 1_000_000
        )
        deadline_microseconds = math.ceil(
            (lineage.effective_deadline_at - lineage.started_at).total_seconds() * 1_000_000
        )
        if state.duration_elapsed_floor_microseconds < wall_floor_microseconds:
            self._invalidate_authority_generation(
                "private acquisition monotonic progress is inconsistent with wall progress"
            )
        if state.duration_elapsed_floor_microseconds >= deadline_microseconds:
            self._expire_duration_authority(
                MassiveAcquisitionError("private acquisition duration authority expired on restart")
            )
        self._network_requests = state.network_requests
        self._network_bytes = state.network_bytes
        self._last_request_started_at = state.last_request_started_at
        self._duration_started_at = state.duration_started_at
        self._duration_deadline_at = state.duration_deadline_at
        self._duration_observed_at = state.duration_observed_at
        self._duration_elapsed_floor_microseconds = state.duration_elapsed_floor_microseconds
        self._duration_expired = False
        current = self._wall_clock_sample()
        if current < self._duration_observed_at:
            self._expire_duration_authority(
                MassiveResponseDriftError(
                    "private acquisition duration authority observed a backward wall clock"
                )
            )
        monotonic_now = self._monotonic_sample()
        self._duration_observed_at = current
        self._duration_elapsed_floor_microseconds = max(
            self._duration_elapsed_floor_microseconds,
            math.ceil((current - self._duration_started_at).total_seconds() * 1_000_000),
        )
        self._monotonic_observed = monotonic_now
        # Every new client/process owes a full monotonic cooldown. Persisted wall pacing
        # remains useful only for backward-clock rejection and never grants first-request credit.
        self._last_request_started = None
        wall_remaining = max(0.0, (self._duration_deadline_at - current).total_seconds())
        progress_remaining = max(
            0.0,
            (self._duration_deadline_at - self._duration_started_at).total_seconds()
            - self._duration_elapsed_floor_microseconds / 1_000_000,
        )
        self._remaining_duration_seconds = min(wall_remaining, progress_remaining)
        self._monotonic_deadline = monotonic_now + self._remaining_duration_seconds
        if self._remaining_duration_seconds == 0.0:
            self._expire_duration_authority(
                MassiveAcquisitionError("private acquisition duration authority expired on restart")
            )

    def _establish_duration_authority(self) -> None:
        observed_at = self._wall_clock_sample()
        monotonic_now = self._monotonic_sample()
        self._duration_started_at = observed_at
        self._duration_deadline_at = observed_at + timedelta(seconds=MAXIMUM_DURATION_SECONDS)
        self._duration_observed_at = observed_at
        self._duration_elapsed_floor_microseconds = 0
        self._duration_expired = False
        self._monotonic_observed = monotonic_now
        self._monotonic_deadline = monotonic_now + MAXIMUM_DURATION_SECONDS
        global_deadline = self._duration_deadline_at
        genesis_value = {
            "generation": self._generation_id,
            "global_deadline_at": self._deadline_timestamp(global_deadline),
            "schema_version": _DEADLINE_LINEAGE_SCHEMA_VERSION,
            "started_at": self._deadline_timestamp(observed_at),
        }
        genesis_sha256 = sha256(self._canonical_json_bytes(genesis_value)).hexdigest()
        self._deadline_lineage = _DeadlineLineage(
            observed_at,
            global_deadline,
            global_deadline,
            genesis_sha256,
            genesis_sha256,
            (),
        )

    def _monotonic_sample(self) -> float:
        value = self._monotonic()
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise MassiveResponseDriftError("private acquisition monotonic clock is invalid")
        try:
            normalized = float(value)
        except OverflowError as error:
            raise MassiveResponseDriftError(
                "private acquisition monotonic clock is invalid"
            ) from error
        if not math.isfinite(normalized):
            raise MassiveResponseDriftError("private acquisition monotonic clock is invalid")
        return normalized

    def _wall_clock_sample(self) -> datetime:
        value = self._now()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise MassiveResponseDriftError("private acquisition wall clock is invalid")
        try:
            return value.astimezone(UTC)
        except (OverflowError, ValueError) as error:
            raise MassiveResponseDriftError("private acquisition wall clock is invalid") from error

    def _metrics_content(self) -> bytes:
        started_at = cast(datetime, self._duration_started_at)
        deadline_at = cast(datetime, self._duration_deadline_at)
        observed_at = cast(datetime, self._duration_observed_at)
        lineage = cast(_DeadlineLineage, self._deadline_lineage)
        return json.dumps(
            {
                "deadline_effective_at": lineage.effective_deadline_at.isoformat().replace(
                    "+00:00", "Z"
                ),
                "deadline_lineage_head": lineage.head_sha256,
                "duration_deadline_at": deadline_at.isoformat().replace("+00:00", "Z"),
                "duration_elapsed_floor_microseconds": (self._duration_elapsed_floor_microseconds),
                "duration_observed_at": observed_at.isoformat().replace("+00:00", "Z"),
                "duration_started_at": started_at.isoformat().replace("+00:00", "Z"),
                "generation": self._generation_id,
                "last_request_started_at": (
                    None
                    if self._last_request_started_at is None
                    else self._last_request_started_at.isoformat().replace("+00:00", "Z")
                ),
                "network_bytes": self._network_bytes,
                "network_requests": self._network_requests,
                "schema_version": _METRICS_SCHEMA_VERSION,
                "sequence": self._network_requests + self._network_bytes,
            },
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")

    def _authority_control_content(self, control: _AuthorityControl) -> bytes:
        return json.dumps(
            {
                "generation": self._generation_id,
                "head_sha256": control.head_sha256,
                "pending": (
                    None if control.pending is None else _authority_receipt_dict(control.pending)
                ),
                "phase": control.phase,
                "receipt_count": control.receipt_count,
                "schema_version": _AUTHORITY_GUARD_SCHEMA_VERSION,
            },
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")

    def _new_authority_receipt(
        self,
        control: _AuthorityControl,
        *,
        request_id: str,
        semantic_label: str,
        sequence: int,
        target: str | None,
        state_sha256: str,
    ) -> _AuthorityReceipt:
        candidate = _AuthorityReceipt(
            self._generation_id,
            control.receipt_count + 1,
            control.head_sha256,
            "0" * 64,
            _strict_sha256(request_id, field_name="request_id"),
            semantic_label,
            sequence,
            target,
            _strict_sha256(state_sha256, field_name="state_sha256"),
        )
        return _AuthorityReceipt(
            candidate.generation,
            candidate.control_sequence,
            candidate.predecessor_sha256,
            _authority_receipt_sha256(candidate),
            candidate.request_id,
            candidate.semantic_label,
            candidate.sequence,
            candidate.target,
            candidate.state_sha256,
        )

    def _begin_authority_transaction(
        self,
        *,
        request_id: str,
        semantic_label: str,
        sequence: int,
        target: str | None,
        state_sha256: str,
    ) -> tuple[_AuthorityControl, _AuthorityReceipt]:
        control = self._load_authority_control_transition_base_locked()
        pending = self._new_authority_receipt(
            control,
            request_id=request_id,
            semantic_label=semantic_label,
            sequence=sequence,
            target=target,
            state_sha256=state_sha256,
        )
        dirty = _AuthorityControl("DIRTY", control.receipt_count, pending, control.head_sha256)
        try:
            self._atomic_replace(
                self._private_path(_AUTHORITY_GUARD_PATH),
                self._authority_control_content(dirty),
            )
        except BaseException as error:
            self._invalidate_authority_generation(
                "private acquisition control transaction failed because authority BEGIN "
                "could not become durably DIRTY",
                error,
            )
        self._active_authority_transaction = pending.receipt_sha256
        try:
            self._pending_authority_validation = self._validate_authority_receipt_targets(
                control,
                allow_incomplete_startup=semantic_label == "clock_validation",
                install_cache=False,
            )
        except (OSError, TypeError, ValueError, MassiveAcquisitionError) as error:
            self._invalidate_authority_generation(
                "private authority receipt chain, semantic/deadline lineage, or target binding is "
                "incomplete or inconsistent",
                error,
            )
        return control, pending

    def _commit_authority_transaction(
        self, control: _AuthorityControl, pending: _AuthorityReceipt
    ) -> None:
        self._commit_authority_receipts(control, (pending,))

    def _commit_authority_receipts(
        self,
        control: _AuthorityControl,
        receipts: tuple[_AuthorityReceipt, ...],
    ) -> None:
        if not receipts:
            raise MassiveResponseDriftError("authority commit requires at least one receipt")
        base = self._pending_authority_validation
        if base is None:
            base_receipt_count = 0
        elif base.reconstructed_receipts is None:
            base_receipt_count = len(self._verified_authority_receipts)
        else:
            base_receipt_count = len(base.reconstructed_receipts)
        if (
            base is None
            or base.control != control
            or base_receipt_count != control.receipt_count
            or (base.reconstructed_receipts is None and self._verified_authority_control != control)
        ):
            # BEGIN always reconstructs and verifies a missing cache before it can return this
            # control.  Losing that exact process head between BEGIN and COMMIT is ambiguous and
            # must never trigger another historical reconstruction inside the dirty transaction.
            raise MassiveResponseDriftError("authority commit lost its exact verified process head")
        # The existing prefix was verified either once at startup/cache loss or incrementally when
        # it was appended.  Clock pairing and startup completion depend on at most the fixed
        # six-receipt protocol tail, never the historical prefix.
        if base.reconstructed_receipts is None:
            protocol_tail = self._authority_protocol_tail(receipts)
        else:
            start = max(0, len(base.reconstructed_receipts) - 6)
            protocol_tail = (*base.reconstructed_receipts[start:], *receipts)
        self._validate_clock_receipt_pairs(protocol_tail)
        self._validate_startup_receipt_completions(
            protocol_tail,
            allow_final_incomplete=(
                control.receipt_count == 0 and receipts[0].semantic_label == "startup_validation"
            ),
        )
        for receipt in receipts:
            self._validate_authority_receipt_path_category(receipt)
        expected_journal = base.snapshot.reserved_map().get(_AUTHORITY_RECEIPT_ROOT)
        self._ensure_directory(self._private_path(_AUTHORITY_RECEIPT_ROOT))
        journal_descriptor, journal_binding = self._open_bound_private_directory(
            Path(_AUTHORITY_RECEIPT_ROOT)
        )
        try:
            opened_journal = self._authority_target_fingerprint_from_stat(
                os.fstat(journal_descriptor)
            )
            if expected_journal is not None and opened_journal != expected_journal:
                raise MassiveResponseDriftError(
                    "private authority receipt journal changed before the authorized append"
                )
            self._commit_authority_receipts_bound(
                control,
                receipts,
                base=base,
                journal_descriptor=journal_descriptor,
                journal_binding=journal_binding,
            )
        finally:
            os.close(journal_descriptor)

    def _commit_authority_receipts_bound(
        self,
        control: _AuthorityControl,
        receipts: tuple[_AuthorityReceipt, ...],
        *,
        base: _AuthorityValidationResult,
        journal_descriptor: int,
        journal_binding: tuple[tuple[str, _AuthorityTargetFingerprint], ...],
    ) -> None:
        base_journal = base.snapshot.reserved_map().get(_AUTHORITY_RECEIPT_ROOT)
        if base_journal is not None and not self._same_authority_target_identity(
            base_journal,
            self._authority_target_fingerprint_from_stat(os.fstat(journal_descriptor)),
        ):
            raise MassiveResponseDriftError(
                "private authority receipt journal changed before the authorized append"
            )
        predecessor = control.head_sha256
        appended: list[tuple[str, bytes, _AuthorityTargetFingerprint]] = []
        for expected_sequence, receipt in enumerate(receipts, start=control.receipt_count + 1):
            if (
                receipt.control_sequence != expected_sequence
                or receipt.predecessor_sha256 != predecessor
            ):
                raise MassiveResponseDriftError("authority batch receipt chain is inconsistent")
            receipt_name = f"receipt-{receipt.control_sequence:08d}-{receipt.receipt_sha256}.json"
            receipt_content = self._canonical_json_bytes(_authority_receipt_dict(receipt))
            receipt_fingerprint = self._atomic_immutable_at(
                journal_descriptor,
                receipt_name,
                receipt_content,
            )
            self._revalidate_bound_regular_at(
                journal_descriptor,
                receipt_name,
                receipt_content,
                receipt_fingerprint,
                label="new private authority receipt",
            )
            appended.append((receipt_name, receipt_content, receipt_fingerprint))
            predecessor = receipt.receipt_sha256
        journal_fingerprint = self._authority_target_fingerprint_from_stat(
            os.fstat(journal_descriptor)
        )
        self._revalidate_private_directory_binding(Path(_AUTHORITY_RECEIPT_ROOT), journal_binding)
        journal_recheck = self._open_private_directory(Path(_AUTHORITY_RECEIPT_ROOT))
        try:
            if (
                self._authority_target_fingerprint_from_stat(os.fstat(journal_recheck))
                != journal_fingerprint
            ):
                raise MassiveResponseDriftError(
                    "private authority receipt journal changed before commit"
                )
        finally:
            os.close(journal_recheck)

        expected_latest = dict(base.latest)
        for receipt in receipts:
            if receipt.target is not None:
                expected_latest[receipt.target] = receipt
        initial_snapshot = self._capture_initial_authority_snapshot()
        if initial_snapshot.reserved_map().get(_AUTHORITY_RECEIPT_ROOT) != (
            self._authority_target_fingerprint_from_stat(os.fstat(journal_descriptor))
        ):
            raise MassiveResponseDriftError(
                "private authority receipt journal changed before target verification"
            )
        mutable_targets: set[str] = set()
        for receipt in receipts:
            if receipt.target is not None:
                mutable_targets.add(receipt.target)
        self._require_authority_snapshot_continuity(
            base.snapshot,
            initial_snapshot,
            mutable_directory_entries=self._authority_mutable_directory_entries(mutable_targets),
            mutable_targets=mutable_targets,
            mutable_reserved={_AUTHORITY_RECEIPT_ROOT},
        )
        actual = initial_snapshot.target_map()
        if set(actual) != set(expected_latest):
            raise MassiveResponseDriftError(
                "private authority targets do not match the post-write receipt state"
            )
        baseline_targets = dict(base.targets)
        verified_targets: dict[str, _AuthorityTargetFingerprint] = {}
        for relative, receipt in expected_latest.items():
            if actual[relative] == baseline_targets.get(relative):
                verified_targets[relative] = actual[relative]
            else:
                verified_targets[relative] = self._verify_authority_receipt_target(
                    relative, receipt
                )
        self._validate_checkpoint_receipt_cross_bindings(expected_latest, verified_targets)
        final_snapshot = self._capture_final_authority_snapshot()
        if (
            initial_snapshot != final_snapshot
            or final_snapshot.target_map() != verified_targets
            or final_snapshot.reserved_map().get(_AUTHORITY_RECEIPT_ROOT)
            != self._authority_target_fingerprint_from_stat(os.fstat(journal_descriptor))
        ):
            raise MassiveResponseDriftError(
                "private authority target binding changed at the final commit boundary"
            )
        for receipt_name, receipt_content, receipt_fingerprint in appended:
            self._revalidate_bound_regular_at(
                journal_descriptor,
                receipt_name,
                receipt_content,
                receipt_fingerprint,
                label="new private authority receipt",
            )
        committed = _AuthorityControl(
            "RECEIPT",
            control.receipt_count + len(receipts),
            None,
            receipts[-1].receipt_sha256,
        )
        committed_content = self._authority_control_content(committed)
        self._bundle_ancestry_binding()
        self._atomic_replace(
            self._private_path(_AUTHORITY_GUARD_PATH),
            committed_content,
        )
        persisted_control = self._read_bound_authority_control_direct()
        if (
            persisted_control is None
            or persisted_control[0] != committed
            or self._read_private_bytes(_AUTHORITY_GUARD_PATH) != committed_content
        ):
            raise MassiveResponseDriftError(
                "private authority committed control lost its exact durable binding"
            )
        committed_snapshot = self._capture_final_authority_snapshot()
        self._require_authority_snapshot_continuity(
            final_snapshot,
            committed_snapshot,
            mutable_directory_entries={"state": frozenset()},
            mutable_targets=set(),
            mutable_reserved={_AUTHORITY_GUARD_PATH},
        )
        if committed_snapshot.target_map() != verified_targets:
            raise MassiveResponseDriftError(
                "private authority target binding changed after control commit"
            )
        if committed_snapshot.reserved_map().get(_AUTHORITY_RECEIPT_ROOT) != (
            self._authority_target_fingerprint_from_stat(os.fstat(journal_descriptor))
        ):
            raise MassiveResponseDriftError(
                "private authority receipt journal changed before cache installation"
            )
        if committed_snapshot.reserved_map().get(_AUTHORITY_GUARD_PATH) != persisted_control[1]:
            raise MassiveResponseDriftError(
                "private authority committed control differs from the final guard binding"
            )
        committed_receipt_prefix = (
            None
            if base.reconstructed_receipts is None
            else (*base.reconstructed_receipts, *receipts)
        )
        result = _AuthorityValidationResult(
            committed,
            persisted_control[1],
            committed_receipt_prefix,
            tuple(sorted(expected_latest.items())),
            tuple(sorted(verified_targets.items())),
            committed_snapshot,
        )
        prepared = self._prepare_authority_cache(
            result,
            appended_receipts=(receipts if committed_receipt_prefix is None else ()),
        )
        final_files = [
            self._final_boundary_private_file(
                f"{_AUTHORITY_RECEIPT_ROOT}/{receipt_name}",
                receipt_fingerprint,
                sha256(receipt_content).hexdigest(),
                label="new private authority receipt",
            )
            for receipt_name, receipt_content, receipt_fingerprint in appended
        ]
        changed_targets: dict[str, _AuthorityReceipt] = {}
        for receipt in receipts:
            if receipt.target is not None:
                changed_targets[receipt.target] = receipt
        for relative, receipt in sorted(changed_targets.items()):
            final_files.append(
                self._final_boundary_private_file(
                    relative,
                    verified_targets[relative],
                    receipt.state_sha256,
                    label="new private authority target",
                )
            )
        lease_spec = self._authority_final_boundary_spec(
            result,
            journal_anchor_descriptor=journal_descriptor,
            files=tuple(final_files),
        )

        def install(_: _FinalBoundaryLeaseCapture) -> None:
            self._install_prepared_authority_cache(prepared)
            self._pending_authority_validation = None
            self._active_authority_transaction = None

        self._execute_after_converged_final_boundary_lease(lease_spec, install)

    def _commit_initial_authority_transaction(
        self, control: _AuthorityControl, pending: _AuthorityReceipt
    ) -> None:
        """Publish the complete bootstrap while the startup control remains durably DIRTY."""
        self._duration_sample_uncontrolled(
            context="private acquisition deadline reached after durable startup DIRTY control",
            fail_on_expiry=True,
        )
        lineage = cast(_DeadlineLineage, self._deadline_lineage)
        publications = (
            (
                self._private_path(_DEADLINE_GENESIS_PATH),
                self._canonical_json_bytes(self._deadline_genesis_dict(lineage)),
                True,
                lineage.genesis_sha256,
                "deadline_genesis",
                0,
            ),
            (
                self._private_path(_DEADLINE_HEAD_PATH),
                self._canonical_json_bytes(self._deadline_head_dict(lineage)),
                False,
                lineage.head_sha256,
                "deadline_head",
                0,
            ),
            (
                self._private_path("state/acquisition-metrics.json"),
                self._metrics_content(),
                False,
                self._global_metrics_request_id,
                "acquisition_metrics",
                0,
            ),
        )
        receipts: list[_AuthorityReceipt] = [pending]
        receipt_control = _AuthorityControl(
            "RECEIPT",
            control.receipt_count + 1,
            None,
            pending.receipt_sha256,
        )
        for target, content, immutable, request_id, semantic_label, sequence in publications:
            self._duration_sample_uncontrolled(
                context="private acquisition deadline reached before startup target publication",
                fail_on_expiry=True,
            )
            if target.name == "acquisition-metrics.json":
                content = self._metrics_content()
            self._ensure_directory(target.parent)
            if immutable:
                self._atomic_immutable(target, content)
            else:
                self._atomic_replace(target, content)
            self._duration_sample_uncontrolled(
                context="private acquisition deadline reached after startup target verification",
                fail_on_expiry=True,
            )
            receipt = self._new_authority_receipt(
                receipt_control,
                request_id=request_id,
                semantic_label=semantic_label,
                sequence=sequence,
                target=target.relative_to(self._private_root).as_posix(),
                state_sha256=sha256(content).hexdigest(),
            )
            receipts.append(receipt)
            receipt_control = _AuthorityControl(
                "RECEIPT",
                receipt_control.receipt_count + 1,
                None,
                receipt.receipt_sha256,
            )
        self._duration_sample_uncontrolled(
            context="private acquisition deadline reached before startup receipt commit",
            fail_on_expiry=True,
        )
        self._commit_authority_receipts(control, tuple(receipts))
        self._needs_initial_authority_persistence = False
        self._require_duration_open(
            "private acquisition deadline reached after startup receipt commit"
        )
        self._duration_sample_uncontrolled(
            context="private acquisition deadline reached after startup receipt verification",
            fail_on_expiry=True,
        )

    def _publish_guarded_authority(
        self,
        target: Path,
        content: bytes,
        *,
        immutable: bool,
        request_id: str,
        semantic_label: str,
        sequence: int,
    ) -> None:
        relative_target = target.relative_to(self._private_root).as_posix()
        state_digest = sha256(content).hexdigest()
        guard_target = self._private_path(_AUTHORITY_GUARD_PATH)
        self._ensure_directory(target.parent)
        self._ensure_directory(guard_target.parent)
        with self.exclusive_bundle():
            self._require_generation_open()
            try:
                control, pending = self._begin_authority_transaction(
                    request_id=request_id,
                    semantic_label=semantic_label,
                    sequence=sequence,
                    target=relative_target,
                    state_sha256=state_digest,
                )
                if self._duration_started_at is not None:
                    self._require_duration_open(
                        "private acquisition deadline reached after durable DIRTY control and before "
                        "authority publication"
                    )
                if immutable:
                    self._atomic_immutable(target, content)
                else:
                    self._atomic_replace(target, content)
                if self._duration_started_at is not None:
                    self._require_duration_open(
                        "private acquisition deadline reached after authority verification and "
                        "before durable receipt"
                    )
                self._commit_authority_transaction(control, pending)
                if self._duration_started_at is not None:
                    self._require_duration_open(
                        "private acquisition deadline reached after durable commit receipt"
                    )
            except BaseException as error:
                if isinstance(error, MassiveResponseDriftError) and "authority BEGIN" in str(error):
                    raise
                if self._duration_expired:
                    self._invalidate_authority_generation(
                        "private acquisition duration cap or clock authority failed during "
                        "guarded authority publication",
                        error,
                    )
                self._invalidate_authority_generation(
                    "private acquisition control transaction failed or became ambiguous",
                    error,
                )

    def _pending_probe_transaction_active(self) -> bool:
        return bool(getattr(self._pending_failure_state, "active", False))

    @contextmanager
    def _pending_probe_transaction(self) -> Iterator[None]:
        """Scope current-process diagnostics to one already-durable pending request."""
        if self._pending_probe_transaction_active():
            raise MassiveResponseDriftError("pending probe transaction scope is not reentrant")
        self._pending_failure_state.active = True
        self._pending_failure_state.hint = None
        self._pending_failure_state.phase = None
        try:
            yield
        finally:
            self._pending_failure_state.active = False
            self._pending_failure_state.hint = None
            self._pending_failure_state.phase = None

    def _record_pending_failure_hint(self, failure_class: str) -> None:
        if (
            self._pending_probe_transaction_active()
            and getattr(self._pending_failure_state, "hint", None) is None
        ):
            self._pending_failure_state.hint = (
                failure_class
                if type(failure_class) is str and failure_class in _PENDING_FAILURE_CLASSES
                else "unexpected-internal-failure"
            )

    def _pending_failure_hint(self) -> str | None:
        value = getattr(self._pending_failure_state, "hint", None)
        return value if type(value) is str and value in _PENDING_FAILURE_CLASSES else None

    @contextmanager
    def _pending_failure_scope(self, failure_class: str) -> Iterator[None]:
        try:
            yield
        except BaseException:
            self._record_pending_failure_hint(failure_class)
            raise

    @contextmanager
    def _metrics_failure_scope(self) -> Iterator[None]:
        """Give failures from the metrics source one private trusted exception type."""
        try:
            yield
        except _MassiveMetricsPersistenceError:
            raise
        except BaseException as error:
            raise _MassiveMetricsPersistenceError(
                "private acquisition accounting failed closed"
            ) from error

    def _private_json_authority_context(
        self, relative_path: str, value: object, content: bytes
    ) -> tuple[str, str, int]:
        fallback_request_id = sha256(f"{self._generation_id}:{relative_path}".encode()).hexdigest()
        if relative_path != "probe/provider-checkpoint.json" or type(value) is not dict:
            return fallback_request_id, "private_json", 0
        mapping = cast(dict[object, object], value)
        pending_value = mapping.get("pending_requests")
        if type(pending_value) is dict and len(pending_value) == 1:
            label, raw_binding = next(iter(cast(dict[object, object], pending_value).items()))
            if type(label) is str and type(raw_binding) is dict:
                request_id = cast(dict[object, object], raw_binding).get("request_id")
                if type(request_id) is str and label in _PROBE_ARTIFACT_LABELS:
                    return (
                        request_id,
                        label,
                        2 * len(cast(dict[object, object], mapping.get("artifacts", {}))) + 1,
                    )
        artifacts_value = mapping.get("artifacts")
        if type(artifacts_value) is dict:
            artifacts = cast(dict[object, object], artifacts_value)
            completed = list(_ordered_probe_artifact_labels(tuple(artifacts)))
            if completed:
                label = completed[-1]
                raw_artifact = artifacts[label]
                if type(raw_artifact) is dict:
                    request_id = cast(dict[object, object], raw_artifact).get("request_id")
                    if type(request_id) is str:
                        return request_id, label, 2 * len(completed)
        return sha256(content).hexdigest(), "provider_checkpoint", 0

    @staticmethod
    def _checkpoint_state_sha256(value: Mapping[str, object]) -> str:
        content = json.dumps(
            {key: item for key, item in value.items() if key != "state_sha256"},
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        return sha256(content).hexdigest()

    @classmethod
    def _seal_provider_checkpoint(cls, value: Mapping[str, object]) -> dict[str, object]:
        sealed = dict(value)
        sealed["state_sha256"] = cls._checkpoint_state_sha256(sealed)
        return sealed

    def _validated_provider_checkpoint(
        self,
        value: object,
        *,
        expected_bundle_id: str | None,
        require_clean: bool,
    ) -> dict[str, object]:
        if type(value) is not dict:
            raise MassiveResponseDriftError("private provider checkpoint is invalid")
        checkpoint = cast(dict[object, object], value)
        schema_version = checkpoint.get("schema_version")
        if schema_version != _CHECKPOINT_SCHEMA_VERSION:
            raise MassiveResponseDriftError(
                "legacy provider checkpoint cannot authorize this generation"
            )

        common_fields = {
            "artifacts",
            "bundle_id",
            "canary_semantic_sha256",
            "deadline_effective_at",
            "deadline_lineage_head",
            "generation",
            "horizon_sha256",
            "pending_requests",
            "schema_version",
            "sequence",
            "state_sha256",
        }
        bundle_id = checkpoint.get("bundle_id")
        try:
            validated_bundle_id = _strict_sha256(bundle_id, field_name="bundle_id")
        except ValueError as error:
            raise MassiveResponseDriftError(
                "private provider checkpoint bundle is invalid"
            ) from error
        sequence_value = checkpoint.get("sequence")
        if (
            set(checkpoint) not in (common_fields, common_fields - {"canary_semantic_sha256"})
            or type(checkpoint.get("artifacts")) is not dict
            or (expected_bundle_id is not None and validated_bundle_id != expected_bundle_id)
            or checkpoint.get("generation") != self._generation_id
            or checkpoint.get("schema_version") != _CHECKPOINT_SCHEMA_VERSION
            or type(sequence_value) is not int
            or sequence_value < 0
        ):
            raise MassiveResponseDriftError("private provider checkpoint is invalid")
        try:
            state_sha256 = _strict_sha256(checkpoint.get("state_sha256"), field_name="state_sha256")
            _strict_sha256(checkpoint.get("horizon_sha256"), field_name="horizon_sha256")
            _strict_sha256(
                checkpoint.get("deadline_lineage_head"), field_name="deadline_lineage_head"
            )
            _strict_metrics_timestamp(
                checkpoint.get("deadline_effective_at"), field_name="deadline_effective_at"
            )
        except ValueError as error:
            raise MassiveResponseDriftError(
                "private provider checkpoint hash is invalid"
            ) from error
        if state_sha256 != MassiveHttpsClient._checkpoint_state_sha256(
            cast(Mapping[str, object], checkpoint)
        ):
            raise MassiveResponseDriftError("private provider checkpoint hash is inconsistent")

        artifacts = cast(dict[object, object], checkpoint["artifacts"])
        if not set(artifacts).issubset(_PROBE_ARTIFACT_LABELS):
            raise MassiveResponseDriftError("private provider checkpoint labels are invalid")
        expected_labels = _ordered_probe_artifact_labels(tuple(artifacts))
        completed_artifacts: list[AcquiredArtifact] = []
        for label in expected_labels:
            try:
                artifact = AcquiredArtifact.from_dict(artifacts[label])
            except ValueError as error:
                raise MassiveResponseDriftError(
                    "private provider checkpoint artifact is invalid"
                ) from error
            expected_relative = (
                f"raw/{artifact.request_id[:2]}/{artifact.request_id}/"
                f"{artifact.content_sha256}.json"
            )
            if artifact.relative_path != expected_relative:
                raise MassiveResponseDriftError(
                    "private provider checkpoint artifact destination is invalid"
                )
            completed_artifacts.append(artifact)
        request_ids = tuple(artifact.request_id for artifact in completed_artifacts)
        if len(set(request_ids)) != len(request_ids):
            raise MassiveResponseDriftError(
                "private provider checkpoint reuses an artifact request identity"
            )

        pending_value = checkpoint.get("pending_requests", {})
        if type(pending_value) is not dict:
            raise MassiveResponseDriftError("private provider checkpoint pending state is invalid")
        pending = cast(dict[object, object], pending_value)
        if (
            not set(pending).issubset(_PROBE_ARTIFACT_LABELS)
            or any(type(label) is not str for label in pending)
            or set(pending).intersection(artifacts)
            or any(type(binding) is not dict for binding in pending.values())
        ):
            raise MassiveResponseDriftError("private provider checkpoint pending state is invalid")
        allowed_pending_labels = _allowed_next_probe_labels(tuple(artifacts))
        if pending and (len(pending) != 1 or not set(pending).issubset(allowed_pending_labels)):
            raise MassiveResponseDriftError(
                "private provider checkpoint pending sequence is invalid"
            )
        if require_clean and pending:
            raise MassiveResponseDriftError(
                "private provider checkpoint has an interrupted pending transaction"
            )
        expected_sequence = 2 * len(artifacts) + (1 if pending else 0)
        if checkpoint.get("sequence") != expected_sequence:
            raise MassiveResponseDriftError(
                "private provider checkpoint control sequence is inconsistent"
            )
        for raw_label, raw_binding in pending.items():
            label = cast(str, raw_label)
            binding = cast(dict[object, object], raw_binding)
            if set(binding) != {
                "bundle_id",
                "generation",
                "label",
                "manifest_directory",
                "prior_checkpoint_sha256",
                "probe_category",
                "raw_directory",
                "request_id",
                "sequence",
            }:
                raise MassiveResponseDriftError(
                    "private provider checkpoint pending binding is invalid"
                )
            request_id = binding.get("request_id")
            try:
                validated_request_id = _strict_sha256(request_id, field_name="request_id")
            except ValueError as error:
                raise MassiveResponseDriftError(
                    "private provider checkpoint pending binding is invalid"
                ) from error
            expected_prefix = f"{validated_request_id[:2]}/{validated_request_id}"
            category = _PROBE_ARTIFACT_CATEGORIES[label]
            predecessor = dict(cast(Mapping[str, object], checkpoint))
            predecessor["pending_requests"] = {}
            predecessor["sequence"] = 2 * len(artifacts)
            predecessor = MassiveHttpsClient._seal_provider_checkpoint(predecessor)
            if (
                validated_request_id in request_ids
                or binding.get("bundle_id") != validated_bundle_id
                or binding.get("generation") != self._generation_id
                or binding.get("label") != label
                or binding.get("prior_checkpoint_sha256") != predecessor.get("state_sha256")
                or binding.get("probe_category") != category.value
                or binding.get("raw_directory") != f"raw/{expected_prefix}"
                or binding.get("manifest_directory") != f"manifests/{expected_prefix}"
                or binding.get("sequence") != 2 * len(artifacts) + 1
            ):
                raise MassiveResponseDriftError(
                    "private provider checkpoint pending binding is invalid"
                )

        has_canary_digest = "canary_semantic_sha256" in checkpoint
        if has_canary_digest and "grouped_daily_canary" not in artifacts:
            raise MassiveResponseDriftError(
                "private provider checkpoint canary state is incomplete"
            )
        if has_canary_digest:
            try:
                _strict_sha256(
                    checkpoint["canary_semantic_sha256"], field_name="canary_semantic_sha256"
                )
            except ValueError as error:
                raise MassiveResponseDriftError(
                    "private provider checkpoint canary digest is invalid"
                ) from error
        normalized = cast(dict[str, object], dict(checkpoint))
        normalized["pending_requests"] = dict(pending)
        return normalized

    @contextmanager
    def _authority_persistence_lock(self) -> Iterator[None]:
        with self.exclusive_bundle():
            yield

    @contextmanager
    def _exclusive_parent_bundle(self) -> Iterator[int]:
        """Hold or reenter the one parent-inode lease shared by sibling roots."""
        state = self._parent_bundle_lock_state
        process_id = self._process_id
        if state.process_id != process_id:
            raise MassiveAcquisitionError(
                "private exclusive-bundle parent lock belongs to a different process"
            )
        with state.thread_lock:
            local_process_id = getattr(state.local, "process_id", None)
            depth = int(getattr(state.local, "depth", 0)) if local_process_id == process_id else 0
            if depth:
                anchor_descriptor = getattr(state.local, "descriptor", None)
                if type(anchor_descriptor) is not int:
                    raise MassiveAcquisitionError(
                        "private exclusive-bundle parent descriptor is missing"
                    )
                state.local.depth = depth + 1
                try:
                    yield anchor_descriptor
                finally:
                    if os.getpid() == process_id:
                        state.local.depth = depth
                return
            root_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
            parent_path = self._storage_root.parent
            try:
                anchor_descriptor = os.open(parent_path, root_flags)
            except OSError as error:
                raise MassiveAcquisitionError(
                    "unable to anchor the private exclusive-bundle parent lock"
                ) from error
            state.active_anchor_descriptor = anchor_descriptor
            locked = False
            try:
                anchored_parent = os.fstat(anchor_descriptor)
                named_parent = os.stat(parent_path, follow_symlinks=False)
                if not stat.S_ISDIR(anchored_parent.st_mode) or (
                    anchored_parent.st_dev,
                    anchored_parent.st_ino,
                ) != (named_parent.st_dev, named_parent.st_ino):
                    raise MassiveAcquisitionError(
                        "private exclusive-bundle parent identity is unsafe"
                    )
                fcntl.flock(anchor_descriptor, fcntl.LOCK_EX)
                locked = True
                named_parent_after_lock = os.stat(parent_path, follow_symlinks=False)
                if (anchored_parent.st_dev, anchored_parent.st_ino) != (
                    named_parent_after_lock.st_dev,
                    named_parent_after_lock.st_ino,
                ):
                    raise MassiveAcquisitionError(
                        "private exclusive-bundle parent changed during lock acquisition"
                    )
                state.local.process_id = process_id
                state.local.depth = 1
                state.local.descriptor = anchor_descriptor
                try:
                    yield anchor_descriptor
                finally:
                    if os.getpid() == process_id:
                        state.local.depth = 0
                        state.local.descriptor = None
            finally:
                if os.getpid() == process_id:
                    try:
                        if locked:
                            fcntl.flock(anchor_descriptor, fcntl.LOCK_UN)
                    finally:
                        state.active_anchor_descriptor = None
                        os.close(anchor_descriptor)

    @contextmanager
    def exclusive_bundle(self) -> Iterator[None]:
        """Hold the one reentrant thread/process lock for the complete private bundle."""
        self._require_owning_process()
        state = self._bundle_lock_state
        process_id = self._process_id
        if state.process_id != process_id:
            raise MassiveAcquisitionError(
                "private exclusive-bundle lock belongs to a different process"
            )
        with self._exclusive_parent_bundle() as anchor_descriptor:
            with state.thread_lock:
                local_process_id = getattr(state.local, "process_id", None)
                depth = (
                    int(getattr(state.local, "depth", 0)) if local_process_id == process_id else 0
                )
                if depth:
                    state.local.depth = depth + 1
                    try:
                        yield
                    finally:
                        if os.getpid() == process_id:
                            state.local.depth = depth
                    return
                root_flags = (
                    os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
                )
                root_descriptor: int | None = None
                try:
                    root_descriptor = os.open(
                        self._storage_root.name, root_flags, dir_fd=anchor_descriptor
                    )
                    state.active_descriptor = root_descriptor
                    anchored_root = os.fstat(root_descriptor)
                    named_root = os.stat(
                        self._storage_root.name,
                        dir_fd=anchor_descriptor,
                        follow_symlinks=False,
                    )
                    if not stat.S_ISDIR(anchored_root.st_mode) or (
                        anchored_root.st_dev,
                        anchored_root.st_ino,
                    ) != (named_root.st_dev, named_root.st_ino):
                        raise MassiveAcquisitionError(
                            "private exclusive-bundle root identity is unsafe"
                        )
                    marker_name = ".massive-exclusive-bundle.lock"
                    marker_flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
                    marker = os.open(marker_name, marker_flags, 0o600, dir_fd=root_descriptor)
                    try:
                        marker_stat = os.fstat(marker)
                        named_marker = os.stat(
                            marker_name, dir_fd=root_descriptor, follow_symlinks=False
                        )
                        if not stat.S_ISREG(marker_stat.st_mode) or (
                            marker_stat.st_dev,
                            marker_stat.st_ino,
                        ) != (named_marker.st_dev, named_marker.st_ino):
                            raise MassiveAcquisitionError(
                                "private exclusive-bundle marker identity changed"
                            )
                        os.fchmod(marker, 0o600)
                        os.fsync(marker)
                        os.fsync(root_descriptor)
                    finally:
                        os.close(marker)
                    named_after_lock = os.stat(
                        self._storage_root.name,
                        dir_fd=anchor_descriptor,
                        follow_symlinks=False,
                    )
                    if (anchored_root.st_dev, anchored_root.st_ino) != (
                        named_after_lock.st_dev,
                        named_after_lock.st_ino,
                    ):
                        raise MassiveAcquisitionError(
                            "private exclusive-bundle root changed during lock acquisition"
                        )
                    lease_started = self._monotonic_sample()
                    self._process_cooldown_deadline = lease_started + self._minimum_interval_seconds
                    state.local.process_id = process_id
                    state.local.depth = 1
                    state.local.descriptor = root_descriptor
                    try:
                        yield
                    finally:
                        if os.getpid() == process_id:
                            state.local.depth = 0
                            state.local.descriptor = None
                finally:
                    if os.getpid() == process_id:
                        if root_descriptor is not None:
                            os.close(root_descriptor)
                        state.active_descriptor = None

    def _require_owning_process(self) -> None:
        if os.getpid() != self._process_id:
            raise MassiveAcquisitionError(
                "inherited Massive HTTPS client has no child-process authority; "
                "create a fresh client"
            )

    def _authority_lock_held(self) -> bool:
        state = self._bundle_lock_state
        return (
            os.getpid() == self._process_id
            and state.process_id == self._process_id
            and getattr(state.local, "process_id", None) == self._process_id
            and bool(getattr(state.local, "depth", 0))
        )

    @contextmanager
    def _resolved_authority_access(self) -> Iterator[None]:
        @contextmanager
        def resolved_locked() -> Iterator[None]:
            depth = int(getattr(self._authority_lock_state, "depth", 0))
            if depth:
                self._authority_lock_state.depth = depth + 1
                try:
                    yield
                finally:
                    self._authority_lock_state.depth = depth
                return
            if self._active_authority_transaction is not None:
                pending = self._pending_authority_validation
                if pending is None:
                    raise MassiveResponseDriftError(
                        "private authority transaction lost its verified pending binding"
                    )
                self._authority_lock_state.depth = 1
                self._authority_lock_state.validation = pending
                self._authority_lock_state.targets = dict(pending.targets)
                self._authority_lock_state.consumed = {}
                try:
                    yield
                finally:
                    self._authority_lock_state.depth = 0
                    self._authority_lock_state.validation = None
                    self._authority_lock_state.targets = None
                    self._authority_lock_state.consumed = None
                return
            self._require_generation_open()
            initial = self._resolve_authority_guard_locked(install_cache=False)
            self._authority_lock_state.depth = 1
            self._authority_lock_state.validation = initial
            self._authority_lock_state.targets = {} if initial is None else dict(initial.targets)
            self._authority_lock_state.consumed = {}
            try:
                yield
                consumed = cast(
                    dict[str, tuple[_AuthorityTargetFingerprint, str]],
                    self._authority_lock_state.consumed,
                )
                files = tuple(
                    self._final_boundary_private_file(
                        relative,
                        fingerprint,
                        content_sha256,
                        label="consumed private authority target",
                    )
                    for relative, (fingerprint, content_sha256) in sorted(consumed.items())
                )
                lease_spec = self._authority_final_boundary_spec(initial, files=files)
                if initial is None:
                    self._execute_after_converged_final_boundary_lease(lease_spec, lambda _: None)
                else:
                    prepared = self._prepare_authority_cache(initial)
                    self._execute_after_converged_final_boundary_lease(
                        lease_spec,
                        lambda _: self._install_prepared_authority_cache(prepared),
                    )
            finally:
                self._authority_lock_state.depth = 0
                self._authority_lock_state.validation = None
                self._authority_lock_state.targets = None
                self._authority_lock_state.consumed = None

        if self._authority_lock_held():
            with resolved_locked():
                yield
            return
        if self._metrics_lock_held():
            with self._authority_persistence_lock():
                with resolved_locked():
                    yield
            return
        with self._metrics_lock():
            with self._authority_persistence_lock():
                with resolved_locked():
                    yield

    def _ensure_authority_guard_resolved(self) -> None:
        if int(getattr(self._authority_lock_state, "depth", 0)):
            return
        with self.exclusive_bundle():
            self._require_generation_open()
            self._resolve_authority_guard_locked()

    def _authority_genesis_head(self) -> str:
        return sha256(f"{self._generation_id}:authority-genesis".encode()).hexdigest()

    @staticmethod
    def _authority_target_fingerprint_from_stat(
        value: os.stat_result,
    ) -> _AuthorityTargetFingerprint:
        return _AuthorityTargetFingerprint(
            value.st_dev,
            value.st_ino,
            value.st_mode,
            value.st_nlink,
            value.st_uid,
            value.st_gid,
            value.st_size,
            value.st_mtime_ns,
            value.st_ctime_ns,
        )

    @staticmethod
    def _same_authority_target_identity(
        before: _AuthorityTargetFingerprint,
        after: _AuthorityTargetFingerprint,
    ) -> bool:
        """Compare the stable filesystem identity fields of one authority object."""
        return (
            before.device,
            before.inode,
            before.mode,
            before.owner,
            before.group,
        ) == (
            after.device,
            after.inode,
            after.mode,
            after.owner,
            after.group,
        )

    def _same_authority_directory_ancestry(
        self,
        before: tuple[tuple[str, _AuthorityTargetFingerprint], ...],
        after: tuple[tuple[str, _AuthorityTargetFingerprint], ...],
    ) -> bool:
        """Compare names and stable inode identities for one canonical directory chain."""
        return len(before) == len(after) and all(
            before_name == after_name
            and self._same_authority_target_identity(before_value, after_value)
            for (before_name, before_value), (after_name, after_value) in zip(
                before, after, strict=True
            )
        )

    def _authority_target_fingerprint(self, relative: str) -> _AuthorityTargetFingerprint:
        path = Path(self._canonical_private_relative_path(relative))
        parent, parent_binding = self._open_bound_private_directory(path.parent)
        try:
            named = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            descriptor = os.open(
                path.name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=parent,
            )
            try:
                status = os.fstat(descriptor)
                if not stat.S_ISREG(status.st_mode):
                    raise MassiveResponseDriftError(
                        "private authority target is not a regular file"
                    )
                fingerprint = self._authority_target_fingerprint_from_stat(status)
                if self._authority_target_fingerprint_from_stat(named) != fingerprint:
                    raise MassiveResponseDriftError(
                        "private authority target changed while opening"
                    )
            finally:
                os.close(descriptor)
        finally:
            os.close(parent)
        self._revalidate_private_directory_binding(path.parent, parent_binding)
        self._bundle_ancestry_binding()
        return fingerprint

    def _authority_receipt_journal_fingerprint(
        self,
    ) -> _AuthorityTargetFingerprint | None:
        try:
            descriptor, binding = self._open_bound_private_directory(Path(_AUTHORITY_RECEIPT_ROOT))
        except FileNotFoundError:
            self._bundle_ancestry_binding()
            return None
        try:
            fingerprint = self._authority_target_fingerprint_from_stat(os.fstat(descriptor))
        finally:
            os.close(descriptor)
        self._revalidate_private_directory_binding(Path(_AUTHORITY_RECEIPT_ROOT), binding)
        self._bundle_ancestry_binding()
        return fingerprint

    def _capture_authority_filesystem_snapshot(self) -> _AuthorityFilesystemSnapshot:
        excluded = {
            _AUTHORITY_GUARD_PATH,
            _BUNDLE_LOCK_PATH,
            _GENERATION_INVALIDATION_INTENT_PATH,
            _GENERATION_TOMBSTONE_PATH,
        }
        excluded_subtrees = {_AUTHORITY_RECEIPT_ROOT, _EMPIRICAL_AUTHORITY_ROOT}
        result: dict[str, _AuthorityTargetFingerprint] = {}
        reserved: dict[str, _AuthorityTargetFingerprint] = {}
        directories: dict[str, tuple[_AuthorityTargetFingerprint, tuple[str, ...]]] = {}
        directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        file_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        ancestry_before = self._bundle_ancestry_binding()
        pending = [("", self._open_private_directory(Path(".")))]
        while pending:
            prefix, directory = pending.pop()
            try:
                directory_before = self._authority_target_fingerprint_from_stat(os.fstat(directory))
                names = tuple(sorted(os.listdir(directory)))
                for name in names:
                    if not name or name in {".", ".."} or "/" in name:
                        raise MassiveResponseDriftError("private authority storage is unsafe")
                    relative = f"{prefix}/{name}" if prefix else name
                    status = os.stat(name, dir_fd=directory, follow_symlinks=False)
                    if relative in excluded_subtrees:
                        if not stat.S_ISDIR(status.st_mode):
                            raise MassiveResponseDriftError("private authority storage is unsafe")
                        child = os.open(name, directory_flags, dir_fd=directory)
                        try:
                            child_status = os.fstat(child)
                            if (child_status.st_dev, child_status.st_ino) != (
                                status.st_dev,
                                status.st_ino,
                            ):
                                raise MassiveResponseDriftError(
                                    "private authority historical root changed during validation"
                                )
                            if relative == _AUTHORITY_RECEIPT_ROOT:
                                reserved[relative] = self._authority_target_fingerprint_from_stat(
                                    child_status
                                )
                        finally:
                            os.close(child)
                        # Receipt history and the separate empirical CAS ledger have their own
                        # compact verified heads.  Do not enumerate either historical subtree
                        # while validating the current target set on every guarded write.
                        continue
                    if stat.S_ISDIR(status.st_mode):
                        child = os.open(name, directory_flags, dir_fd=directory)
                        child_status = os.fstat(child)
                        if (child_status.st_dev, child_status.st_ino) != (
                            status.st_dev,
                            status.st_ino,
                        ):
                            os.close(child)
                            raise MassiveResponseDriftError(
                                "private authority directory changed during validation"
                            )
                        pending.append((relative, child))
                    elif stat.S_ISREG(status.st_mode):
                        descriptor = os.open(name, file_flags, dir_fd=directory)
                        try:
                            file_status = os.fstat(descriptor)
                            if (file_status.st_dev, file_status.st_ino) != (
                                status.st_dev,
                                status.st_ino,
                            ):
                                raise MassiveResponseDriftError(
                                    "private authority target changed during validation"
                                )
                            fingerprint = self._authority_target_fingerprint_from_stat(file_status)
                            if relative in excluded:
                                reserved[relative] = fingerprint
                            else:
                                result[relative] = fingerprint
                        finally:
                            os.close(descriptor)
                    else:
                        raise MassiveResponseDriftError("private authority storage is unsafe")
                directory_after = self._authority_target_fingerprint_from_stat(os.fstat(directory))
                if (
                    directory_after != directory_before
                    or tuple(sorted(os.listdir(directory))) != names
                ):
                    raise MassiveResponseDriftError(
                        "private authority directory changed during validation"
                    )
                directories[prefix] = (directory_after, names)
            finally:
                os.close(directory)
        ancestry_after = self._bundle_ancestry_binding()
        if ancestry_after != ancestry_before:
            raise MassiveResponseDriftError("private authority ancestry changed during validation")
        return _AuthorityFilesystemSnapshot(
            ancestry_after,
            tuple(
                (relative, fingerprint, names)
                for relative, (fingerprint, names) in sorted(directories.items())
            ),
            tuple(sorted(result.items())),
            tuple(sorted(reserved.items())),
        )

    def _converged_authority_filesystem_snapshot(self) -> _AuthorityFilesystemSnapshot:
        first = self._capture_initial_authority_snapshot()
        second = self._capture_final_authority_snapshot()
        if first != second:
            raise MassiveResponseDriftError(
                "private authority filesystem did not converge at the authority boundary"
            )
        return second

    def _capture_initial_authority_snapshot(self) -> _AuthorityFilesystemSnapshot:
        """Capture the first transaction-scoped filesystem authority binding."""
        return self._capture_authority_filesystem_snapshot()

    def _capture_final_authority_snapshot(self) -> _AuthorityFilesystemSnapshot:
        """Revalidate the exact binding at the final authority boundary."""
        return self._capture_authority_filesystem_snapshot()

    def _open_final_boundary_directory_chain(
        self,
        *,
        root_kind: str,
        components: tuple[str, ...],
    ) -> tuple[tuple[int, ...], tuple[tuple[str, _AuthorityTargetFingerprint], ...]]:
        """Open and retain every canonical directory descriptor in one bounded lease path."""
        root_descriptor = getattr(self._bundle_lock_state.local, "descriptor", None)
        if not self._authority_lock_held() or type(root_descriptor) is not int:
            raise MassiveAcquisitionError(
                "final authority binding requires the descriptor-anchored root lock"
            )
        if root_kind == "private":
            path_components = ("generations", self._generation_id, *components)
        elif root_kind == "storage":
            path_components = components
        else:
            raise ValueError("final authority path has an invalid root kind")
        if any(
            not component or component in {".", ".."} or "/" in component
            for component in path_components
        ):
            raise ValueError("final authority path is not canonical")
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptors: list[int] = [os.dup(root_descriptor)]
        binding: list[tuple[str, _AuthorityTargetFingerprint]] = []
        try:
            current = descriptors[0]
            for component in path_components:
                descriptor = os.open(component, flags, dir_fd=current)
                status = os.fstat(descriptor)
                if not stat.S_ISDIR(status.st_mode):
                    os.close(descriptor)
                    raise MassiveResponseDriftError(
                        "final authority path contains an unsafe directory"
                    )
                descriptors.append(descriptor)
                current = descriptor
                binding.append((component, self._authority_target_fingerprint_from_stat(status)))
            return tuple(descriptors), tuple(binding)
        except BaseException:
            for descriptor in reversed(descriptors):
                os.close(descriptor)
            raise

    @staticmethod
    def _descriptor_sha256(descriptor: int) -> str:
        digest = sha256()
        os.lseek(descriptor, 0, os.SEEK_SET)
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
        os.lseek(descriptor, 0, os.SEEK_SET)
        return digest.hexdigest()

    def _open_final_boundary_file(
        self,
        parent_descriptor: int,
        expected: _FinalBoundaryFileExpectation,
    ) -> tuple[int, _AuthorityTargetFingerprint, str]:
        try:
            named_before = self._authority_target_fingerprint_from_stat(
                os.stat(expected.name, dir_fd=parent_descriptor, follow_symlinks=False)
            )
            descriptor = os.open(
                expected.name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=parent_descriptor,
            )
        except FileNotFoundError as error:
            raise MassiveResponseDriftError(
                f"{expected.label} disappeared before final authority"
            ) from error
        try:
            opened_before = self._authority_target_fingerprint_from_stat(os.fstat(descriptor))
            if not stat.S_ISREG(os.fstat(descriptor).st_mode) or (
                named_before != expected.fingerprint or opened_before != expected.fingerprint
            ):
                raise MassiveResponseDriftError(f"{expected.label} lost its exact final binding")
            digest = self._descriptor_sha256(descriptor)
            opened_after = self._authority_target_fingerprint_from_stat(os.fstat(descriptor))
            named_after = self._authority_target_fingerprint_from_stat(
                os.stat(expected.name, dir_fd=parent_descriptor, follow_symlinks=False)
            )
            if (
                digest != expected.content_sha256
                or opened_after != expected.fingerprint
                or named_after != expected.fingerprint
            ):
                raise MassiveResponseDriftError(f"{expected.label} lost its exact final binding")
            return descriptor, opened_after, digest
        except BaseException:
            os.close(descriptor)
            raise

    @staticmethod
    def _normalized_final_boundary_files(
        values: tuple[_FinalBoundaryFileExpectation, ...],
    ) -> tuple[_FinalBoundaryFileExpectation, ...]:
        by_path: dict[tuple[str, tuple[str, ...], str], _FinalBoundaryFileExpectation] = {}
        for value in values:
            key = (value.root_kind, value.parent_components, value.name)
            existing = by_path.get(key)
            if existing is not None and existing != value:
                raise MassiveResponseDriftError(
                    "final authority lease contains conflicting object bindings"
                )
            by_path[key] = value
        return tuple(by_path[key] for key in sorted(by_path))

    @staticmethod
    def _normalized_empirical_claims(
        values: tuple[_EmpiricalClaimBinding, ...],
    ) -> tuple[_EmpiricalClaimBinding, ...]:
        by_path: dict[tuple[str, ...], _EmpiricalClaimBinding] = {}
        for value in values:
            existing = by_path.get(value.components)
            if existing is not None and existing != value:
                raise MassiveResponseDriftError(
                    "final authority lease contains conflicting empirical bindings"
                )
            by_path[value.components] = value
        return tuple(by_path[key] for key in sorted(by_path))

    def _retain_authority_snapshot_descriptors(
        self,
        snapshot: _AuthorityFilesystemSnapshot,
        *,
        require_generation_open: bool,
    ) -> tuple[tuple[int, ...], tuple[_AuthorityTargetFingerprint, tuple[str, ...]]]:
        """Retain every descriptor whose metadata is installed in the authority cache."""
        retained: list[int] = []
        directories: dict[str, int] = {}
        try:
            root_chain, root_binding = self._open_final_boundary_directory_chain(
                root_kind="private", components=()
            )
            retained.extend(root_chain)
            if tuple(root_binding) != snapshot.ancestry.components:
                raise MassiveResponseDriftError(
                    "private authority generation ancestry lost its snapshot binding"
                )
            directories[""] = root_chain[-1]
            directory_map = snapshot.directory_map()
            root_expected = directory_map.get("")
            if root_expected is None:
                raise MassiveResponseDriftError(
                    "private authority snapshot lost its generation root"
                )
            root_actual = self._authority_target_fingerprint_from_stat(os.fstat(root_chain[-1]))
            root_entries = tuple(sorted(os.listdir(root_chain[-1])))
            if (root_actual, root_entries) != root_expected:
                raise MassiveResponseDriftError(
                    "private authority generation root lost its snapshot binding"
                )

            for relative in sorted(
                (value for value in directory_map if value),
                key=lambda value: (value.count("/"), value),
            ):
                path = Path(relative)
                parent_relative = "" if path.parent == Path(".") else path.parent.as_posix()
                parent = directories.get(parent_relative)
                if parent is None:
                    raise MassiveResponseDriftError(
                        "private authority snapshot directory ancestry is incomplete"
                    )
                expected_fingerprint, expected_entries = directory_map[relative]
                named = self._authority_target_fingerprint_from_stat(
                    os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                )
                descriptor = os.open(
                    path.name,
                    os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=parent,
                )
                retained.append(descriptor)
                opened = self._authority_target_fingerprint_from_stat(os.fstat(descriptor))
                entries = tuple(sorted(os.listdir(descriptor)))
                if (
                    named != expected_fingerprint
                    or opened != expected_fingerprint
                    or entries != expected_entries
                ):
                    raise MassiveResponseDriftError(
                        "private authority directory lost its retained snapshot binding"
                    )
                directories[relative] = descriptor

            marker_names = {
                Path(_GENERATION_TOMBSTONE_PATH).name,
                Path(_GENERATION_INVALIDATION_INTENT_PATH).name,
            }
            state_expected = directory_map.get("state")
            if state_expected is None or (
                require_generation_open and marker_names.intersection(state_expected[1])
            ):
                raise MassiveResponseDriftError(
                    "private acquisition generation is permanently invalid"
                )

            targets = {**snapshot.target_map(), **snapshot.reserved_map()}
            journal_expected = targets.pop(_AUTHORITY_RECEIPT_ROOT, None)
            if journal_expected is not None:
                state_descriptor = directories.get("state")
                if state_descriptor is None:
                    raise MassiveResponseDriftError(
                        "private authority journal lost its state ancestry"
                    )
                journal_name = Path(_AUTHORITY_RECEIPT_ROOT).name
                named = self._authority_target_fingerprint_from_stat(
                    os.stat(journal_name, dir_fd=state_descriptor, follow_symlinks=False)
                )
                descriptor = os.open(
                    journal_name,
                    os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=state_descriptor,
                )
                retained.append(descriptor)
                if named != journal_expected or (
                    self._authority_target_fingerprint_from_stat(os.fstat(descriptor))
                    != journal_expected
                ):
                    raise MassiveResponseDriftError(
                        "private authority journal lost its retained snapshot binding"
                    )

            for relative, expected_fingerprint in sorted(targets.items()):
                path = Path(relative)
                parent_relative = "" if path.parent == Path(".") else path.parent.as_posix()
                parent = directories.get(parent_relative)
                if parent is None:
                    raise MassiveResponseDriftError(
                        "private authority target lost its snapshot directory"
                    )
                named = self._authority_target_fingerprint_from_stat(
                    os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                )
                descriptor = os.open(
                    path.name,
                    os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=parent,
                )
                retained.append(descriptor)
                status = os.fstat(descriptor)
                opened = self._authority_target_fingerprint_from_stat(status)
                if (
                    not stat.S_ISREG(status.st_mode)
                    or named != expected_fingerprint
                    or opened != expected_fingerprint
                ):
                    raise MassiveResponseDriftError(
                        "private authority target lost its retained snapshot binding"
                    )
            return tuple(retained), state_expected
        except BaseException:
            for descriptor in reversed(retained):
                try:
                    os.close(descriptor)
                except OSError:
                    pass
            raise

    def _capture_final_boundary_lease(
        self, spec: _FinalBoundaryLeaseSpec
    ) -> _FinalBoundaryLeaseCapture:
        """Capture one complete binding while retaining every bounded authority descriptor."""
        descriptors: list[int] = []
        descriptor_bindings: list[tuple[int, _AuthorityTargetFingerprint, str]] = []
        temporary_descriptors: list[int] = []
        marker_names = {
            Path(_GENERATION_TOMBSTONE_PATH).name,
            Path(_GENERATION_INVALIDATION_INTENT_PATH).name,
        }
        files = self._normalized_final_boundary_files(spec.files)
        claims = self._normalized_empirical_claims(spec.empirical_claims)
        try:
            ancestry_before = self._bundle_ancestry_binding()
            parent_descriptor = getattr(self._parent_bundle_lock_state.local, "descriptor", None)
            root_descriptor = getattr(self._bundle_lock_state.local, "descriptor", None)
            if type(parent_descriptor) is not int or type(root_descriptor) is not int:
                raise MassiveAcquisitionError("final authority lease lost its root descriptors")
            retained_parent = os.dup(parent_descriptor)
            retained_root = os.dup(root_descriptor)
            descriptors.extend((retained_parent, retained_root))
            descriptor_bindings.extend(
                (
                    (retained_parent, ancestry_before.parent, "private authority parent"),
                    (retained_root, ancestry_before.root, "private authority root"),
                )
            )

            state_chain, state_binding = self._open_final_boundary_directory_chain(
                root_kind="private", components=("state",)
            )
            descriptors.extend(state_chain)
            for descriptor, (_, fingerprint) in zip(state_chain[1:], state_binding, strict=True):
                descriptor_bindings.append(
                    (descriptor, fingerprint, "private authority generation/state ancestry")
                )
            state_descriptor = state_chain[-1]
            state_entries = tuple(sorted(os.listdir(state_descriptor)))
            if spec.require_generation_open and marker_names.intersection(state_entries):
                raise MassiveResponseDriftError(
                    "private acquisition generation is permanently invalid"
                )

            authority_snapshot: _AuthorityFilesystemSnapshot | None = None
            journal_fingerprint: _AuthorityTargetFingerprint | None = None
            if spec.validate_authority:
                authority_snapshot = self._capture_final_authority_snapshot()
                if spec.authority is None:
                    if (
                        authority_snapshot.target_map()
                        or authority_snapshot.reserved_map().get(_AUTHORITY_GUARD_PATH) is not None
                    ):
                        raise MassiveResponseDriftError(
                            "private authority appeared before final authority"
                        )
                else:
                    if authority_snapshot != spec.authority.snapshot:
                        raise MassiveResponseDriftError(
                            "private authority filesystem changed before final authority"
                        )
                    if authority_snapshot.target_map() != dict(spec.authority.targets):
                        raise MassiveResponseDriftError(
                            "private authority targets changed before final authority"
                        )
                    if (
                        authority_snapshot.reserved_map().get(_AUTHORITY_GUARD_PATH)
                        != spec.authority.control_binding
                    ):
                        raise MassiveResponseDriftError(
                            "private authority control lost its final snapshot binding"
                        )
                    journal_fingerprint = authority_snapshot.reserved_map().get(
                        _AUTHORITY_RECEIPT_ROOT
                    )
                    if journal_fingerprint is not None:
                        journal_chain, journal_binding = self._open_final_boundary_directory_chain(
                            root_kind="private",
                            components=tuple(Path(_AUTHORITY_RECEIPT_ROOT).parts),
                        )
                        descriptors.extend(journal_chain)
                        for descriptor, (_, fingerprint) in zip(
                            journal_chain[1:], journal_binding, strict=True
                        ):
                            descriptor_bindings.append(
                                (descriptor, fingerprint, "private authority journal ancestry")
                            )
                        if (
                            self._authority_target_fingerprint_from_stat(
                                os.fstat(journal_chain[-1])
                            )
                            != journal_fingerprint
                        ):
                            raise MassiveResponseDriftError(
                                "private authority journal lost its final snapshot binding"
                            )
                    if spec.journal_anchor_descriptor is not None:
                        if journal_fingerprint is None or (
                            self._authority_target_fingerprint_from_stat(
                                os.fstat(spec.journal_anchor_descriptor)
                            )
                            != journal_fingerprint
                        ):
                            raise MassiveResponseDriftError(
                                "private authority append descriptor lost its canonical journal"
                            )
                        descriptor_bindings.append(
                            (
                                spec.journal_anchor_descriptor,
                                journal_fingerprint,
                                "private authority append descriptor",
                            )
                        )
            elif spec.authority is not None or spec.journal_anchor_descriptor is not None:
                raise MassiveResponseDriftError(
                    "final authority lease has an inconsistent authority specification"
                )

            actual_files: list[
                tuple[str, tuple[str, ...], str, _AuthorityTargetFingerprint, str]
            ] = []
            retained_file_descriptors: dict[tuple[str, tuple[str, ...], str], int] = {}
            retained_file_parents: dict[
                tuple[str, tuple[str, ...], str],
                tuple[tuple[str, _AuthorityTargetFingerprint], ...],
            ] = {}
            for expected_file in files:
                parent_chain, parent_binding = self._open_final_boundary_directory_chain(
                    root_kind=expected_file.root_kind,
                    components=expected_file.parent_components,
                )
                descriptors.extend(parent_chain)
                for descriptor, (_, fingerprint) in zip(
                    parent_chain[1:], parent_binding, strict=True
                ):
                    descriptor_bindings.append(
                        (descriptor, fingerprint, f"{expected_file.label} ancestry")
                    )
                descriptor, fingerprint, digest = self._open_final_boundary_file(
                    parent_chain[-1], expected_file
                )
                descriptors.append(descriptor)
                descriptor_bindings.append((descriptor, fingerprint, expected_file.label))
                key = (
                    expected_file.root_kind,
                    expected_file.parent_components,
                    expected_file.name,
                )
                retained_file_descriptors[key] = descriptor
                retained_file_parents[key] = parent_binding
                actual_files.append((*key, fingerprint, digest))

            actual_claims: list[_EmpiricalClaimBinding] = []
            retained_claims: dict[
                tuple[str, ...], tuple[int, tuple[tuple[str, _AuthorityTargetFingerprint], ...]]
            ] = {}
            for expected_claim in claims:
                claim_chain, claim_binding = self._open_final_boundary_directory_chain(
                    root_kind="storage", components=expected_claim.components
                )
                descriptors.extend(claim_chain)
                for descriptor, (_, fingerprint) in zip(
                    claim_chain[1:], claim_binding, strict=True
                ):
                    descriptor_bindings.append(
                        (descriptor, fingerprint, "durable empirical claim ancestry")
                    )
                claim_descriptor = claim_chain[-1]
                claim_fingerprint = self._authority_target_fingerprint_from_stat(
                    os.fstat(claim_descriptor)
                )
                if (
                    not self._same_authority_directory_ancestry(
                        expected_claim.ancestry, claim_binding
                    )
                    or claim_fingerprint != expected_claim.directory
                    or tuple(sorted(os.listdir(claim_descriptor))) != expected_claim.entries
                ):
                    raise MassiveResponseDriftError(
                        "durable empirical claim lost its final canonical binding"
                    )
                record_expected = _FinalBoundaryFileExpectation(
                    "storage",
                    expected_claim.components,
                    "record.json",
                    expected_claim.record,
                    sha256(expected_claim.content).hexdigest(),
                    "durable empirical claim record",
                )
                record_descriptor, record_fingerprint, _ = self._open_final_boundary_file(
                    claim_descriptor, record_expected
                )
                descriptors.append(record_descriptor)
                descriptor_bindings.append(
                    (record_descriptor, record_fingerprint, "durable empirical claim record")
                )
                retained_claims[expected_claim.components] = (claim_descriptor, claim_binding)
                actual_claims.append(
                    _EmpiricalClaimBinding(
                        expected_claim.components,
                        claim_binding,
                        claim_fingerprint,
                        record_fingerprint,
                        expected_claim.content,
                        expected_claim.entries,
                    )
                )

            # Preliminary reads are deliberately discarded. The following closure phase freshly
            # opens every canonical object, retains those exact descriptors through the callback,
            # and is the final filesystem operation performed by this capture.
            for descriptor in reversed(descriptors):
                os.close(descriptor)
            descriptors.clear()
            descriptor_bindings.clear()
            retained_file_descriptors.clear()
            retained_file_parents.clear()
            retained_claims.clear()

            final_ancestry = self._bundle_ancestry_binding()
            if final_ancestry != ancestry_before:
                raise MassiveResponseDriftError(
                    "private authority ancestry changed before final lease closure"
                )
            parent_descriptor = getattr(self._parent_bundle_lock_state.local, "descriptor", None)
            root_descriptor = getattr(self._bundle_lock_state.local, "descriptor", None)
            if type(parent_descriptor) is not int or type(root_descriptor) is not int:
                raise MassiveAcquisitionError("final authority lease lost its root descriptors")
            descriptors.extend((os.dup(parent_descriptor), os.dup(root_descriptor)))

            final_snapshot: _AuthorityFilesystemSnapshot | None = None
            journal_fingerprint = None
            if spec.validate_authority:
                final_snapshot = self._capture_final_authority_snapshot()
                if spec.authority is None:
                    if (
                        final_snapshot.target_map()
                        or final_snapshot.reserved_map().get(_AUTHORITY_GUARD_PATH) is not None
                    ):
                        raise MassiveResponseDriftError(
                            "private authority appeared before final lease closure"
                        )
                elif (
                    final_snapshot != spec.authority.snapshot
                    or final_snapshot.target_map() != dict(spec.authority.targets)
                    or final_snapshot.reserved_map().get(_AUTHORITY_GUARD_PATH)
                    != spec.authority.control_binding
                ):
                    raise MassiveResponseDriftError(
                        "private authority snapshot changed before final lease closure"
                    )
                snapshot_descriptors, snapshot_state = self._retain_authority_snapshot_descriptors(
                    final_snapshot,
                    require_generation_open=spec.require_generation_open,
                )
                descriptors.extend(snapshot_descriptors)
                journal_fingerprint = final_snapshot.reserved_map().get(_AUTHORITY_RECEIPT_ROOT)
                if spec.journal_anchor_descriptor is not None and (
                    journal_fingerprint is None
                    or self._authority_target_fingerprint_from_stat(
                        os.fstat(spec.journal_anchor_descriptor)
                    )
                    != journal_fingerprint
                ):
                    raise MassiveResponseDriftError(
                        "private authority append descriptor lost its canonical journal"
                    )
            else:
                snapshot_state = None

            final_directories: list[
                tuple[
                    str,
                    tuple[str, ...],
                    tuple[tuple[str, _AuthorityTargetFingerprint], ...],
                ]
            ] = []
            final_files: list[
                tuple[str, tuple[str, ...], str, _AuthorityTargetFingerprint, str]
            ] = []
            for expected_file in files:
                parent_chain, parent_binding = self._open_final_boundary_directory_chain(
                    root_kind=expected_file.root_kind,
                    components=expected_file.parent_components,
                )
                descriptors.extend(parent_chain)
                descriptor, fingerprint, digest = self._open_final_boundary_file(
                    parent_chain[-1], expected_file
                )
                descriptors.append(descriptor)
                final_directories.append(
                    (expected_file.root_kind, expected_file.parent_components, parent_binding)
                )
                final_files.append(
                    (
                        expected_file.root_kind,
                        expected_file.parent_components,
                        expected_file.name,
                        fingerprint,
                        digest,
                    )
                )

            final_claims: list[_EmpiricalClaimBinding] = []
            for expected_claim in claims:
                claim_chain, claim_binding = self._open_final_boundary_directory_chain(
                    root_kind="storage", components=expected_claim.components
                )
                descriptors.extend(claim_chain)
                claim_descriptor = claim_chain[-1]
                claim_fingerprint = self._authority_target_fingerprint_from_stat(
                    os.fstat(claim_descriptor)
                )
                if (
                    not self._same_authority_directory_ancestry(
                        expected_claim.ancestry, claim_binding
                    )
                    or claim_fingerprint != expected_claim.directory
                    or tuple(sorted(os.listdir(claim_descriptor))) != expected_claim.entries
                ):
                    raise MassiveResponseDriftError(
                        "durable empirical claim lost its final lease binding"
                    )
                record_expected = _FinalBoundaryFileExpectation(
                    "storage",
                    expected_claim.components,
                    "record.json",
                    expected_claim.record,
                    sha256(expected_claim.content).hexdigest(),
                    "durable empirical claim record",
                )
                record_descriptor, record_fingerprint, _ = self._open_final_boundary_file(
                    claim_descriptor, record_expected
                )
                descriptors.append(record_descriptor)
                final_directories.append(("storage", expected_claim.components, claim_binding))
                final_claims.append(
                    _EmpiricalClaimBinding(
                        expected_claim.components,
                        claim_binding,
                        claim_fingerprint,
                        record_fingerprint,
                        expected_claim.content,
                        expected_claim.entries,
                    )
                )

            state_chain, state_binding = self._open_final_boundary_directory_chain(
                root_kind="private", components=("state",)
            )
            descriptors.extend(state_chain)
            state_descriptor = state_chain[-1]
            final_state = (
                self._authority_target_fingerprint_from_stat(os.fstat(state_descriptor)),
                tuple(sorted(os.listdir(state_descriptor))),
            )
            if snapshot_state is not None and final_state != snapshot_state:
                raise MassiveResponseDriftError(
                    "private acquisition generation changed during final lease closure"
                )
            if spec.require_generation_open and marker_names.intersection(final_state[1]):
                raise MassiveResponseDriftError(
                    "private acquisition generation is permanently invalid"
                )
            final_directories.append(("private", ("state",), state_binding))

            # No filesystem operation may be added between this return and authority_action.
            binding = _FinalBoundaryLeaseBinding(
                final_ancestry,
                final_state,
                final_snapshot,
                journal_fingerprint,
                tuple(sorted(set(final_directories))),
                tuple(final_files),
                tuple(final_claims),
            )
            return _FinalBoundaryLeaseCapture(binding, tuple(descriptors))
        except BaseException:
            for descriptor in reversed(temporary_descriptors):
                try:
                    os.close(descriptor)
                except OSError:
                    pass
            for descriptor in reversed(descriptors):
                try:
                    os.close(descriptor)
                except OSError:
                    pass
            raise

    def _execute_after_converged_final_boundary_lease(
        self,
        spec: _FinalBoundaryLeaseSpec,
        authority_action: Callable[[_FinalBoundaryLeaseCapture], _LeaseResultT],
    ) -> _LeaseResultT:
        """Run the sole authority-producing action after two exact, non-retried captures."""
        first = self._capture_final_boundary_lease(spec)
        try:
            first_binding = first.binding
        finally:
            first.close()
        second = self._capture_final_boundary_lease(spec)
        try:
            if second.binding != first_binding:
                raise MassiveResponseDriftError(
                    "private authority final-boundary lease did not converge"
                )
            return authority_action(second)
        finally:
            second.close()

    def _authority_final_boundary_spec(
        self,
        result: _AuthorityValidationResult | None,
        *,
        journal_anchor_descriptor: int | None = None,
        files: tuple[_FinalBoundaryFileExpectation, ...] = (),
    ) -> _FinalBoundaryLeaseSpec:
        values = list(files)
        if result is not None and result.control_binding is not None:
            control_path = Path(_AUTHORITY_GUARD_PATH)
            values.append(
                _FinalBoundaryFileExpectation(
                    "private",
                    tuple(control_path.parent.parts),
                    control_path.name,
                    result.control_binding,
                    sha256(self._authority_control_content(result.control)).hexdigest(),
                    "private authority compact control",
                )
            )
        return _FinalBoundaryLeaseSpec(
            True,
            result,
            True,
            journal_anchor_descriptor,
            tuple(values),
        )

    @staticmethod
    def _final_boundary_private_file(
        relative: str,
        fingerprint: _AuthorityTargetFingerprint,
        content_sha256: str,
        *,
        label: str,
    ) -> _FinalBoundaryFileExpectation:
        path = Path(relative)
        return _FinalBoundaryFileExpectation(
            "private",
            () if path.parent == Path(".") else tuple(path.parent.parts),
            path.name,
            fingerprint,
            content_sha256,
            label,
        )

    @staticmethod
    def _prepare_authority_cache(
        result: _AuthorityValidationResult,
        *,
        appended_receipts: tuple[_AuthorityReceipt, ...] = (),
    ) -> _PreparedAuthorityCache:
        return _PreparedAuthorityCache(
            (
                None
                if result.reconstructed_receipts is None
                else list(result.reconstructed_receipts)
            ),
            appended_receipts,
            dict(result.latest),
            dict(result.targets),
            result.control,
            result.control_binding,
            result.snapshot,
        )

    def _install_prepared_authority_cache(self, prepared: _PreparedAuthorityCache) -> None:
        if prepared.replacement_receipts is not None:
            self._verified_authority_receipts = prepared.replacement_receipts
        elif prepared.appended_receipts:
            self._verified_authority_receipts.extend(prepared.appended_receipts)
        self._verified_authority_latest = prepared.latest
        self._verified_authority_targets = prepared.targets
        self._verified_authority_control = prepared.control
        self._verified_authority_control_binding = prepared.control_binding
        self._verified_authority_snapshot = prepared.snapshot

    @staticmethod
    def _authority_mutable_directory_entries(
        targets: set[str],
    ) -> dict[str, frozenset[str]]:
        additions: dict[str, set[str]] = {"state": {_AUTHORITY_RECEIPT_ROOT.split("/")[-1]}}
        for relative in targets:
            components = relative.split("/")
            for index, component in enumerate(components):
                parent = "/".join(components[:index])
                additions.setdefault(parent, set()).add(component)
        return {relative: frozenset(names) for relative, names in additions.items()}

    @staticmethod
    def _same_authority_ancestry_identity(
        before: _AuthorityAncestryBinding, after: _AuthorityAncestryBinding
    ) -> bool:
        return (
            MassiveHttpsClient._same_authority_target_identity(before.parent, after.parent)
            and MassiveHttpsClient._same_authority_target_identity(before.root, after.root)
            and len(before.components) == len(after.components)
            and all(
                before_name == after_name
                and MassiveHttpsClient._same_authority_target_identity(before_value, after_value)
                for (before_name, before_value), (after_name, after_value) in zip(
                    before.components, after.components, strict=True
                )
            )
        )

    @staticmethod
    def _staged_empty_directory_entries(
        before: _AuthorityFilesystemSnapshot,
        after: _AuthorityFilesystemSnapshot,
    ) -> dict[str, frozenset[str]]:
        before_directories = before.directory_map()
        after_directories = after.directory_map()
        new_directories = set(after_directories) - set(before_directories)
        additions: dict[str, set[str]] = {}
        for relative in new_directories:
            _, names = after_directories[relative]
            for name in names:
                child = f"{relative}/{name}" if relative else name
                if child not in new_directories:
                    raise MassiveResponseDriftError(
                        "private authority staging directory contains an unreceipted object"
                    )
            additions[relative] = set(names)
            path = Path(relative)
            parent = "" if path.parent == Path(".") else path.parent.as_posix()
            additions.setdefault(parent, set()).add(path.name)
        return {relative: frozenset(names) for relative, names in additions.items()}

    @staticmethod
    def _require_authority_snapshot_continuity(
        before: _AuthorityFilesystemSnapshot,
        after: _AuthorityFilesystemSnapshot,
        *,
        mutable_directory_entries: Mapping[str, frozenset[str]],
        mutable_targets: set[str],
        mutable_reserved: set[str],
    ) -> None:
        if not MassiveHttpsClient._same_authority_ancestry_identity(
            before.ancestry, after.ancestry
        ):
            raise MassiveResponseDriftError(
                "private authority ancestry changed across the transaction"
            )
        before_directories = before.directory_map()
        after_directories = after.directory_map()
        allowed_new_directories = set(mutable_directory_entries) - set(before_directories)
        if set(after_directories) != set(before_directories) | allowed_new_directories:
            raise MassiveResponseDriftError(
                "private authority directory set changed outside the transaction"
            )
        for relative, after_value in after_directories.items():
            before_value = before_directories.get(relative)
            additions = mutable_directory_entries.get(relative)
            if before_value is None:
                if additions is None or set(after_value[1]) != set(additions):
                    raise MassiveResponseDriftError(
                        "private authority directory appeared outside the transaction"
                    )
                continue
            if additions is None:
                if after_value != before_value:
                    raise MassiveResponseDriftError(
                        "private authority directory binding changed outside the transaction"
                    )
                continue
            if not MassiveHttpsClient._same_authority_target_identity(
                before_value[0], after_value[0]
            ):
                raise MassiveResponseDriftError(
                    "private authority mutable directory lost its inode binding"
                )
            if set(after_value[1]) != set(before_value[1]) | set(additions):
                raise MassiveResponseDriftError(
                    "private authority directory entries changed outside the transaction"
                )
        before_targets = before.target_map()
        after_targets = after.target_map()
        for relative, fingerprint in before_targets.items():
            if relative not in mutable_targets and after_targets.get(relative) != fingerprint:
                raise MassiveResponseDriftError(
                    "private authority target binding changed outside the transaction"
                )
        before_reserved = before.reserved_map()
        after_reserved = after.reserved_map()
        if set(after_reserved) != set(before_reserved) | (mutable_reserved & set(after_reserved)):
            raise MassiveResponseDriftError(
                "private authority control or invalidation state changed across the transaction"
            )
        for relative, fingerprint in before_reserved.items():
            if relative not in mutable_reserved and after_reserved[relative] != fingerprint:
                raise MassiveResponseDriftError(
                    "private authority reserved binding changed across the transaction"
                )
            if (
                relative == _AUTHORITY_RECEIPT_ROOT
                and relative in mutable_reserved
                and not MassiveHttpsClient._same_authority_target_identity(
                    fingerprint, after_reserved[relative]
                )
            ):
                raise MassiveResponseDriftError(
                    "private authority receipt journal lost its inode binding"
                )

    def _authority_state_fingerprints(self) -> dict[str, _AuthorityTargetFingerprint]:
        return self._converged_authority_filesystem_snapshot().target_map()

    def _authority_state_files(self) -> set[str]:
        return set(self._authority_state_fingerprints())

    def _read_verified_authority_receipt_chain(
        self, *, expected_count: int, expected_head_sha256: str
    ) -> tuple[_AuthorityReceipt, ...]:
        """Reconstruct and verify the immutable journal against a compact durable head.

        This is the trust-boundary verifier used before any compact control may be accepted.
        It rejects missing, extra, reordered, malformed, substituted, or hash-inconsistent
        receipt files and proves the exact predecessor chain through the advertised head.
        """
        if expected_count < 0:
            raise MassiveResponseDriftError("private authority receipt count is invalid")
        try:
            root_descriptor, root_binding = self._open_bound_private_directory(
                Path(_AUTHORITY_RECEIPT_ROOT)
            )
        except FileNotFoundError:
            self._bundle_ancestry_binding()
            if expected_count != 0:
                raise MassiveResponseDriftError(
                    "private authority receipt journal is missing"
                ) from None
            if expected_head_sha256 != self._authority_genesis_head():
                raise MassiveResponseDriftError(
                    "empty private authority head is inconsistent"
                ) from None
            return ()
        try:
            root_fingerprint = self._authority_target_fingerprint_from_stat(
                os.fstat(root_descriptor)
            )
            entries = tuple(os.listdir(root_descriptor))
            if len(entries) != expected_count:
                raise MassiveResponseDriftError(
                    "private authority receipt journal does not match the durable count"
                )
            by_sequence: dict[int, _AuthorityReceipt] = {}
            entry_fingerprints: dict[str, _AuthorityTargetFingerprint] = {}
            for name in entries:
                match = re.fullmatch(
                    r"receipt-(?P<sequence>\d{8})-(?P<digest>[0-9a-f]{64})\.json", name
                )
                if match is None:
                    raise MassiveResponseDriftError(
                        "private authority receipt journal filename is invalid"
                    )
                named_before = os.stat(name, dir_fd=root_descriptor, follow_symlinks=False)
                if not stat.S_ISREG(named_before.st_mode):
                    raise MassiveResponseDriftError(
                        "private authority receipt journal does not match the durable count"
                    )
                descriptor = os.open(
                    name,
                    os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=root_descriptor,
                )
                try:
                    opened_before = os.fstat(descriptor)
                    if not stat.S_ISREG(opened_before.st_mode) or (
                        opened_before.st_dev,
                        opened_before.st_ino,
                    ) != (named_before.st_dev, named_before.st_ino):
                        raise MassiveResponseDriftError(
                            "private authority receipt journal entry changed during validation"
                        )
                    with os.fdopen(os.dup(descriptor), "rb", closefd=True) as handle:
                        content = handle.read()
                    opened_after = os.fstat(descriptor)
                    named_after = os.stat(name, dir_fd=root_descriptor, follow_symlinks=False)
                    if self._authority_target_fingerprint_from_stat(
                        opened_before
                    ) != self._authority_target_fingerprint_from_stat(opened_after) or (
                        named_after.st_dev,
                        named_after.st_ino,
                    ) != (opened_after.st_dev, opened_after.st_ino):
                        raise MassiveResponseDriftError(
                            "private authority receipt journal entry changed during validation"
                        )
                finally:
                    os.close(descriptor)
                sequence = int(match.group("sequence"))
                try:
                    value = json.loads(
                        content,
                        object_pairs_hook=_reject_duplicate_private_keys,
                        parse_constant=_reject_nonfinite_private_number,
                    )
                    receipt = _strict_authority_receipt(
                        value, expected_generation=self._generation_id
                    )
                except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as error:
                    raise MassiveResponseDriftError(
                        "private authority receipt journal entry is malformed"
                    ) from error
                if (
                    sequence in by_sequence
                    or receipt.control_sequence != sequence
                    or receipt.receipt_sha256 != match.group("digest")
                    or content != self._canonical_json_bytes(_authority_receipt_dict(receipt))
                ):
                    raise MassiveResponseDriftError(
                        "private authority receipt journal entry is inconsistent"
                    )
                by_sequence[sequence] = receipt
                entry_fingerprints[name] = self._authority_target_fingerprint_from_stat(
                    opened_after
                )
            if set(by_sequence) != set(range(1, expected_count + 1)):
                raise MassiveResponseDriftError(
                    "private authority receipt journal sequence is incomplete"
                )
            predecessor = self._authority_genesis_head()
            receipts: list[_AuthorityReceipt] = []
            for sequence in range(1, expected_count + 1):
                receipt = by_sequence[sequence]
                if receipt.predecessor_sha256 != predecessor:
                    raise MassiveResponseDriftError(
                        "private authority receipt predecessor chain is inconsistent"
                    )
                receipts.append(receipt)
                predecessor = receipt.receipt_sha256
            if predecessor != expected_head_sha256:
                raise MassiveResponseDriftError(
                    "private authority receipt journal head is inconsistent"
                )
            final_entries = tuple(os.listdir(root_descriptor))
            if len(final_entries) != len(entries) or set(final_entries) != set(entries):
                raise MassiveResponseDriftError(
                    "private authority receipt journal changed during validation"
                )
            for name, expected_fingerprint in entry_fingerprints.items():
                named_final = os.stat(name, dir_fd=root_descriptor, follow_symlinks=False)
                if (
                    not stat.S_ISREG(named_final.st_mode)
                    or self._authority_target_fingerprint_from_stat(named_final)
                    != expected_fingerprint
                ):
                    raise MassiveResponseDriftError(
                        "private authority receipt journal entry changed during validation"
                    )
            if (
                self._authority_target_fingerprint_from_stat(os.fstat(root_descriptor))
                != root_fingerprint
            ):
                raise MassiveResponseDriftError(
                    "private authority receipt journal changed during validation"
                )
            self._revalidate_private_directory_binding(Path(_AUTHORITY_RECEIPT_ROOT), root_binding)
            self._bundle_ancestry_binding()
            return tuple(receipts)
        finally:
            os.close(root_descriptor)

    def _read_bound_authority_control_direct(
        self,
    ) -> tuple[_AuthorityControl, _AuthorityTargetFingerprint] | None:
        persisted = self._read_optional_private_file(_AUTHORITY_GUARD_PATH)
        if persisted is None:
            return None
        try:
            value = json.loads(
                persisted.content,
                object_pairs_hook=_reject_duplicate_private_keys,
                parse_constant=_reject_nonfinite_private_number,
            )
            return (
                _strict_authority_control(value, expected_generation=self._generation_id),
                persisted.fingerprint,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as error:
            raise MassiveResponseDriftError(
                "private acquisition authority control is malformed or unreadable"
            ) from error

    def _read_authority_control_direct(self) -> _AuthorityControl | None:
        persisted = self._read_bound_authority_control_direct()
        return None if persisted is None else persisted[0]

    def _validate_authority_receipt_targets(
        self,
        control: _AuthorityControl,
        *,
        allow_incomplete_startup: bool = False,
        install_cache: bool = True,
    ) -> _AuthorityValidationResult:
        durable_control = self._read_bound_authority_control_direct()
        if durable_control is None:
            if control.receipt_count != 0 or self._active_authority_transaction is not None:
                raise MassiveResponseDriftError(
                    "private authority compact control disappeared during validation"
                )
        else:
            observed_control, _ = durable_control
            if self._active_authority_transaction is None:
                if observed_control != control:
                    raise MassiveResponseDriftError(
                        "private authority compact control changed during validation"
                    )
            elif (
                observed_control.phase != "DIRTY"
                or observed_control.receipt_count != control.receipt_count
                or observed_control.head_sha256 != control.head_sha256
                or observed_control.pending is None
                or observed_control.pending.receipt_sha256 != self._active_authority_transaction
            ):
                raise MassiveResponseDriftError(
                    "private authority DIRTY control changed during validation"
                )
        if (
            self._active_authority_transaction is None
            and self._verified_authority_control == control
            and (
                durable_control is None
                or durable_control[1] != self._verified_authority_control_binding
            )
        ):
            raise MassiveResponseDriftError(
                "private authority compact control lost its verified inode binding"
            )
        cache_hit = (
            self._verified_authority_control == control
            and len(self._verified_authority_receipts) == control.receipt_count
            and set(self._verified_authority_targets) == set(self._verified_authority_latest)
            and self._verified_authority_snapshot is not None
        )
        if cache_hit:
            # The immutable prefix and its protocol grammar were already verified.  The latest
            # target map is maintained as each suffix commits, so hot writes perform no work
            # proportional to historical receipt count.
            latest = self._verified_authority_latest
            protocol_tail = self._authority_protocol_tail(())
            self._validate_clock_receipt_pairs(protocol_tail)
            self._validate_startup_receipt_completions(
                protocol_tail, allow_final_incomplete=allow_incomplete_startup
            )
            reconstructed_receipts = None
        else:
            receipts = self._read_verified_authority_receipt_chain(
                expected_count=control.receipt_count,
                expected_head_sha256=control.head_sha256,
            )
            self._validate_clock_receipt_pairs(receipts)
            self._validate_startup_receipt_completions(
                receipts, allow_final_incomplete=allow_incomplete_startup
            )
            latest = {}
            for receipt in receipts:
                self._validate_authority_receipt_path_category(receipt)
                if receipt.target is not None:
                    latest[receipt.target] = receipt
            reconstructed_receipts = receipts
        initial_snapshot = self._capture_initial_authority_snapshot()
        if cache_hit:
            cached_snapshot = cast(_AuthorityFilesystemSnapshot, self._verified_authority_snapshot)
            mutable_directory_entries = (
                self._staged_empty_directory_entries(cached_snapshot, initial_snapshot)
                if self._active_authority_transaction is not None
                else {}
            )
            if self._active_authority_transaction is not None:
                mutable_directory_entries["state"] = frozenset(
                    mutable_directory_entries.get("state", frozenset())
                )
            self._require_authority_snapshot_continuity(
                cached_snapshot,
                initial_snapshot,
                mutable_directory_entries=mutable_directory_entries,
                mutable_targets=set(),
                mutable_reserved=(
                    {_AUTHORITY_GUARD_PATH}
                    if self._active_authority_transaction is not None
                    else set()
                ),
            )
        actual = initial_snapshot.target_map()
        if set(actual) != set(latest):
            raise MassiveResponseDriftError(
                "private authority targets do not match the complete receipt chain"
            )
        verified_targets: dict[str, _AuthorityTargetFingerprint] = {}
        for relative, receipt in latest.items():
            if cache_hit and actual[relative] == self._verified_authority_targets[relative]:
                verified_targets[relative] = actual[relative]
                continue
            verified_targets[relative] = self._verify_authority_receipt_target(relative, receipt)
        self._validate_checkpoint_receipt_cross_bindings(latest, verified_targets)
        final_snapshot = self._capture_final_authority_snapshot()
        if initial_snapshot != final_snapshot:
            raise MassiveResponseDriftError(
                "private authority filesystem changed before cache installation"
            )
        final_targets = final_snapshot.target_map()
        if final_targets != verified_targets:
            raise MassiveResponseDriftError(
                "private authority target binding changed before cache installation"
            )
        control_binding = None if durable_control is None else durable_control[1]
        final_control_binding = final_snapshot.reserved_map().get(_AUTHORITY_GUARD_PATH)
        if control_binding != final_control_binding:
            raise MassiveResponseDriftError(
                "private authority compact control differs from the final guard binding"
            )
        result = _AuthorityValidationResult(
            control,
            control_binding,
            reconstructed_receipts,
            tuple(sorted(latest.items())),
            tuple(sorted(final_targets.items())),
            final_snapshot,
        )
        if install_cache:
            prepared = self._prepare_authority_cache(result)
            lease_spec = self._authority_final_boundary_spec(result)
            self._execute_after_converged_final_boundary_lease(
                lease_spec,
                lambda _: self._install_prepared_authority_cache(prepared),
            )
        return result

    def _verify_authority_receipt_target(
        self, relative: str, receipt: _AuthorityReceipt
    ) -> _AuthorityTargetFingerprint:
        before = self._authority_target_fingerprint(relative)
        persisted = self._read_optional_private_file(relative)
        if persisted is None:
            raise MassiveResponseDriftError(
                "private authority target disappeared during receipt verification"
            )
        content = persisted.content
        after = self._authority_target_fingerprint(relative)
        if (
            before != persisted.fingerprint
            or persisted.fingerprint != after
            or sha256(content).hexdigest() != receipt.state_sha256
        ):
            raise MassiveResponseDriftError(
                "private authority target differs from its exact commit receipt"
            )
        expected = self._typed_authority_receipt_context(relative, content)
        if (
            receipt.request_id,
            receipt.semantic_label,
            receipt.sequence,
        ) != expected:
            raise MassiveResponseDriftError(
                "private authority receipt semantic binding is inconsistent"
            )
        return persisted.fingerprint

    def _authority_protocol_tail(
        self, appended: tuple[_AuthorityReceipt, ...]
    ) -> tuple[_AuthorityReceipt, ...]:
        """Return the bounded suffix needed for incremental receipt-protocol validation."""
        count = len(self._verified_authority_receipts)
        start = max(0, count - 6)
        existing_tail = tuple(
            self._verified_authority_receipts[index] for index in range(start, count)
        )
        return (*existing_tail, *appended)

    @staticmethod
    def _validate_clock_receipt_pairs(receipts: tuple[_AuthorityReceipt, ...]) -> None:
        for index, receipt in enumerate(receipts):
            if receipt.semantic_label != "clock_validation":
                continue
            paired = receipts[index + 1] if index + 1 < len(receipts) else None
            if (
                paired is None
                or paired.semantic_label != "acquisition_metrics"
                or paired.target != "state/acquisition-metrics.json"
                or paired.sequence != receipt.sequence
                or paired.predecessor_sha256 != receipt.receipt_sha256
            ):
                raise MassiveResponseDriftError(
                    "clock-validation receipt lacks exact paired schema-v8 progress authority"
                )

    @staticmethod
    def _validate_startup_receipt_completions(
        receipts: tuple[_AuthorityReceipt, ...], *, allow_final_incomplete: bool
    ) -> None:
        expected_initial = (
            "deadline_genesis",
            "deadline_head",
            "acquisition_metrics",
            "clock_validation",
            "acquisition_metrics",
        )
        startup_indexes = tuple(
            index
            for index, receipt in enumerate(receipts)
            if receipt.semantic_label == "startup_validation"
        )
        for position, index in enumerate(startup_indexes):
            end = (
                startup_indexes[position + 1]
                if position + 1 < len(startup_indexes)
                else len(receipts)
            )
            labels = tuple(receipt.semantic_label for receipt in receipts[index + 1 : end])
            complete = labels[: len(expected_initial)] == expected_initial
            if complete:
                continue
            if (
                allow_final_incomplete
                and position == len(startup_indexes) - 1
                and labels == expected_initial[:-2]
            ):
                continue
            raise MassiveResponseDriftError(
                "startup receipt lacks its exact post-receipt clock/progress completion"
            )

    def _validate_authority_receipt_path_category(self, receipt: _AuthorityReceipt) -> None:
        if receipt.generation != self._generation_id:
            raise MassiveResponseDriftError("private authority receipt generation is inconsistent")
        if receipt.target is None:
            if receipt.semantic_label == "startup_validation":
                expected_request_id = self._startup_validation_request_id
                expected_sequence = 0
            elif receipt.semantic_label == "clock_validation":
                expected_sequence = receipt.sequence
                expected_request_id = sha256(
                    (f"{self._generation_id}:clock-validation:{expected_sequence}").encode()
                ).hexdigest()
            else:
                raise MassiveResponseDriftError(
                    "private authority receipt has no typed target category"
                )
            if (
                receipt.request_id != expected_request_id
                or receipt.state_sha256 != expected_request_id
            ):
                raise MassiveResponseDriftError(
                    "private authority protocol receipt binding is inconsistent"
                )
            return
        target = receipt.target
        if target == "state/acquisition-metrics.json":
            expected_label = "acquisition_metrics"
        elif target == _DEADLINE_GENESIS_PATH:
            expected_label = "deadline_genesis"
        elif target == _DEADLINE_HEAD_PATH:
            expected_label = "deadline_head"
        elif target.startswith(f"{_DEADLINE_LINEAGE_ROOT}/ratchet-"):
            expected_label = "deadline_ratchet"
        elif target == "probe/provider-checkpoint.json":
            expected_label = receipt.semantic_label
            if expected_label not in _PROBE_ARTIFACT_LABELS | {"provider_checkpoint"}:
                raise MassiveResponseDriftError(
                    "private authority checkpoint receipt category is invalid"
                )
        elif target == "probe/horizon.json":
            expected_label = "probe_horizon"
        elif target == "final-summary.json":
            expected_label = "final_probe_summary"
        elif target.startswith("empirical/"):
            match = re.fullmatch(
                r"empirical/(?P<phase>selection|selected|holdout)/(?P<sequence>\d{3})\.json",
                target,
            )
            if (
                match is None
                or not receipt.semantic_label.startswith(f"{match.group('phase')}:")
                or receipt.sequence != int(match.group("sequence"))
            ):
                raise MassiveResponseDriftError(
                    "private authority empirical receipt category is invalid"
                )
            expected_label = receipt.semantic_label
        elif target == "probe/latest.json" or target.startswith("probe/reports/"):
            raise MassiveResponseDriftError(
                "private authority receipt targets an obsolete probe-report category"
            )
        elif target.startswith("raw/"):
            expected_label = "raw_artifact"
        elif target.startswith("manifests/"):
            expected_label = "artifact_manifest"
        elif target.startswith("state/"):
            raise MassiveResponseDriftError(
                "private authority receipt targets an unknown control-state category"
            )
        else:
            expected_label = "private_json"
        if receipt.semantic_label != expected_label:
            raise MassiveResponseDriftError(
                "private authority receipt path category is inconsistent"
            )

    def _typed_authority_receipt_context(
        self, relative: str, content: bytes
    ) -> tuple[str, str, int]:
        try:
            value = json.loads(
                content,
                object_pairs_hook=_reject_duplicate_private_keys,
                parse_constant=_reject_nonfinite_private_number,
            )
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            if relative.startswith("raw/"):
                value = None
            else:
                raise MassiveResponseDriftError(
                    "private authority target is not canonical typed JSON"
                ) from error
        if relative == "state/acquisition-metrics.json":
            try:
                metrics = _strict_metrics_state(value, expected_generation=self._generation_id)
            except (KeyError, TypeError, ValueError) as error:
                raise MassiveResponseDriftError(
                    "private authority metrics target is invalid"
                ) from error
            if content != self._canonical_json_bytes(value):
                raise MassiveResponseDriftError("private authority metrics target is not canonical")
            return self._global_metrics_request_id, "acquisition_metrics", metrics.sequence
        if relative == _DEADLINE_GENESIS_PATH:
            if type(value) is not dict or content != self._canonical_json_bytes(value):
                raise MassiveResponseDriftError("private authority deadline genesis is invalid")
            return sha256(content).hexdigest(), "deadline_genesis", 0
        if relative == _DEADLINE_HEAD_PATH:
            if type(value) is not dict or content != self._canonical_json_bytes(value):
                raise MassiveResponseDriftError("private authority deadline head is invalid")
            try:
                return (
                    _strict_sha256(value.get("head_sha256"), field_name="head_sha256"),
                    "deadline_head",
                    cast(int, value["ratchet_count"]),
                )
            except (KeyError, TypeError, ValueError) as error:
                raise MassiveResponseDriftError(
                    "private authority deadline head is invalid"
                ) from error
        if relative.startswith(f"{_DEADLINE_LINEAGE_ROOT}/ratchet-"):
            if type(value) is not dict or content != self._canonical_json_bytes(value):
                raise MassiveResponseDriftError("private authority deadline ratchet is invalid")
            try:
                return (
                    _strict_sha256(value.get("entry_sha256"), field_name="entry_sha256"),
                    "deadline_ratchet",
                    cast(int, value["sequence"]),
                )
            except (KeyError, TypeError, ValueError) as error:
                raise MassiveResponseDriftError(
                    "private authority deadline ratchet is invalid"
                ) from error
        if relative == "probe/provider-checkpoint.json":
            checkpoint = self._validated_provider_checkpoint(
                value, expected_bundle_id=None, require_clean=False
            )
            if content != self._canonical_json_bytes(checkpoint):
                raise MassiveResponseDriftError(
                    "private authority checkpoint target is not canonical"
                )
            return self._private_json_authority_context(relative, checkpoint, content)
        if relative == "probe/horizon.json":
            try:
                horizon = FrozenProbeHorizon.from_dict(value)
                horizon.validate_exact_semantics()
            except (TypeError, ValueError) as error:
                raise MassiveResponseDriftError(
                    "private authority horizon target is invalid"
                ) from error
            if content != horizon.canonical_bytes():
                raise MassiveResponseDriftError("private authority horizon target is not canonical")
            return horizon.state_sha256, "probe_horizon", 0
        if relative == "final-summary.json":
            if (
                type(value) is not dict
                or set(value)
                != {
                    "generation_id",
                    "request_id",
                    "schema_version",
                    "semantic_label",
                    "sequence",
                    "summary",
                    "summary_sha256",
                    "target_path",
                }
                or value.get("generation_id") != self._generation_id
                or value.get("schema_version") != 1
                or value.get("semantic_label") != "final_probe_summary"
                or value.get("target_path") != relative
                or type(value.get("sequence")) is not int
                or content != self._canonical_json_bytes(value)
            ):
                raise MassiveResponseDriftError("private authority final summary is invalid")
            summary_digest = sha256(self._canonical_json_bytes(value.get("summary"))).hexdigest()
            if (
                value.get("request_id") != summary_digest
                or value.get("summary_sha256") != summary_digest
            ):
                raise MassiveResponseDriftError(
                    "private authority final summary identity is invalid"
                )
            return summary_digest, "final_probe_summary", cast(int, value["sequence"])
        if relative.startswith("empirical/"):
            match = re.fullmatch(
                r"empirical/(?P<phase>selection|selected|holdout)/(?P<sequence>\d{3})\.json",
                relative,
            )
            if (
                match is None
                or type(value) is not dict
                or set(value)
                != {
                    "generation_id",
                    "request_id",
                    "schema_version",
                    "semantic_label",
                    "sequence",
                    "target_path",
                    "value",
                }
                or value.get("generation_id") != self._generation_id
                or value.get("schema_version") != 1
                or value.get("target_path") != relative
                or value.get("sequence") != int(match.group("sequence"))
                or type(value.get("semantic_label")) is not str
                or not cast(str, value["semantic_label"]).startswith(f"{match.group('phase')}:")
                or content != self._canonical_json_bytes(value)
            ):
                raise MassiveResponseDriftError("private authority empirical artifact is invalid")
            expected_request_id = sha256(
                self._canonical_json_bytes(
                    {
                        "generation_id": self._generation_id,
                        "semantic_label": value["semantic_label"],
                        "sequence": value["sequence"],
                        "target_path": relative,
                    }
                )
            ).hexdigest()
            if value.get("request_id") != expected_request_id:
                raise MassiveResponseDriftError(
                    "private authority empirical artifact identity is invalid"
                )
            return (
                expected_request_id,
                cast(str, value["semantic_label"]),
                cast(int, value["sequence"]),
            )
        if relative.startswith("raw/"):
            components = relative.split("/")
            if (
                len(components) != 4
                or components[1] != components[2][:2]
                or components[3] != f"{sha256(content).hexdigest()}.json"
            ):
                raise MassiveResponseDriftError("private authority raw target identity is invalid")
            return _strict_sha256(components[2], field_name="raw request_id"), "raw_artifact", 0
        if relative.startswith("manifests/"):
            artifact, request = self._decode_manifest(value)
            expected = (
                f"manifests/{request.request_id[:2]}/{request.request_id}/"
                f"{artifact.content_sha256}.json"
            )
            if relative != expected or content != self._canonical_json_bytes(value):
                raise MassiveResponseDriftError(
                    "private authority manifest target identity is invalid"
                )
            return request.request_id, "artifact_manifest", 0
        if relative == "probe/latest.json" or relative.startswith("probe/reports/"):
            raise MassiveResponseDriftError(
                "obsolete probe-report targets have no receipt authority"
            )
        if content != self._canonical_json_bytes(value):
            raise MassiveResponseDriftError("private authority JSON target is not canonical")
        return (
            sha256(f"{self._generation_id}:{relative}".encode()).hexdigest(),
            "private_json",
            0,
        )

    def _validate_checkpoint_receipt_cross_bindings(
        self,
        latest: Mapping[str, _AuthorityReceipt],
        verified_targets: Mapping[str, _AuthorityTargetFingerprint],
    ) -> None:
        checkpoint_receipt = latest.get("probe/provider-checkpoint.json")
        if checkpoint_receipt is None:
            return
        persisted = self._read_optional_private_file("probe/provider-checkpoint.json")
        if persisted is None or persisted.fingerprint != verified_targets.get(
            "probe/provider-checkpoint.json"
        ):
            raise MassiveResponseDriftError(
                "private checkpoint descriptor read lost its verified target binding"
            )
        try:
            checkpoint_value = json.loads(
                persisted.content,
                object_pairs_hook=_reject_duplicate_private_keys,
                parse_constant=_reject_nonfinite_private_number,
            )
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise MassiveResponseDriftError(
                "private provider checkpoint is not strict JSON"
            ) from error
        checkpoint = self._validated_provider_checkpoint(
            checkpoint_value, expected_bundle_id=None, require_clean=False
        )
        artifacts = cast(dict[str, object], checkpoint["artifacts"])
        for label, raw_artifact in artifacts.items():
            artifact = AcquiredArtifact.from_dict(raw_artifact)
            raw_target = artifact.relative_path
            manifest_target = (
                f"manifests/{artifact.request_id[:2]}/{artifact.request_id}/"
                f"{artifact.content_sha256}.json"
            )
            raw_receipt = latest.get(raw_target)
            manifest_receipt = latest.get(manifest_target)
            if (
                raw_receipt is None
                or manifest_receipt is None
                or raw_receipt.request_id != artifact.request_id
                or raw_receipt.semantic_label != "raw_artifact"
                or raw_receipt.sequence != 0
                or manifest_receipt.request_id != artifact.request_id
                or manifest_receipt.semantic_label != "artifact_manifest"
                or manifest_receipt.sequence != 0
                or label not in _PROBE_ARTIFACT_LABELS
            ):
                raise MassiveResponseDriftError(
                    "private checkpoint lacks exact raw and manifest receipt bindings"
                )

    def _load_authority_control_transition_base_locked(self) -> _AuthorityControl:
        """Load only enough structure to preserve the chain before writing DIRTY.

        A malformed or residual control is already durable invalidation evidence. Exact target
        validation intentionally happens only after the next DIRTY state is durable, so a startup
        validation failure cannot leave a previously clean receipt as apparent restart authority.
        """
        persisted = self._read_bound_authority_control_direct()
        if persisted is None:
            if self._verified_authority_control is not None:
                self._invalidate_authority_generation(
                    "private authority compact control disappeared after verification"
                )
            return _AuthorityControl("RECEIPT", 0, None, self._authority_genesis_head())
        control, binding = persisted
        if control.phase != "RECEIPT" or control.pending is not None:
            self._invalidate_authority_generation(
                "residual dirty authority control permanently invalidates its generation"
            )
        if self._verified_authority_control is not None:
            if (
                control != self._verified_authority_control
                or binding != self._verified_authority_control_binding
            ):
                self._invalidate_authority_generation(
                    "private authority compact control diverged from the verified process head"
                )
        return control

    def _require_generation_open(self) -> None:
        state, state_binding = self._open_bound_private_directory(Path("state"))
        try:
            before = self._authority_target_fingerprint_from_stat(os.fstat(state))
            names = tuple(sorted(os.listdir(state)))
            after = self._authority_target_fingerprint_from_stat(os.fstat(state))
            if before != after or tuple(sorted(os.listdir(state))) != names:
                raise MassiveResponseDriftError(
                    "private acquisition generation state did not converge"
                )
        finally:
            os.close(state)
        marker_names = {
            Path(_GENERATION_TOMBSTONE_PATH).name,
            Path(_GENERATION_INVALIDATION_INTENT_PATH).name,
        }
        if marker_names.intersection(names):
            raise MassiveResponseDriftError("private acquisition generation is permanently invalid")
        self._revalidate_private_directory_binding(Path("state"), state_binding)
        self._bundle_ancestry_binding()
        final_state, final_binding = self._open_bound_private_directory(Path("state"))
        try:
            final_fingerprint = self._authority_target_fingerprint_from_stat(os.fstat(final_state))
            final_names = tuple(sorted(os.listdir(final_state)))
            if (
                final_binding != state_binding
                or final_fingerprint != before
                or final_names != names
                or marker_names.intersection(final_names)
            ):
                raise MassiveResponseDriftError(
                    "private acquisition generation changed at the open-authority boundary"
                )
        finally:
            os.close(final_state)

    def _resolve_authority_guard_locked(
        self, *, install_cache: bool = True
    ) -> _AuthorityValidationResult | None:
        try:
            control = self._read_authority_control_direct()
        except (OSError, TypeError, ValueError, MassiveAcquisitionError) as error:
            self._invalidate_authority_generation(
                "private acquisition authority control is malformed or unreadable", error
            )
        if control is None:
            if self._authority_state_files():
                self._invalidate_authority_generation(
                    "private authority targets exist without a durable commit receipt"
                )
            return None
        if control.phase == "DIRTY":
            self._invalidate_authority_generation(
                "residual dirty authority control permanently invalidates its generation"
            )
        try:
            return self._validate_authority_receipt_targets(control, install_cache=install_cache)
        except (OSError, TypeError, ValueError, MassiveAcquisitionError) as error:
            self._invalidate_authority_generation(
                "private authority receipt chain, semantic/deadline lineage, or target binding is "
                "incomplete or inconsistent",
                error,
            )

    def _invalidate_authority_generation(
        self, message: str, cause: BaseException | None = None
    ) -> NoReturn:
        self._duration_expired = True
        self._persist_generation_tombstone(message)
        error = MassiveResponseDriftError(message)
        if cause is None:
            raise error
        raise error from cause

    def _persist_generation_tombstone(self, message: str) -> None:
        if self._pending_probe_transaction_active():
            message = _FAILED_PROBE_TRANSACTION_REASON
        with self.exclusive_bundle():
            tombstone_target = self._private_path(_GENERATION_TOMBSTONE_PATH)
            guard_target = self._private_path(_AUTHORITY_GUARD_PATH)
            intent_target = self._private_path(_GENERATION_INVALIDATION_INTENT_PATH)
            self._ensure_directory(tombstone_target.parent)
            reason_sha256 = sha256(message.encode("utf-8")).hexdigest()
            reason_bound_dirty_content: bytes | None = None
            reason_bound_dirty_confirmed = False

            # The durable control is the primary fail-closed evidence. A restart rejects DIRTY
            # even when both the auxiliary intent and tombstone publications fail.
            try:
                control = self._read_authority_control_direct()
                if control is None:
                    control = _AuthorityControl("RECEIPT", 0, None, self._authority_genesis_head())
                if control.phase == "RECEIPT":
                    pending = self._new_authority_receipt(
                        control,
                        request_id=reason_sha256,
                        semantic_label="generation_invalidation",
                        sequence=control.receipt_count + 1,
                        target=None,
                        state_sha256=reason_sha256,
                    )
                    dirty = _AuthorityControl(
                        "DIRTY", control.receipt_count, pending, control.head_sha256
                    )
                    reason_bound_dirty_content = self._authority_control_content(dirty)
                    self._atomic_replace(guard_target, reason_bound_dirty_content)
                    self._active_authority_transaction = pending.receipt_sha256
            except BaseException:
                # A malformed/residual control is already permanent invalidation evidence. If a
                # clean-control rewrite itself failed, the intent remains a secondary fallback.
                pass

            if reason_bound_dirty_content is not None:
                try:
                    persisted_content = self._read_private_bytes(_AUTHORITY_GUARD_PATH)
                    persisted_value = json.loads(
                        persisted_content,
                        object_pairs_hook=_reject_duplicate_private_keys,
                        parse_constant=_reject_nonfinite_private_number,
                    )
                    persisted_control = _strict_authority_control(
                        persisted_value, expected_generation=self._generation_id
                    )
                    reason_bound_dirty_confirmed = (
                        persisted_content == reason_bound_dirty_content
                        and persisted_control.phase == "DIRTY"
                        and persisted_control.pending is not None
                        and persisted_control.pending.request_id == reason_sha256
                        and persisted_control.pending.semantic_label == "generation_invalidation"
                        and persisted_control.pending.state_sha256 == reason_sha256
                    )
                except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
                    reason_bound_dirty_confirmed = False
            else:
                try:
                    existing_control = self._read_authority_control_direct()
                    reason_bound_dirty_confirmed = (
                        existing_control is not None and existing_control.phase == "DIRTY"
                    )
                except BaseException:
                    reason_bound_dirty_confirmed = False

            intent_error: BaseException | None = None
            if (
                not reason_bound_dirty_confirmed
                and self._read_optional_private_file(_GENERATION_INVALIDATION_INTENT_PATH) is None
            ):
                intent = json.dumps(
                    {
                        "generation": self._generation_id,
                        "reason_sha256": reason_sha256,
                        "schema_version": 1,
                    },
                    ensure_ascii=True,
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode("ascii")
                try:
                    # This durable intent closes the guard-free tombstone failure window.
                    self._atomic_immutable(intent_target, intent)
                except BaseException as error:
                    # Tombstone publication remains mandatory even if intent persistence fails.
                    intent_error = error

            try:
                tombstone = json.dumps(
                    {
                        "generation": self._generation_id,
                        "invalidated_at": self._wall_clock_sample()
                        .isoformat()
                        .replace("+00:00", "Z"),
                        "reason_sha256": reason_sha256,
                        "schema_version": 1,
                    },
                    ensure_ascii=True,
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode("ascii")
                existing_file = self._read_optional_private_file(_GENERATION_TOMBSTONE_PATH)
                if existing_file is not None:
                    existing = existing_file.content
                    if existing != tombstone:
                        # The first durable invalidation is immutable authority; never overwrite it.
                        json.loads(
                            existing,
                            object_pairs_hook=_reject_duplicate_private_keys,
                            parse_constant=_reject_nonfinite_private_number,
                        )
                else:
                    self._atomic_immutable(tombstone_target, tombstone)
            except BaseException as persistence_error:
                cause = persistence_error if intent_error is None else intent_error
                raise _MassiveMetricsPersistenceError(
                    "private acquisition invalid-generation tombstone could not be persisted"
                ) from cause

    def _persist_probe_failure_diagnostic(self, diagnostic: ProbeFailureDiagnostic) -> None:
        """Publish detached bounded evidence only after generic invalidation is durable."""
        if (
            type(diagnostic) is not ProbeFailureDiagnostic
            or diagnostic.failure_class is ProbeFailureClass.UNKNOWN
        ):
            diagnostic = ProbeFailureDiagnostic(ProbeFailureClass.UNEXPECTED_INTERNAL_FAILURE)
        tombstone_file = self._read_optional_private_file(_GENERATION_TOMBSTONE_PATH)
        if tombstone_file is None:
            raise _MassiveMetricsPersistenceError(
                "probe failure diagnostic requires its permanent generation tombstone"
            )
        tombstone_content = tombstone_file.content
        try:
            tombstone = json.loads(
                tombstone_content,
                object_pairs_hook=_reject_duplicate_private_keys,
                parse_constant=_reject_nonfinite_private_number,
            )
            expected_reason = sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
            if (
                type(tombstone) is not dict
                or set(tombstone)
                != {"generation", "invalidated_at", "reason_sha256", "schema_version"}
                or tombstone.get("generation") != self._generation_id
                or tombstone.get("reason_sha256") != expected_reason
                or type(tombstone.get("schema_version")) is not int
                or tombstone.get("schema_version") != 1
                or self._canonical_json_bytes(tombstone) != tombstone_content
            ):
                raise ValueError
            _strict_metrics_timestamp(tombstone.get("invalidated_at"), field_name="invalidated_at")
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as error:
            raise _MassiveMetricsPersistenceError(
                "probe failure diagnostic lacks its exact generic tombstone binding"
            ) from error

        value = {
            "failure_class": probe_failure_class_literal(diagnostic.failure_class),
            "generation": self._generation_id,
            "http_status": diagnostic.http_status,
            "phase": probe_failure_phase_literal(diagnostic.phase),
            "reason_sha256": expected_reason,
            "schema_version": 2,
            "tombstone_sha256": sha256(tombstone_content).hexdigest(),
        }
        content = self._canonical_json_bytes(value)
        target = self._private_path(_PROBE_FAILURE_DIAGNOSTIC_PATH)
        existing = self._read_optional_private_file(_PROBE_FAILURE_DIAGNOSTIC_PATH)
        if existing is not None:
            if existing.content != content:
                raise _MassiveMetricsPersistenceError(
                    "probe failure diagnostic is already immutably bound"
                )
            return
        self._atomic_immutable(target, content)

    def _durable_probe_failure_diagnostic(self, tombstone_content: bytes) -> ProbeFailureDiagnostic:
        """Decode only the fixed sidecar; missing legacy evidence remains UNKNOWN."""
        diagnostic_file = self._read_optional_private_file(_PROBE_FAILURE_DIAGNOSTIC_PATH)
        if diagnostic_file is None:
            return ProbeFailureDiagnostic.unknown()
        try:
            value = json.loads(
                diagnostic_file.content,
                object_pairs_hook=_reject_duplicate_private_keys,
                parse_constant=_reject_nonfinite_private_number,
            )
            expected_reason = sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
            expected_fields = {
                "failure_class",
                "generation",
                "http_status",
                "phase",
                "reason_sha256",
                "schema_version",
                "tombstone_sha256",
            }
            if (
                type(value) is not dict
                or set(value) != expected_fields
                or value.get("generation") != self._generation_id
                or value.get("reason_sha256") != expected_reason
                or type(value.get("schema_version")) is not int
                or value.get("schema_version") != 2
                or value.get("tombstone_sha256") != sha256(tombstone_content).hexdigest()
                or self._canonical_json_bytes(value) != diagnostic_file.content
            ):
                raise ValueError
            diagnostic = ProbeFailureDiagnostic.from_values(
                value.get("failure_class"), value.get("http_status"), value.get("phase")
            )
            if diagnostic.failure_class is ProbeFailureClass.UNKNOWN or diagnostic.as_dict() != {
                "failure_class": value.get("failure_class"),
                "http_status": value.get("http_status"),
                "phase": value.get("phase"),
            }:
                raise ValueError
            return diagnostic
        except BaseException:
            return ProbeFailureDiagnostic(ProbeFailureClass.UNEXPECTED_INTERNAL_FAILURE)

    def _merge_persisted_metrics(self, state: _MetricsState) -> None:
        lineage = cast(_DeadlineLineage, self._deadline_lineage)
        if (
            state.schema_version != _METRICS_SCHEMA_VERSION
            or state.generation != self._generation_id
            or state.sequence != state.network_requests + state.network_bytes
            or state.deadline_lineage_head != lineage.head_sha256
            or state.deadline_effective_at != lineage.effective_deadline_at
            or state.duration_deadline_at != lineage.effective_deadline_at
        ):
            raise MassiveResponseDriftError(
                "acquisition metrics lack exact generation, sequence, and deadline lineage authority"
            )
        if self._duration_started_at != state.duration_started_at:
            raise MassiveResponseDriftError("private acquisition duration start changed")
        wall_floor_microseconds = math.ceil(
            (state.duration_observed_at - state.duration_started_at).total_seconds() * 1_000_000
        )
        if state.duration_elapsed_floor_microseconds < wall_floor_microseconds:
            raise MassiveResponseDriftError(
                "private acquisition monotonic progress is inconsistent with wall progress"
            )
        self._duration_elapsed_floor_microseconds = max(
            self._duration_elapsed_floor_microseconds,
            state.duration_elapsed_floor_microseconds,
        )
        self._duration_deadline_at = lineage.effective_deadline_at
        self._duration_observed_at = max(
            cast(datetime, self._duration_observed_at),
            state.duration_observed_at,
        )

    def _persist_duration_tombstone(self) -> None:
        self._duration_expired = True
        with self.exclusive_bundle():
            self._persist_generation_tombstone("private acquisition absolute deadline expired")

    def _expire_duration_authority(self, error: MassiveAcquisitionError) -> None:
        self._duration_expired = True
        self._record_pending_failure_hint("deadline-cap-or-policy")
        try:
            self._persist_duration_tombstone()
        except BaseException as persistence_error:
            raise _MassiveMetricsPersistenceError(
                "private acquisition duration tombstone could not be persisted"
            ) from persistence_error
        raise error

    def _duration_sample_uncontrolled(
        self, *, context: str, fail_on_expiry: bool
    ) -> tuple[datetime, float]:
        started_at = self._duration_started_at
        deadline_at = self._duration_deadline_at
        prior_observed_at = self._duration_observed_at
        if started_at is None or deadline_at is None or prior_observed_at is None:
            raise MassiveResponseDriftError("private acquisition duration authority is missing")
        observed_at = self._wall_clock_sample()
        if observed_at < prior_observed_at:
            self._expire_duration_authority(
                MassiveResponseDriftError(
                    "private acquisition duration authority observed a backward wall clock"
                )
            )
        monotonic_deadline = self._monotonic_deadline
        if monotonic_deadline is None:
            raise MassiveResponseDriftError(
                "private acquisition monotonic duration authority is missing"
            )
        monotonic_now = self._monotonic_sample()
        if monotonic_now < self._monotonic_observed:
            self._expire_duration_authority(
                MassiveResponseDriftError(
                    "private acquisition duration authority observed a backward monotonic clock"
                )
            )
        monotonic_delta = monotonic_now - self._monotonic_observed
        self._monotonic_observed = monotonic_now
        wall_elapsed = max(0.0, (observed_at - started_at).total_seconds())
        self._duration_elapsed_floor_microseconds = max(
            self._duration_elapsed_floor_microseconds + math.ceil(monotonic_delta * 1_000_000),
            math.ceil(wall_elapsed * 1_000_000),
        )
        self._duration_observed_at = observed_at
        monotonic_remaining = min(
            max(0.0, monotonic_deadline - monotonic_now),
            max(
                0.0,
                (deadline_at - started_at).total_seconds()
                - self._duration_elapsed_floor_microseconds / 1_000_000,
            ),
        )
        self._remaining_duration_seconds = min(
            max(0.0, (deadline_at - observed_at).total_seconds()),
            monotonic_remaining,
        )
        elapsed_seconds = self._conservative_duration_elapsed(wall_elapsed)
        monotonic_expired = monotonic_remaining == 0.0
        if self._duration_expired or observed_at >= deadline_at or monotonic_expired:
            self._duration_expired = True
            if fail_on_expiry:
                self._expire_duration_authority(MassiveAcquisitionError(context))
        return observed_at, elapsed_seconds

    def _duration_sample(self, *, context: str, fail_on_expiry: bool) -> tuple[datetime, float]:
        if self._active_authority_transaction is not None:
            return self._duration_sample_uncontrolled(
                context=context, fail_on_expiry=fail_on_expiry
            )
        with self.exclusive_bundle():
            self._require_generation_open()
            clock_request_id = sha256(
                (
                    f"{self._generation_id}:clock-validation:"
                    f"{self._network_requests + self._network_bytes}"
                ).encode()
            ).hexdigest()
            control, pending = self._begin_authority_transaction(
                request_id=clock_request_id,
                semantic_label="clock_validation",
                sequence=self._network_requests + self._network_bytes,
                target=None,
                state_sha256=clock_request_id,
            )
            try:
                result = self._duration_sample_uncontrolled(
                    context=context, fail_on_expiry=fail_on_expiry
                )
                if self._duration_expired:
                    self._expire_duration_authority(MassiveAcquisitionError(context))
                target = self._private_path("state/acquisition-metrics.json")
                content = self._metrics_content()
                self._atomic_replace(target, content)
                receipt_control = _AuthorityControl(
                    "RECEIPT",
                    control.receipt_count + 1,
                    None,
                    pending.receipt_sha256,
                )
                metrics_receipt = self._new_authority_receipt(
                    receipt_control,
                    request_id=self._global_metrics_request_id,
                    semantic_label="acquisition_metrics",
                    sequence=self._network_requests + self._network_bytes,
                    target="state/acquisition-metrics.json",
                    state_sha256=sha256(content).hexdigest(),
                )
                self._commit_authority_receipts(control, (pending, metrics_receipt))
            except BaseException as error:
                if (
                    self._read_optional_private_file(_GENERATION_TOMBSTONE_PATH) is not None
                    or self._read_optional_private_file(_GENERATION_INVALIDATION_INTENT_PATH)
                    is not None
                ):
                    raise
                self._invalidate_authority_generation(
                    "private acquisition duration or clock-validation control transaction failed "
                    "or became ambiguous",
                    error,
                )
            return result

    def _require_duration_open(self, context: str) -> tuple[datetime, float]:
        if self._metrics_lock_held():
            # Locked acquisition transactions durably publish the sampled clock with each metrics
            # boundary. Intermediate expiry checks remain mandatory but need no separate clock
            # journal entry while no peer can enter the exclusive bundle.
            return self._duration_sample_uncontrolled(context=context, fail_on_expiry=True)
        return self._duration_sample(context=context, fail_on_expiry=True)

    def _remaining_duration(self, context: str) -> float:
        self._require_duration_open(context)
        return self._remaining_duration_seconds

    def _prepare_duration_budget(self, budget: AcquisitionBudget) -> None:
        if type(budget) is not AcquisitionBudget:
            raise TypeError("budget must be an exact AcquisitionBudget")
        observed_at, elapsed_seconds = self._require_duration_open(
            "availability probe exhausted the duration cap before budget preparation"
        )
        started_at = cast(datetime, self._duration_started_at)
        candidate_deadline = started_at + timedelta(seconds=budget.maximum_duration_seconds)
        deadline_at = cast(datetime, self._duration_deadline_at)
        deadline_ratcheted = candidate_deadline < deadline_at
        if deadline_ratcheted:
            self._append_deadline_ratchet(candidate_deadline)
            monotonic_candidate = self._monotonic_observed + max(
                0.0, (candidate_deadline - observed_at).total_seconds()
            )
            self._monotonic_deadline = min(
                cast(float, self._monotonic_deadline), monotonic_candidate
            )
        expired_before_persistence = (
            observed_at >= cast(datetime, self._duration_deadline_at)
            or elapsed_seconds
            >= (cast(datetime, self._duration_deadline_at) - started_at).total_seconds()
        )
        self._persist_metrics_allow_expired()
        checkpoint_value = (
            self.read_private_json("probe/provider-checkpoint.json") if deadline_ratcheted else None
        )
        if checkpoint_value is not None:
            try:
                checkpoint = self._validated_provider_checkpoint(
                    checkpoint_value, expected_bundle_id=None, require_clean=True
                )
                lineage = cast(_DeadlineLineage, self._deadline_lineage)
                deadline_candidate = dict(checkpoint)
                deadline_candidate["deadline_effective_at"] = self._deadline_timestamp(
                    lineage.effective_deadline_at
                )
                deadline_candidate["deadline_lineage_head"] = lineage.head_sha256
                self._write_provider_checkpoint(deadline_candidate)
            except (TypeError, ValueError, MassiveAcquisitionError) as error:
                self._invalidate_authority_generation(
                    "private checkpoint could not bind the ratcheted deadline lineage", error
                )
        self._require_duration_open(
            "availability probe exhausted the duration cap before transport"
            if expired_before_persistence
            else "private cumulative duration cap reached during metrics persistence"
        )

    def _persist_metrics(self) -> float:
        return self._write_metrics(fail_on_expiry=True)

    def _persist_metrics_allow_expired(self) -> float:
        return self._write_metrics(fail_on_expiry=False)

    def _write_metrics(self, *, fail_on_expiry: bool) -> float:
        with (
            self._pending_failure_scope("local-accounting-persistence"),
            self._metrics_failure_scope(),
        ):
            if not self._metrics_lock_held():
                with self._metrics_lock():
                    return self._write_metrics_locked(
                        fail_on_expiry=fail_on_expiry, merge_counters=True
                    )
            return self._write_metrics_locked(fail_on_expiry=fail_on_expiry, merge_counters=False)

    def _write_metrics_locked(self, *, fail_on_expiry: bool, merge_counters: bool) -> float:
        try:
            existing = self.read_private_json("state/acquisition-metrics.json")
        except MassiveResponseDriftError as error:
            self._invalidate_authority_generation(
                "private acquisition metrics are invalid: malformed or inconsistent", error
            )
        if existing is not None:
            try:
                state = _strict_metrics_state(existing, expected_generation=self._generation_id)
                if merge_counters:
                    self._merge_persisted_metrics(state)
                elif (
                    state.schema_version != _METRICS_SCHEMA_VERSION
                    or state.generation != self._generation_id
                ):
                    raise MassiveResponseDriftError(
                        "private acquisition metrics advanced outside the exclusive bundle"
                    )
            except (KeyError, TypeError, ValueError, MassiveResponseDriftError) as error:
                self._invalidate_authority_generation(
                    "private acquisition metrics are invalid: malformed or inconsistent", error
                )
            if merge_counters:
                self._network_requests = max(self._network_requests, state.network_requests)
                self._network_bytes = max(self._network_bytes, state.network_bytes)
                if state.last_request_started_at is not None and (
                    self._last_request_started_at is None
                    or state.last_request_started_at > self._last_request_started_at
                ):
                    self._last_request_started_at = state.last_request_started_at
                    self._last_request_started = None
        # The exclusive bundle and metrics locks are already held. The guarded metrics CAS below
        # durably binds this sample; separate clock-only CAS records around the same publication
        # add no cross-process authority and amplify the journal substantially.
        observed_at, _ = self._duration_sample_uncontrolled(
            context="private cumulative duration cap reached before metrics persistence",
            fail_on_expiry=fail_on_expiry,
        )
        self._duration_observed_at = observed_at
        target = self._private_path("state/acquisition-metrics.json")
        self._ensure_directory(target.parent)
        published_expired = self._duration_expired
        try:
            self._publish_guarded_authority(
                target,
                self._metrics_content(),
                immutable=False,
                request_id=self._global_metrics_request_id,
                semantic_label="acquisition_metrics",
                sequence=self._network_requests + self._network_bytes,
            )
        except BaseException:
            if not fail_on_expiry:
                self._finalize_failed_allow_expired_publication(published_expired)
            raise
        _, completed_elapsed = self._duration_sample_uncontrolled(
            context="private cumulative duration cap reached during metrics persistence",
            fail_on_expiry=fail_on_expiry,
        )
        if self._duration_expired and not published_expired:
            self._persist_duration_tombstone()
        if self._duration_expired:
            completed_elapsed = max(
                completed_elapsed,
                (
                    cast(datetime, self._duration_deadline_at)
                    - cast(datetime, self._duration_started_at)
                ).total_seconds(),
            )
        return completed_elapsed

    def _finalize_failed_allow_expired_publication(self, published_expired: bool) -> None:
        with self._authority_persistence_lock():
            if self._read_optional_private_file(_AUTHORITY_GUARD_PATH) is not None:
                return
        self._duration_sample(
            context="private cumulative duration cap reached during failed metrics persistence",
            fail_on_expiry=False,
        )
        if self._duration_expired and not published_expired:
            self._persist_duration_tombstone()

    @contextmanager
    def _metrics_lock(self) -> Iterator[None]:
        with self.exclusive_bundle():
            self._metrics_lock_state.depth = int(getattr(self._metrics_lock_state, "depth", 0)) + 1
            try:
                yield
            finally:
                self._metrics_lock_state.depth -= 1

    def _refresh_metrics_for_attempt(
        self,
        *,
        allow_expired: bool = False,
        persist: bool = True,
        expiry_context: str = "private acquisition duration authority expired before refresh",
    ) -> float:
        self._ensure_authority_guard_resolved()
        self._refresh_deadline_lineage()
        try:
            value = self.read_private_json("state/acquisition-metrics.json")
        except MassiveResponseDriftError as error:
            self._invalidate_authority_generation(
                "private acquisition metrics are invalid: malformed or inconsistent", error
            )
        if value is None:
            self._invalidate_authority_generation(
                "private acquisition duration authority is missing"
            )
        try:
            state = _strict_metrics_state(value, expected_generation=self._generation_id)
        except (KeyError, TypeError, ValueError) as error:
            self._invalidate_authority_generation(
                "private acquisition metrics are invalid: malformed or inconsistent", error
            )
        if state.schema_version != _METRICS_SCHEMA_VERSION:
            self._invalidate_authority_generation(
                "non-current acquisition metrics cannot authorize this generation"
            )
        prior_last_started_at = self._last_request_started_at
        prior_counter_sequence = self._network_requests + self._network_bytes
        try:
            self._merge_persisted_metrics(state)
        except MassiveResponseDriftError as error:
            self._invalidate_authority_generation(
                "private acquisition metrics are invalid: malformed or inconsistent", error
            )
        self._network_requests = state.network_requests
        self._network_bytes = state.network_bytes
        current, elapsed_seconds = self._duration_sample(
            context=expiry_context,
            # Exact expiry never retains read, write, progress, or transport authority. The
            # argument remains only for callers that may return forensic state after a separate
            # generation tombstone has already been observed.
            fail_on_expiry=True,
        )
        monotonic_now = self._monotonic_observed
        if state.last_request_started_at is None:
            self._last_request_started = None
        elif (
            state.sequence > prior_counter_sequence
            or state.last_request_started_at != prior_last_started_at
            or self._last_request_started is None
        ):
            wall_since_last_start = (current - state.last_request_started_at).total_seconds()
            if wall_since_last_start < 0:
                self._expire_duration_authority(
                    MassiveResponseDriftError(
                        "private acquisition pacing cannot continue across a backward wall clock"
                    )
                )
            # Persisted wall time never grants pacing credit. Observing a peer request starts
            # a fresh local monotonic interval, so wall jumps cannot bypass global pacing.
            self._last_request_started = monotonic_now
        self._last_request_started_at = state.last_request_started_at
        if not persist:
            return elapsed_seconds
        if allow_expired:
            return self._persist_metrics_allow_expired()
        return self._persist_metrics()

    def _require_fresh_durable_duration(self, context: str) -> tuple[datetime, float]:
        if not self._metrics_lock_held():
            with self._metrics_lock():
                elapsed = self._refresh_metrics_for_attempt(persist=False, expiry_context=context)
                return cast(datetime, self._duration_observed_at), elapsed
        elapsed = self._refresh_metrics_for_attempt(persist=False, expiry_context=context)
        return cast(datetime, self._duration_observed_at), elapsed

    def _metrics_lock_held(self) -> bool:
        return bool(getattr(self._metrics_lock_state, "depth", 0))

    def acquire(self, request: HistoricalDataRequest) -> AcquiredPayload:
        """Perform one bounded GET (plus eligible retries) and freeze its exact raw bytes."""
        if not isinstance(request, HistoricalDataRequest):
            raise TypeError("request must be HistoricalDataRequest")
        with self.exclusive_bundle():
            self._require_generation_open()
            self._ensure_authority_guard_resolved()
            return self._acquire_bounded(request, AcquisitionBudget())

    def _acquire_empirical_bounded(
        self, request: HistoricalDataRequest, budget: AcquisitionBudget
    ) -> AcquiredPayload:
        """Acquire once through the bounded provider path."""
        return self._acquire_bounded(request, budget)

    def _acquire_empirical_ticker_events_bounded(
        self,
        request: HistoricalDataRequest,
        budget: AcquisitionBudget,
        *,
        expected_composite_figi: str,
    ) -> AcquiredPayload:
        """Acquire ticker events while keeping locator and stable identity separate."""
        if not self._valid_composite_figi(expected_composite_figi):
            raise MassiveResponseDriftError(
                "ticker-event acquisition lacks its authoritative stable provider identity"
            )
        return self._acquire_bounded(
            request,
            budget,
            expected_ticker_event_composite_figi=expected_composite_figi,
        )

    def _acquire_bounded(
        self,
        request: HistoricalDataRequest,
        budget: AcquisitionBudget,
        *,
        expected_ticker_event_composite_figi: str | None = None,
    ) -> AcquiredPayload:
        if not isinstance(request, HistoricalDataRequest):
            raise TypeError("request must be HistoricalDataRequest")
        if type(budget) is not AcquisitionBudget:
            raise TypeError("budget must be an exact AcquisitionBudget")
        self._reject_credential_material(request)
        with self._metrics_lock():
            self._refresh_metrics_for_attempt(persist=False)
            self._prepare_duration_budget(budget)
            return self._acquire_with_metrics_lock(
                request,
                budget,
                expected_ticker_event_composite_figi=expected_ticker_event_composite_figi,
            )

    def _acquire_with_prepared_budget(
        self, request: HistoricalDataRequest, budget: AcquisitionBudget
    ) -> AcquiredPayload:
        """Acquire after the current locked probe transaction has prepared its budget."""
        if not isinstance(request, HistoricalDataRequest):
            raise TypeError("request must be HistoricalDataRequest")
        if type(budget) is not AcquisitionBudget:
            raise TypeError("budget must be an exact AcquisitionBudget")
        self._reject_credential_material(request)
        with self._metrics_lock():
            self._refresh_metrics_for_attempt(persist=False)
            return self._acquire_with_metrics_lock(request, budget)

    def _acquire_with_metrics_lock(
        self,
        request: HistoricalDataRequest,
        budget: AcquisitionBudget,
        *,
        expected_ticker_event_composite_figi: str | None = None,
    ) -> AcquiredPayload:
        last_status: int | None = None
        for attempt in range(1, self._maximum_attempts + 1):
            self._enforce_next_attempt_caps(budget)
            self._throttle(budget)
            self._enforce_next_attempt_caps(budget)
            outbound = Request(
                self._massive_url(request),
                headers={
                    "Accept": "application/json",
                    "Authorization": f"Bearer {self._api_key}",
                    "User-Agent": _USER_AGENT,
                },
                method="GET",
            )
            self._network_requests += 1
            self._persist_metrics()
            transport_timeout = self._final_transport_timeout(request, budget)
            try:
                with self._resolved_authority_access():
                    opened_response = self._opener.open(outbound, timeout=transport_timeout)
                with opened_response as response:
                    body = self._read_and_account_response(response, request, budget)
                    with self._pending_failure_scope("response-contract-validation"):
                        status_code = self._validate_response(
                            response, request, request_attempt=attempt
                        )
            except HTTPError as error:
                try:
                    status_snapshot = error.code
                except BaseException:
                    status_snapshot = None
                status = (
                    status_snapshot
                    if type(status_snapshot) is int and 100 <= status_snapshot <= 599
                    else None
                )
                last_status = status
                if status is None:
                    self._finish_attempt()
                    raise _MassiveResponseContractError(
                        f"request {request.request_id} returned an invalid HTTP status"
                    ) from None
                if status in (401, 403):
                    self._finish_attempt()
                    raise _MassiveCredentialResponseError(
                        f"request {request.request_id} failed with status {status}", status
                    ) from None
                try:
                    if error.fp is not None:
                        self._read_and_account_response(error, request, budget)
                    final_destination = self._exact_response_destination(error, request)
                except _MassiveMetricsPersistenceError:
                    raise
                except MassiveAcquisitionError:
                    self._finish_attempt()
                    raise
                except (TimeoutError, URLError, OSError, HTTPException) as read_error:
                    reason = read_error.reason if isinstance(read_error, URLError) else read_error
                    category = type(reason).__name__
                    self._finish_attempt()
                    if attempt == self._maximum_attempts:
                        raise _MassiveTransportError(
                            f"request {request.request_id} failed at the HTTPS boundary "
                            f"({category})"
                        ) from None
                    self._sleep_for_retry(min(float(2 ** (attempt - 1)), 8.0), budget)
                    continue
                self._finish_attempt()
                if status == 429 or 500 <= status <= 599:
                    if attempt == self._maximum_attempts:
                        break
                    self._sleep_for_retry(self._retry_delay(error.headers, attempt), budget)
                    continue
                raise _MassiveProviderStatusError(
                    f"request {request.request_id} failed with status {status}",
                    status,
                    request_attempt=attempt,
                    final_destination=final_destination,
                ) from None
            except _MassiveMetricsPersistenceError:
                raise
            except MassiveAcquisitionError:
                self._finish_attempt()
                raise
            except (TimeoutError, URLError, OSError, HTTPException) as error:
                reason = error.reason if isinstance(error, URLError) else error
                category = type(reason).__name__
                self._finish_attempt()
                if attempt == self._maximum_attempts:
                    raise _MassiveTransportError(
                        f"request {request.request_id} failed at the HTTPS boundary ({category})"
                    ) from None
                self._sleep_for_retry(min(float(2 ** (attempt - 1)), 8.0), budget)
            else:
                try:
                    self._require_duration_open(
                        f"request {request.request_id} exceeded the cumulative duration cap"
                    )
                    try:
                        contains_credential = self._body_contains_configured_credential(body)
                    except MassiveResponseDriftError as error:
                        raise _MassiveResponseContractError(str(error)) from error
                    self._require_duration_open(
                        f"request {request.request_id} exceeded the cumulative duration cap"
                    )
                    if contains_credential:
                        raise _MassiveCredentialResponseError(
                            f"request {request.request_id} returned prohibited credential material"
                        )
                    if expected_ticker_event_composite_figi is not None:
                        with self._pending_failure_scope("response-contract-validation"):
                            try:
                                self._validate_ticker_event_page_before_persistence(
                                    body,
                                    expected_composite_figi=(expected_ticker_event_composite_figi),
                                )
                            except MassiveResponseDriftError as error:
                                raise _MassiveResponseContractError(str(error)) from None
                    with self._pending_failure_scope("local-artifact-persistence-or-integrity"):
                        try:
                            payload = self._freeze(request, body, status_code)
                        except OSError:
                            raise
                        except MassiveResponseDriftError as error:
                            raise _MassiveLocalArtifactIntegrityError(str(error)) from None
                    self._require_duration_open(
                        f"request {request.request_id} exceeded the cumulative duration cap"
                    )
                finally:
                    self._finish_attempt()
                self._require_duration_open(
                    f"request {request.request_id} exceeded the cumulative duration cap"
                )
                return payload
        label = "rate limit" if last_status == 429 else "transient provider failure"
        self._persist_metrics()
        if last_status is None:
            raise _MassiveResponseContractError(
                f"request {request.request_id} exhausted recovery without a valid HTTP status"
            )
        raise _MassiveRetryableProviderStatusError(
            f"request {request.request_id} exhausted bounded recovery after {label}", last_status
        )

    def _final_transport_timeout(
        self, request: HistoricalDataRequest, budget: AcquisitionBudget
    ) -> float:
        """Compute timeout only after durable accounting and final fail-closed checks."""
        self._require_generation_open()
        self._ensure_authority_guard_resolved()
        if self._network_requests > budget.maximum_requests:
            raise MassiveAcquisitionError(
                "availability probe exhausted the request cap before transport"
            )
        if self._network_bytes >= budget.maximum_raw_bytes:
            raise MassiveAcquisitionError(
                "availability probe exhausted the raw-byte cap before transport"
            )
        # Commit the final paired progress first. Receipt I/O itself consumes budget, so one last
        # non-publishing sample follows the commit and is immediately adjacent to the opener.
        self._require_duration_open(
            f"request {request.request_id} reached the cumulative duration cap"
        )
        self._duration_sample_uncontrolled(
            context=f"request {request.request_id} reached the cumulative duration cap",
            fail_on_expiry=True,
        )
        remaining_duration = self._remaining_duration_seconds
        monotonic_now = self._monotonic_observed
        cooldown_deadline = self._process_cooldown_deadline
        if cooldown_deadline is None or monotonic_now < cooldown_deadline:
            self._expire_duration_authority(
                MassiveResponseDriftError(
                    "private acquisition process cooldown was not satisfied before transport"
                )
            )
        if self._last_request_started is None or monotonic_now < self._last_request_started:
            self._expire_duration_authority(
                MassiveResponseDriftError(
                    "private acquisition pacing state was not committed before transport"
                )
            )
        transport_timeout = min(self._timeout_seconds, remaining_duration)
        if not math.isfinite(transport_timeout) or transport_timeout <= 0:
            raise MassiveAcquisitionError(
                f"request {request.request_id} reached the cumulative duration cap"
            )
        return transport_timeout

    def _read_and_account_response(
        self,
        response: _Response | HTTPError,
        request: HistoricalDataRequest,
        budget: AcquisitionBudget,
    ) -> bytes:
        """Durably debit every response byte before any semantic or size rejection."""
        chunks: list[bytes] = []
        response_bytes = 0
        while True:
            self._require_duration_open(
                f"request {request.request_id} reached the cumulative duration cap"
            )
            remaining_raw_bytes = budget.maximum_raw_bytes - self._network_bytes
            if remaining_raw_bytes <= 0:
                raise MassiveAcquisitionError(
                    f"request {request.request_id} reached the cumulative raw-byte cap"
                )
            remaining_response_bytes = _MAX_RESPONSE_BYTES + 1 - response_bytes
            if remaining_response_bytes <= 0:
                raise MassiveAcquisitionError(
                    f"request {request.request_id} exceeded the 256 MiB response cap"
                )
            read_limit = min(
                _RESPONSE_READ_CHUNK_BYTES,
                remaining_raw_bytes,
                remaining_response_bytes,
            )

            # Reserve the maximum next chunk before reading. An interrupted or failed read keeps
            # the conservative debit; a returned chunk immediately reconciles to its exact size.
            self._network_bytes += read_limit
            self._persist_accounting_without_transport_retry()
            chunk = self._read_reserved_stream_chunk(response, request, read_limit)
            if type(chunk) is not bytes:
                raise _MassiveResponseContractError(
                    f"request {request.request_id} returned an invalid response body type"
                )
            if len(chunk) > read_limit:
                self._network_bytes += len(chunk) - read_limit
            else:
                self._network_bytes -= read_limit - len(chunk)
            self._persist_accounting_without_transport_retry()

            self._require_duration_open(
                f"request {request.request_id} reached the cumulative duration cap"
            )

            if not chunk:
                return b"".join(chunks)
            chunks.append(chunk)
            response_bytes += len(chunk)
            if response_bytes > _MAX_RESPONSE_BYTES:
                raise MassiveAcquisitionError(
                    f"request {request.request_id} exceeded the 256 MiB response cap"
                )
            if self._network_bytes >= budget.maximum_raw_bytes:
                raise MassiveAcquisitionError(
                    f"request {request.request_id} reached the cumulative raw-byte cap"
                )

    def _read_reserved_stream_chunk(
        self,
        response: _Response | HTTPError,
        request: HistoricalDataRequest,
        read_limit: int,
    ) -> bytes:
        """Fill one durable reservation through individually deadline-checked reads."""
        if not self._metrics_lock_held() or not self._authority_lock_held():
            raise MassiveResponseDriftError(
                "private response streaming requires the generation and metrics locks"
            )
        read_once = getattr(response, "read1", None)
        if not callable(read_once):
            raise _MassiveResponseContractError(
                f"request {request.request_id} lacks bounded single-read response streaming"
            )

        fragments: list[bytes] = []
        remaining = read_limit
        while remaining > 0:
            try:
                fragment = cast(Callable[[int], bytes], read_once)(remaining)
            except (TimeoutError, URLError, OSError, HTTPException):
                raise
            except Exception:
                raise _MassiveResponseContractError(
                    f"request {request.request_id} failed bounded response streaming"
                ) from None
            if type(fragment) is not bytes:
                raise _MassiveResponseContractError(
                    f"request {request.request_id} returned an invalid response body type"
                )
            fragments.append(fragment)

            # The enclosing acquisition holds both locks for the complete transport operation.
            # Sampling only in memory here is therefore single-writer authority. The application
            # chunk was conservatively debited before its first read, and expiry or clock anomaly
            # durably tombstones the generation before this helper can return. Publishing the
            # exact sample after every provider/TLS fragment would recreate quadratic receipt-
            # journal validation; the outer reservation is reconciled and published once below.
            self._duration_sample_uncontrolled(
                context=f"request {request.request_id} reached the cumulative duration cap",
                fail_on_expiry=True,
            )

            if not fragment or len(fragment) >= remaining:
                break
            remaining -= len(fragment)
        return b"".join(fragments)

    def _persist_accounting_without_transport_retry(self) -> None:
        try:
            self._persist_metrics()
        except OSError as error:
            raise _MassiveMetricsPersistenceError(
                "private cumulative raw-byte accounting could not be persisted"
            ) from error

    def _finish_attempt(self) -> None:
        # Once the attempt has invalidated its generation there is no remaining
        # authority to refresh.  A best-effort accounting write here would both
        # be unauthorized and could mask the original fail-closed exception.
        if self._read_optional_private_file(_GENERATION_TOMBSTONE_PATH) is not None:
            return
        self._persist_metrics_allow_expired()

    def _reject_credential_material(self, request: HistoricalDataRequest) -> None:
        if self._contains_configured_credential(request.path) or any(
            self._contains_configured_credential(name)
            or self._contains_configured_credential(value)
            for name, value in request.query
        ):
            raise MassiveAuthorizationError(
                "historical data request contains prohibited credential material"
            )

    def _contains_configured_credential(self, value: str) -> bool:
        if self._bytes_contain_configured_credential(value.encode("utf-8")):
            return True
        compacted = "".join(value.split())
        return compacted != value and self._bytes_contain_configured_credential(
            compacted.encode("utf-8")
        )

    def _bytes_contain_configured_credential(self, value: bytes) -> bool:
        """Fail closed across composed percent, Base64, whitespace, and JSON transforms."""
        key = self._api_key.encode("ascii")
        minimum_encoded_length = (4 * len(key) + 2) // 3
        pending = [(value, 0)]
        seen: set[bytes] = set()
        while pending:
            current, depth = pending.pop()
            if current in seen:
                continue
            if len(seen) >= 4096:
                raise MassiveAuthorizationError(
                    "historical data request has excessive reversible encoding"
                )
            seen.add(current)
            if key in current:
                return True

            transformed: set[bytes] = set()
            unquoted = unquote_to_bytes(current)
            if unquoted != current:
                transformed.add(unquoted)
            try:
                decoded_text = current.decode("utf-8")
            except UnicodeDecodeError:
                pass
            else:
                unicode_compacted = "".join(decoded_text.split()).encode("utf-8")
                if unicode_compacted != current:
                    transformed.add(unicode_compacted)

            try:
                decoded_json = json.loads(current)
            except (UnicodeDecodeError, json.JSONDecodeError):
                pass
            except RecursionError as error:
                raise MassiveAuthorizationError(
                    "historical data request has excessive reversible encoding"
                ) from error
            else:
                json_pending: list[object] = [decoded_json]
                while json_pending:
                    item = json_pending.pop()
                    if isinstance(item, str):
                        transformed.add(item.encode("utf-8"))
                    elif type(item) is dict:
                        mapping = cast(dict[object, object], item)
                        json_pending.extend(mapping.keys())
                        json_pending.extend(mapping.values())
                    elif type(item) in (list, tuple):
                        sequence = cast(list[object] | tuple[object, ...], item)
                        json_pending.extend(sequence)

            if b"\\" in current:
                try:
                    decoded_fragment = json.loads(b'"' + current + b'"')
                except (UnicodeDecodeError, json.JSONDecodeError):
                    pass
                else:
                    if isinstance(decoded_fragment, str):
                        transformed.add(decoded_fragment.encode("utf-8"))

            compacted = b"".join(current.split())
            encoded_candidates = {match.group() for match in _BASE64_BYTES_TOKEN.finditer(current)}
            encoded_candidates.update(
                match.group() for match in _BASE64_BYTES_TOKEN.finditer(compacted)
            )
            for candidate in encoded_candidates:
                unpadded = candidate.rstrip(b"=")
                if len(unpadded) < minimum_encoded_length or len(unpadded) % 4 == 1:
                    continue
                padded = candidate + b"=" * (-len(candidate) % 4)
                try:
                    transformed.add(b64decode(padded, validate=True))
                except (Base64Error, ValueError):
                    pass
                try:
                    transformed.add(urlsafe_b64decode(padded))
                except (Base64Error, ValueError):
                    pass

            transformed.discard(current)
            if transformed and depth >= 31:
                raise MassiveAuthorizationError(
                    "historical data request has excessive reversible encoding"
                )
            pending.extend((item, depth + 1) for item in transformed)
        return False

    def _object_contains_configured_credential(self, value: object) -> bool:
        if isinstance(value, str):
            return self._contains_configured_credential(value)
        if type(value) is dict:
            mapping = cast(dict[object, object], value)
            return any(
                self._object_contains_configured_credential(key)
                or self._object_contains_configured_credential(item)
                for key, item in mapping.items()
            )
        if type(value) in (list, tuple):
            sequence = cast(list[object] | tuple[object, ...], value)
            return any(self._object_contains_configured_credential(item) for item in sequence)
        return False

    def _body_contains_configured_credential(self, body: bytes) -> bool:
        try:
            decoded = json.loads(
                body,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_nonfinite_provider_number,
            )
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self._bytes_contain_configured_credential(body)
        return self._object_contains_configured_credential(decoded)

    def _enforce_next_attempt_caps(self, budget: AcquisitionBudget) -> None:
        if self._network_requests >= budget.maximum_requests:
            raise MassiveAcquisitionError(
                "availability probe exhausted the request cap before transport"
            )
        if self._network_bytes >= budget.maximum_raw_bytes:
            raise MassiveAcquisitionError(
                "availability probe exhausted the raw-byte cap before transport"
            )
        self._require_duration_open(
            "availability probe exhausted the duration cap before transport"
        )

    def _sleep_for_retry(self, seconds: float, budget: AcquisitionBudget) -> None:
        remaining = self._remaining_duration(
            "availability probe exhausted the duration cap before retry"
        )
        self._sleep(min(seconds, remaining))
        self._require_duration_open(
            "availability probe exhausted the duration cap during retry wait"
        )

    @staticmethod
    def _validate_massive_artifact_lineage(
        artifact: AcquiredArtifact, request: HistoricalDataRequest
    ) -> None:
        raw = artifact.raw_artifact
        expected_relative = (
            f"raw/{request.request_id[:2]}/{request.request_id}/{artifact.content_sha256}.json"
        )
        expected_finding = QualityFinding(
            "source_availability_inferred",
            QualitySeverity.WARNING,
            "Provider source availability is conservatively set to local ingestion.",
        )
        if (
            artifact.request_id != request.request_id
            or artifact.relative_path != expected_relative
            or artifact.status_code != 200
            or raw.artifact_id.value != f"{artifact.request_id}:{artifact.content_sha256}"
            or raw.provenance_id.value != f"massive-rest-v1:{request.request_id}"
            or raw.source.source_id != SourceId("massive")
            or raw.source.source_reference != MassiveHttpsClient._massive_url(request)
            or raw.content.content_hash.digest != artifact.content_sha256
            or raw.content.byte_length != artifact.byte_length
            or raw.content_type != "application/json"
            or raw.availability.source_available_at != artifact.acquired_at
            or raw.availability.ingested_at != artifact.acquired_at
            or raw.recorded_at != artifact.acquired_at
            or raw.availability.source_availability_quality is not TimestampQuality.INFERRED
            or raw.quality.status is not QualityStatus.UNCERTAIN
            or raw.quality.findings != (expected_finding,)
        ):
            raise MassiveResponseDriftError(
                "immutable manifest lacks exact adapter-owned Massive lineage"
            )

    def _decode_manifest(self, value: object) -> tuple[AcquiredArtifact, HistoricalDataRequest]:
        if type(value) is not dict or set(value) != {
            "artifact",
            "content_sha256",
            "generation_id",
            "method",
            "path",
            "query",
            "request_id",
            "schema_version",
            "semantic_label",
            "sequence",
            "target_path",
        }:
            raise MassiveResponseDriftError("immutable manifest fields are invalid")
        if (
            value["method"] != "GET"
            or type(value["method"]) is not str
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 3
            or value["generation_id"] != self._generation_id
            or value["semantic_label"] != "artifact_manifest"
            or value["sequence"] != 0
            or type(value["path"]) is not str
            or type(value["query"]) is not list
        ):
            raise MassiveResponseDriftError("immutable manifest envelope is invalid")
        raw_query = cast(list[object], value["query"])
        query: list[tuple[str, str]] = []
        for item in raw_query:
            if (
                type(item) is not list
                or len(item) != 2
                or type(item[0]) is not str
                or type(item[1]) is not str
            ):
                raise MassiveResponseDriftError("immutable manifest query is invalid")
            query.append((item[0], item[1]))
        try:
            request = HistoricalDataRequest(value["path"], tuple(query))
            artifact = AcquiredArtifact.from_dict(value["artifact"])
        except (TypeError, ValueError) as error:
            raise MassiveResponseDriftError("immutable manifest content is invalid") from error
        expected = {
            "artifact": artifact.as_dict(),
            "content_sha256": artifact.content_sha256,
            "generation_id": self._generation_id,
            "method": "GET",
            "path": request.path,
            "query": [list(item) for item in request.query],
            "request_id": request.request_id,
            "schema_version": 3,
            "semantic_label": "artifact_manifest",
            "sequence": 0,
            "target_path": (
                f"manifests/{request.request_id[:2]}/{request.request_id}/"
                f"{artifact.content_sha256}.json"
            ),
        }
        if value != expected or artifact.request_id != request.request_id:
            raise MassiveResponseDriftError("immutable manifest is not canonical")
        self._validate_massive_artifact_lineage(artifact, request)
        return artifact, request

    def _load_verified_artifact(
        self, artifact: AcquiredArtifact
    ) -> tuple[AcquiredPayload, HistoricalDataRequest]:
        with self._resolved_authority_access():
            if not isinstance(artifact, AcquiredArtifact):
                raise TypeError("artifact must be AcquiredArtifact")
            body = self._read_private_bytes(artifact.relative_path)
            manifest_relative = (
                f"manifests/{artifact.request_id[:2]}/{artifact.request_id}/"
                f"{artifact.content_sha256}.json"
            )
            manifest = self.read_private_json(manifest_relative)
            try:
                manifest_artifact, manifest_request = self._decode_manifest(manifest)
            except MassiveResponseDriftError as error:
                raise MassiveResponseDriftError(
                    f"request {artifact.request_id} has an invalid immutable manifest"
                ) from error
            if manifest_artifact != artifact:
                raise MassiveResponseDriftError(
                    f"request {artifact.request_id} has altered immutable manifest metadata"
                )
            return AcquiredPayload(artifact, body), manifest_request

    def load(self, artifact: AcquiredArtifact) -> AcquiredPayload:
        """Read and verify one immutable raw response without contacting the provider."""
        with self.exclusive_bundle():
            self._require_generation_open()
            self._ensure_authority_guard_resolved()
            self._require_fresh_durable_duration(
                "private acquisition duration authority expired before artifact verification"
            )
            try:
                checkpoint = self._validated_provider_checkpoint(
                    self.read_private_json("probe/provider-checkpoint.json"),
                    expected_bundle_id=None,
                    require_clean=True,
                )
                verified_artifacts, _, verified_payloads = (
                    self._verify_checkpoint_artifact_bindings(checkpoint)
                )
            except (KeyError, TypeError, ValueError, OSError, MassiveAcquisitionError) as error:
                self._invalidate_authority_generation(
                    "artifact adoption rejected inconsistent clean checkpoint authority", error
                )
            checkpoint_artifacts = cast(dict[str, object], checkpoint["artifacts"])
            if artifact.as_dict() not in checkpoint_artifacts.values():
                raise MassiveResponseDriftError(
                    "raw and manifest bytes have no clean checkpoint authority"
                )
            adopted_payload: AcquiredPayload | None = None
            verified_labels = _ordered_probe_artifact_labels(tuple(checkpoint_artifacts))
            for label, verified_artifact in zip(verified_labels, verified_artifacts, strict=True):
                if verified_artifact == artifact:
                    adopted_payload = verified_payloads[label]
                    break
            if adopted_payload is None:
                raise MassiveResponseDriftError(
                    "raw and manifest bytes have no exact clean checkpoint authority"
                )
            self._require_fresh_durable_duration(
                "private acquisition duration authority expired before artifact adoption"
            )
            return adopted_payload

    @staticmethod
    def _reserved_private_path(relative_path: str) -> bool:
        relative_path = MassiveHttpsClient._canonical_private_relative_path(relative_path)
        normalized_path = unicodedata.normalize("NFKC", relative_path).casefold()
        try:
            filesystem_path = MassiveHttpsClient._canonical_private_relative_path(normalized_path)
        except ValueError:
            # Compatibility normalization can expose separators or traversal components that the
            # caller's original spelling concealed. Treat those aliases as reserved, never safe.
            return True
        return (
            filesystem_path == "raw"
            or filesystem_path.startswith("raw/")
            or filesystem_path == "manifests"
            or filesystem_path.startswith("manifests/")
            or filesystem_path == "state"
            or filesystem_path.startswith("state/")
            or filesystem_path == "empirical"
            or filesystem_path.startswith("empirical/")
            or filesystem_path
            in {
                "final-summary.json",
                "probe/horizon.json",
                "probe/latest.json",
                "probe/provider-checkpoint.json",
            }
            or filesystem_path == "probe/reports"
            or filesystem_path.startswith("probe/reports/")
            or filesystem_path.endswith(".lock")
        )

    def write_private_json(self, relative_path: str, value: object, *, replace: bool) -> Path:
        """Persist non-authoritative private JSON; reserved targets require typed writers."""
        relative_path = self._canonical_private_relative_path(relative_path)
        if self._reserved_private_path(relative_path):
            raise MassiveAcquisitionError(
                "reserved private acquisition path requires a typed semantic writer"
            )
        with self.exclusive_bundle():
            self._require_generation_open()
            self._ensure_authority_guard_resolved()
            return self._write_non_authoritative_private_json(relative_path, value, replace=replace)

    def _persist_empirical_artifact(
        self,
        *,
        phase: str,
        sequence: int,
        semantic_label: str,
        value: object,
    ) -> tuple[str, bytes]:
        """Publish one typed immutable empirical artifact in the current generation."""
        if phase not in {"selection", "selected", "holdout"}:
            raise ValueError("empirical artifact phase is invalid")
        if type(sequence) is not int or not 0 <= sequence <= 999:
            raise ValueError("empirical artifact sequence is invalid")
        if type(semantic_label) is not str or not semantic_label.startswith(f"{phase}:"):
            raise ValueError("empirical artifact semantic label is invalid")
        relative = f"empirical/{phase}/{sequence:03d}.json"
        request_id = sha256(
            self._canonical_json_bytes(
                {
                    "generation_id": self._generation_id,
                    "semantic_label": semantic_label,
                    "sequence": sequence,
                    "target_path": relative,
                }
            )
        ).hexdigest()
        content = self._canonical_json_bytes(
            {
                "generation_id": self._generation_id,
                "request_id": request_id,
                "schema_version": 1,
                "semantic_label": semantic_label,
                "sequence": sequence,
                "target_path": relative,
                "value": value,
            }
        )
        with self.exclusive_bundle():
            self._require_generation_open()
            self._ensure_authority_guard_resolved()
            self._ensure_directory(self._private_path(relative).parent)
            self._publish_guarded_authority(
                self._private_path(relative),
                content,
                immutable=True,
                request_id=request_id,
                semantic_label=semantic_label,
                sequence=sequence,
            )
        return relative, content

    @staticmethod
    def _empirical_authority_identity(value: str, *, label: str) -> str:
        if type(value) is not str or _EMPIRICAL_AUTHORITY_ID.fullmatch(value) is None:
            raise ValueError(f"{label} must be lowercase SHA-256 hexadecimal")
        return value

    def _open_storage_directory(self, components: tuple[str, ...]) -> int:
        """Open a root-relative directory beneath the descriptor-anchored private root."""
        descriptor, _ = self._open_bound_storage_directory(components)
        return descriptor

    def _open_bound_storage_directory(
        self, components: tuple[str, ...]
    ) -> tuple[int, tuple[tuple[str, _AuthorityTargetFingerprint], ...]]:
        """Open an empirical directory and retain every descriptor-anchored identity."""
        root_descriptor = getattr(self._bundle_lock_state.local, "descriptor", None)
        if not self._authority_lock_held() or type(root_descriptor) is not int:
            raise MassiveAcquisitionError(
                "durable empirical authority requires the descriptor-anchored root lock"
            )
        descriptor = os.dup(root_descriptor)
        binding: list[tuple[str, _AuthorityTargetFingerprint]] = []
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            for component in components:
                if not component or component in {".", ".."} or "/" in component:
                    raise ValueError("durable empirical authority path is not canonical")
                next_descriptor = os.open(component, flags, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = next_descriptor
                if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
                    raise ValueError("durable empirical authority contains an unsafe component")
                binding.append(
                    (
                        component,
                        self._authority_target_fingerprint_from_stat(os.fstat(descriptor)),
                    )
                )
            return descriptor, tuple(binding)
        except BaseException:
            os.close(descriptor)
            raise

    def _revalidate_storage_directory_binding(
        self,
        components: tuple[str, ...],
        expected: tuple[tuple[str, _AuthorityTargetFingerprint], ...],
    ) -> None:
        descriptor, actual = self._open_bound_storage_directory(components)
        try:
            if len(actual) != len(expected) or any(
                actual_name != expected_name
                or not self._same_authority_target_identity(expected_value, actual_value)
                for (expected_name, expected_value), (actual_name, actual_value) in zip(
                    expected, actual, strict=True
                )
            ):
                raise MassiveResponseDriftError(
                    "durable empirical authority lost its canonical directory binding"
                )
        finally:
            os.close(descriptor)
        self._bundle_ancestry_binding()

    def _ensure_storage_directories(self, components: tuple[str, ...]) -> int:
        """Create fixed non-authority container directories and durably return the leaf."""
        root_descriptor = getattr(self._bundle_lock_state.local, "descriptor", None)
        if not self._authority_lock_held() or type(root_descriptor) is not int:
            raise MassiveAcquisitionError(
                "durable empirical authority requires the descriptor-anchored root lock"
            )
        descriptor = os.dup(root_descriptor)
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            for component in components:
                if not component or component in {".", ".."} or "/" in component:
                    raise ValueError("durable empirical authority path is not canonical")
                try:
                    os.mkdir(component, mode=0o700, dir_fd=descriptor)
                    os.fsync(descriptor)
                except FileExistsError:
                    pass
                next_descriptor = os.open(component, flags, dir_fd=descriptor)
                if not stat.S_ISDIR(os.fstat(next_descriptor).st_mode):
                    raise ValueError("durable empirical authority contains an unsafe component")
                os.fchmod(next_descriptor, 0o700)
                os.fsync(next_descriptor)
                os.close(descriptor)
                descriptor = next_descriptor
            return descriptor
        except BaseException:
            os.close(descriptor)
            raise

    @staticmethod
    def _publish_claim_record(claim_descriptor: int, name: str, content: bytes) -> None:
        if name not in {"record.json", "tombstone.json"}:
            raise ValueError("durable empirical authority record name is invalid")
        temporary: str | None = None
        try:
            temporary = MassiveHttpsClient._write_temp(claim_descriptor, content)
            os.link(
                temporary,
                name,
                src_dir_fd=claim_descriptor,
                dst_dir_fd=claim_descriptor,
                follow_symlinks=False,
            )
            target = os.open(
                name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=claim_descriptor,
            )
            try:
                if not stat.S_ISREG(os.fstat(target).st_mode):
                    raise ValueError("durable empirical authority record is not regular")
                os.fchmod(target, 0o600)
                os.fsync(target)
            finally:
                os.close(target)
            os.fsync(claim_descriptor)
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary, dir_fd=claim_descriptor)
                except FileNotFoundError:
                    pass
            os.fsync(claim_descriptor)

    def _create_empirical_claim_directory(
        self,
        *,
        parent_components: tuple[str, ...],
        claim_name: str,
        content: bytes,
        expected_parent: _EmpiricalClaimBinding | None = None,
    ) -> _EmpiricalClaimBinding:
        """Create one permanent claim directory; the directory itself is the crash tombstone."""
        if claim_name in {"", ".", ".."} or "/" in claim_name:
            raise ValueError("durable empirical claim name is invalid")
        parent, parent_binding = self._open_bound_storage_directory(parent_components)
        if expected_parent is not None and (
            expected_parent.components != parent_components
            or not parent_binding
            or not self._same_authority_target_identity(
                expected_parent.directory, parent_binding[-1][1]
            )
        ):
            os.close(parent)
            raise MassiveResponseDriftError(
                "durable empirical authority prerequisite lost its inode binding"
            )
        claim: int | None = None
        claim_fingerprint: _AuthorityTargetFingerprint | None = None
        record_fingerprint: _AuthorityTargetFingerprint | None = None
        try:
            try:
                os.mkdir(claim_name, mode=0o700, dir_fd=parent)
            except FileExistsError as error:
                raise MassiveAcquisitionError(
                    "durable empirical authority was already consumed"
                ) from error
            os.fsync(parent)
            flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
            claim = os.open(claim_name, flags, dir_fd=parent)
            os.fchmod(claim, 0o700)
            os.fsync(claim)
            try:
                self._publish_claim_record(claim, "record.json", content)
            except BaseException:
                try:
                    tombstone = self._canonical_json_bytes(
                        {
                            "kind": "ambiguous-durable-authority-claim",
                            "schema_version": 1,
                        }
                    )
                    self._publish_claim_record(claim, "tombstone.json", tombstone)
                except BaseException:
                    pass
                raise
            os.fsync(claim)
            os.fsync(parent)
            claim_fingerprint = self._authority_target_fingerprint_from_stat(os.fstat(claim))
            record_fingerprint = self._authority_target_fingerprint_from_stat(
                os.stat("record.json", dir_fd=claim, follow_symlinks=False)
            )
        finally:
            if claim is not None:
                os.close(claim)
            os.close(parent)
        if claim_fingerprint is None or record_fingerprint is None:
            raise MassiveResponseDriftError(
                "durable empirical authority claim lost its descriptor binding"
            )
        self._revalidate_storage_directory_binding(parent_components, parent_binding)
        components = (*parent_components, claim_name)
        initial = _EmpiricalClaimBinding(
            components,
            (*parent_binding, (claim_name, claim_fingerprint)),
            claim_fingerprint,
            record_fingerprint,
            content,
            ("record.json",),
        )
        return self._revalidate_empirical_claim_binding(initial)

    def _revalidate_empirical_claim_binding(
        self,
        expected: _EmpiricalClaimBinding,
        *,
        entries: tuple[str, ...] | None = None,
    ) -> _EmpiricalClaimBinding:
        expected_entries = expected.entries if entries is None else tuple(sorted(entries))
        self._bundle_ancestry_binding()
        claim, ancestry = self._open_bound_storage_directory(expected.components)
        try:
            actual_claim = self._authority_target_fingerprint_from_stat(os.fstat(claim))
            if not self._same_authority_directory_ancestry(expected.ancestry, ancestry) or (
                expected.directory != actual_claim
                if entries is None
                else not self._same_authority_target_identity(expected.directory, actual_claim)
            ):
                raise MassiveResponseDriftError(
                    "durable empirical authority claim lost its inode binding"
                )
            actual_entries = tuple(sorted(os.listdir(claim)))
            if actual_entries != expected_entries:
                raise MassiveResponseDriftError(
                    "durable empirical authority claim is incomplete or inconsistent"
                )
            record = self._read_bound_regular_at(claim, "record.json")
            if record.content != expected.content or record.fingerprint != expected.record:
                raise MassiveResponseDriftError(
                    "durable empirical authority claim record changed before authority use"
                )
            named_record = self._authority_target_fingerprint_from_stat(
                os.stat("record.json", dir_fd=claim, follow_symlinks=False)
            )
            final_claim = self._authority_target_fingerprint_from_stat(os.fstat(claim))
            if (
                named_record != expected.record
                or final_claim != actual_claim
                or tuple(sorted(os.listdir(claim))) != expected_entries
            ):
                raise MassiveResponseDriftError(
                    "durable empirical authority claim changed during final verification"
                )
        finally:
            os.close(claim)
        return _EmpiricalClaimBinding(
            expected.components,
            ancestry,
            final_claim,
            expected.record,
            expected.content,
            expected_entries,
        )

    def _execute_empirical_authority_transition(
        self,
        operation: Callable[[list[_EmpiricalClaimBinding]], _LeaseResultT],
        *,
        require_open: bool = True,
    ) -> _LeaseResultT:
        """Build one empirical CAS result, then return it through the shared final lease."""
        with self.exclusive_bundle():
            if require_open:
                self._require_generation_open()
            final_bindings: list[_EmpiricalClaimBinding] = []
            result = operation(final_bindings)
            lease_spec = _FinalBoundaryLeaseSpec(
                False,
                None,
                require_open,
                empirical_claims=tuple(final_bindings),
            )
            return self._execute_after_converged_final_boundary_lease(lease_spec, lambda _: result)

    def _reserve_empirical_acquisition_scope(
        self, scope_identity: str, content: bytes
    ) -> _EmpiricalClaimBinding:
        scope = self._empirical_authority_identity(scope_identity, label="acquisition scope")

        def transition(
            final_bindings: list[_EmpiricalClaimBinding],
        ) -> _EmpiricalClaimBinding:
            parent = self._ensure_storage_directories(
                (_EMPIRICAL_AUTHORITY_ROOT, "scopes", scope[:2])
            )
            os.close(parent)
            binding = self._create_empirical_claim_directory(
                parent_components=(_EMPIRICAL_AUTHORITY_ROOT, "scopes", scope[:2]),
                claim_name=scope,
                content=content,
            )
            final_bindings.append(binding)
            return binding

        return self._execute_empirical_authority_transition(transition)

    @staticmethod
    def _require_empirical_scope_unfailed(binding: _EmpiricalClaimBinding) -> None:
        if "failure" in binding.entries:
            raise MassiveAcquisitionError("tombstoned empirical scope grants no authority")

    def _bind_empirical_raw_holdout(
        self,
        scope_identity: str,
        raw_identity: str,
        content: bytes,
        scope_binding: _EmpiricalClaimBinding,
    ) -> tuple[_EmpiricalClaimBinding, _EmpiricalClaimBinding, _EmpiricalClaimBinding]:
        scope = self._empirical_authority_identity(scope_identity, label="acquisition scope")
        raw = self._empirical_authority_identity(raw_identity, label="raw holdout identity")

        def transition(
            final_bindings: list[_EmpiricalClaimBinding],
        ) -> tuple[_EmpiricalClaimBinding, _EmpiricalClaimBinding, _EmpiricalClaimBinding]:
            current_scope = self._revalidate_empirical_claim_binding(scope_binding)
            self._require_empirical_scope_unfailed(current_scope)
            raw_parent = self._ensure_storage_directories(
                (_EMPIRICAL_AUTHORITY_ROOT, "raw", raw[:2])
            )
            os.close(raw_parent)
            raw_binding = self._create_empirical_claim_directory(
                parent_components=(_EMPIRICAL_AUTHORITY_ROOT, "raw", raw[:2]),
                claim_name=raw,
                content=content,
            )
            current_scope = self._revalidate_empirical_claim_binding(current_scope)
            scope_raw_binding = self._create_empirical_claim_directory(
                parent_components=(_EMPIRICAL_AUTHORITY_ROOT, "scopes", scope[:2], scope),
                claim_name="raw-binding",
                content=content,
                expected_parent=current_scope,
            )
            current_scope = self._revalidate_empirical_claim_binding(
                current_scope,
                entries=(*current_scope.entries, "raw-binding"),
            )
            raw_binding = self._revalidate_empirical_claim_binding(raw_binding)
            scope_raw_binding = self._revalidate_empirical_claim_binding(scope_raw_binding)
            final_bindings.extend((current_scope, raw_binding, scope_raw_binding))
            return current_scope, raw_binding, scope_raw_binding

        return self._execute_empirical_authority_transition(transition)

    def _claim_empirical_release(
        self,
        raw_identity: str,
        content: bytes,
        scope_binding: _EmpiricalClaimBinding | None = None,
        raw_binding: _EmpiricalClaimBinding | None = None,
        scope_raw_binding: _EmpiricalClaimBinding | None = None,
    ) -> tuple[
        _EmpiricalClaimBinding,
        _EmpiricalClaimBinding,
        _EmpiricalClaimBinding,
        _EmpiricalClaimBinding,
    ]:
        raw = self._empirical_authority_identity(raw_identity, label="raw holdout identity")
        if scope_binding is None or raw_binding is None or scope_raw_binding is None:
            raise MassiveAcquisitionError(
                "durable empirical authority was already consumed or lacks its verified binding"
            )

        def transition(
            final_bindings: list[_EmpiricalClaimBinding],
        ) -> tuple[
            _EmpiricalClaimBinding,
            _EmpiricalClaimBinding,
            _EmpiricalClaimBinding,
            _EmpiricalClaimBinding,
        ]:
            current_scope = self._revalidate_empirical_claim_binding(scope_binding)
            self._require_empirical_scope_unfailed(current_scope)
            current_raw = self._revalidate_empirical_claim_binding(raw_binding)
            current_scope_raw = self._revalidate_empirical_claim_binding(scope_raw_binding)
            release = self._create_empirical_claim_directory(
                parent_components=(_EMPIRICAL_AUTHORITY_ROOT, "raw", raw[:2], raw),
                claim_name="release",
                content=content,
                expected_parent=current_raw,
            )
            current_scope = self._revalidate_empirical_claim_binding(current_scope)
            current_raw = self._revalidate_empirical_claim_binding(
                current_raw,
                entries=(*current_raw.entries, "release"),
            )
            current_scope_raw = self._revalidate_empirical_claim_binding(current_scope_raw)
            release = self._revalidate_empirical_claim_binding(release)
            final_bindings.extend((current_scope, current_raw, current_scope_raw, release))
            return current_scope, current_raw, current_scope_raw, release

        return self._execute_empirical_authority_transition(transition)

    def _claim_empirical_terminal(
        self,
        raw_identity: str,
        content: bytes,
        scope_binding: _EmpiricalClaimBinding | None = None,
        raw_binding: _EmpiricalClaimBinding | None = None,
        scope_raw_binding: _EmpiricalClaimBinding | None = None,
        release_binding: _EmpiricalClaimBinding | None = None,
    ) -> tuple[
        _EmpiricalClaimBinding,
        _EmpiricalClaimBinding,
        _EmpiricalClaimBinding,
        _EmpiricalClaimBinding,
        _EmpiricalClaimBinding,
    ]:
        raw = self._empirical_authority_identity(raw_identity, label="raw holdout identity")
        if (
            scope_binding is None
            or raw_binding is None
            or scope_raw_binding is None
            or release_binding is None
        ):
            raise MassiveAcquisitionError(
                "durable empirical authority was already consumed or lacks its verified release binding"
            )

        def transition(
            final_bindings: list[_EmpiricalClaimBinding],
        ) -> tuple[
            _EmpiricalClaimBinding,
            _EmpiricalClaimBinding,
            _EmpiricalClaimBinding,
            _EmpiricalClaimBinding,
            _EmpiricalClaimBinding,
        ]:
            current_scope = self._revalidate_empirical_claim_binding(scope_binding)
            self._require_empirical_scope_unfailed(current_scope)
            current_raw = self._revalidate_empirical_claim_binding(raw_binding)
            current_scope_raw = self._revalidate_empirical_claim_binding(scope_raw_binding)
            current_release = self._revalidate_empirical_claim_binding(release_binding)
            release_components = (
                _EMPIRICAL_AUTHORITY_ROOT,
                "raw",
                raw[:2],
                raw,
                "release",
            )
            release, release_directory_binding = self._open_bound_storage_directory(
                release_components
            )
            os.close(release)
            terminal = self._create_empirical_claim_directory(
                parent_components=(_EMPIRICAL_AUTHORITY_ROOT, "raw", raw[:2], raw),
                claim_name="terminal",
                content=content,
                expected_parent=current_raw,
            )
            self._revalidate_storage_directory_binding(
                release_components, release_directory_binding
            )
            current_scope = self._revalidate_empirical_claim_binding(current_scope)
            current_raw = self._revalidate_empirical_claim_binding(
                current_raw,
                entries=(*current_raw.entries, "terminal"),
            )
            current_scope_raw = self._revalidate_empirical_claim_binding(current_scope_raw)
            current_release = self._revalidate_empirical_claim_binding(current_release)
            terminal = self._revalidate_empirical_claim_binding(terminal)
            final_bindings.extend(
                (
                    current_scope,
                    current_raw,
                    current_scope_raw,
                    current_release,
                    terminal,
                )
            )
            return (
                current_scope,
                current_raw,
                current_scope_raw,
                current_release,
                terminal,
            )

        return self._execute_empirical_authority_transition(transition)

    def _tombstone_empirical_scope(
        self,
        scope_identity: str,
        content: bytes,
        scope_binding: _EmpiricalClaimBinding,
    ) -> tuple[_EmpiricalClaimBinding, _EmpiricalClaimBinding]:
        scope = self._empirical_authority_identity(scope_identity, label="acquisition scope")

        def transition(
            final_bindings: list[_EmpiricalClaimBinding],
        ) -> tuple[_EmpiricalClaimBinding, _EmpiricalClaimBinding]:
            current_scope = self._revalidate_empirical_claim_binding(scope_binding)
            failure = self._create_empirical_claim_directory(
                parent_components=(_EMPIRICAL_AUTHORITY_ROOT, "scopes", scope[:2], scope),
                claim_name="failure",
                content=content,
                expected_parent=current_scope,
            )
            current_scope = self._revalidate_empirical_claim_binding(
                current_scope,
                entries=(*current_scope.entries, "failure"),
            )
            failure = self._revalidate_empirical_claim_binding(failure)
            final_bindings.extend((current_scope, failure))
            return current_scope, failure

        return self._execute_empirical_authority_transition(transition, require_open=False)

    def _write_non_authoritative_private_json(
        self, relative_path: str, value: object, *, replace: bool
    ) -> Path:
        if self._duration_started_at is not None:
            self._require_duration_open(
                "private acquisition duration cap reached before checkpoint persistence"
            )
        if self._object_contains_configured_credential(value):
            raise MassiveAcquisitionError("private JSON contains prohibited credential material")
        content = json.dumps(
            value, ensure_ascii=True, separators=(",", ":"), sort_keys=True
        ).encode("ascii")
        if self._api_key.encode("ascii") in content:
            raise MassiveAcquisitionError("private JSON contains prohibited credential material")
        target = self._private_path(relative_path)
        self._ensure_directory(target.parent)
        if self._duration_started_at is not None:
            self._require_duration_open(
                "private acquisition duration cap reached before checkpoint persistence"
            )
        request_id, semantic_label, sequence = self._private_json_authority_context(
            relative_path, value, content
        )
        self._publish_guarded_authority(
            target,
            content,
            immutable=not replace,
            request_id=request_id,
            semantic_label=semantic_label,
            sequence=sequence,
        )
        if self._duration_started_at is not None:
            self._require_duration_open(
                "private acquisition duration cap reached during checkpoint persistence"
            )
            if relative_path == "probe/provider-checkpoint.json":
                self._require_fresh_durable_duration(
                    "private acquisition duration cap reached after durable checkpoint publication"
                )
        return target

    def persist_probe_horizon(self, horizon: FrozenProbeHorizon) -> None:
        if type(horizon) is not FrozenProbeHorizon:
            raise TypeError("horizon must be an exact FrozenProbeHorizon")
        with self.exclusive_bundle():
            self._require_generation_open()
            self._ensure_authority_guard_resolved()
            if horizon.generation_id != self._generation_id:
                self._invalidate_authority_generation(
                    "frozen probe horizon belongs to a different generation"
                )
            try:
                horizon.validate_exact_semantics()
            except ValueError as error:
                self._invalidate_authority_generation(
                    "frozen probe horizon is not exact calendar authority", error
                )
            self._require_fresh_durable_duration(
                "private acquisition deadline reached before horizon publication"
            )
            content = horizon.canonical_bytes()
            self._publish_guarded_authority(
                self._private_path("probe/horizon.json"),
                content,
                immutable=True,
                request_id=horizon.state_sha256,
                semantic_label="probe_horizon",
                sequence=0,
            )
            self._require_fresh_durable_duration(
                "private acquisition deadline reached after horizon publication"
            )

    @staticmethod
    def _report_receipt_sequence(report: PrivateProbeReport) -> int:
        value = json.loads(report.canonical_json)
        request_count = value.get("request_count") if type(value) is dict else None
        return request_count if type(request_count) is int and request_count >= 0 else 0

    def persist_probe_report(self, report: PrivateProbeReport) -> None:
        """Atomically publish only this generation's fully successful final summary."""
        if type(report) is not PrivateProbeReport:
            raise TypeError("report must be an exact PrivateProbeReport")
        if self._bytes_contain_configured_credential(report.canonical_json):
            self.abort_generation()
            raise MassiveAuthorizationError(
                "private report contains prohibited credential material"
            )
        value = json.loads(
            report.canonical_json,
            object_pairs_hook=_reject_duplicate_private_keys,
            parse_constant=_reject_nonfinite_private_number,
        )
        completion = self._completed_probe
        expected_fields = {
            "artifact_count",
            "artifact_manifest_sha256",
            "blocker",
            "calendar",
            "checks",
            "cheapest_paid_tier_fix",
            "completed_at",
            "elapsed_seconds",
            "estimated_bulk",
            "free_disk_bytes",
            "minimum_request_interval_seconds",
            "outcome",
            "passed",
            "progress_snapshot_available",
            "request_count",
            "required_free_disk_bytes",
            "response_bytes",
            "schema_version",
            "started_at",
        }
        if (
            type(value) is not dict
            or set(value) != expected_fields
            or value.get("outcome") != "PASS"
            or value.get("passed") is not True
            or value.get("blocker") is not None
            or completion is None
            or completion.generation != self._generation_id
        ):
            self.abort_generation()
            raise MassiveResponseDriftError(
                "only a fully completed passing probe may publish a final summary"
            )
        horizon = self._exact_frozen_probe_horizon()
        checkpoint = self._provider_checkpoint(completion.bundle_id)
        artifacts, _, _ = self._verify_checkpoint_artifact_bindings(
            checkpoint, expected_sessions=horizon.sessions
        )
        evidence = completion.evidence
        budget = completion.budget
        provider_checks = [item.as_dict() for item in evidence.checks]
        checks = value.get("checks")
        calendar = value.get("calendar")
        bulk = value.get("estimated_bulk")
        free_disk = value.get("free_disk_bytes")
        required_free = value.get("required_free_disk_bytes")
        projected_requests = evidence.request_count + evidence.estimated_bulk_requests
        projected_bytes = evidence.response_bytes + evidence.estimated_bulk_raw_bytes
        estimated_duration = budget.estimated_duration_seconds(
            evidence.estimated_bulk_requests,
            self._minimum_interval_seconds,
            estimated_raw_bytes=evidence.estimated_bulk_raw_bytes,
            existing_requests=evidence.request_count,
            existing_raw_bytes=evidence.response_bytes,
        )
        projected_duration = evidence.elapsed_seconds + estimated_duration
        expected_required_free = budget.required_free_bytes(evidence.estimated_bulk_raw_bytes)
        expected_estimate_evidence = (
            f"current plus bulk projects {projected_requests} requests, "
            f"{projected_bytes} bytes, {math.ceil(projected_duration)} seconds; free "
            f"{free_disk}, required {expected_required_free}"
        )
        try:
            completed_at = _strict_metrics_timestamp(
                value.get("completed_at"), field_name="completed_at"
            )
        except ValueError as error:
            self.abort_generation()
            raise MassiveResponseDriftError(
                "passing probe report completion timestamp is invalid"
            ) from error
        if (
            horizon.generation_id != self._generation_id
            or horizon.state_sha256 != completion.horizon_sha256
            or checkpoint.get("state_sha256") != completion.checkpoint_sha256
            or len(artifacts)
            != len(
                _require_complete_probe_labels(
                    tuple(cast(dict[str, object], checkpoint["artifacts"]))
                )
            )
            or type(checks) is not list
            or checks[: len(provider_checks)] != provider_checks
            or len(checks) != len(provider_checks) + 1
            or type(checks[-1]) is not dict
            or set(checks[-1]) != {"evidence", "name", "passed"}
            or checks[-1].get("name") != "request_byte_time_disk_estimates"
            or checks[-1].get("passed") is not True
            or checks[-1].get("evidence") != expected_estimate_evidence
            or type(calendar) is not dict
            or calendar
            != {
                "first_session": horizon.sessions[0].session_date.isoformat(),
                "last_session": horizon.sessions[-1].session_date.isoformat(),
                "session_count": 500,
                "version": horizon.calendar_version,
            }
            or type(bulk) is not dict
            or set(bulk) != {"duration_seconds", "raw_bytes", "requests"}
            or bulk.get("requests") != evidence.estimated_bulk_requests
            or bulk.get("raw_bytes") != evidence.estimated_bulk_raw_bytes
            or bulk.get("duration_seconds") != estimated_duration
            or value.get("artifact_count") != evidence.artifact_count
            or value.get("artifact_manifest_sha256") != evidence.artifact_manifest_sha256
            or value.get("request_count") != evidence.request_count
            or value.get("response_bytes") != evidence.response_bytes
            or value.get("elapsed_seconds") != math.ceil(evidence.elapsed_seconds)
            or value.get("progress_snapshot_available") is not True
            or value.get("minimum_request_interval_seconds") != self._minimum_interval_seconds
            or value.get("schema_version") != 4
            or value.get("started_at")
            != horizon.started_at.value.isoformat().replace("+00:00", "Z")
            or type(free_disk) is not int
            or type(required_free) is not int
            or required_free != expected_required_free
            or free_disk < required_free
            or projected_requests > budget.maximum_requests
            or projected_bytes > budget.maximum_raw_bytes
            or projected_duration > budget.maximum_duration_seconds
            or value.get("cheapest_paid_tier_fix")
            != "not applicable; the Basic probe passed and no purchase is authorized"
            or completed_at < horizon.started_at.value
        ):
            self.abort_generation()
            raise MassiveResponseDriftError(
                "passing probe report does not bind the completed current-generation evidence"
            )
        sequence = self._report_receipt_sequence(report)
        target_relative = "final-summary.json"
        envelope = {
            "generation_id": self._generation_id,
            "request_id": report.report_sha256,
            "schema_version": 1,
            "semantic_label": "final_probe_summary",
            "sequence": sequence,
            "summary": value,
            "summary_sha256": report.report_sha256,
            "target_path": target_relative,
        }
        content = self._canonical_json_bytes(envelope)
        try:
            with self.exclusive_bundle():
                self._require_generation_open()
                self._ensure_authority_guard_resolved()
                self._require_fresh_durable_duration(
                    "private acquisition deadline reached before report publication"
                )
                self._publish_guarded_authority(
                    self._private_path(target_relative),
                    content,
                    immutable=True,
                    request_id=report.report_sha256,
                    semantic_label="final_probe_summary",
                    sequence=sequence,
                )
        except BaseException:
            self.abort_generation()
            raise

    def _verified_empirical_probe_binding(self) -> _EmpiricalProbeBinding:
        """Re-prove the live persisted PASS immediately before empirical bulk work."""
        with self.exclusive_bundle():
            self._require_generation_open()
            self._ensure_authority_guard_resolved()
            self._require_fresh_durable_duration(
                "private acquisition deadline reached before empirical admission"
            )
            completion = self._completed_probe
            if completion is None or completion.generation != self._generation_id:
                raise MassiveResponseDriftError(
                    "empirical admission requires this live generation's completed probe"
                )
            horizon = self._exact_frozen_probe_horizon()
            checkpoint = self._provider_checkpoint(completion.bundle_id)
            artifacts, _, _ = self._verify_checkpoint_artifact_bindings(
                checkpoint,
                expected_sessions=horizon.sessions,
            )
            try:
                content = self._read_private_bytes("final-summary.json")
                envelope = json.loads(
                    content,
                    object_pairs_hook=_reject_duplicate_private_keys,
                    parse_constant=_reject_nonfinite_private_number,
                )
                if type(envelope) is not dict or set(envelope) != {
                    "generation_id",
                    "request_id",
                    "schema_version",
                    "semantic_label",
                    "sequence",
                    "summary",
                    "summary_sha256",
                    "target_path",
                }:
                    raise ValueError
                summary = envelope["summary"]
                report = PrivateProbeReport.from_value(summary)
                metrics_content = self._read_private_bytes("state/acquisition-metrics.json")
                metrics_value = json.loads(
                    metrics_content,
                    object_pairs_hook=_reject_duplicate_private_keys,
                    parse_constant=_reject_nonfinite_private_number,
                )
                metrics = _strict_metrics_state(
                    metrics_value,
                    expected_generation=self._generation_id,
                )
            except (
                KeyError,
                OSError,
                TypeError,
                ValueError,
                UnicodeDecodeError,
                json.JSONDecodeError,
            ) as error:
                self._invalidate_authority_generation(
                    "empirical admission rejected incomplete persisted probe evidence",
                    error,
                )
            evidence = completion.evidence
            expected_sequence = self._report_receipt_sequence(report)
            if (
                content != self._canonical_json_bytes(envelope)
                or envelope.get("generation_id") != self._generation_id
                or envelope.get("request_id") != report.report_sha256
                or type(envelope.get("schema_version")) is not int
                or envelope.get("schema_version") != 1
                or envelope.get("summary_sha256") != report.report_sha256
                or envelope.get("semantic_label") != "final_probe_summary"
                or type(envelope.get("sequence")) is not int
                or envelope.get("sequence") != expected_sequence
                or expected_sequence != evidence.request_count
                or envelope.get("target_path") != "final-summary.json"
                or type(summary) is not dict
                or summary.get("outcome") != "PASS"
                or summary.get("passed") is not True
                or summary.get("blocker") is not None
                or horizon.state_sha256 != completion.horizon_sha256
                or checkpoint.get("state_sha256") != completion.checkpoint_sha256
                or len(artifacts)
                != len(
                    _require_complete_probe_labels(
                        tuple(cast(dict[str, object], checkpoint["artifacts"]))
                    )
                )
                or checkpoint.get("pending_requests") != {}
                or metrics_content != self._canonical_json_bytes(metrics_value)
                or metrics.network_requests != evidence.request_count
                or metrics.network_bytes != evidence.response_bytes
                or metrics.sequence != evidence.request_count + evidence.response_bytes
                or summary.get("artifact_count") != evidence.artifact_count
                or summary.get("artifact_manifest_sha256") != evidence.artifact_manifest_sha256
                or summary.get("request_count") != evidence.request_count
                or summary.get("response_bytes") != evidence.response_bytes
            ):
                self._invalidate_authority_generation(
                    "empirical admission rejected altered persisted probe evidence"
                )
            self._ensure_authority_guard_resolved()
            self._bundle_ancestry_binding()
            return _EmpiricalProbeBinding(horizon, report.report_sha256, completion.budget)

    def abort_generation(self) -> None:
        """Make this failed current-process generation permanently inert."""
        self._duration_expired = True
        try:
            self._persist_generation_tombstone("private availability probe did not pass")
        except BaseException:
            # No later process can adopt this unique generation. The in-memory expired bit closes
            # the current client even when the best-effort forensic marker itself cannot commit.
            return

    def read_private_json(self, relative_path: str) -> object | None:
        """Read a private checkpoint, returning None when it has not been created."""
        with self._resolved_authority_access():
            persisted = self._read_authority_bound_optional_private_file(relative_path)
            if persisted is None:
                return None
            try:
                value: object = json.loads(
                    persisted.content,
                    object_pairs_hook=_reject_duplicate_private_keys,
                    parse_constant=_reject_nonfinite_private_number,
                )
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise MassiveResponseDriftError("private checkpoint is not strict JSON") from error
            return value

    def _throttle(self, budget: AcquisitionBudget) -> None:
        del budget

        def validated_remaining(wall_now: datetime, monotonic_now: float) -> float:
            wall_started = self._last_request_started_at
            shared_started = self._parent_bundle_lock_state.last_request_started_by_clock.get(
                self._pacing_clock_key
            )
            local_started = self._last_request_started
            monotonic_started = (
                shared_started
                if local_started is None
                else local_started
                if shared_started is None
                else max(local_started, shared_started)
            )
            cooldown_deadline = self._process_cooldown_deadline
            if cooldown_deadline is None:
                raise MassiveResponseDriftError(
                    "private acquisition lease has no monotonic startup cooldown"
                )
            cooldown_remaining = max(0.0, cooldown_deadline - monotonic_now)
            if wall_started is None and monotonic_started is None:
                return cooldown_remaining
            if wall_started is not None:
                wall_elapsed = (wall_now - wall_started).total_seconds()
                if wall_elapsed < 0:
                    self._expire_duration_authority(
                        MassiveResponseDriftError(
                            "private acquisition pacing cannot continue across a backward wall clock"
                        )
                    )
            if monotonic_started is not None:
                monotonic_elapsed = monotonic_now - monotonic_started
                if monotonic_elapsed < 0:
                    self._expire_duration_authority(
                        MassiveResponseDriftError(
                            "private acquisition pacing cannot continue across a backward "
                            "monotonic clock"
                        )
                    )
                elapsed = monotonic_elapsed
            else:
                elapsed = wall_elapsed
            return max(cooldown_remaining, self._minimum_interval_seconds - elapsed, 0.0)

        wall_now, _ = self._require_duration_open(
            "availability probe exhausted the duration cap before pacing wait"
        )
        current = self._monotonic_observed
        remaining = validated_remaining(wall_now, current)
        if remaining > 0:
            duration_remaining = self._remaining_duration_seconds
            self._sleep(min(remaining, duration_remaining))
            wall_now, _ = self._require_duration_open(
                "availability probe exhausted the duration cap during pacing wait"
            )
            current = self._monotonic_observed
            if validated_remaining(wall_now, current) > 0:
                self._expire_duration_authority(
                    MassiveResponseDriftError(
                        "private acquisition pacing clocks did not prove the minimum interval"
                    )
                )
        self._last_request_started = current
        self._last_request_started_at = wall_now
        self._parent_bundle_lock_state.last_request_started_by_clock[self._pacing_clock_key] = (
            current
        )

    def _retry_delay(self, headers: Message[str, str], attempt: int) -> float:
        raw_value = headers.get("Retry-After")
        if raw_value:
            try:
                seconds = float(int(raw_value))
            except (ValueError, OverflowError):
                try:
                    parsed = parsedate_to_datetime(raw_value)
                    if parsed.tzinfo is None:
                        parsed = parsed.replace(tzinfo=UTC)
                    seconds = max(
                        0.0,
                        (parsed.astimezone(UTC) - self._wall_clock_sample()).total_seconds(),
                    )
                except (TypeError, ValueError, OverflowError):
                    seconds = float(2 ** (attempt - 1))
        else:
            seconds = float(2 ** (attempt - 1))
        return min(max(seconds, 0.0), float(self._maximum_retry_after_seconds))

    def _validate_response(
        self,
        response: _Response,
        request: HistoricalDataRequest,
        *,
        request_attempt: int,
    ) -> int:
        try:
            status = response.status
        except BaseException:
            raise _MassiveResponseContractError(
                f"request {request.request_id} returned an invalid HTTP status"
            ) from None
        if type(status) is not int or not 100 <= status <= 599:
            raise _MassiveResponseContractError(
                f"request {request.request_id} returned an invalid HTTP status"
            )
        final_destination = self._exact_response_destination(response, request)
        if status != 200:
            raise _MassiveProviderStatusError(
                f"request {request.request_id} returned unexpected status {status}",
                status,
                request_attempt=request_attempt,
                final_destination=final_destination,
            )
        try:
            content_type = response.headers.get("Content-Type", "")
        except BaseException:
            content_type = None
        if type(content_type) is not str or "application/json" not in content_type.lower():
            raise _MassiveResponseContractError(
                f"request {request.request_id} returned a non-JSON content type"
            )
        return status

    def _exact_response_destination(
        self,
        response: _Response | HTTPError,
        request: HistoricalDataRequest,
    ) -> str:
        """Return the transport-observed destination only when it is exactly canonical."""
        try:
            observed = response.geturl()
        except BaseException:
            raise _MassiveResponseContractError(
                f"request {request.request_id} final destination is unavailable"
            ) from None
        if type(observed) is not str:
            raise _MassiveResponseContractError(
                f"request {request.request_id} final destination is unverifiable"
            )
        try:
            final_request = self._request_from_url(observed)
        except MassiveAuthorizationError:
            raise
        except MassiveAcquisitionError:
            raise _MassiveResponseContractError(
                f"request {request.request_id} final destination is unverifiable"
            ) from None
        canonical = self._massive_url(request)
        if observed != canonical or final_request != request:
            raise _MassiveResponseContractError(
                f"request {request.request_id} changed destination at the HTTPS boundary"
            )
        return observed

    def _freeze(
        self, request: HistoricalDataRequest, body: bytes, status_code: int
    ) -> AcquiredPayload:
        content_digest = sha256(body).hexdigest()
        relative = f"raw/{request.request_id[:2]}/{request.request_id}/{content_digest}.json"
        target = self._private_path(relative)
        self._ensure_directory(target.parent)
        self._require_duration_open(
            f"request {request.request_id} reached the duration cap before raw persistence"
        )
        self._publish_guarded_authority(
            target,
            body,
            immutable=True,
            request_id=request.request_id,
            semantic_label="raw_artifact",
            sequence=0,
        )
        self._require_duration_open(
            f"request {request.request_id} reached the duration cap during raw persistence"
        )
        manifest_relative = (
            f"manifests/{request.request_id[:2]}/{request.request_id}/{content_digest}.json"
        )
        manifest_target = self._private_path(manifest_relative)
        self._ensure_directory(manifest_target.parent)
        if self._read_optional_private_file(manifest_relative) is not None:
            existing = self.read_private_json(manifest_relative)
            try:
                artifact, manifest_request = self._decode_manifest(existing)
            except MassiveResponseDriftError as error:
                raise MassiveResponseDriftError(
                    f"request {request.request_id} has an invalid immutable manifest"
                ) from error
            if manifest_request != request or (
                artifact.request_id != request.request_id
                or artifact.content_sha256 != content_digest
                or artifact.byte_length != len(body)
                or artifact.relative_path != relative
                or artifact.status_code != status_code
                or artifact.raw_artifact.source.source_reference != self._massive_url(request)
            ):
                raise MassiveResponseDriftError(
                    f"request {request.request_id} has altered immutable manifest metadata"
                )
        else:
            self._require_duration_open(
                f"request {request.request_id} reached the duration cap before manifest persistence"
            )
            acquired_at = UtcTimestamp(self._wall_clock_sample())
            raw_artifact = RawArtifact(
                RawArtifactId(f"{request.request_id}:{content_digest}"),
                ProvenanceId(f"massive-rest-v1:{request.request_id}"),
                SourceReference(SourceId("massive"), self._massive_url(request)),
                ContentIdentity.from_bytes(body),
                Availability(acquired_at, TimestampQuality.INFERRED, acquired_at),
                acquired_at,
                QualityAssessment(
                    QualityStatus.UNCERTAIN,
                    (
                        QualityFinding(
                            "source_availability_inferred",
                            QualitySeverity.WARNING,
                            "Provider source availability is conservatively set to local ingestion.",
                        ),
                    ),
                ),
                content_type="application/json",
            )
            artifact = AcquiredArtifact(
                request.request_id,
                content_digest,
                len(body),
                relative,
                acquired_at,
                status_code,
                raw_artifact,
            )
            self._validate_massive_artifact_lineage(artifact, request)
            manifest = {
                "artifact": artifact.as_dict(),
                "content_sha256": content_digest,
                "generation_id": self._generation_id,
                "method": "GET",
                "path": request.path,
                "query": [list(item) for item in request.query],
                "request_id": request.request_id,
                "schema_version": 3,
                "semantic_label": "artifact_manifest",
                "sequence": 0,
                "target_path": manifest_relative,
            }
            manifest_content = json.dumps(
                manifest, ensure_ascii=True, separators=(",", ":"), sort_keys=True
            ).encode("ascii")
            self._publish_guarded_authority(
                manifest_target,
                manifest_content,
                immutable=True,
                request_id=request.request_id,
                semantic_label="artifact_manifest",
                sequence=0,
            )
            self._require_duration_open(
                f"request {request.request_id} reached the duration cap during manifest persistence"
            )
        self._require_duration_open(
            f"request {request.request_id} reached the duration cap before raw adoption"
        )
        return AcquiredPayload(artifact, body)

    def probe_availability(
        self, sessions: tuple[XnysSession, ...], budget: AcquisitionBudget
    ) -> ProviderProbeEvidence:
        """Serialize one complete semantic probe/checkpoint transaction across processes."""
        with self._provider_checkpoint_lock():
            self._require_generation_open()
            self._ensure_authority_guard_resolved()
            with self._metrics_lock():
                self._refresh_metrics_for_attempt(persist=False)
                self._prepare_duration_budget(budget)
            evidence = self._probe_availability_locked(sessions, budget)
            bundle_id = self._probe_bundle_id(sessions)
            checkpoint = self._provider_checkpoint(bundle_id)
            artifacts, _, _ = self._verify_checkpoint_artifact_bindings(
                checkpoint, expected_sessions=sessions
            )
            horizon = self._exact_frozen_probe_horizon()
            complete_labels = _require_complete_probe_labels(
                tuple(cast(dict[str, object], checkpoint["artifacts"]))
            )
            if (
                len(artifacts) != len(complete_labels)
                or checkpoint.get("sequence") != 2 * len(complete_labels)
                or checkpoint.get("pending_requests") != {}
            ):
                self._invalidate_authority_generation(
                    "completed probe checkpoint is not an exact clean artifact prefix"
                )
            self._completed_probe = _CompletedProbe(
                self._generation_id,
                bundle_id,
                horizon.state_sha256,
                _strict_sha256(
                    checkpoint.get("state_sha256"), field_name="checkpoint_state_sha256"
                ),
                evidence,
                budget,
            )
            return evidence

    @staticmethod
    def _validate_probe_progress_request(
        label: str,
        request: HistoricalDataRequest,
        sessions: tuple[XnysSession, ...],
    ) -> None:
        """Bind a completed checkpoint label to its immutable manifest request."""
        session0 = sessions[0].session_date.isoformat()
        last_date = sessions[-1].session_date.isoformat()
        exact: HistoricalDataRequest | None = None
        if label == "grouped_daily_canary":
            exact = HistoricalDataRequest(
                f"/v2/aggs/grouped/locale/us/market/stocks/{last_date}",
                (("adjusted", "false"), ("include_otc", "false")),
            )
        elif label == _MEMBERSHIP_PAGE_LABELS[0]:
            exact = dated_xnys_common_stock_membership_request(sessions[0].session_date)
        elif label in _MEMBERSHIP_PAGE_LABELS[1:]:
            if (
                request.path != "/v3/reference/tickers"
                or len(request.query) != 1
                or request.query[0][0] != "cursor"
                or not request.query[0][1]
            ):
                raise MassiveResponseDriftError(
                    "provider progress artifact does not match its checkpoint label"
                )
            return
        elif label == _SPY_BENCHMARK_DETAIL_LABEL:
            exact = dated_spy_benchmark_request(sessions[0].session_date)
        elif label == "inactive_xnys_common_stocks":
            exact = HistoricalDataRequest(
                "/v3/reference/tickers",
                (
                    ("active", "false"),
                    ("exchange", "XNYS"),
                    ("limit", "1000"),
                    ("market", "stocks"),
                    ("order", "desc"),
                    ("sort", "ticker"),
                    ("type", "CS"),
                ),
            )
        elif label in _INACTIVE_DETAIL_LABELS:
            if _TICKER_DETAIL_PATH.fullmatch(request.path) is None or request.query != (
                ("date", session0),
            ):
                raise MassiveResponseDriftError(
                    "provider progress artifact does not match its checkpoint label"
                )
            return
        elif label.startswith("minute_sample_"):
            ticker = label.removeprefix("minute_sample_")
            if ticker not in _SAMPLE_TICKERS:
                raise MassiveResponseDriftError("provider progress artifact label is invalid")
            sample = minute_sample_xnys_sessions(sessions)
            exact = HistoricalDataRequest(
                (
                    f"/v2/aggs/ticker/{ticker}/range/1/minute/"
                    f"{sample[0].session_date}/{sample[-1].session_date}"
                ),
                (("adjusted", "false"), ("limit", "50000"), ("sort", "asc")),
            )
        elif label == "splits_sample":
            exact = HistoricalDataRequest(
                "/v3/reference/splits",
                (
                    ("execution_date.gte", session0),
                    ("execution_date.lte", last_date),
                    ("limit", "10"),
                    ("order", "asc"),
                    ("sort", "execution_date"),
                ),
            )
        elif label == "dividends_sample":
            exact = HistoricalDataRequest(
                "/v3/reference/dividends",
                (
                    ("ex_dividend_date.gte", session0),
                    ("ex_dividend_date.lte", last_date),
                    ("limit", "10"),
                    ("order", "asc"),
                    ("sort", "ex_dividend_date"),
                ),
            )
        elif label == _TICKER_EVENT_WITNESS_DETAIL_LABEL:
            exact = MassiveHttpsClient._ticker_event_witness_detail_request(sessions)
        elif label == "ticker_events_sample":
            if _TICKER_EVENTS_PATH.fullmatch(request.path) is None or request.query != (
                ("types", "ticker_change"),
            ):
                raise MassiveResponseDriftError(
                    "provider progress artifact does not match its checkpoint label"
                )
            return
        if exact is None or request != exact:
            raise MassiveResponseDriftError(
                "provider progress artifact does not match its checkpoint label"
            )

    def _exact_frozen_probe_horizon(self) -> FrozenProbeHorizon:
        horizon_value = self.read_private_json("probe/horizon.json")
        if horizon_value is None:
            raise MassiveResponseDriftError(
                "provider checkpoint has no exact frozen horizon authority"
            )
        try:
            horizon = FrozenProbeHorizon.from_dict(horizon_value)
            horizon.validate_exact_semantics()
        except (TypeError, ValueError) as error:
            raise MassiveResponseDriftError(
                "provider checkpoint frozen horizon is invalid"
            ) from error
        if horizon.generation_id != self._generation_id:
            raise MassiveResponseDriftError(
                "provider checkpoint frozen horizon generation is invalid"
            )
        if self._read_private_bytes("probe/horizon.json") != horizon.canonical_bytes():
            raise MassiveResponseDriftError("provider checkpoint frozen horizon is not canonical")
        return horizon

    def _verify_checkpoint_artifact_bindings(
        self,
        checkpoint: Mapping[str, object],
        *,
        expected_sessions: tuple[XnysSession, ...] | None = None,
    ) -> tuple[
        tuple[AcquiredArtifact, ...],
        dict[str, HistoricalDataRequest],
        dict[str, AcquiredPayload],
    ]:
        """Verify the complete frozen horizon, manifest semantics, and predecessor chain."""
        horizon = self._exact_frozen_probe_horizon()
        sessions = horizon.sessions
        if expected_sessions is not None and sessions != expected_sessions:
            raise MassiveResponseDriftError("provider checkpoint frozen horizon changed")
        if checkpoint.get("horizon_sha256") != horizon.state_sha256 or checkpoint.get(
            "bundle_id"
        ) != self._probe_bundle_id(sessions):
            raise MassiveResponseDriftError(
                "provider checkpoint bundle does not bind the exact frozen horizon"
            )
        lineage = cast(_DeadlineLineage, self._deadline_lineage)
        try:
            checkpoint_deadline = _strict_metrics_timestamp(
                checkpoint.get("deadline_effective_at"), field_name="deadline_effective_at"
            )
        except (TypeError, ValueError) as error:
            raise MassiveResponseDriftError(
                "provider checkpoint deadline lineage binding is invalid"
            ) from error
        if (
            checkpoint.get("deadline_lineage_head") != lineage.head_sha256
            or checkpoint_deadline != lineage.effective_deadline_at
        ):
            raise MassiveResponseDriftError(
                "provider checkpoint does not bind the exact deadline lineage head"
            )

        artifact_values = checkpoint.get("artifacts")
        if type(artifact_values) is not dict:
            raise MassiveResponseDriftError("provider checkpoint artifacts are invalid")
        artifact_mapping = cast(dict[str, object], artifact_values)
        ordered_labels = _ordered_probe_artifact_labels(tuple(artifact_mapping))
        artifacts: list[AcquiredArtifact] = []
        requests: dict[str, HistoricalDataRequest] = {}
        payloads: dict[str, AcquiredPayload] = {}
        expected_raw_paths: set[str] = set()
        expected_manifest_paths: set[str] = set()
        for label in ordered_labels:
            if _PROBE_ARTIFACT_CATEGORIES.get(label) is None:
                raise MassiveResponseDriftError(
                    "provider checkpoint artifact category is not allowlisted"
                )
            try:
                artifact = AcquiredArtifact.from_dict(artifact_mapping[label])
            except (KeyError, TypeError, ValueError) as error:
                raise MassiveResponseDriftError(
                    "provider checkpoint contains invalid artifact evidence"
                ) from error
            payload, request = self._load_verified_artifact(artifact)
            self._validate_probe_progress_request(label, request, sessions)
            artifacts.append(artifact)
            requests[label] = request
            payloads[label] = payload
            expected_raw_paths.add(artifact.relative_path)
            expected_manifest_paths.add(
                f"manifests/{artifact.request_id[:2]}/{artifact.request_id}/"
                f"{artifact.content_sha256}.json"
            )

        authority_files = set(self._authority_state_fingerprints())

        def frozen_files(relative_root: str) -> set[str]:
            prefix = f"{relative_root}/"
            return {relative for relative in authority_files if relative.startswith(prefix)}

        if (
            frozen_files("raw") != expected_raw_paths
            or frozen_files("manifests") != expected_manifest_paths
        ):
            raise MassiveResponseDriftError(
                "frozen request bytes do not exactly match the clean checkpoint"
            )

        canary_digest = checkpoint.get("canary_semantic_sha256")
        canary_payload = payloads.get("grouped_daily_canary")
        if canary_digest is not None and (
            canary_payload is None
            or canary_digest != _semantic_digest(_json_payload(canary_payload.body))
        ):
            raise MassiveResponseDriftError(
                "provider checkpoint canary semantic digest is inconsistent"
            )

        detail_requests = tuple(requests.get(label) for label in _INACTIVE_DETAIL_LABELS)
        ticker_event_detail = requests.get(_TICKER_EVENT_WITNESS_DETAIL_LABEL)
        events = requests.get("ticker_events_sample")
        pending = checkpoint.get("pending_requests")
        pending_mapping = cast(Mapping[str, object], pending) if type(pending) is dict else {}
        completed_membership_labels = tuple(
            label for label in _MEMBERSHIP_PAGE_LABELS if label in requests
        )
        membership_payloads = tuple(
            _json_payload(payloads[label].body) for label in completed_membership_labels
        )
        membership_request = requests.get(_MEMBERSHIP_PAGE_LABELS[0])
        for index, label in enumerate(completed_membership_labels[1:], start=1):
            prior_payload = membership_payloads[index - 1]
            next_url = prior_payload.get("next_url")
            if type(next_url) is not str or membership_request is None:
                raise MassiveResponseDriftError(
                    "provider checkpoint membership pagination binding is incomplete"
                )
            if requests[label] != self._scoped_pagination_request(next_url, membership_request):
                raise MassiveResponseDriftError(
                    "provider checkpoint membership pagination request changed"
                )
        if membership_payloads:
            next_url = membership_payloads[-1].get("next_url")
            pending_membership_labels = tuple(
                label for label in _MEMBERSHIP_PAGE_LABELS if label in pending_mapping
            )
            if pending_membership_labels:
                if (
                    type(next_url) is not str
                    or membership_request is None
                    or len(pending_membership_labels) != 1
                ):
                    raise MassiveResponseDriftError(
                        "provider checkpoint pending membership pagination is incomplete"
                    )
                expected_pending = self._scoped_pagination_request(next_url, membership_request)
                binding = pending_mapping[pending_membership_labels[0]]
                if (
                    type(binding) is not dict
                    or binding.get("request_id") != expected_pending.request_id
                ):
                    raise MassiveResponseDriftError(
                        "provider checkpoint pending membership request changed"
                    )
            if next_url is None:
                if membership_request is None:
                    raise MassiveResponseDriftError(
                        "provider checkpoint membership request is absent"
                    )
                try:
                    eligibility = validate_common_stock_membership(
                        membership_payloads,
                        session0=sessions[0].session_date,
                        first_request=membership_request,
                    )
                except MassiveMembershipContractError as error:
                    raise MassiveResponseDriftError(str(error)) from error
                benchmark_request = requests.get(_SPY_BENCHMARK_DETAIL_LABEL)
                if benchmark_request is not None:
                    try:
                        benchmark_identity = validate_spy_benchmark(
                            _json_payload(payloads[_SPY_BENCHMARK_DETAIL_LABEL].body),
                            session0=sessions[0].session_date,
                            request=benchmark_request,
                            common_stock_composite_figis=tuple(
                                value.composite_figi for value in eligibility.eligible
                            ),
                        )
                        project_massive_membership_and_benchmark(
                            eligibility,
                            benchmark_identity,
                        )
                    except MassiveMembershipContractError as error:
                        raise MassiveResponseDriftError(str(error)) from error
            elif any(label in requests for label in _PROBE_ARTIFACT_SUFFIX):
                raise MassiveResponseDriftError(
                    "provider checkpoint advanced before complete membership pagination"
                )
        continuity_pending = any(label in pending_mapping for label in _INACTIVE_DETAIL_LABELS)
        if any(request is not None for request in detail_requests) or continuity_pending:
            inactive_results = _results(
                _json_payload(payloads["inactive_xnys_common_stocks"].body),
                label="provider checkpoint inactive membership",
            )
            candidates = self._inactive_candidates(
                inactive_results,
                sessions[0].session_date,
                sessions[-1].session_date,
            )
            for candidate, detail_request in zip(candidates, detail_requests, strict=True):
                if detail_request is None:
                    continue
                ticker = cast(str, candidate["ticker"])
                if detail_request != HistoricalDataRequest(
                    f"/v3/reference/tickers/{ticker}",
                    (("date", sessions[0].session_date.isoformat()),),
                ):
                    raise MassiveResponseDriftError(
                        "provider checkpoint inactive-detail predecessor changed"
                    )
            pending_detail_labels = tuple(
                label for label in _INACTIVE_DETAIL_LABELS if label in pending_mapping
            )
            if pending_detail_labels:
                pending_label = pending_detail_labels[0]
                candidate_index = _INACTIVE_DETAIL_LABELS.index(pending_label)
                pending_candidate = candidates[candidate_index]
                pending_ticker = cast(str, pending_candidate["ticker"])
                expected_pending_detail = HistoricalDataRequest(
                    f"/v3/reference/tickers/{pending_ticker}",
                    (("date", sessions[0].session_date.isoformat()),),
                )
                pending_binding = pending_mapping[pending_label]
                if (
                    type(pending_binding) is not dict
                    or pending_binding.get("request_id") != expected_pending_detail.request_id
                ):
                    raise MassiveResponseDriftError(
                        "provider checkpoint pending inactive-detail predecessor changed"
                    )
            if all(request is not None for request in detail_requests):
                detail_results = tuple(
                    _json_payload(payloads[label].body).get("results")
                    for label in _INACTIVE_DETAIL_LABELS
                )
                complete_detail_requests = tuple(
                    request for request in detail_requests if request is not None
                )
                self._select_inactive_witness(
                    candidates,
                    detail_results,
                    complete_detail_requests,
                    sessions[0].session_date,
                    sessions[-1].session_date,
                )
        expected_detail = self._ticker_event_witness_detail_request(sessions)
        pending_ticker_event_detail = pending_mapping.get(_TICKER_EVENT_WITNESS_DETAIL_LABEL)
        if pending_ticker_event_detail is not None and (
            type(pending_ticker_event_detail) is not dict
            or pending_ticker_event_detail.get("request_id") != expected_detail.request_id
        ):
            raise MassiveResponseDriftError(
                "provider checkpoint pending ticker-event witness detail changed"
            )
        if ticker_event_detail is not None and ticker_event_detail != expected_detail:
            raise MassiveResponseDriftError(
                "provider checkpoint ticker-event witness detail changed"
            )
        validated_ticker_event_witness: Mapping[str, object] | None = None
        if ticker_event_detail is not None:
            validated_ticker_event_witness = self._validate_ticker_event_witness_detail(
                _json_payload(payloads[_TICKER_EVENT_WITNESS_DETAIL_LABEL].body).get("results"),
                ticker_event_detail,
                sessions[0].session_date,
                sessions[-1].session_date,
            )

        event_predecessor_required = events is not None or "ticker_events_sample" in pending_mapping
        if event_predecessor_required:
            if validated_ticker_event_witness is None:
                raise MassiveResponseDriftError(
                    "provider checkpoint ticker-events stable-identity predecessor is incomplete"
                )
            expected_events = self._ticker_events_request(validated_ticker_event_witness)
            pending_events_binding = pending_mapping.get("ticker_events_sample")
            if pending_events_binding is not None and (
                type(pending_events_binding) is not dict
                or pending_events_binding.get("request_id") != expected_events.request_id
            ):
                raise MassiveResponseDriftError(
                    "provider checkpoint pending ticker-events stable-identity predecessor changed"
                )
            if events is not None and events != expected_events:
                raise MassiveResponseDriftError(
                    "provider checkpoint ticker-events stable-identity predecessor changed"
                )
        return tuple(artifacts), requests, payloads

    def probe_progress(self, sessions: tuple[XnysSession, ...]) -> ProviderProbeProgress:
        """Return one locked global accounting and verified partial-artifact snapshot."""
        if len(sessions) != 500 or tuple(value.index for value in sessions) != tuple(range(500)):
            raise MassiveResponseDriftError("probe progress requires the frozen 500 sessions")
        with self._provider_checkpoint_lock():
            failed_progress = self._failed_probe_progress
            if failed_progress is not None:
                return self._validated_failed_probe_progress(failed_progress, sessions)
            self._require_generation_open()
            self._ensure_authority_guard_resolved()
            self._require_fresh_durable_duration(
                "private acquisition deadline reached before progress verification"
            )
            checkpoint = self._provider_checkpoint(self._probe_bundle_id(sessions))
            try:
                artifacts, _, _ = self._verify_checkpoint_artifact_bindings(
                    checkpoint, expected_sessions=sessions
                )
            except (KeyError, TypeError, ValueError, OSError, MassiveAcquisitionError) as error:
                self._invalidate_authority_generation(
                    "provider progress rejected inconsistent checkpoint authority", error
                )
            manifest = json.dumps(
                [artifact.as_dict() for artifact in artifacts],
                ensure_ascii=True,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("ascii")
            with self._metrics_lock():
                elapsed_seconds = self._refresh_metrics_for_attempt(allow_expired=True)
                return ProviderProbeProgress(
                    len(artifacts),
                    sha256(manifest).hexdigest(),
                    self._network_requests,
                    self._network_bytes,
                    elapsed_seconds,
                )

    def probe_failure_diagnostic(self) -> ProbeFailureDiagnostic:
        """Return only bounded evidence for this process's exact failed generation."""
        with self._provider_checkpoint_lock():
            return self._validated_failed_probe_diagnostic()

    def _validated_failed_probe_diagnostic(self) -> ProbeFailureDiagnostic:
        self._require_owning_process()
        if (
            self._completed_probe is not None
            or self._read_optional_private_file("final-summary.json") is not None
        ):
            raise MassiveResponseDriftError("failed probe diagnostic generation is invalid")
        try:
            content = self._read_private_bytes(_GENERATION_TOMBSTONE_PATH)
            value = json.loads(
                content,
                object_pairs_hook=_reject_duplicate_private_keys,
                parse_constant=_reject_nonfinite_private_number,
            )
            expected_reason = sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
            if (
                type(value) is not dict
                or set(value) != {"generation", "invalidated_at", "reason_sha256", "schema_version"}
                or value.get("generation") != self._generation_id
                or value.get("reason_sha256") != expected_reason
                or type(value.get("schema_version")) is not int
                or value.get("schema_version") != 1
                or self._canonical_json_bytes(value) != content
            ):
                raise ValueError
            _strict_metrics_timestamp(value.get("invalidated_at"), field_name="invalidated_at")
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as error:
            raise MassiveResponseDriftError(
                "failed probe diagnostic lacks its exact durable tombstone"
            ) from error
        return self._durable_probe_failure_diagnostic(content)

    def _capture_failed_probe_progress(self, checkpoint: Mapping[str, object]) -> None:
        """Freeze verified current-process progress before making a failed generation inert."""
        self._require_generation_open()
        self._ensure_authority_guard_resolved()
        horizon = self._exact_frozen_probe_horizon()
        bundle_id = self._probe_bundle_id(horizon.sessions)
        persisted_value = self.read_private_json("probe/provider-checkpoint.json")
        persisted = self._validated_provider_checkpoint(
            persisted_value,
            expected_bundle_id=bundle_id,
            require_clean=False,
        )
        pending = persisted.get("pending_requests")
        if (
            persisted != checkpoint
            or type(pending) is not dict
            or len(pending) != 1
            or self._completed_probe is not None
            or self._read_optional_private_file("final-summary.json") is not None
        ):
            raise MassiveResponseDriftError(
                "failed probe progress lacks one exact pending transaction"
            )
        artifacts, _, _ = self._verify_checkpoint_artifact_bindings(
            persisted, expected_sessions=horizon.sessions
        )
        manifest = json.dumps(
            [artifact.as_dict() for artifact in artifacts],
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        with self._metrics_lock():
            elapsed_seconds = self._refresh_metrics_for_attempt(allow_expired=True)
            metrics_value = self.read_private_json("state/acquisition-metrics.json")
            metrics = _strict_metrics_state(metrics_value, expected_generation=self._generation_id)
            metrics_content = self._read_private_bytes("state/acquisition-metrics.json")
            if metrics_content != self._canonical_json_bytes(metrics_value):
                raise MassiveResponseDriftError("failed probe progress metrics are not canonical")
            progress = ProviderProbeProgress(
                len(artifacts),
                sha256(manifest).hexdigest(),
                self._network_requests,
                self._network_bytes,
                elapsed_seconds,
            )
        if (
            metrics.network_requests != progress.request_count
            or metrics.network_bytes != progress.response_bytes
            or metrics.sequence != progress.request_count + progress.response_bytes
        ):
            raise MassiveResponseDriftError(
                "failed probe progress differs from durable acquisition metrics"
            )
        self._failed_probe_progress = _FailedProbeProgress(
            self._generation_id,
            self._process_id,
            bundle_id,
            _strict_sha256(persisted.get("state_sha256"), field_name="checkpoint_state_sha256"),
            sha256(metrics_content).hexdigest(),
        )

    def _validated_failed_probe_progress(
        self,
        failed: _FailedProbeProgress,
        sessions: tuple[XnysSession, ...],
    ) -> ProviderProbeProgress:
        """Return only an exact same-process snapshot after its durable tombstone exists."""
        self._require_owning_process()
        if type(failed) is not _FailedProbeProgress:
            raise MassiveResponseDriftError("failed probe progress snapshot is invalid")
        try:
            checkpoint_sha256 = _strict_sha256(
                failed.checkpoint_sha256, field_name="checkpoint_state_sha256"
            )
            metrics_sha256 = _strict_sha256(failed.metrics_sha256, field_name="metrics_sha256")
        except ValueError as error:
            raise MassiveResponseDriftError("failed probe progress snapshot is invalid") from error
        if (
            failed.generation != self._generation_id
            or failed.process_id != self._process_id
            or failed.bundle_id != self._probe_bundle_id(sessions)
            or checkpoint_sha256 != failed.checkpoint_sha256
            or metrics_sha256 != failed.metrics_sha256
            or self._completed_probe is not None
            or self._read_optional_private_file("final-summary.json") is not None
        ):
            raise MassiveResponseDriftError("failed probe progress snapshot is invalid")
        failure_diagnostic = self._validated_failed_probe_diagnostic()
        try:
            checkpoint_content = self._read_private_bytes("probe/provider-checkpoint.json")
            checkpoint_value = json.loads(
                checkpoint_content,
                object_pairs_hook=_reject_duplicate_private_keys,
                parse_constant=_reject_nonfinite_private_number,
            )
            checkpoint = self._validated_provider_checkpoint(
                checkpoint_value,
                expected_bundle_id=failed.bundle_id,
                require_clean=False,
            )
            pending = checkpoint.get("pending_requests")
            artifacts_value = checkpoint.get("artifacts")
            if (
                self._canonical_json_bytes(checkpoint) != checkpoint_content
                or checkpoint.get("state_sha256") != checkpoint_sha256
                or type(pending) is not dict
                or len(pending) != 1
                or type(artifacts_value) is not dict
            ):
                raise MassiveResponseDriftError("failed probe progress checkpoint is invalid")
            ordered_labels = _ordered_probe_artifact_labels(tuple(artifacts_value))
            artifacts = tuple(
                AcquiredArtifact.from_dict(artifacts_value[label]) for label in ordered_labels
            )
            manifest = json.dumps(
                [artifact.as_dict() for artifact in artifacts],
                ensure_ascii=True,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("ascii")

            metrics_content = self._read_private_bytes("state/acquisition-metrics.json")
            metrics_value = json.loads(
                metrics_content,
                object_pairs_hook=_reject_duplicate_private_keys,
                parse_constant=_reject_nonfinite_private_number,
            )
            metrics = _strict_metrics_state(metrics_value, expected_generation=self._generation_id)
            if (
                self._canonical_json_bytes(metrics_value) != metrics_content
                or sha256(metrics_content).hexdigest() != metrics_sha256
            ):
                raise MassiveResponseDriftError("failed probe progress metrics are invalid")
        except (
            KeyError,
            OSError,
            UnicodeDecodeError,
            json.JSONDecodeError,
            TypeError,
            ValueError,
            MassiveAcquisitionError,
        ) as error:
            raise MassiveResponseDriftError(
                "failed probe progress durable state is invalid"
            ) from error
        return ProviderProbeProgress(
            len(artifacts),
            sha256(manifest).hexdigest(),
            metrics.network_requests,
            metrics.network_bytes,
            metrics.duration_elapsed_floor_microseconds / 1_000_000,
            failure_diagnostic,
        )

    def _probe_availability_locked(
        self, sessions: tuple[XnysSession, ...], budget: AcquisitionBudget
    ) -> ProviderProbeEvidence:
        """Translate Massive wire data into provider-neutral availability evidence."""
        if len(sessions) != 500 or tuple(value.index for value in sessions) != tuple(range(500)):
            raise MassiveResponseDriftError("availability probe requires the frozen 500 sessions")
        if type(budget) is not AcquisitionBudget:
            raise TypeError("budget must be an exact AcquisitionBudget")
        try:
            sample_sessions = minute_sample_xnys_sessions(sessions)
        except (TypeError, ValueError) as error:
            raise MassiveResponseDriftError(
                "availability probe requires a valid five-session early-close minute sample"
            ) from error
        bundle_id = self._probe_bundle_id(sessions)
        checkpoint = self._provider_checkpoint(bundle_id)

        def fetch(label: str, request: HistoricalDataRequest) -> AcquiredPayload:
            nonlocal checkpoint
            payload, checkpoint = self._fetch_probe_artifact(label, request, budget, checkpoint)
            return payload

        session0 = sessions[0].session_date.isoformat()
        last_date = sessions[-1].session_date.isoformat()
        canary_request = HistoricalDataRequest(
            f"/v2/aggs/grouped/locale/us/market/stocks/{last_date}",
            (("adjusted", "false"), ("include_otc", "false")),
        )
        canary = fetch("grouped_daily_canary", canary_request)
        canary_payload = _json_payload(canary.body)
        digest = _semantic_digest(canary_payload)
        prior = checkpoint.get("canary_semantic_sha256")
        if prior is not None and prior != digest:
            raise MassiveResponseDriftError("historical grouped-daily canary drifted")
        canary_candidate = dict(checkpoint)
        canary_candidate["canary_semantic_sha256"] = digest
        checkpoint = self._write_provider_checkpoint(canary_candidate)
        canary_results = _results(canary_payload, label="grouped daily")
        if not canary_results:
            raise MassiveResponseDriftError("grouped-daily canary returned no results")

        membership_request = dated_xnys_common_stock_membership_request(sessions[0].session_date)
        membership_payloads: list[Mapping[str, object]] = []
        membership_artifacts: list[AcquiredArtifact] = []
        next_request = membership_request
        while True:
            page_number = len(membership_payloads) + 1
            if page_number > MAXIMUM_MEMBERSHIP_PAGES:
                raise MassiveResponseDriftError(
                    "dated membership exceeded its bounded five-page topology"
                )
            page = fetch(membership_page_label(page_number), next_request)
            page_payload = _json_payload(page.body)
            membership_payloads.append(page_payload)
            membership_artifacts.append(page.artifact)
            next_url = page_payload.get("next_url")
            if next_url is None:
                break
            if type(next_url) is not str or not next_url or next_url != next_url.strip():
                raise MassiveResponseDriftError("dated membership pagination URL is invalid")
            if page_number == MAXIMUM_MEMBERSHIP_PAGES:
                raise MassiveResponseDriftError(
                    "dated membership exceeded its bounded five-page topology"
                )
            next_request = self._scoped_pagination_request(next_url, membership_request)
        try:
            membership_eligibility = validate_common_stock_membership(
                tuple(membership_payloads),
                session0=sessions[0].session_date,
                first_request=membership_request,
            )
        except MassiveMembershipContractError as error:
            raise MassiveResponseDriftError(str(error)) from error

        spy_benchmark_request = dated_spy_benchmark_request(sessions[0].session_date)
        spy_benchmark_detail = fetch(_SPY_BENCHMARK_DETAIL_LABEL, spy_benchmark_request)
        try:
            spy_benchmark_identity = validate_spy_benchmark(
                _json_payload(spy_benchmark_detail.body),
                session0=sessions[0].session_date,
                request=spy_benchmark_request,
                common_stock_composite_figis=tuple(
                    value.composite_figi for value in membership_eligibility.eligible
                ),
            )
            membership_projection = project_massive_membership_and_benchmark(
                membership_eligibility,
                spy_benchmark_identity,
            )
        except MassiveMembershipContractError as error:
            raise MassiveResponseDriftError(str(error)) from error

        inactive = fetch(
            "inactive_xnys_common_stocks",
            HistoricalDataRequest(
                "/v3/reference/tickers",
                (
                    ("active", "false"),
                    ("exchange", "XNYS"),
                    ("limit", "1000"),
                    ("market", "stocks"),
                    ("order", "desc"),
                    ("sort", "ticker"),
                    ("type", "CS"),
                ),
            ),
        )
        candidates = self._inactive_candidates(
            _results(_json_payload(inactive.body), label="inactive membership"),
            sessions[0].session_date,
            sessions[-1].session_date,
        )
        detail_payloads: list[AcquiredPayload] = []
        detail_results: list[object] = []
        detail_requests: list[HistoricalDataRequest] = []
        for label, candidate in zip(_INACTIVE_DETAIL_LABELS, candidates, strict=True):
            ticker = cast(str, candidate["ticker"])
            detail_request = HistoricalDataRequest(
                f"/v3/reference/tickers/{ticker}", (("date", session0),)
            )
            detail = fetch(label, detail_request)
            detail_payloads.append(detail)
            detail_results.append(_json_payload(detail.body).get("results"))
            detail_requests.append(detail_request)
        self._select_inactive_witness(
            candidates,
            detail_results,
            detail_requests,
            sessions[0].session_date,
            sessions[-1].session_date,
        )

        minute_artifacts: list[AcquiredArtifact] = []
        minute_statistics: list[_MinuteSampleStatistics] = []
        for sample_ticker in _SAMPLE_TICKERS:
            minute = fetch(
                f"minute_sample_{sample_ticker}",
                HistoricalDataRequest(
                    (
                        f"/v2/aggs/ticker/{sample_ticker}/range/1/minute/"
                        f"{sample_sessions[0].session_date}/{sample_sessions[-1].session_date}"
                    ),
                    (("adjusted", "false"), ("limit", "50000"), ("sort", "asc")),
                ),
            )
            minute_payload = _json_payload(minute.body)
            if minute_payload.get("adjusted") is not False:
                raise MassiveResponseDriftError(
                    f"minute sample for {sample_ticker} is not explicitly unadjusted"
                )
            minute_results = self._validated_minute_payload_results(
                minute_payload, expected_ticker=sample_ticker
            )
            minute_statistics.append(
                self._validate_sparse_session_minutes(minute_results, sample_sessions)
            )
            minute_artifacts.append(minute.artifact)

        splits = fetch(
            "splits_sample",
            HistoricalDataRequest(
                "/v3/reference/splits",
                (
                    ("execution_date.gte", session0),
                    ("execution_date.lte", last_date),
                    ("limit", "10"),
                    ("order", "asc"),
                    ("sort", "execution_date"),
                ),
            ),
        )
        dividends = fetch(
            "dividends_sample",
            HistoricalDataRequest(
                "/v3/reference/dividends",
                (
                    ("ex_dividend_date.gte", session0),
                    ("ex_dividend_date.lte", last_date),
                    ("limit", "10"),
                    ("order", "asc"),
                    ("sort", "ex_dividend_date"),
                ),
            ),
        )
        self._validate_splits(
            _results(_json_payload(splits.body), label="splits"),
            sessions[0].session_date,
            sessions[-1].session_date,
        )
        self._validate_dividends(
            _results(_json_payload(dividends.body), label="dividends"),
            sessions[0].session_date,
            sessions[-1].session_date,
        )
        ticker_event_detail_request = self._ticker_event_witness_detail_request(sessions)
        ticker_event_detail_payload = fetch(
            _TICKER_EVENT_WITNESS_DETAIL_LABEL,
            ticker_event_detail_request,
        )
        ticker_event_witness = self._validate_ticker_event_witness_detail(
            _json_payload(ticker_event_detail_payload.body).get("results"),
            ticker_event_detail_request,
            sessions[0].session_date,
            sessions[-1].session_date,
        )
        ticker_events_request = self._ticker_events_request(ticker_event_witness)
        ticker_events = fetch(
            "ticker_events_sample",
            ticker_events_request,
        )
        self._validate_ticker_events(
            _json_payload(ticker_events.body),
            sessions[0].session_date,
            sessions[-1].session_date,
            cast(str, ticker_event_witness[_SECURITY_IDENTITY_FIELD]),
        )

        canary_tickers = {
            value.get("T") for value in canary_results if isinstance(value.get("T"), str)
        }
        if not set(_SAMPLE_TICKERS).issubset(canary_tickers):
            raise MassiveResponseDriftError("grouped daily and minute sample universes disagree")

        evidence_artifacts = (
            canary.artifact,
            *membership_artifacts,
            spy_benchmark_detail.artifact,
            inactive.artifact,
            *(detail.artifact for detail in detail_payloads),
            *minute_artifacts,
            splits.artifact,
            dividends.artifact,
            ticker_event_detail_payload.artifact,
            ticker_events.artifact,
        )
        estimated_requests, estimated_bytes = self._estimate_bulk(
            evidence_artifacts, sessions, sample_sessions, minute_statistics
        )
        artifact_manifest = json.dumps(
            [artifact.as_dict() for artifact in evidence_artifacts],
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        with self._metrics_lock():
            elapsed_seconds = self._refresh_metrics_for_attempt()
            request_count = self._network_requests
            response_bytes = self._network_bytes
        return ProviderProbeEvidence(
            (
                ProviderProbeCheck(
                    ProbeCheckCategory.COMPLETED_SESSIONS_CALENDAR_COMPATIBILITY,
                    True,
                    (
                        "500 frozen XNYS sessions were accepted and the grouped-daily/minute "
                        "samples matched the local calendar"
                    ),
                ),
                ProviderProbeCheck(
                    ProbeCheckCategory.SESSION0_XNYS_COMMON_STOCK_MEMBERSHIP,
                    True,
                    membership_projection.probe_summary.membership_evidence(),
                ),
                ProviderProbeCheck(
                    ProbeCheckCategory.SESSION0_SPY_BENCHMARK_IDENTITY,
                    True,
                    membership_projection.probe_summary.benchmark_evidence(),
                ),
                ProviderProbeCheck(
                    ProbeCheckCategory.INACTIVE_DELISTED_ACCESS,
                    True,
                    "inactive/delisted XNYS common-stock evidence was available",
                ),
                ProviderProbeCheck(
                    ProbeCheckCategory.STABLE_SECURITY_IDENTITY_CONTINUITY,
                    True,
                    (
                        "a nonempty stable provider security identity matched the active "
                        "XNYS/CS session-0 security identity"
                    ),
                ),
                ProviderProbeCheck(
                    ProbeCheckCategory.UNADJUSTED_MINUTE_SAMPLE_AND_PAGINATION,
                    True,
                    (
                        "IBM/JPM/KO exactly matched four regular sessions plus the latest "
                        "qualifying early-close boundary and pagination remained scope-bound"
                    ),
                ),
                ProviderProbeCheck(
                    ProbeCheckCategory.SPLITS,
                    True,
                    "split endpoint returned horizon evidence",
                ),
                ProviderProbeCheck(
                    ProbeCheckCategory.DIVIDENDS,
                    True,
                    "dividend endpoint returned horizon evidence",
                ),
                ProviderProbeCheck(
                    ProbeCheckCategory.TICKER_EVENTS,
                    True,
                    (
                        "the deterministic ticker-change witness detail bound a stable security "
                        "identity before its provider-faithful historical ticker timeline"
                    ),
                ),
            ),
            len(evidence_artifacts),
            sha256(artifact_manifest).hexdigest(),
            estimated_requests,
            estimated_bytes,
            request_count,
            response_bytes,
            elapsed_seconds,
        )

    @staticmethod
    def _probe_bundle_id(sessions: tuple[XnysSession, ...]) -> str:
        payload = [
            {
                "closes_at": value.closes_at.value.isoformat(),
                "early_close": value.early_close,
                "index": value.index,
                "opens_at": value.opens_at.value.isoformat(),
                "session_date": value.session_date.isoformat(),
            }
            for value in sessions
        ]
        return sha256(
            json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
                "ascii"
            )
        ).hexdigest()

    def _pending_request_binding(
        self, label: str, request: HistoricalDataRequest, checkpoint: Mapping[str, object]
    ) -> dict[str, object]:
        category = _PROBE_ARTIFACT_CATEGORIES.get(label)
        bundle_id = checkpoint.get("bundle_id")
        generation = checkpoint.get("generation")
        prior_checkpoint_sha256 = checkpoint.get("state_sha256")
        artifacts = checkpoint.get("artifacts")
        if (
            category is None
            or type(bundle_id) is not str
            or generation != self._generation_id
            or type(artifacts) is not dict
        ):
            raise MassiveResponseDriftError("provider checkpoint binding context is invalid")
        try:
            prior_checkpoint_sha256 = _strict_sha256(
                prior_checkpoint_sha256, field_name="prior_checkpoint_sha256"
            )
        except ValueError as error:
            raise MassiveResponseDriftError(
                "provider checkpoint binding context is invalid"
            ) from error
        request_directory = f"{request.request_id[:2]}/{request.request_id}"
        return {
            "bundle_id": bundle_id,
            "generation": generation,
            "label": label,
            "manifest_directory": f"manifests/{request_directory}",
            "prior_checkpoint_sha256": prior_checkpoint_sha256,
            "probe_category": category.value,
            "raw_directory": f"raw/{request_directory}",
            "request_id": request.request_id,
            "sequence": 2 * len(artifacts) + 1,
        }

    def _provider_checkpoint(self, bundle_id: str) -> dict[str, object]:
        with self._resolved_authority_access():
            return self._provider_checkpoint_locked(bundle_id)

    def _provider_checkpoint_locked(self, bundle_id: str) -> dict[str, object]:
        if (
            type(bundle_id) is not str
            or len(bundle_id) != 64
            or any(character not in "0123456789abcdef" for character in bundle_id)
        ):
            raise MassiveResponseDriftError("private provider checkpoint bundle is invalid")
        value = self.read_private_json("probe/provider-checkpoint.json")
        if value is None:
            horizon = self._exact_frozen_probe_horizon()
            lineage = cast(_DeadlineLineage, self._deadline_lineage)
            return self._seal_provider_checkpoint(
                {
                    "artifacts": {},
                    "bundle_id": bundle_id,
                    "deadline_effective_at": self._deadline_timestamp(
                        lineage.effective_deadline_at
                    ),
                    "deadline_lineage_head": lineage.head_sha256,
                    "generation": self._generation_id,
                    "horizon_sha256": horizon.state_sha256,
                    "pending_requests": {},
                    "schema_version": _CHECKPOINT_SCHEMA_VERSION,
                    "sequence": 0,
                }
            )
        try:
            return self._validated_provider_checkpoint(
                value, expected_bundle_id=bundle_id, require_clean=True
            )
        except MassiveResponseDriftError as error:
            self._invalidate_authority_generation(
                "private provider checkpoint is not a clean committed authority", error
            )

    def _record_checkpoint_failure_phase(self, phase: ProbeFailurePhase) -> None:
        if type(phase) is not ProbeFailurePhase:
            raise MassiveResponseDriftError("checkpoint failure phase is invalid")
        self._pending_failure_state.phase = phase

    def _checkpoint_transition_failpoint(self, phase: ProbeFailurePhase) -> None:
        """Test seam at one closed transition boundary; production intentionally does nothing."""
        del phase

    def _checkpoint_transition_boundary(self, phase: ProbeFailurePhase) -> None:
        self._record_checkpoint_failure_phase(phase)
        self._checkpoint_transition_failpoint(phase)

    def _prepare_checkpoint_transition(
        self, checkpoint: Mapping[str, object]
    ) -> tuple[_PreparedCheckpointTransition, dict[str, object]]:
        """Build and fully validate a detached immutable checkpoint candidate."""
        artifacts = checkpoint.get("artifacts")
        pending = checkpoint.get("pending_requests")
        if type(artifacts) is not dict or type(pending) is not dict:
            raise MassiveResponseDriftError(
                "private provider checkpoint control state is malformed"
            )
        detached = json.loads(
            self._canonical_json_bytes(checkpoint),
            object_pairs_hook=_reject_duplicate_private_keys,
            parse_constant=_reject_nonfinite_private_number,
        )
        if type(detached) is not dict:
            raise MassiveResponseDriftError("private provider checkpoint candidate is invalid")
        candidate = cast(dict[str, object], detached)
        candidate["sequence"] = 2 * len(artifacts) + (1 if pending else 0)
        candidate = self._seal_provider_checkpoint(candidate)
        validated = self._validated_provider_checkpoint(
            candidate,
            expected_bundle_id=cast(str, candidate["bundle_id"]),
            require_clean=False,
        )
        # This is intentionally the last accumulated semantic/content/filesystem traversal. The
        # guarded CAS below consumes only immutable bytes and cached typed predecessor bindings.
        self._verify_checkpoint_artifact_bindings(validated)
        content = self._canonical_json_bytes(validated)
        request_id, semantic_label, sequence = self._private_json_authority_context(
            "probe/provider-checkpoint.json", validated, content
        )
        self._checkpoint_transition_boundary(ProbeFailurePhase.CANDIDATE_VALIDATION)

        with self.exclusive_bundle():
            self._require_generation_open()
            self._ensure_authority_guard_resolved()
            control = self._verified_authority_control
            control_binding = self._verified_authority_control_binding
            snapshot = self._verified_authority_snapshot
            if (
                control is None
                or control_binding is None
                or snapshot is None
                or control.phase != "RECEIPT"
                or control.pending is not None
                or len(self._verified_authority_receipts) != control.receipt_count
            ):
                raise MassiveResponseDriftError(
                    "checkpoint preparation lacks an exact clean authority head"
                )

            prior = self._read_optional_private_file("probe/provider-checkpoint.json")
            prior_receipt = self._verified_authority_latest.get("probe/provider-checkpoint.json")
            prior_state_sha256: str | None = None
            if prior is None:
                if prior_receipt is not None or "probe/provider-checkpoint.json" in (
                    self._verified_authority_targets
                ):
                    raise MassiveResponseDriftError(
                        "checkpoint preparation lost its prior checkpoint binding"
                    )
            else:
                prior_value = json.loads(
                    prior.content,
                    object_pairs_hook=_reject_duplicate_private_keys,
                    parse_constant=_reject_nonfinite_private_number,
                )
                prior_checkpoint = self._validated_provider_checkpoint(
                    prior_value, expected_bundle_id=None, require_clean=False
                )
                prior_state_sha256 = _strict_sha256(
                    prior_checkpoint.get("state_sha256"), field_name="prior_checkpoint_state_sha256"
                )
                if (
                    prior_receipt is None
                    or prior_receipt.state_sha256 != sha256(prior.content).hexdigest()
                    or self._verified_authority_targets.get("probe/provider-checkpoint.json")
                    != prior.fingerprint
                ):
                    raise MassiveResponseDriftError(
                        "checkpoint preparation lacks its exact prior checkpoint receipt"
                    )

            artifact_bindings: list[_PreparedCheckpointArtifactBinding] = []
            artifact_values = cast(dict[str, object], validated["artifacts"])
            for label in _ordered_probe_artifact_labels(tuple(artifact_values)):
                artifact = AcquiredArtifact.from_dict(artifact_values[label])
                raw_target = artifact.relative_path
                manifest_target = (
                    f"manifests/{artifact.request_id[:2]}/{artifact.request_id}/"
                    f"{artifact.content_sha256}.json"
                )
                raw_receipt = self._verified_authority_latest.get(raw_target)
                manifest_receipt = self._verified_authority_latest.get(manifest_target)
                raw_fingerprint = self._verified_authority_targets.get(raw_target)
                manifest_fingerprint = self._verified_authority_targets.get(manifest_target)
                if (
                    raw_receipt is None
                    or manifest_receipt is None
                    or raw_fingerprint is None
                    or manifest_fingerprint is None
                    or raw_receipt.request_id != artifact.request_id
                    or raw_receipt.semantic_label != "raw_artifact"
                    or raw_receipt.state_sha256 != artifact.content_sha256
                    or manifest_receipt.request_id != artifact.request_id
                    or manifest_receipt.semantic_label != "artifact_manifest"
                ):
                    raise MassiveResponseDriftError(
                        "checkpoint preparation lacks exact cached artifact receipt bindings"
                    )
                artifact_bindings.append(
                    _PreparedCheckpointArtifactBinding(
                        label,
                        artifact.request_id,
                        artifact.content_sha256,
                        raw_target,
                        raw_receipt,
                        raw_fingerprint,
                        manifest_target,
                        manifest_receipt,
                        manifest_fingerprint,
                    )
                )
            directory_map = snapshot.directory_map()
            bounded_directories = {"", "probe", "state"}
            for binding in artifact_bindings:
                for target in (binding.raw_target, binding.manifest_target):
                    parent = Path(target).parent
                    while parent != Path("."):
                        bounded_directories.add(parent.as_posix())
                        parent = parent.parent
            consumed_control_targets = (_DEADLINE_HEAD_PATH, "probe/horizon.json")
            for target in consumed_control_targets:
                parent = Path(target).parent
                while parent != Path("."):
                    bounded_directories.add(parent.as_posix())
                    parent = parent.parent
            directory_bindings: list[_PreparedCheckpointDirectoryBinding] = []
            for relative in sorted(
                bounded_directories, key=lambda value: (value.count("/"), value)
            ):
                expected = directory_map.get(relative)
                if expected is None:
                    raise MassiveResponseDriftError(
                        "checkpoint preparation lacks a bounded directory binding"
                    )
                directory_bindings.append(
                    _PreparedCheckpointDirectoryBinding(relative, expected[0], expected[1])
                )
            journal_fingerprint = snapshot.reserved_map().get(_AUTHORITY_RECEIPT_ROOT)
            if journal_fingerprint is None:
                raise MassiveResponseDriftError(
                    "checkpoint preparation lacks its receipt journal binding"
                )
            # Exact clean head/count plus the journal identity detect receipt-journal drift. Its
            # filenames stay uncaptured so the final commit path never enumerates history.
            directory_bindings.append(
                _PreparedCheckpointDirectoryBinding(
                    _AUTHORITY_RECEIPT_ROOT, journal_fingerprint, None
                )
            )
            consumed_target_bindings: list[_PreparedCheckpointTargetBinding] = []
            target_map = snapshot.target_map()
            for relative in consumed_control_targets:
                consumed = self._read_optional_private_file(relative)
                if consumed is None or target_map.get(relative) != consumed.fingerprint:
                    raise MassiveResponseDriftError(
                        "checkpoint preparation lacks an exact consumed control target"
                    )
                consumed_target_bindings.append(
                    _PreparedCheckpointTargetBinding(
                        relative,
                        sha256(consumed.content).hexdigest(),
                        consumed.fingerprint,
                    )
                )
            if not self._verified_authority_receipts:
                raise MassiveResponseDriftError(
                    "checkpoint preparation lacks its expected-head receipt"
                )
            expected_head_receipt = self._verified_authority_receipts[-1]
            if expected_head_receipt.receipt_sha256 != control.head_sha256:
                raise MassiveResponseDriftError(
                    "checkpoint preparation expected-head receipt changed"
                )
            expected_head_name = (
                f"receipt-{expected_head_receipt.control_sequence:08d}-"
                f"{expected_head_receipt.receipt_sha256}.json"
            )
            expected_head_relative = f"{_AUTHORITY_RECEIPT_ROOT}/{expected_head_name}"
            expected_head_file = self._read_optional_private_file(expected_head_relative)
            expected_head_content = self._canonical_json_bytes(
                _authority_receipt_dict(expected_head_receipt)
            )
            if expected_head_file is None or expected_head_file.content != expected_head_content:
                raise MassiveResponseDriftError(
                    "checkpoint preparation lacks its exact durable expected-head receipt"
                )
            consumed_target_bindings.append(
                _PreparedCheckpointTargetBinding(
                    expected_head_relative,
                    sha256(expected_head_content).hexdigest(),
                    expected_head_file.fingerprint,
                )
            )
            prepared = _PreparedCheckpointTransition(
                self._generation_id,
                self._process_id,
                semantic_label,
                sequence,
                request_id,
                control,
                control_binding,
                None if prior is None else prior.content,
                None if prior is None else sha256(prior.content).hexdigest(),
                prior_state_sha256,
                None if prior is None else prior.fingerprint,
                prior_receipt,
                tuple(artifact_bindings),
                tuple(directory_bindings),
                tuple(consumed_target_bindings),
                cast(str, validated["deadline_lineage_head"]),
                cast(str, validated["deadline_effective_at"]),
                content,
                sha256(content).hexdigest(),
                _strict_sha256(validated["state_sha256"], field_name="candidate_state_sha256"),
                snapshot,
            )
            if self._issued_checkpoint_transition is not None:
                raise MassiveResponseDriftError(
                    "checkpoint preparation already has an unconsumed process-local issuance"
                )
            self._issued_checkpoint_transition = prepared
            self._issued_checkpoint_transition_binding = deepcopy(prepared)
        return prepared, validated

    def _consume_prepared_checkpoint_transition(
        self, prepared: _PreparedCheckpointTransition
    ) -> None:
        """Consume exactly one module-created instance before entering the final CAS."""
        issued = self._issued_checkpoint_transition
        issued_binding = self._issued_checkpoint_transition_binding
        self._issued_checkpoint_transition = None
        self._issued_checkpoint_transition_binding = None
        if issued is not prepared or issued_binding is None or prepared != issued_binding:
            raise MassiveResponseDriftError(
                "prepared checkpoint is not the exact unchanged issued process-local transition"
            )
        if sha256(prepared.candidate_content).hexdigest() != prepared.candidate_content_sha256:
            raise MassiveResponseDriftError("prepared checkpoint candidate bytes changed")
        candidate = json.loads(
            prepared.candidate_content,
            object_pairs_hook=_reject_duplicate_private_keys,
            parse_constant=_reject_nonfinite_private_number,
        )
        if (
            type(candidate) is not dict
            or self._canonical_json_bytes(candidate) != prepared.candidate_content
            or candidate.get("state_sha256") != prepared.candidate_state_sha256
        ):
            raise MassiveResponseDriftError("prepared checkpoint candidate state changed")
        if prepared.prior_checkpoint_content is None:
            if any(
                value is not None
                for value in (
                    prepared.prior_checkpoint_content_sha256,
                    prepared.prior_checkpoint_state_sha256,
                    prepared.prior_checkpoint_fingerprint,
                    prepared.prior_checkpoint_receipt,
                )
            ):
                raise MassiveResponseDriftError(
                    "prepared checkpoint prior-state absence binding changed"
                )
        else:
            prior = json.loads(
                prepared.prior_checkpoint_content,
                object_pairs_hook=_reject_duplicate_private_keys,
                parse_constant=_reject_nonfinite_private_number,
            )
            if (
                sha256(prepared.prior_checkpoint_content).hexdigest()
                != prepared.prior_checkpoint_content_sha256
                or type(prior) is not dict
                or self._canonical_json_bytes(prior) != prepared.prior_checkpoint_content
                or prior.get("state_sha256") != prepared.prior_checkpoint_state_sha256
                or prepared.prior_checkpoint_fingerprint is None
                or prepared.prior_checkpoint_receipt is None
            ):
                raise MassiveResponseDriftError("prepared checkpoint prior-state binding changed")

    @staticmethod
    def _checkpoint_snapshot_after_commit(
        prepared: _PreparedCheckpointTransition,
        *,
        checkpoint_fingerprint: _AuthorityTargetFingerprint,
        guard_fingerprint: _AuthorityTargetFingerprint,
        state_directory: _AuthorityTargetFingerprint,
        probe_directory: _AuthorityTargetFingerprint,
        journal_directory: _AuthorityTargetFingerprint,
    ) -> _AuthorityFilesystemSnapshot:
        snapshot = prepared.predecessor_snapshot
        directories = snapshot.directory_map()
        state_names = directories["state"][1]
        probe_names = directories["probe"][1]
        checkpoint_name = "provider-checkpoint.json"
        if checkpoint_name not in probe_names:
            probe_names = tuple(sorted((*probe_names, checkpoint_name)))
        directories["state"] = (state_directory, state_names)
        directories["probe"] = (probe_directory, probe_names)
        targets = snapshot.target_map()
        targets["probe/provider-checkpoint.json"] = checkpoint_fingerprint
        reserved = snapshot.reserved_map()
        reserved[_AUTHORITY_GUARD_PATH] = guard_fingerprint
        reserved[_AUTHORITY_RECEIPT_ROOT] = journal_directory
        return _AuthorityFilesystemSnapshot(
            snapshot.ancestry,
            tuple(
                (relative, fingerprint, names)
                for relative, (fingerprint, names) in sorted(directories.items())
            ),
            tuple(sorted(targets.items())),
            tuple(sorted(reserved.items())),
        )

    def _commit_prepared_checkpoint_transition(
        self, prepared: _PreparedCheckpointTransition
    ) -> None:
        """Commit one prepared checkpoint with metadata-only provider descriptor checks."""
        self._consume_prepared_checkpoint_transition(prepared)
        checkpoint_target = self._private_path("probe/provider-checkpoint.json")
        guard_target = self._private_path(_AUTHORITY_GUARD_PATH)
        retained: list[int] = []
        with self.exclusive_bundle():
            try:
                self._require_owning_process()
                if (
                    prepared.generation != self._generation_id
                    or prepared.process_id != self._process_id
                    or prepared.predecessor_snapshot.ancestry != self._bundle_ancestry_binding()
                ):
                    raise MassiveResponseDriftError(
                        "prepared checkpoint belongs to a different generation or process"
                    )
                lineage = self._deadline_lineage
                if (
                    type(lineage) is not _DeadlineLineage
                    or lineage.head_sha256 != prepared.deadline_lineage_head
                    or self._deadline_timestamp(lineage.effective_deadline_at)
                    != prepared.deadline_effective_at
                ):
                    raise MassiveResponseDriftError(
                        "checkpoint CAS deadline lineage binding changed"
                    )
                durable = self._read_bound_authority_control_direct()
                if (
                    durable is None
                    or durable[0] != prepared.expected_control
                    or durable[1] != prepared.expected_control_binding
                    or durable[0].phase != "RECEIPT"
                    or durable[0].pending is not None
                ):
                    raise MassiveResponseDriftError(
                        "checkpoint CAS expected authority head or count changed"
                    )
                prior = self._read_optional_private_file("probe/provider-checkpoint.json")
                if prepared.prior_checkpoint_content is None:
                    if prior is not None or prepared.prior_checkpoint_receipt is not None:
                        raise MassiveResponseDriftError(
                            "checkpoint CAS prior checkpoint binding changed"
                        )
                elif (
                    prior is None
                    or prior.content != prepared.prior_checkpoint_content
                    or sha256(prior.content).hexdigest() != prepared.prior_checkpoint_content_sha256
                    or prior.fingerprint != prepared.prior_checkpoint_fingerprint
                    or self._verified_authority_latest.get("probe/provider-checkpoint.json")
                    != prepared.prior_checkpoint_receipt
                ):
                    raise MassiveResponseDriftError(
                        "checkpoint CAS prior checkpoint binding changed"
                    )
                if (
                    self._verified_authority_control != prepared.expected_control
                    or self._verified_authority_control_binding != prepared.expected_control_binding
                    or self._verified_authority_snapshot != prepared.predecessor_snapshot
                    or len(self._verified_authority_receipts)
                    != prepared.expected_control.receipt_count
                ):
                    raise MassiveResponseDriftError(
                        "checkpoint CAS lost its typed current-process predecessor"
                    )
                for binding in prepared.artifact_bindings:
                    if (
                        binding.raw_receipt.request_id != binding.request_id
                        or binding.raw_receipt.semantic_label != "raw_artifact"
                        or binding.raw_receipt.state_sha256 != binding.content_sha256
                        or binding.manifest_receipt.request_id != binding.request_id
                        or binding.manifest_receipt.semantic_label != "artifact_manifest"
                        or self._verified_authority_latest.get(binding.raw_target)
                        != binding.raw_receipt
                        or self._verified_authority_latest.get(binding.manifest_target)
                        != binding.manifest_receipt
                        or self._verified_authority_targets.get(binding.raw_target)
                        != binding.raw_fingerprint
                        or self._verified_authority_targets.get(binding.manifest_target)
                        != binding.manifest_fingerprint
                    ):
                        raise MassiveResponseDriftError(
                            "checkpoint CAS cached artifact receipt binding changed"
                        )

                retained_directories: dict[str, int] = {}
                for directory_binding in prepared.directory_bindings:
                    relative = directory_binding.relative_path
                    descriptor, _ = self._open_bound_private_directory(
                        Path(".") if not relative else Path(relative)
                    )
                    retained.append(descriptor)
                    retained_directories[relative] = descriptor
                    actual_fingerprint = self._authority_target_fingerprint_from_stat(
                        os.fstat(descriptor)
                    )
                    actual_entries = (
                        None
                        if directory_binding.entries is None
                        else tuple(sorted(os.listdir(descriptor)))
                    )
                    if (
                        actual_fingerprint != directory_binding.fingerprint
                        or actual_entries != directory_binding.entries
                    ):
                        raise MassiveResponseDriftError(
                            "checkpoint CAS bounded directory identity or entries changed"
                        )
                state_descriptor = retained_directories.get("state")
                probe_descriptor = retained_directories.get("probe")
                journal_descriptor = retained_directories.get(_AUTHORITY_RECEIPT_ROOT)
                if (
                    state_descriptor is None
                    or probe_descriptor is None
                    or journal_descriptor is None
                ):
                    raise MassiveResponseDriftError(
                        "checkpoint CAS lost a required retained directory"
                    )
                state_names = tuple(sorted(os.listdir(state_descriptor)))
                if {
                    Path(_GENERATION_TOMBSTONE_PATH).name,
                    Path(_GENERATION_INVALIDATION_INTENT_PATH).name,
                }.intersection(state_names):
                    raise MassiveResponseDriftError(
                        "private acquisition generation is permanently invalid"
                    )

                pinned_targets: list[_PinnedCheckpointTarget] = []

                def retain_predecessor(
                    relative_path: str,
                    fingerprint: _AuthorityTargetFingerprint,
                    content_sha256: str | None,
                ) -> _PinnedCheckpointTarget:
                    parent_relative = Path(relative_path).parent.as_posix()
                    if parent_relative == ".":
                        parent_relative = ""
                    parent_descriptor = retained_directories.get(parent_relative)
                    if parent_descriptor is None:
                        raise MassiveResponseDriftError(
                            "checkpoint CAS lost a consumed target parent descriptor"
                        )
                    pinned = self._pin_checkpoint_target_at(
                        parent_descriptor,
                        Path(relative_path).name,
                        relative_path=relative_path,
                        expected_fingerprint=fingerprint,
                        expected_content_sha256=content_sha256,
                    )
                    retained.append(pinned.descriptor)
                    pinned_targets.append(pinned)
                    return pinned

                guard_predecessor = retain_predecessor(
                    _AUTHORITY_GUARD_PATH,
                    prepared.expected_control_binding,
                    sha256(self._authority_control_content(prepared.expected_control)).hexdigest(),
                )
                prior_checkpoint_predecessor: _PinnedCheckpointTarget | None = None
                if prepared.prior_checkpoint_fingerprint is not None:
                    if prepared.prior_checkpoint_content_sha256 is None:
                        raise MassiveResponseDriftError(
                            "checkpoint CAS prior checkpoint digest binding disappeared"
                        )
                    prior_checkpoint_predecessor = retain_predecessor(
                        "probe/provider-checkpoint.json",
                        prepared.prior_checkpoint_fingerprint,
                        prepared.prior_checkpoint_content_sha256,
                    )
                for target_binding in prepared.consumed_target_bindings:
                    retain_predecessor(
                        target_binding.relative_path,
                        target_binding.fingerprint,
                        target_binding.content_sha256,
                    )
                for artifact_binding in prepared.artifact_bindings:
                    # Provider and manifest bytes were validated while preparing the immutable
                    # candidate. The final CAS pins only their exact cached inodes.
                    retain_predecessor(
                        artifact_binding.raw_target,
                        artifact_binding.raw_fingerprint,
                        None,
                    )
                    retain_predecessor(
                        artifact_binding.manifest_target,
                        artifact_binding.manifest_fingerprint,
                        None,
                    )

                pending = self._new_authority_receipt(
                    prepared.expected_control,
                    request_id=prepared.request_id,
                    semantic_label=prepared.semantic_label,
                    sequence=prepared.semantic_sequence,
                    target="probe/provider-checkpoint.json",
                    state_sha256=prepared.candidate_content_sha256,
                )
                self._checkpoint_transition_boundary(ProbeFailurePhase.PRECOMMIT_CAS)
                self._verify_pinned_checkpoint_targets(pinned_targets)
                for directory_binding in prepared.directory_bindings:
                    descriptor = retained_directories[directory_binding.relative_path]
                    actual_entries = (
                        None
                        if directory_binding.entries is None
                        else tuple(sorted(os.listdir(descriptor)))
                    )
                    if (
                        self._authority_target_fingerprint_from_stat(os.fstat(descriptor))
                        != directory_binding.fingerprint
                        or actual_entries != directory_binding.entries
                    ):
                        raise MassiveResponseDriftError(
                            "checkpoint CAS bounded directory changed at precommit"
                        )
                dirty = _AuthorityControl(
                    "DIRTY",
                    prepared.expected_control.receipt_count,
                    pending,
                    prepared.expected_control.head_sha256,
                )
                dirty_content = self._authority_control_content(dirty)
                self._atomic_replace(guard_target, dirty_content)
                self._verify_detached_replaced_checkpoint_target(guard_predecessor)
                self._active_authority_transaction = pending.receipt_sha256
                self._checkpoint_transition_boundary(ProbeFailurePhase.GUARDED_BEGIN)
                self._verify_pinned_checkpoint_targets(
                    tuple(
                        target
                        for target in pinned_targets
                        if target.relative_path != _AUTHORITY_GUARD_PATH
                    )
                )

                self._atomic_replace(checkpoint_target, prepared.candidate_content)
                if prior_checkpoint_predecessor is not None:
                    self._verify_detached_replaced_checkpoint_target(prior_checkpoint_predecessor)
                self._checkpoint_transition_boundary(ProbeFailurePhase.CHECKPOINT_PUBLICATION)

                receipt_name = (
                    f"receipt-{pending.control_sequence:08d}-{pending.receipt_sha256}.json"
                )
                receipt_content = self._canonical_json_bytes(_authority_receipt_dict(pending))
                receipt_fingerprint = self._atomic_immutable_at(
                    journal_descriptor, receipt_name, receipt_content
                )
                self._revalidate_bound_regular_at(
                    journal_descriptor,
                    receipt_name,
                    receipt_content,
                    receipt_fingerprint,
                    label="new private checkpoint authority receipt",
                )
                self._checkpoint_transition_boundary(ProbeFailurePhase.RECEIPT_PUBLICATION)

                committed = _AuthorityControl(
                    "RECEIPT",
                    prepared.expected_control.receipt_count + 1,
                    None,
                    pending.receipt_sha256,
                )
                committed_content = self._authority_control_content(committed)
                self._atomic_replace(guard_target, committed_content)
                self._checkpoint_transition_boundary(ProbeFailurePhase.CLEAN_CONTROL_PUBLICATION)

                checkpoint_file = self._read_optional_private_file("probe/provider-checkpoint.json")
                receipt_read = self._read_bound_regular_at(journal_descriptor, receipt_name)
                guard = self._read_bound_authority_control_direct()
                if (
                    checkpoint_file is None
                    or checkpoint_file.content != prepared.candidate_content
                    or sha256(checkpoint_file.content).hexdigest()
                    != prepared.candidate_content_sha256
                    or receipt_read.content != receipt_content
                    or receipt_read.fingerprint != receipt_fingerprint
                    or guard is None
                    or guard[0] != committed
                    or self._read_private_bytes(_AUTHORITY_GUARD_PATH) != committed_content
                ):
                    raise MassiveResponseDriftError("checkpoint CAS postcommit verification failed")
                for directory_binding in prepared.directory_bindings:
                    relative = directory_binding.relative_path
                    descriptor = retained_directories[relative]
                    if relative in {"state", "probe", _AUTHORITY_RECEIPT_ROOT}:
                        continue
                    if (
                        self._authority_target_fingerprint_from_stat(os.fstat(descriptor))
                        != directory_binding.fingerprint
                        or tuple(sorted(os.listdir(descriptor))) != directory_binding.entries
                    ):
                        raise MassiveResponseDriftError(
                            "checkpoint CAS retained directory changed during commit"
                        )
                state_entries = next(
                    binding.entries
                    for binding in prepared.directory_bindings
                    if binding.relative_path == "state"
                )
                probe_entries = next(
                    binding.entries
                    for binding in prepared.directory_bindings
                    if binding.relative_path == "probe"
                )
                expected_probe_entries = cast(tuple[str, ...], probe_entries)
                if "provider-checkpoint.json" not in expected_probe_entries:
                    expected_probe_entries = tuple(
                        sorted((*expected_probe_entries, "provider-checkpoint.json"))
                    )
                if (
                    tuple(sorted(os.listdir(state_descriptor))) != state_entries
                    or tuple(sorted(os.listdir(probe_descriptor))) != expected_probe_entries
                ):
                    raise MassiveResponseDriftError(
                        "checkpoint CAS retained control directory entries changed"
                    )

                state_fingerprint = self._authority_target_fingerprint_from_stat(
                    os.fstat(state_descriptor)
                )
                probe_fingerprint = self._authority_target_fingerprint_from_stat(
                    os.fstat(probe_descriptor)
                )
                journal_fingerprint = self._authority_target_fingerprint_from_stat(
                    os.fstat(journal_descriptor)
                )
                snapshot = self._checkpoint_snapshot_after_commit(
                    prepared,
                    checkpoint_fingerprint=checkpoint_file.fingerprint,
                    guard_fingerprint=guard[1],
                    state_directory=state_fingerprint,
                    probe_directory=probe_fingerprint,
                    journal_directory=journal_fingerprint,
                )
                self._checkpoint_transition_boundary(ProbeFailurePhase.POSTCOMMIT_VERIFICATION)
                durable_predecessors = tuple(
                    target
                    for target in pinned_targets
                    if target.relative_path
                    not in {_AUTHORITY_GUARD_PATH, "probe/provider-checkpoint.json"}
                )
                self._verify_pinned_checkpoint_targets(durable_predecessors)
                self._verified_authority_receipts.append(pending)
                self._verified_authority_latest["probe/provider-checkpoint.json"] = pending
                self._verified_authority_targets["probe/provider-checkpoint.json"] = (
                    checkpoint_file.fingerprint
                )
                self._verified_authority_control = committed
                self._verified_authority_control_binding = guard[1]
                self._verified_authority_snapshot = snapshot
                self._pending_authority_validation = None
                self._active_authority_transaction = None
            finally:
                for descriptor in reversed(retained):
                    try:
                        os.close(descriptor)
                    except OSError:
                        pass

    def _write_provider_checkpoint(self, checkpoint: Mapping[str, object]) -> dict[str, object]:
        try:
            prepared, validated = self._prepare_checkpoint_transition(checkpoint)
            self._commit_prepared_checkpoint_transition(prepared)
        except (KeyError, TypeError, ValueError, OSError, MassiveAcquisitionError) as error:
            self._invalidate_authority_generation(
                "private provider checkpoint failed exact semantic binding validation", error
            )
        self._require_fresh_durable_duration(
            "private acquisition duration cap reached after durable checkpoint publication"
        )
        return validated

    def _validate_new_generation_storage(self) -> None:
        unexpected = (
            self._read_optional_private_file("probe/horizon.json") is not None
            or self._read_optional_private_file("probe/provider-checkpoint.json") is not None
            or self._bound_private_directory_entries("raw") is not None
            or self._bound_private_directory_entries("manifests") is not None
            or self._read_optional_private_file("final-summary.json") is not None
        )
        if unexpected:
            self._invalidate_authority_generation(
                "new generation cannot adopt preexisting horizon, checkpoint, artifact, or summary state"
            )

    def _fetch_probe_artifact(
        self,
        label: str,
        request: HistoricalDataRequest,
        budget: AcquisitionBudget,
        checkpoint: Mapping[str, object],
    ) -> tuple[AcquiredPayload, dict[str, object]]:
        return self._fetch_probe_artifact_locked(label, request, budget, checkpoint)

    def _fetch_probe_artifact_locked(
        self,
        label: str,
        request: HistoricalDataRequest,
        budget: AcquisitionBudget,
        checkpoint: Mapping[str, object],
    ) -> tuple[AcquiredPayload, dict[str, object]]:
        if label not in _PROBE_ARTIFACT_LABELS:
            raise MassiveResponseDriftError("provider checkpoint label is not allowlisted")
        self._reject_credential_material(request)
        with self._metrics_lock():
            self._refresh_metrics_for_attempt(persist=False)
            self._prepare_duration_budget(budget)
        self._require_duration_open(
            "availability probe exhausted the duration cap before artifact recovery"
        )
        artifacts = cast(dict[str, object], checkpoint["artifacts"])
        pending = cast(dict[str, object], checkpoint["pending_requests"])
        existing = artifacts.get(label)
        if existing is not None:
            try:
                artifact = AcquiredArtifact.from_dict(existing)
            except ValueError as error:
                raise MassiveResponseDriftError(
                    f"provider checkpoint artifact is invalid for {label}"
                ) from error
            if artifact.request_id != request.request_id:
                self._invalidate_authority_generation(
                    f"provider checkpoint request changed for {label}"
                )
            recovered_existing, manifest_request = self._load_verified_artifact(artifact)
            if manifest_request != request:
                self._invalidate_authority_generation(
                    f"provider checkpoint storage changed for {label}"
                )
            self._require_fresh_durable_duration(
                "availability probe exhausted the duration cap before artifact adoption"
            )
            return recovered_existing, dict(checkpoint)

        expected_binding = self._pending_request_binding(label, request, checkpoint)
        pending_binding = pending.get(label)
        if pending_binding is not None and pending_binding != expected_binding:
            self._invalidate_authority_generation(
                f"provider checkpoint recovery binding changed for {label}"
            )
        recovered = self._recover_frozen_payload(request)
        self._require_fresh_durable_duration(
            "availability probe exhausted the duration cap after artifact recovery"
        )
        if pending_binding is None and recovered is not None:
            self._invalidate_authority_generation(
                f"provider checkpoint rejected an unbound frozen response for {label}"
            )
        if pending_binding is not None and recovered is None:
            self._invalidate_authority_generation(
                f"provider checkpoint has an incomplete pending acquisition for {label}; "
                "transport will not retry"
            )
        if pending_binding is not None:
            self._invalidate_authority_generation(
                "residual pending control state permanently invalidates the generation"
            )
        if recovered is None:
            pending_candidate = dict(checkpoint)
            pending_candidate["artifacts"] = dict(artifacts)
            pending_requests = dict(pending)
            pending_requests[label] = expected_binding
            pending_candidate["pending_requests"] = pending_requests
            pending_checkpoint = self._write_provider_checkpoint(pending_candidate)
            failed_transaction: MassiveResponseDriftError | None = None
            clean_checkpoint: dict[str, object] | None = None
            with self._pending_probe_transaction():
                try:
                    # The budget and any stricter deadline ratchet were durably prepared before the
                    # pending checkpoint commit. Preparing them again here would require a clean
                    # checkpoint and incorrectly reject this intentional in-process pending phase.
                    payload = self._acquire_with_prepared_budget(request, budget)
                    self._require_fresh_durable_duration(
                        "availability probe exhausted the duration cap before pending artifact "
                        "adoption"
                    )
                    clean_candidate = dict(pending_checkpoint)
                    clean_artifacts = dict(cast(dict[str, object], pending_checkpoint["artifacts"]))
                    clean_artifacts[label] = payload.artifact.as_dict()
                    clean_candidate["artifacts"] = clean_artifacts
                    clean_candidate["pending_requests"] = {}
                    self._enforce_absolute_probe_caps(budget)
                    with self._pending_failure_scope("local-artifact-persistence-or-integrity"):
                        clean_checkpoint = self._write_provider_checkpoint(clean_candidate)
                except BaseException as error:
                    diagnostic = self._pending_failure_diagnostic(
                        error, self._pending_failure_hint()
                    )
                    phase = getattr(self._pending_failure_state, "phase", None)
                    diagnostic = ProbeFailureDiagnostic(
                        diagnostic.failure_class,
                        diagnostic.http_status,
                        phase if type(phase) is ProbeFailurePhase else None,
                    )
                    try:
                        self._capture_failed_probe_progress(pending_checkpoint)
                    except BaseException:
                        # Progress is optional forensic evidence. Any ambiguity leaves it absent,
                        # while the failed generation is still made permanently inert below.
                        self._failed_probe_progress = None
                    failed_transaction = self._failed_probe_transaction_error(diagnostic)
            if failed_transaction is not None:
                # Raising after the handled exception and pending scope have both ended prevents
                # implicit context retention as well as explicit cause chaining.
                raise failed_transaction from None
        else:
            self._invalidate_authority_generation(
                "mid-transaction frozen-response salvage is prohibited"
            )
        self._require_fresh_durable_duration(
            "availability probe exhausted the duration cap before artifact adoption"
        )
        with self._resolved_authority_access():
            pass
        if clean_checkpoint is None:
            self._invalidate_authority_generation(
                "checkpoint transaction lost its clean prepared candidate"
            )
        return payload, clean_checkpoint

    @staticmethod
    def _pending_failure_diagnostic(
        error: BaseException, hint: str | None = None
    ) -> ProbeFailureDiagnostic:
        def status_of(value: BaseException) -> int | None:
            try:
                status = getattr(value, "status", None)
            except BaseException:
                return None
            return status if type(status) is int and 100 <= status <= 599 else None

        if isinstance(error, _MassiveCredentialResponseError):
            return ProbeFailureDiagnostic(
                ProbeFailureClass.CREDENTIAL_RESPONSE_REJECTION, status_of(error)
            )
        if isinstance(error, _MassiveRetryableProviderStatusError):
            status = status_of(error)
            if status is None:
                return ProbeFailureDiagnostic(ProbeFailureClass.RESPONSE_CONTRACT_VALIDATION)
            return ProbeFailureDiagnostic(
                ProbeFailureClass.RETRYABLE_PROVIDER_HTTP_STATUS_EXHAUSTED, status
            )
        if isinstance(error, _MassiveProviderStatusError):
            status = status_of(error)
            if status is None:
                return ProbeFailureDiagnostic(ProbeFailureClass.RESPONSE_CONTRACT_VALIDATION)
            return ProbeFailureDiagnostic(ProbeFailureClass.PROVIDER_HTTP_STATUS_REJECTION, status)
        if isinstance(error, _MassiveTransportError):
            return ProbeFailureDiagnostic(ProbeFailureClass.TRANSPORT_FAILURE)
        if isinstance(error, _MassiveResponseContractError):
            return ProbeFailureDiagnostic(ProbeFailureClass.RESPONSE_CONTRACT_VALIDATION)
        if isinstance(error, _MassiveMetricsPersistenceError):
            return ProbeFailureDiagnostic(ProbeFailureClass.LOCAL_ACCOUNTING_PERSISTENCE)
        if isinstance(error, _MassiveLocalArtifactIntegrityError):
            return ProbeFailureDiagnostic(ProbeFailureClass.LOCAL_ARTIFACT_PERSISTENCE_OR_INTEGRITY)
        if type(hint) is str and hint in _PENDING_FAILURE_CLASSES:
            return ProbeFailureDiagnostic.from_values(hint, None)
        if isinstance(error, OSError):
            return ProbeFailureDiagnostic(ProbeFailureClass.LOCAL_ARTIFACT_PERSISTENCE_OR_INTEGRITY)
        if isinstance(error, MassiveAuthorizationError):
            return ProbeFailureDiagnostic(ProbeFailureClass.CREDENTIAL_RESPONSE_REJECTION)
        if isinstance(error, MassiveResponseDriftError):
            return ProbeFailureDiagnostic(ProbeFailureClass.DEADLINE_CAP_OR_POLICY)
        if isinstance(error, MassiveAcquisitionError):
            return ProbeFailureDiagnostic(ProbeFailureClass.DEADLINE_CAP_OR_POLICY)
        return ProbeFailureDiagnostic(ProbeFailureClass.UNEXPECTED_INTERNAL_FAILURE)

    def _failed_probe_transaction_error(
        self, diagnostic: ProbeFailureDiagnostic
    ) -> MassiveResponseDriftError:
        """Persist generic invalidation plus detached immutable bounded diagnostic evidence."""
        self._duration_expired = True
        try:
            self._persist_generation_tombstone(_FAILED_PROBE_TRANSACTION_REASON)
        except BaseException:
            diagnostic = ProbeFailureDiagnostic(
                ProbeFailureClass.LOCAL_ARTIFACT_PERSISTENCE_OR_INTEGRITY
            )
        else:
            try:
                self._persist_probe_failure_diagnostic(diagnostic)
            except BaseException:
                # Generic tombstone/DIRTY invalidation remains permanent even when the detached
                # diagnostic sidecar cannot be published.
                pass
        blocker = (
            f"{_FAILED_PROBE_TRANSACTION_REASON}; "
            f"failure_class={probe_failure_class_literal(diagnostic.failure_class)}"
        )
        if diagnostic.http_status is not None:
            blocker = f"{blocker}; http_status={diagnostic.http_status}"
        return MassiveResponseDriftError(blocker)

    def _recover_frozen_payload(self, request: HistoricalDataRequest) -> AcquiredPayload | None:
        with self._resolved_authority_access():
            return self._recover_frozen_payload_locked(request)

    def _recover_frozen_payload_locked(
        self, request: HistoricalDataRequest
    ) -> AcquiredPayload | None:
        raw_directory = f"raw/{request.request_id[:2]}/{request.request_id}"
        manifest_directory = f"manifests/{request.request_id[:2]}/{request.request_id}"

        def artifact_files(directory: str) -> dict[str, str]:
            entries = self._bound_private_directory_entries(directory)
            if entries is None:
                return {}
            files: dict[str, str] = {}
            for name in entries:
                if not name.endswith(".json"):
                    raise MassiveResponseDriftError("frozen request storage has an unsafe entry")
                relative = f"{directory}/{name}"
                self._authority_target_fingerprint(relative)
                files[name] = relative
            if self._bound_private_directory_entries(directory) != entries:
                raise MassiveResponseDriftError(
                    "frozen request storage changed during descriptor-bound recovery"
                )
            return files

        raw_files = artifact_files(raw_directory)
        manifest_files = artifact_files(manifest_directory)
        if not raw_files and not manifest_files:
            return None
        if set(raw_files) != set(manifest_files) or len(raw_files) != 1:
            raise MassiveResponseDriftError(
                "frozen request storage is incomplete or has ambiguous response versions"
            )
        filename = next(iter(raw_files))
        digest = filename.removesuffix(".json")
        if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
            raise MassiveResponseDriftError(
                "frozen request storage has an invalid content identity"
            )
        relative_manifest = manifest_files[filename]
        artifact, manifest_request = self._decode_manifest(
            self.read_private_json(relative_manifest)
        )
        expected_relative = f"raw/{request.request_id[:2]}/{request.request_id}/{digest}.json"
        if (
            manifest_request != request
            or artifact.content_sha256 != digest
            or artifact.relative_path != expected_relative
        ):
            raise MassiveResponseDriftError("frozen request storage does not match its request")
        payload, _ = self._load_verified_artifact(artifact)
        return payload

    @contextmanager
    def _provider_checkpoint_lock(self) -> Iterator[None]:
        with self.exclusive_bundle():
            yield

    def _enforce_absolute_probe_caps(self, budget: AcquisitionBudget) -> None:
        if self.network_requests > budget.maximum_requests:
            raise MassiveAcquisitionError("availability probe exceeded its request cap")
        if self.network_bytes > budget.maximum_raw_bytes:
            raise MassiveAcquisitionError("availability probe exceeded its raw-byte cap")
        self._require_duration_open("availability probe exceeded its duration cap")

    def _scoped_pagination_request(
        self, value: str, original: HistoricalDataRequest
    ) -> HistoricalDataRequest:
        request = self._request_from_url(value)
        if request.path != original.path:
            raise MassiveResponseDriftError(
                "pagination changed endpoint path outside the allowlisted scope"
            )
        # Credential screening in _request_from_url is an orthogonal fail-closed safety gate.
        # Pagination itself neither interprets the opaque cursor nor infers page-1 filters from
        # it: the frozen page-1 request retains that visible scope, while checkpoint verification
        # cross-binds this exact cursor-only request to page 1's frozen next_url.
        if (
            not (
                original.path == "/v3/reference/tickers"
                or original.path in {"/v3/reference/splits", "/v3/reference/dividends"}
                or _MINUTE_PATH.fullmatch(original.path) is not None
                or _TICKER_EVENTS_PATH.fullmatch(original.path) is not None
            )
            or len(request.query) != 1
            or request.query[0][0] != "cursor"
            or not request.query[0][1]
        ):
            raise MassiveResponseDriftError("pagination changed query scope")
        return request

    @staticmethod
    def _strict_delisting_date(value: object) -> date:
        if type(value) is not str:
            raise ValueError("delisted_utc must be a string")
        if len(value) == 10:
            parsed_date = date.fromisoformat(value)
            if parsed_date.isoformat() != value:
                raise ValueError("delisted_utc date is not canonical")
            return parsed_date
        if _FULL_UTC_TIMESTAMP.fullmatch(value) is None:
            raise ValueError("delisted_utc timestamp is not a full UTC timestamp")
        parsed_timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed_timestamp.tzinfo is None or parsed_timestamp.utcoffset() != timedelta(0):
            raise ValueError("delisted_utc timestamp must be UTC")
        return parsed_timestamp.astimezone(UTC).date()

    @staticmethod
    def _valid_composite_figi(value: object) -> bool:
        return valid_composite_figi(value)

    @staticmethod
    def _inactive_candidates(
        values: Sequence[Mapping[str, object]], first_session: date, last_session: date
    ) -> tuple[Mapping[str, object], ...]:
        candidates_by_ticker: dict[str, list[Mapping[str, object]]] = {}
        for value in values:
            ticker = value.get("ticker")
            delisted = value.get("delisted_utc")
            security_identity = value.get(_SECURITY_IDENTITY_FIELD)
            if (
                value.get("active") is False
                and value.get("primary_exchange") == "XNYS"
                and value.get("type") == "CS"
                and isinstance(ticker, str)
                and _SAFE_TICKER.fullmatch(ticker) is not None
                and isinstance(delisted, str)
                and MassiveHttpsClient._valid_composite_figi(security_identity)
                and security_identity != ticker
            ):
                try:
                    delisted_date = MassiveHttpsClient._strict_delisting_date(delisted)
                    if first_session <= delisted_date <= last_session:
                        candidates_by_ticker.setdefault(ticker, []).append(value)
                except ValueError:
                    pass
        candidates = tuple(
            records[0]
            for _ticker, records in sorted(candidates_by_ticker.items(), reverse=True)
            if len(records) == 1
        )
        if len(candidates) >= _INACTIVE_IDENTITY_CANDIDATE_LIMIT:
            return candidates[:_INACTIVE_IDENTITY_CANDIDATE_LIMIT]
        raise MassiveResponseDriftError(
            "inactive results cannot supply the fixed bounded set of recently delisted XNYS "
            "common stocks with unique tickers and stable security identities"
        )

    @staticmethod
    def _select_inactive_witness(
        candidates: Sequence[Mapping[str, object]],
        detail_results: Sequence[object],
        detail_requests: Sequence[HistoricalDataRequest],
        first_session: date,
        last_session: date,
    ) -> Mapping[str, object]:
        if (
            len(candidates) != _INACTIVE_IDENTITY_CANDIDATE_LIMIT
            or len(detail_results) != _INACTIVE_IDENTITY_CANDIDATE_LIMIT
            or len(detail_requests) != _INACTIVE_IDENTITY_CANDIDATE_LIMIT
        ):
            raise MassiveResponseDriftError(
                "inactive/session-0 continuity requires the exact bounded candidate set"
            )
        for candidate, detail_result, detail_request in zip(
            candidates, detail_results, detail_requests, strict=True
        ):
            ticker = cast(str, candidate["ticker"])
            expected_request = HistoricalDataRequest(
                f"/v3/reference/tickers/{ticker}",
                (("date", first_session.isoformat()),),
            )
            if detail_request != expected_request:
                raise MassiveResponseDriftError(
                    "inactive/session-0 continuity detail request changed"
                )
            if type(detail_result) is not dict:
                continue
            try:
                MassiveHttpsClient._validate_inactive_identity(
                    candidate,
                    cast(Mapping[str, object], detail_result),
                    detail_request,
                    first_session,
                    last_session,
                )
            except MassiveResponseDriftError:
                continue
            return candidate
        raise MassiveResponseDriftError(
            "bounded inactive/session-0 candidates contain no matching stable security identity"
        )

    @staticmethod
    def _ticker_event_witness_detail_request(
        sessions: Sequence[XnysSession],
    ) -> HistoricalDataRequest:
        if (
            len(sessions) != 500
            or sessions[0].session_date > _TICKER_EVENT_WITNESS_EFFECTIVE_DATE
            or sessions[-1].session_date < _TICKER_EVENT_WITNESS_EFFECTIVE_DATE
        ):
            raise MassiveResponseDriftError(
                "ticker-event witness effective date is outside the frozen horizon"
            )
        return HistoricalDataRequest(
            f"/v3/reference/tickers/{_TICKER_EVENT_WITNESS_CURRENT_TICKER}",
            (("date", _TICKER_EVENT_WITNESS_EFFECTIVE_DATE.isoformat()),),
        )

    @staticmethod
    def _validate_ticker_event_witness_detail(
        detail: object,
        detail_request: HistoricalDataRequest,
        first_session: date,
        last_session: date,
    ) -> Mapping[str, object]:
        if not first_session <= _TICKER_EVENT_WITNESS_EFFECTIVE_DATE <= last_session:
            raise MassiveResponseDriftError(
                "ticker-event witness effective date is outside the frozen horizon"
            )
        expected_request = HistoricalDataRequest(
            f"/v3/reference/tickers/{_TICKER_EVENT_WITNESS_CURRENT_TICKER}",
            (("date", _TICKER_EVENT_WITNESS_EFFECTIVE_DATE.isoformat()),),
        )
        if detail_request != expected_request:
            raise MassiveResponseDriftError(
                "ticker-event witness detail is not scoped to its exact effective date"
            )
        if type(detail) is not dict:
            raise MassiveResponseDriftError("ticker-event witness detail has no exact result")
        witness = cast(dict[str, object], detail)
        identity = witness.get(_SECURITY_IDENTITY_FIELD)
        if (
            witness.get("ticker") != _TICKER_EVENT_WITNESS_CURRENT_TICKER
            or witness.get("active") is not True
            or witness.get("primary_exchange") != "XNYS"
            or witness.get("type") != "CS"
            or not MassiveHttpsClient._valid_composite_figi(identity)
            or identity == _TICKER_EVENT_WITNESS_CURRENT_TICKER
        ):
            raise MassiveResponseDriftError(
                "ticker-event witness detail lacks exact XNYS/CS stable-identity authority"
            )
        return witness

    @staticmethod
    def _ticker_events_request(witness: Mapping[str, object]) -> HistoricalDataRequest:
        ticker = witness.get("ticker")
        security_identity = witness.get(_SECURITY_IDENTITY_FIELD)
        if (
            ticker != _TICKER_EVENT_WITNESS_CURRENT_TICKER
            or witness.get("active") is not True
            or witness.get("primary_exchange") != "XNYS"
            or witness.get("type") != "CS"
            or not MassiveHttpsClient._valid_composite_figi(security_identity)
            or security_identity == ticker
        ):
            raise MassiveResponseDriftError(
                "ticker-events witness has no provenance-bound stable security identity"
            )
        assert isinstance(security_identity, str)
        return HistoricalDataRequest(
            f"/vX/reference/tickers/{security_identity}/events",
            (("types", "ticker_change"),),
        )

    @staticmethod
    def _validate_inactive_identity(
        inactive: Mapping[str, object],
        session0_detail: Mapping[str, object],
        detail_request: HistoricalDataRequest,
        first_session: date,
        last_session: date,
    ) -> None:
        ticker = inactive.get("ticker")
        delisted = inactive.get("delisted_utc")
        if (
            not isinstance(ticker, str)
            or _SAFE_TICKER.fullmatch(ticker) is None
            or inactive.get("active") is not False
            or inactive.get("primary_exchange") != "XNYS"
            or inactive.get("type") != "CS"
            or not isinstance(delisted, str)
        ):
            raise MassiveResponseDriftError("inactive evidence is not a delisted XNYS common stock")
        try:
            delisted_date = MassiveHttpsClient._strict_delisting_date(delisted)
            if delisted_date < first_session:
                raise MassiveResponseDriftError(
                    "inactive evidence was delisted before the frozen horizon"
                )
            if delisted_date > last_session:
                raise MassiveResponseDriftError(
                    "inactive evidence was delisted after the frozen horizon"
                )
        except ValueError as error:
            raise MassiveResponseDriftError(
                "inactive evidence has an invalid delisting date"
            ) from error

        expected_request = HistoricalDataRequest(
            f"/v3/reference/tickers/{ticker}",
            (("date", first_session.isoformat()),),
        )
        if detail_request != expected_request:
            raise MassiveResponseDriftError(
                "inactive identity evidence is not scoped to frozen session 0"
            )
        if session0_detail.get("ticker") != ticker:
            raise MassiveResponseDriftError("inactive ticker detail has no matching result")
        if session0_detail.get("active") is not True:
            raise MassiveResponseDriftError(
                "session-0 identity is not active and may be a current-state substitution"
            )
        if session0_detail.get("primary_exchange") != "XNYS" or session0_detail.get("type") != "CS":
            raise MassiveResponseDriftError("session-0 identity is not an XNYS common stock")

        inactive_identity = inactive.get(_SECURITY_IDENTITY_FIELD)
        session0_identity = session0_detail.get(_SECURITY_IDENTITY_FIELD)
        if (
            not MassiveHttpsClient._valid_composite_figi(inactive_identity)
            or not MassiveHttpsClient._valid_composite_figi(session0_identity)
            or inactive_identity == ticker
            or session0_identity == ticker
        ):
            raise MassiveResponseDriftError(
                "inactive/session-0 evidence is missing a valid distinct stable security identity"
            )
        if inactive_identity != session0_identity:
            raise MassiveResponseDriftError(
                "inactive/session-0 stable security identity does not match"
            )

    @staticmethod
    def _validated_minute_payload_results(
        payload: Mapping[str, object], *, expected_ticker: str
    ) -> tuple[Mapping[str, object], ...]:
        if payload.get("ticker") != expected_ticker or payload.get("status") != "OK":
            raise MassiveResponseDriftError("minute payload scope or status does not match")
        if payload.get("next_url") is not None:
            raise MassiveResponseDriftError("minute payload unexpectedly requires pagination")
        results = _results(payload, label=f"minute sample {expected_ticker}")
        result_count = len(results)
        for field in ("queryCount", "resultsCount", "count"):
            count = payload.get(field)
            if type(count) is not int or count != result_count:
                raise MassiveResponseDriftError(
                    f"minute payload {field} is missing or count-inconsistent"
                )
        return tuple(results)

    @staticmethod
    def _validate_sparse_session_minutes(
        values: Sequence[Mapping[str, object]], sessions: Sequence[XnysSession]
    ) -> _MinuteSampleStatistics:
        if len(sessions) != 5 or len({value.session_date for value in sessions}) != 5:
            raise MassiveResponseDriftError("minute sample calendar is incomplete or duplicated")
        session_by_date: dict[date, tuple[int, XnysSession]] = {}
        regular_capacity = 0
        early_close_count = 0
        for index, session in enumerate(sessions):
            local_open = session.opens_at.value.astimezone(_NEW_YORK)
            local_close = session.closes_at.value.astimezone(_NEW_YORK)
            duration = session.closes_at.value - session.opens_at.value
            if (
                local_open.date() != session.session_date
                or local_close.date() != session.session_date
                or local_open.hour != 9
                or local_open.minute != 30
                or local_open.second != 0
                or local_open.microsecond != 0
                or local_close.second != 0
                or local_close.microsecond != 0
                or duration.days != 0
                or duration.microseconds != 0
                or duration.seconds <= 0
                or duration.seconds % 60 != 0
            ):
                raise MassiveResponseDriftError("minute sample has malformed XNYS boundaries")
            if session.early_close:
                early_close_count += 1
                if local_close.hour != 13 or local_close.minute != 0:
                    raise MassiveResponseDriftError(
                        "minute sample early close is not exactly 13:00 America/New_York"
                    )
            elif local_close.hour != 16 or local_close.minute != 0:
                raise MassiveResponseDriftError("minute sample regular close is not exactly 16:00")
            regular_capacity += duration.seconds // 60
            session_by_date[session.session_date] = (index, session)
        if early_close_count != 1:
            raise MassiveResponseDriftError(
                "minute sample requires exactly one early-close session"
            )

        regular_by_session = [0] * len(sessions)
        premarket_bars = 0
        after_hours_bars = 0
        prior_timestamp: int | None = None
        for value in values:
            timestamp = value.get("t")
            if isinstance(timestamp, bool) or not isinstance(timestamp, int):
                raise MassiveResponseDriftError("minute aggregate has an invalid timestamp")
            if timestamp % 60_000 != 0:
                raise MassiveResponseDriftError("minute aggregate timestamp is not minute-aligned")
            if prior_timestamp is not None and timestamp <= prior_timestamp:
                if timestamp == prior_timestamp:
                    raise MassiveResponseDriftError("minute aggregate timestamps are duplicated")
                raise MassiveResponseDriftError("minute aggregate timestamps are out of order")
            prior_timestamp = timestamp
            opening = MassiveHttpsClient._provider_number(
                value.get("o"), label="minute open", positive=True
            )
            high = MassiveHttpsClient._provider_number(
                value.get("h"), label="minute high", positive=True
            )
            low = MassiveHttpsClient._provider_number(
                value.get("l"), label="minute low", positive=True
            )
            close = MassiveHttpsClient._provider_number(
                value.get("c"), label="minute close", positive=True
            )
            MassiveHttpsClient._provider_number(
                value.get("v"), label="minute volume", positive=False
            )
            if low > min(opening, close) or high < max(opening, close) or low > high:
                raise MassiveResponseDriftError("minute aggregate has inconsistent OHLC values")
            try:
                observed_at = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=timestamp)
            except OverflowError as error:
                raise MassiveResponseDriftError(
                    "minute aggregate has an invalid timestamp"
                ) from error
            local_date = observed_at.astimezone(_NEW_YORK).date()
            session_entry = session_by_date.get(local_date)
            if session_entry is None:
                raise MassiveResponseDriftError(
                    "minute aggregate falls on a wrong or non-session local date"
                )
            session_index, session = session_entry
            if observed_at < session.opens_at.value:
                premarket_bars += 1
            elif observed_at < session.closes_at.value:
                regular_by_session[session_index] += 1
            else:
                after_hours_bars += 1
        if any(count <= 0 for count in regular_by_session):
            raise MassiveResponseDriftError(
                "minute aggregates contain no regular-session evidence for a sampled session"
            )
        regular_bars = sum(regular_by_session)
        return _MinuteSampleStatistics(
            returned_bars=len(values),
            regular_bars=regular_bars,
            premarket_bars=premarket_bars,
            after_hours_bars=after_hours_bars,
            regular_capacity=regular_capacity,
            regular_bars_by_session=tuple(regular_by_session),
        )

    @staticmethod
    def _provider_number(value: object, *, label: str, positive: bool) -> float:
        if type(value) not in (int, float):
            raise MassiveResponseDriftError(f"{label} must be a finite provider number")
        try:
            normalized = float(cast(int | float, value))
        except OverflowError as error:
            raise MassiveResponseDriftError(f"{label} must be a finite provider number") from error
        if not math.isfinite(normalized) or (normalized <= 0 if positive else normalized < 0):
            raise MassiveResponseDriftError(f"{label} has an invalid provider value")
        return normalized

    @staticmethod
    def _provider_date_in_horizon(
        value: object, *, label: str, first_session: date, last_session: date
    ) -> date:
        if type(value) is not str:
            raise MassiveResponseDriftError(f"{label} must be an ISO date")
        try:
            parsed = date.fromisoformat(value)
        except ValueError as error:
            raise MassiveResponseDriftError(f"{label} must be an ISO date") from error
        if parsed < first_session or parsed > last_session:
            raise MassiveResponseDriftError(f"{label} escaped the frozen horizon")
        return parsed

    @staticmethod
    def _provider_ticker(value: object, *, label: str) -> str:
        if type(value) is not str or _SAFE_TICKER.fullmatch(value) is None:
            raise MassiveResponseDriftError(f"{label} has an unsafe or missing ticker")
        return value

    @classmethod
    def _validate_splits(
        cls,
        values: Sequence[Mapping[str, object]],
        first_session: date,
        last_session: date,
    ) -> None:
        if not values:
            raise MassiveResponseDriftError("split endpoint returned no horizon evidence")
        for value in values:
            cls._provider_ticker(value.get("ticker"), label="split")
            cls._provider_date_in_horizon(
                value.get("execution_date"),
                label="split execution_date",
                first_session=first_session,
                last_session=last_session,
            )
            split_from = cls._provider_number(
                value.get("split_from"), label="split_from", positive=True
            )
            split_to = cls._provider_number(value.get("split_to"), label="split_to", positive=True)
            if split_from == split_to:
                raise MassiveResponseDriftError("split evidence has a no-op ratio")

    @classmethod
    def _validate_dividends(
        cls,
        values: Sequence[Mapping[str, object]],
        first_session: date,
        last_session: date,
    ) -> None:
        if not values:
            raise MassiveResponseDriftError("dividend endpoint returned no horizon evidence")
        for value in values:
            cls._provider_ticker(value.get("ticker"), label="dividend")
            cls._provider_date_in_horizon(
                value.get("ex_dividend_date"),
                label="dividend ex_dividend_date",
                first_session=first_session,
                last_session=last_session,
            )
            cls._provider_number(
                value.get("cash_amount"), label="dividend cash_amount", positive=True
            )

    @classmethod
    def _validate_ticker_events(
        cls,
        payload: Mapping[str, object],
        first_session: date,
        last_session: date,
        expected_composite_figi: str,
    ) -> None:
        if not first_session <= _TICKER_EVENT_WITNESS_EFFECTIVE_DATE <= last_session:
            raise MassiveResponseDriftError(
                "ticker-change witness effective date is outside the frozen horizon"
            )
        events = cls._validated_ticker_event_envelope(
            payload,
            expected_composite_figi=expected_composite_figi,
        )
        if not events:
            raise MassiveResponseDriftError("ticker-events endpoint returned no symbol evidence")
        dated_tickers: dict[date, str] = {}
        ticker_dates: dict[str, date] = {}
        for item in events:
            if type(item) is not dict or item.get("type") != "ticker_change":
                raise MassiveResponseDriftError("ticker-events evidence is not a ticker change")
            raw_date = item.get("date")
            if type(raw_date) is not str:
                raise MassiveResponseDriftError("ticker-change event date is not an ISO date")
            try:
                event_date = date.fromisoformat(raw_date)
            except ValueError as error:
                raise MassiveResponseDriftError(
                    "ticker-change event date is not an ISO date"
                ) from error
            if event_date.isoformat() != raw_date or event_date > last_session:
                raise MassiveResponseDriftError(
                    "ticker-change event date exceeds frozen point-in-time authority"
                )
            change = item.get("ticker_change")
            if type(change) is not dict:
                raise MassiveResponseDriftError("ticker-change event has no symbol mapping")
            changed_ticker = cls._provider_ticker(change.get("ticker"), label="ticker-change event")
            if event_date in dated_tickers or changed_ticker in ticker_dates:
                raise MassiveResponseDriftError(
                    "ticker-change timeline contains a duplicate or conflicting transition"
                )
            dated_tickers[event_date] = changed_ticker
            ticker_dates[changed_ticker] = event_date

        if dated_tickers.get(_TICKER_EVENT_WITNESS_EFFECTIVE_DATE) != (
            _TICKER_EVENT_WITNESS_CURRENT_TICKER
        ):
            raise MassiveResponseDriftError(
                "ticker-change timeline lacks the exact in-horizon witness transition"
            )
        historical_date = ticker_dates.get(_TICKER_EVENT_WITNESS_HISTORICAL_TICKER)
        if historical_date is None or historical_date >= _TICKER_EVENT_WITNESS_EFFECTIVE_DATE:
            raise MassiveResponseDriftError(
                "ticker-change timeline lacks consistent distinct historical ticker evidence"
            )

    @staticmethod
    def _validated_ticker_event_envelope(
        payload: Mapping[str, object],
        *,
        expected_composite_figi: str,
    ) -> list[object]:
        """Validate the exact stable-identity-addressed provider result envelope."""
        if not valid_composite_figi(expected_composite_figi):
            raise MassiveResponseDriftError(
                "ticker-event request lacks its exact stable provider identity"
            )
        results = payload.get("results")
        if type(results) is not dict or set(results) != {
            "cik",
            _SECURITY_IDENTITY_FIELD,
            "events",
            "name",
        }:
            raise MassiveResponseDriftError("ticker-event result envelope is malformed")
        if (
            results.get(_SECURITY_IDENTITY_FIELD) != expected_composite_figi
            or type(results.get("cik")) is not str
            or not cast(str, results["cik"]).isdigit()
            or type(results.get("name")) is not str
            or not cast(str, results["name"]).strip()
        ):
            raise MassiveResponseDriftError(
                "ticker-event result envelope does not bind its stable provider identity"
            )
        events = results.get("events")
        if type(events) is not list:
            raise MassiveResponseDriftError("ticker-events response has no events array")
        return cast(list[object], events)

    @classmethod
    def _validate_ticker_event_page_before_persistence(
        cls,
        body: bytes,
        *,
        expected_composite_figi: str,
    ) -> None:
        """Reject non-success and unbound ticker-event envelopes before raw admission."""
        payload = _json_payload(body)
        response_id = payload.get("request_id")
        if (
            payload.get("status") != "OK"
            or type(response_id) is not str
            or not response_id
            or not response_id.isascii()
            or len(response_id) > 128
        ):
            raise MassiveResponseDriftError(
                "ticker-event page lacks one successful response identity"
            )
        cls._validated_ticker_event_envelope(
            payload,
            expected_composite_figi=expected_composite_figi,
        )

    @staticmethod
    def _is_exact_http_not_found(
        error: BaseException,
        *,
        expected_request: HistoricalDataRequest,
    ) -> bool:
        """Return true only for a canonical first-attempt HTTP 404."""
        return (
            type(error) is _MassiveProviderStatusError
            and type(error.status) is int
            and error.status == 404
            and type(error.request_attempt) is int
            and error.request_attempt == 1
            and type(error.final_destination) is str
            and error.final_destination == MassiveHttpsClient._massive_url(expected_request)
        )

    @staticmethod
    def _estimate_bulk(
        artifacts: Sequence[AcquiredArtifact],
        sessions: Sequence[XnysSession],
        sample_sessions: Sequence[XnysSession],
        minute_statistics: Sequence[_MinuteSampleStatistics],
    ) -> tuple[int, int]:
        membership_page_count = len(artifacts) - 1 - len(_PROBE_ARTIFACT_SUFFIX)
        if not 1 <= membership_page_count <= MAXIMUM_MEMBERSHIP_PAGES:
            raise MassiveResponseDriftError("probe artifacts are incomplete for a bulk estimate")
        if len(sessions) != 500 or len(sample_sessions) != 5:
            raise MassiveResponseDriftError("calendar sessions are incomplete for a bulk estimate")
        minute_start = 1 + membership_page_count + _PROBE_ARTIFACT_SUFFIX.index("minute_sample_IBM")
        minute_artifacts = artifacts[minute_start : minute_start + len(_SAMPLE_TICKERS)]
        grouped_bytes = artifacts[0].byte_length
        if len(minute_statistics) != len(_SAMPLE_TICKERS):
            raise MassiveResponseDriftError(
                "minute statistics cannot support a conservative bulk estimate"
            )
        if (
            len(minute_artifacts) != len(_SAMPLE_TICKERS)
            or grouped_bytes <= 0
            or any(value.byte_length <= 0 for value in minute_artifacts)
        ):
            raise MassiveResponseDriftError("probe sizes cannot support a bulk estimate")

        def exact_minutes(values: Sequence[XnysSession]) -> int:
            total = 0
            for value in values:
                duration = value.closes_at.value - value.opens_at.value
                if duration.days != 0 or duration.microseconds != 0 or duration.seconds % 60 != 0:
                    raise MassiveResponseDriftError(
                        "calendar duration is not an exact positive minute count"
                    )
                total += duration.seconds // 60
            return total

        horizon_minutes = exact_minutes(sessions)
        sample_minutes = exact_minutes(sample_sessions)
        if horizon_minutes <= 0 or sample_minutes <= 0:
            raise MassiveResponseDriftError("calendar durations cannot support a bulk estimate")
        projected_bars: list[int] = []
        projected_bytes: list[int] = []
        for artifact, statistics in zip(minute_artifacts, minute_statistics, strict=True):
            if (
                type(statistics) is not _MinuteSampleStatistics
                or statistics.returned_bars <= 0
                or statistics.regular_bars <= 0
                or statistics.regular_capacity != sample_minutes
                or statistics.regular_bars > statistics.regular_capacity
                or statistics.extended_hours_bars < 0
                or statistics.premarket_bars < 0
                or statistics.after_hours_bars < 0
                or statistics.returned_bars
                != statistics.regular_bars + statistics.extended_hours_bars
                or len(statistics.regular_bars_by_session) != len(sample_sessions)
                or any(count <= 0 for count in statistics.regular_bars_by_session)
                or sum(statistics.regular_bars_by_session) != statistics.regular_bars
            ):
                raise MassiveResponseDriftError(
                    "minute statistics cannot support a conservative bulk estimate"
                )
            dense_sample_with_extended = sample_minutes + statistics.extended_hours_bars
            returned_projection = (
                dense_sample_with_extended * horizon_minutes + sample_minutes - 1
            ) // sample_minutes
            byte_projection = (
                artifact.byte_length * returned_projection + statistics.returned_bars - 1
            ) // statistics.returned_bars
            projected_bars.append(returned_projection)
            projected_bytes.append(byte_projection)
        worst_projected_bars = max(projected_bars)
        worst_projected_bytes = max(projected_bytes)
        minute_pages_per_symbol = (worst_projected_bars + 50_000 - 1) // 50_000
        # Five membership pages are reserved fail-closed even when the completed membership uses
        # fewer pages. The sixth fixed request is the separate dated SPY detail.
        # Reserve both the Composite-FIGI primary and ticker-locator fallback for all 51
        # instruments. A fallback is issued only after an exact first-request HTTP 404.
        requests = 6 + 20 + 51 * minute_pages_per_symbol + 10 + 102
        estimated_minute_bytes = worst_projected_bytes * 51
        estimated_bytes = estimated_minute_bytes + grouped_bytes * 20 + 64 * 1024**2
        return requests, estimated_bytes

    @staticmethod
    def _canonical_private_relative_path(relative_path: str) -> str:
        if not isinstance(relative_path, str) or not relative_path:
            raise ValueError("relative private path must be non-empty")
        if "\x00" in relative_path or "\\" in relative_path or relative_path.startswith("/"):
            raise ValueError("private path must be relative and canonicalizable")
        canonical = posixpath.normpath(relative_path)
        if canonical in ("", ".", "..") or canonical.startswith("../"):
            raise ValueError("private path escapes the configured root")
        return canonical

    def _private_path(self, relative_path: str) -> Path:
        canonical = self._canonical_private_relative_path(relative_path)
        candidate = self._private_root.joinpath(canonical)
        if candidate.is_symlink():
            raise ValueError("private paths must not be symlinks")
        resolved_parent = candidate.parent.resolve(strict=False)
        if (
            resolved_parent != self._private_root
            and self._private_root not in resolved_parent.parents
        ):
            raise ValueError("private path escapes the configured root")
        return candidate

    def _ensure_directory(self, path: Path) -> None:
        relative = path.relative_to(self._private_root)
        descriptor = self._open_private_directory(Path("."))
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            for component in relative.parts:
                try:
                    os.mkdir(component, mode=0o700, dir_fd=descriptor)
                except FileExistsError:
                    pass
                next_descriptor = os.open(component, flags, dir_fd=descriptor)
                if stat.S_IMODE(os.fstat(next_descriptor).st_mode) != 0o700:
                    os.fchmod(next_descriptor, 0o700)
                os.fsync(next_descriptor)
                os.close(descriptor)
                descriptor = next_descriptor
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def _bundle_ancestry_binding(self) -> _AuthorityAncestryBinding:
        """Prove the configured parent/root and current generation still name the lease inodes."""
        parent_descriptor = getattr(self._parent_bundle_lock_state.local, "descriptor", None)
        root_descriptor = getattr(self._bundle_lock_state.local, "descriptor", None)
        if (
            not self._authority_lock_held()
            or type(parent_descriptor) is not int
            or type(root_descriptor) is not int
        ):
            raise MassiveAcquisitionError(
                "private ancestry verification requires the descriptor-anchored root lock"
            )
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        anchored_parent = os.fstat(parent_descriptor)
        anchored_root = os.fstat(root_descriptor)
        reopened_parent = os.open(self._storage_root.parent, flags)
        try:
            named_parent = os.stat(self._storage_root.parent, follow_symlinks=False)
            reopened_parent_status = os.fstat(reopened_parent)
            if (
                not stat.S_ISDIR(anchored_parent.st_mode)
                or not stat.S_ISDIR(reopened_parent_status.st_mode)
                or (anchored_parent.st_dev, anchored_parent.st_ino)
                != (named_parent.st_dev, named_parent.st_ino)
                or (anchored_parent.st_dev, anchored_parent.st_ino)
                != (reopened_parent_status.st_dev, reopened_parent_status.st_ino)
            ):
                raise MassiveResponseDriftError(
                    "private authority parent ancestry changed during the lease"
                )
        finally:
            os.close(reopened_parent)
        reopened_root = os.open(self._storage_root.name, flags, dir_fd=parent_descriptor)
        try:
            named_root = os.stat(
                self._storage_root.name,
                dir_fd=parent_descriptor,
                follow_symlinks=False,
            )
            reopened_root_status = os.fstat(reopened_root)
            if (
                not stat.S_ISDIR(anchored_root.st_mode)
                or not stat.S_ISDIR(reopened_root_status.st_mode)
                or (anchored_root.st_dev, anchored_root.st_ino)
                != (named_root.st_dev, named_root.st_ino)
                or (anchored_root.st_dev, anchored_root.st_ino)
                != (reopened_root_status.st_dev, reopened_root_status.st_ino)
            ):
                raise MassiveResponseDriftError(
                    "private authority root ancestry changed during the lease"
                )
        finally:
            os.close(reopened_root)
        descriptor = os.dup(root_descriptor)
        components: list[tuple[str, _AuthorityTargetFingerprint]] = []
        try:
            for component in ("generations", self._generation_id):
                next_descriptor = os.open(component, flags, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = next_descriptor
                status = os.fstat(descriptor)
                if not stat.S_ISDIR(status.st_mode):
                    raise MassiveResponseDriftError(
                        "private authority generation ancestry is unsafe"
                    )
                components.append((component, self._authority_target_fingerprint_from_stat(status)))
        finally:
            os.close(descriptor)
        return _AuthorityAncestryBinding(
            self._authority_target_fingerprint_from_stat(anchored_parent),
            self._authority_target_fingerprint_from_stat(anchored_root),
            tuple(components),
        )

    def _open_bound_private_directory(
        self, relative_directory: Path
    ) -> tuple[int, tuple[tuple[str, _AuthorityTargetFingerprint], ...]]:
        if relative_directory.is_absolute() or any(
            component in ("", ".", "..") for component in relative_directory.parts
        ):
            raise ValueError("private directory path is not canonical")
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        root_descriptor = getattr(self._bundle_lock_state.local, "descriptor", None)
        if not self._authority_lock_held() or type(root_descriptor) is not int:
            raise MassiveAcquisitionError(
                "private directory access requires the descriptor-anchored root lock"
            )
        descriptor = os.dup(root_descriptor)
        binding: list[tuple[str, _AuthorityTargetFingerprint]] = []
        try:
            for component in ("generations", self._generation_id, *relative_directory.parts):
                next_descriptor = os.open(component, flags, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = next_descriptor
                status = os.fstat(descriptor)
                if not stat.S_ISDIR(status.st_mode):
                    raise ValueError("private storage contains an unsafe path component")
                binding.append((component, self._authority_target_fingerprint_from_stat(status)))
            return descriptor, tuple(binding)
        except BaseException:
            os.close(descriptor)
            raise

    def _revalidate_private_directory_binding(
        self,
        relative_directory: Path,
        expected: tuple[tuple[str, _AuthorityTargetFingerprint], ...],
    ) -> None:
        descriptor, actual = self._open_bound_private_directory(relative_directory)
        try:
            if len(actual) != len(expected) or any(
                actual_name != expected_name
                or not self._same_authority_target_identity(expected_value, actual_value)
                for (expected_name, expected_value), (actual_name, actual_value) in zip(
                    expected, actual, strict=True
                )
            ):
                raise MassiveResponseDriftError(
                    "private authority directory ancestry changed during validation"
                )
        finally:
            os.close(descriptor)

    def _open_private_directory(self, relative_directory: Path) -> int:
        """Walk from the verified external-root descriptor without following symlinks."""
        descriptor, _ = self._open_bound_private_directory(relative_directory)
        return descriptor

    @staticmethod
    def _write_temp(parent_descriptor: int, content: bytes) -> str:
        temporary = f".massive-{uuid4().hex}.tmp"
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(temporary, flags, 0o600, dir_fd=parent_descriptor)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "wb", closefd=True) as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException:
            try:
                os.unlink(temporary, dir_fd=parent_descriptor)
            except FileNotFoundError:
                pass
            raise
        return temporary

    @staticmethod
    def _read_regular_at(parent_descriptor: int, name: str) -> bytes:
        descriptor = os.open(
            name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=parent_descriptor
        )
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise ValueError("private storage durability target is not a regular file")
            with os.fdopen(os.dup(descriptor), "rb", closefd=True) as handle:
                return handle.read()
        finally:
            os.close(descriptor)

    def _read_bound_regular_at(self, parent_descriptor: int, name: str) -> _PrivateFileRead:
        named_before = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        descriptor = os.open(
            name,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
            dir_fd=parent_descriptor,
        )
        try:
            opened_before = os.fstat(descriptor)
            if not stat.S_ISREG(opened_before.st_mode) or (
                opened_before.st_dev,
                opened_before.st_ino,
            ) != (named_before.st_dev, named_before.st_ino):
                raise MassiveResponseDriftError("private authority file changed while opening")
            with os.fdopen(os.dup(descriptor), "rb", closefd=True) as handle:
                content = handle.read()
            opened_after = os.fstat(descriptor)
            named_after = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
            fingerprint = self._authority_target_fingerprint_from_stat(opened_after)
            if (
                self._authority_target_fingerprint_from_stat(opened_before) != fingerprint
                or self._authority_target_fingerprint_from_stat(named_after) != fingerprint
            ):
                raise MassiveResponseDriftError(
                    "private authority file changed during descriptor read"
                )
            return _PrivateFileRead(content, fingerprint, ())
        finally:
            os.close(descriptor)

    def _pin_checkpoint_target_at(
        self,
        parent_descriptor: int,
        name: str,
        *,
        relative_path: str,
        expected_fingerprint: _AuthorityTargetFingerprint,
        expected_content_sha256: str | None,
    ) -> _PinnedCheckpointTarget:
        """Open and retain one exact predecessor inode without rereading artifact bytes."""
        named_before = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        descriptor = os.open(
            name,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
            dir_fd=parent_descriptor,
        )
        try:
            opened_before = os.fstat(descriptor)
            if (
                not stat.S_ISREG(opened_before.st_mode)
                or self._authority_target_fingerprint_from_stat(named_before)
                != expected_fingerprint
                or self._authority_target_fingerprint_from_stat(opened_before)
                != expected_fingerprint
            ):
                raise MassiveResponseDriftError(
                    "checkpoint CAS predecessor target changed while pinning"
                )
            if expected_content_sha256 is not None:
                with os.fdopen(os.dup(descriptor), "rb", closefd=True) as handle:
                    if sha256(handle.read()).hexdigest() != expected_content_sha256:
                        raise MassiveResponseDriftError(
                            "checkpoint CAS consumed control target changed"
                        )
            opened_after = os.fstat(descriptor)
            named_after = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
            if (
                self._authority_target_fingerprint_from_stat(opened_after) != expected_fingerprint
                or self._authority_target_fingerprint_from_stat(named_after) != expected_fingerprint
            ):
                raise MassiveResponseDriftError(
                    "checkpoint CAS predecessor target changed while pinning"
                )
            return _PinnedCheckpointTarget(
                relative_path,
                parent_descriptor,
                descriptor,
                expected_fingerprint,
                expected_content_sha256,
            )
        except BaseException:
            os.close(descriptor)
            raise

    def _verify_pinned_checkpoint_targets(self, targets: Iterable[_PinnedCheckpointTarget]) -> None:
        """Re-prove retained predecessor inodes and their descriptor-relative names."""
        for target in targets:
            try:
                opened = self._authority_target_fingerprint_from_stat(os.fstat(target.descriptor))
                if opened != target.fingerprint:
                    raise MassiveResponseDriftError(
                        "checkpoint CAS pinned predecessor target changed"
                    )
                named = self._authority_target_fingerprint_from_stat(
                    os.stat(
                        Path(target.relative_path).name,
                        dir_fd=target.parent_descriptor,
                        follow_symlinks=False,
                    )
                )
            except FileNotFoundError as error:
                raise MassiveResponseDriftError(
                    "checkpoint CAS pinned predecessor target disappeared"
                ) from error
            if named != target.fingerprint:
                raise MassiveResponseDriftError("checkpoint CAS pinned predecessor target changed")

    def _verify_detached_replaced_checkpoint_target(self, target: _PinnedCheckpointTarget) -> None:
        """Content-bind one intentionally unlinked bounded control through its descriptor."""
        actual = self._authority_target_fingerprint_from_stat(os.fstat(target.descriptor))
        expected = target.fingerprint
        if (
            actual.device != expected.device
            or actual.inode != expected.inode
            or actual.mode != expected.mode
            or actual.owner != expected.owner
            or actual.group != expected.group
            or actual.size != expected.size
            or actual.modified_ns != expected.modified_ns
            or expected.link_count < 1
            or actual.link_count != expected.link_count - 1
            or actual.changed_ns < expected.changed_ns
        ):
            raise MassiveResponseDriftError("checkpoint CAS detached predecessor target changed")
        expected_content_sha256 = target.expected_content_sha256
        if expected_content_sha256 is None:
            raise MassiveResponseDriftError(
                "checkpoint CAS detached predecessor lost its content binding"
            )
        actual_content_sha256 = self._descriptor_sha256(target.descriptor)
        verified = self._authority_target_fingerprint_from_stat(os.fstat(target.descriptor))
        if actual_content_sha256 != expected_content_sha256 or verified != actual:
            raise MassiveResponseDriftError("checkpoint CAS detached predecessor target changed")

    def _atomic_immutable_at(
        self, parent_descriptor: int, name: str, content: bytes
    ) -> _AuthorityTargetFingerprint:
        """Create and verify one immutable file through an already-bound directory."""
        temporary: str | None = None
        written: _AuthorityTargetFingerprint | None = None
        try:
            temporary = self._write_temp(parent_descriptor, content)
            try:
                os.link(
                    temporary,
                    name,
                    src_dir_fd=parent_descriptor,
                    dst_dir_fd=parent_descriptor,
                    follow_symlinks=False,
                )
            except FileExistsError:
                if self._read_regular_at(parent_descriptor, name) != content:
                    raise MassiveResponseDriftError(
                        "immutable private artifact differs from its existing path"
                    ) from None
            target = self._read_bound_regular_at(parent_descriptor, name)
            descriptor = os.open(
                name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=parent_descriptor,
            )
            try:
                os.fchmod(descriptor, 0o600)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            os.fsync(parent_descriptor)
            if target.content != content:
                raise MassiveResponseDriftError(
                    "immutable private artifact lost its exact durable bytes"
                )
            written = self._read_bound_regular_at(parent_descriptor, name).fingerprint
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary, dir_fd=parent_descriptor)
                except FileNotFoundError:
                    pass
            os.fsync(parent_descriptor)
        if written is None:
            raise MassiveResponseDriftError("immutable private artifact lost its durable binding")
        final = self._read_bound_regular_at(parent_descriptor, name)
        if final.content != content or not self._same_authority_target_identity(
            written, final.fingerprint
        ):
            raise MassiveResponseDriftError(
                "immutable private artifact changed at the final authority boundary"
            )
        return final.fingerprint

    def _read_optional_private_file(self, relative_path: str) -> _PrivateFileRead | None:
        relative = Path(self._canonical_private_relative_path(relative_path))
        try:
            parent, parent_binding = self._open_bound_private_directory(relative.parent)
        except FileNotFoundError:
            self._bundle_ancestry_binding()
            return None
        try:
            try:
                named_before = os.stat(relative.name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                self._revalidate_private_directory_binding(relative.parent, parent_binding)
                self._bundle_ancestry_binding()
                return None
            if not stat.S_ISREG(named_before.st_mode):
                raise MassiveResponseDriftError("private authority file is not a regular file")
            descriptor = os.open(
                relative.name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=parent,
            )
            try:
                opened_before = os.fstat(descriptor)
                if not stat.S_ISREG(opened_before.st_mode) or (
                    opened_before.st_dev,
                    opened_before.st_ino,
                ) != (named_before.st_dev, named_before.st_ino):
                    raise MassiveResponseDriftError("private authority file changed while opening")
                with os.fdopen(os.dup(descriptor), "rb", closefd=True) as handle:
                    content = handle.read()
                opened_after = os.fstat(descriptor)
                named_after = os.stat(relative.name, dir_fd=parent, follow_symlinks=False)
                fingerprint = self._authority_target_fingerprint_from_stat(opened_after)
                if (
                    self._authority_target_fingerprint_from_stat(opened_before) != fingerprint
                    or self._authority_target_fingerprint_from_stat(named_after) != fingerprint
                ):
                    raise MassiveResponseDriftError(
                        "private authority file changed during validation"
                    )
            finally:
                os.close(descriptor)
            self._revalidate_private_directory_binding(relative.parent, parent_binding)
            self._bundle_ancestry_binding()
            return _PrivateFileRead(content, fingerprint, parent_binding)
        finally:
            os.close(parent)

    def _revalidate_bound_regular_at(
        self,
        parent_descriptor: int,
        name: str,
        expected_content: bytes,
        expected_fingerprint: _AuthorityTargetFingerprint,
        *,
        label: str,
    ) -> _PrivateFileRead:
        """Re-prove one bounded descriptor-relative object at its authority boundary."""
        try:
            result = self._read_bound_regular_at(parent_descriptor, name)
            named_after = self._authority_target_fingerprint_from_stat(
                os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
            )
        except FileNotFoundError as error:
            raise MassiveResponseDriftError(f"{label} disappeared before authority use") from error
        if (
            result.content != expected_content
            or result.fingerprint != expected_fingerprint
            or named_after != expected_fingerprint
        ):
            raise MassiveResponseDriftError(f"{label} lost its exact durable binding")
        return result

    def _read_authority_bound_optional_private_file(
        self, relative_path: str
    ) -> _PrivateFileRead | None:
        """Read the exact target inode admitted by the active authority transaction."""
        relative_path = self._canonical_private_relative_path(relative_path)
        result = self._read_optional_private_file(relative_path)
        targets = getattr(self._authority_lock_state, "targets", None)
        if type(targets) is not dict:
            raise MassiveResponseDriftError(
                "private authority read lacks a transaction-scoped target binding"
            )
        expected = cast(dict[str, _AuthorityTargetFingerprint], targets).get(relative_path)
        if result is None:
            if expected is not None:
                raise MassiveResponseDriftError(
                    "private authority target disappeared before descriptor read"
                )
            return None
        if expected is None or result.fingerprint != expected:
            raise MassiveResponseDriftError(
                "private authority descriptor read differs from its verified target binding"
            )
        consumed = getattr(self._authority_lock_state, "consumed", None)
        if type(consumed) is not dict:
            raise MassiveResponseDriftError(
                "private authority read lacks a final-boundary consumption binding"
            )
        consumed_binding = (result.fingerprint, sha256(result.content).hexdigest())
        existing = cast(dict[str, tuple[_AuthorityTargetFingerprint, str]], consumed).get(
            relative_path
        )
        if existing is not None and existing != consumed_binding:
            raise MassiveResponseDriftError(
                "private authority target changed across descriptor reads"
            )
        cast(dict[str, tuple[_AuthorityTargetFingerprint, str]], consumed)[relative_path] = (
            consumed_binding
        )
        return result

    def _bound_private_directory_entries(self, relative_directory: str) -> tuple[str, ...] | None:
        relative = Path(self._canonical_private_relative_path(relative_directory))
        try:
            descriptor, binding = self._open_bound_private_directory(relative)
        except FileNotFoundError:
            self._bundle_ancestry_binding()
            return None
        try:
            before = self._authority_target_fingerprint_from_stat(os.fstat(descriptor))
            names = tuple(sorted(os.listdir(descriptor)))
            if any(not name or name in {".", ".."} or "/" in name for name in names):
                raise MassiveResponseDriftError(
                    "private authority directory contains an unsafe entry"
                )
            after = self._authority_target_fingerprint_from_stat(os.fstat(descriptor))
            if before != after or tuple(sorted(os.listdir(descriptor))) != names:
                raise MassiveResponseDriftError(
                    "private authority directory changed during enumeration"
                )
        finally:
            os.close(descriptor)
        self._revalidate_private_directory_binding(relative, binding)
        self._bundle_ancestry_binding()
        return names

    def _read_private_bytes(self, relative_path: str) -> bytes:
        if int(getattr(self._authority_lock_state, "depth", 0)):
            result = self._read_authority_bound_optional_private_file(relative_path)
        else:
            result = self._read_optional_private_file(relative_path)
        if result is None:
            raise FileNotFoundError(relative_path)
        if not int(getattr(self._authority_lock_state, "depth", 0)):
            expected = self._verified_authority_targets.get(
                self._canonical_private_relative_path(relative_path)
            )
            if expected is not None and result.fingerprint != expected:
                raise MassiveResponseDriftError(
                    "private authority descriptor read differs from its cached target binding"
                )
        return result.content

    def _revalidate_private_file_binding(
        self,
        relative: Path,
        content: bytes,
        fingerprint: _AuthorityTargetFingerprint,
        expected_parent_binding: tuple[tuple[str, _AuthorityTargetFingerprint], ...],
        *,
        label: str,
    ) -> _AuthorityTargetFingerprint:
        self._revalidate_private_directory_binding(relative.parent, expected_parent_binding)
        self._bundle_ancestry_binding()
        parent, parent_binding = self._open_bound_private_directory(relative.parent)
        try:
            if len(parent_binding) != len(expected_parent_binding) or any(
                actual_name != expected_name
                or not self._same_authority_target_identity(expected_value, actual_value)
                for (expected_name, expected_value), (actual_name, actual_value) in zip(
                    expected_parent_binding, parent_binding, strict=True
                )
            ):
                raise MassiveResponseDriftError(f"{label} parent lost its canonical binding")
            try:
                current = self._read_bound_regular_at(parent, relative.name)
            except FileNotFoundError as error:
                raise MassiveResponseDriftError(
                    f"{label} disappeared before authority use"
                ) from error
            if current.content != content or not self._same_authority_target_identity(
                fingerprint, current.fingerprint
            ):
                raise MassiveResponseDriftError(f"{label} lost its exact durable binding")
            named_final = self._authority_target_fingerprint_from_stat(
                os.stat(relative.name, dir_fd=parent, follow_symlinks=False)
            )
            if named_final != current.fingerprint:
                raise MassiveResponseDriftError(f"{label} changed at the final authority boundary")
        finally:
            os.close(parent)
        return current.fingerprint

    def _atomic_immutable(self, target: Path, content: bytes) -> _AuthorityTargetFingerprint:
        relative = target.relative_to(self._private_root)
        parent_relative = relative.parent
        parent, parent_binding = self._open_bound_private_directory(parent_relative)
        temporary: str | None = None
        written: _AuthorityTargetFingerprint | None = None
        try:
            temporary = self._write_temp(parent, content)
            try:
                os.link(
                    temporary,
                    relative.name,
                    src_dir_fd=parent,
                    dst_dir_fd=parent,
                    follow_symlinks=False,
                )
            except FileExistsError:
                if self._read_regular_at(parent, relative.name) != content:
                    raise MassiveResponseDriftError(
                        "immutable private artifact differs from its existing path"
                    ) from None
            target_descriptor = os.open(
                relative.name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=parent,
            )
            try:
                if not stat.S_ISREG(os.fstat(target_descriptor).st_mode):
                    raise ValueError("private storage durability target is not a regular file")
                os.fchmod(target_descriptor, 0o600)
                os.fsync(target_descriptor)
            finally:
                os.close(target_descriptor)
            os.fsync(parent)
            persisted = self._read_bound_regular_at(parent, relative.name)
            if persisted.content != content:
                raise MassiveResponseDriftError(
                    "private immutable target lost its exact durable bytes"
                )
            written = persisted.fingerprint
            self._revalidate_private_directory_binding(parent_relative, parent_binding)
            self._bundle_ancestry_binding()
        finally:
            try:
                if temporary is not None:
                    try:
                        os.unlink(temporary, dir_fd=parent)
                    except FileNotFoundError:
                        pass
                os.fsync(parent)
            finally:
                os.close(parent)
        if written is None:
            raise MassiveResponseDriftError("private immutable target lost its durable binding")
        return self._revalidate_private_file_binding(
            relative,
            content,
            written,
            parent_binding,
            label="private immutable target",
        )

    def _atomic_replace(self, target: Path, content: bytes) -> _AuthorityTargetFingerprint:
        relative = target.relative_to(self._private_root)
        parent_relative = relative.parent
        parent, parent_binding = self._open_bound_private_directory(parent_relative)
        temporary: str | None = None
        written: _AuthorityTargetFingerprint | None = None
        try:
            temporary = self._write_temp(parent, content)
            os.replace(temporary, relative.name, src_dir_fd=parent, dst_dir_fd=parent)
            target_descriptor = os.open(
                relative.name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=parent,
            )
            try:
                if not stat.S_ISREG(os.fstat(target_descriptor).st_mode):
                    raise ValueError("private storage durability target is not a regular file")
                os.fchmod(target_descriptor, 0o600)
                os.fsync(target_descriptor)
            finally:
                os.close(target_descriptor)
            os.fsync(parent)
            persisted = self._read_bound_regular_at(parent, relative.name)
            if persisted.content != content:
                raise MassiveResponseDriftError(
                    "private replace target lost its exact durable bytes"
                )
            written = persisted.fingerprint
            self._revalidate_private_directory_binding(parent_relative, parent_binding)
            self._bundle_ancestry_binding()
        finally:
            try:
                if temporary is not None:
                    try:
                        os.unlink(temporary, dir_fd=parent)
                    except FileNotFoundError:
                        pass
                os.fsync(parent)
            finally:
                os.close(parent)
        if written is None:
            raise MassiveResponseDriftError("private replace target lost its durable binding")
        return self._revalidate_private_file_binding(
            relative,
            content,
            written,
            parent_binding,
            label="private replace target",
        )
