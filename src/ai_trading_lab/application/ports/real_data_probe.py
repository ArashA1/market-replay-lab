"""Provider-neutral application boundary for the Milestone 7 availability gate."""

from __future__ import annotations

import json
import math
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from hashlib import sha256
from typing import Protocol

from ai_trading_lab.domain.real_data_validation import (
    CALENDAR_VERSION,
    AcquisitionBudget,
    XnysSession,
    completed_xnys_sessions,
)
from ai_trading_lab.domain.temporal import UtcTimestamp


class ProbeCheckCategory(StrEnum):
    """Closed provider-neutral semantics required before private bulk acquisition."""

    COMPLETED_SESSIONS_CALENDAR_COMPATIBILITY = "completed_sessions_calendar_compatibility"
    SESSION0_XNYS_COMMON_STOCK_MEMBERSHIP = "session0_xnys_common_stock_membership"
    SESSION0_SPY_BENCHMARK_IDENTITY = "session0_spy_benchmark_identity"
    INACTIVE_DELISTED_ACCESS = "inactive_delisted_access"
    STABLE_SECURITY_IDENTITY_CONTINUITY = "stable_security_identity_continuity"
    UNADJUSTED_MINUTE_SAMPLE_AND_PAGINATION = "unadjusted_minute_sample_and_pagination"
    SPLITS = "splits"
    DIVIDENDS = "dividends"
    TICKER_EVENTS = "ticker_events"
    REQUEST_BYTE_TIME_DISK_ESTIMATES = "request_byte_time_disk_estimates"


PROVIDER_PROBE_CATEGORIES = (
    ProbeCheckCategory.COMPLETED_SESSIONS_CALENDAR_COMPATIBILITY,
    ProbeCheckCategory.SESSION0_XNYS_COMMON_STOCK_MEMBERSHIP,
    ProbeCheckCategory.SESSION0_SPY_BENCHMARK_IDENTITY,
    ProbeCheckCategory.INACTIVE_DELISTED_ACCESS,
    ProbeCheckCategory.STABLE_SECURITY_IDENTITY_CONTINUITY,
    ProbeCheckCategory.UNADJUSTED_MINUTE_SAMPLE_AND_PAGINATION,
    ProbeCheckCategory.SPLITS,
    ProbeCheckCategory.DIVIDENDS,
    ProbeCheckCategory.TICKER_EVENTS,
)
REQUIRED_PROBE_CATEGORIES = (
    *PROVIDER_PROBE_CATEGORIES,
    ProbeCheckCategory.REQUEST_BYTE_TIME_DISK_ESTIMATES,
)


class ProbeFailureClass(StrEnum):
    """Closed provider-neutral diagnostics with no recovery or acquisition authority."""

    CREDENTIAL_RESPONSE_REJECTION = "credential-response-rejection"
    DEADLINE_CAP_OR_POLICY = "deadline-cap-or-policy"
    LOCAL_ACCOUNTING_PERSISTENCE = "local-accounting-persistence"
    LOCAL_ARTIFACT_PERSISTENCE_OR_INTEGRITY = "local-artifact-persistence-or-integrity"
    PROVIDER_HTTP_STATUS_REJECTION = "provider-http-status-rejection"
    RESPONSE_CONTRACT_VALIDATION = "response-contract-validation"
    RETRYABLE_PROVIDER_HTTP_STATUS_EXHAUSTED = "retryable-provider-http-status-exhausted"
    TRANSPORT_FAILURE = "transport-failure"
    UNEXPECTED_INTERNAL_FAILURE = "unexpected-internal-failure"
    UNKNOWN = "UNKNOWN"


class ProbeFailurePhase(StrEnum):
    """Closed checkpoint-transaction phases with no retry or recovery authority."""

    CANDIDATE_VALIDATION = "candidate-validation"
    PRECOMMIT_CAS = "precommit-cas"
    GUARDED_BEGIN = "guarded-begin"
    CHECKPOINT_PUBLICATION = "checkpoint-publication"
    RECEIPT_PUBLICATION = "receipt-publication"
    CLEAN_CONTROL_PUBLICATION = "clean-control-publication"
    POSTCOMMIT_VERIFICATION = "postcommit-verification"


def probe_failure_class_literal(value: object) -> str:
    """Preserve legacy bytes through identity-only hardcoded projection."""
    if value is ProbeFailureClass.CREDENTIAL_RESPONSE_REJECTION:
        return "credential-response-rejection"
    if value is ProbeFailureClass.DEADLINE_CAP_OR_POLICY:
        return "deadline-cap-or-policy"
    if value is ProbeFailureClass.LOCAL_ACCOUNTING_PERSISTENCE:
        return "local-accounting-persistence"
    if value is ProbeFailureClass.LOCAL_ARTIFACT_PERSISTENCE_OR_INTEGRITY:
        return "local-artifact-persistence-or-integrity"
    if value is ProbeFailureClass.PROVIDER_HTTP_STATUS_REJECTION:
        return "provider-http-status-rejection"
    if value is ProbeFailureClass.RESPONSE_CONTRACT_VALIDATION:
        return "response-contract-validation"
    if value is ProbeFailureClass.RETRYABLE_PROVIDER_HTTP_STATUS_EXHAUSTED:
        return "retryable-provider-http-status-exhausted"
    if value is ProbeFailureClass.TRANSPORT_FAILURE:
        return "transport-failure"
    if value is ProbeFailureClass.UNEXPECTED_INTERNAL_FAILURE:
        return "unexpected-internal-failure"
    return "UNKNOWN"


def probe_failure_phase_literal(value: object) -> str | None:
    """Preserve legacy checkpoint-phase bytes without reading token attributes."""
    if value is ProbeFailurePhase.CANDIDATE_VALIDATION:
        return "candidate-validation"
    if value is ProbeFailurePhase.PRECOMMIT_CAS:
        return "precommit-cas"
    if value is ProbeFailurePhase.GUARDED_BEGIN:
        return "guarded-begin"
    if value is ProbeFailurePhase.CHECKPOINT_PUBLICATION:
        return "checkpoint-publication"
    if value is ProbeFailurePhase.RECEIPT_PUBLICATION:
        return "receipt-publication"
    if value is ProbeFailurePhase.CLEAN_CONTROL_PUBLICATION:
        return "clean-control-publication"
    if value is ProbeFailurePhase.POSTCOMMIT_VERIFICATION:
        return "postcommit-verification"
    return None


def _probe_failure_class_from_literal(value: str) -> ProbeFailureClass | None:
    if value == "credential-response-rejection":
        return ProbeFailureClass.CREDENTIAL_RESPONSE_REJECTION
    if value == "deadline-cap-or-policy":
        return ProbeFailureClass.DEADLINE_CAP_OR_POLICY
    if value == "local-accounting-persistence":
        return ProbeFailureClass.LOCAL_ACCOUNTING_PERSISTENCE
    if value == "local-artifact-persistence-or-integrity":
        return ProbeFailureClass.LOCAL_ARTIFACT_PERSISTENCE_OR_INTEGRITY
    if value == "provider-http-status-rejection":
        return ProbeFailureClass.PROVIDER_HTTP_STATUS_REJECTION
    if value == "response-contract-validation":
        return ProbeFailureClass.RESPONSE_CONTRACT_VALIDATION
    if value == "retryable-provider-http-status-exhausted":
        return ProbeFailureClass.RETRYABLE_PROVIDER_HTTP_STATUS_EXHAUSTED
    if value == "transport-failure":
        return ProbeFailureClass.TRANSPORT_FAILURE
    if value == "unexpected-internal-failure":
        return ProbeFailureClass.UNEXPECTED_INTERNAL_FAILURE
    if value == "UNKNOWN":
        return ProbeFailureClass.UNKNOWN
    return None


def _probe_failure_phase_from_literal(value: str) -> ProbeFailurePhase | None:
    if value == "candidate-validation":
        return ProbeFailurePhase.CANDIDATE_VALIDATION
    if value == "precommit-cas":
        return ProbeFailurePhase.PRECOMMIT_CAS
    if value == "guarded-begin":
        return ProbeFailurePhase.GUARDED_BEGIN
    if value == "checkpoint-publication":
        return ProbeFailurePhase.CHECKPOINT_PUBLICATION
    if value == "receipt-publication":
        return ProbeFailurePhase.RECEIPT_PUBLICATION
    if value == "clean-control-publication":
        return ProbeFailurePhase.CLEAN_CONTROL_PUBLICATION
    if value == "postcommit-verification":
        return ProbeFailurePhase.POSTCOMMIT_VERIFICATION
    return None


@dataclass(frozen=True, slots=True)
class ProbeFailureDiagnostic:
    """Bounded failure evidence; arbitrary provider and exception detail cannot enter it."""

    failure_class: ProbeFailureClass
    http_status: int | None = None
    phase: ProbeFailurePhase | None = None

    def __post_init__(self) -> None:
        if type(self.failure_class) is not ProbeFailureClass:
            object.__setattr__(self, "failure_class", ProbeFailureClass.UNEXPECTED_INTERNAL_FAILURE)
            object.__setattr__(self, "http_status", None)
            object.__setattr__(self, "phase", None)
            return
        if self.http_status is not None and (
            type(self.http_status) is not int or not 100 <= self.http_status <= 599
        ):
            object.__setattr__(self, "http_status", None)
        if self.phase is not None and type(self.phase) is not ProbeFailurePhase:
            object.__setattr__(self, "phase", None)

    @classmethod
    def from_values(
        cls, failure_class: object, http_status: object, phase: object = None
    ) -> ProbeFailureDiagnostic:
        if type(failure_class) is not str:
            return cls(ProbeFailureClass.UNEXPECTED_INTERNAL_FAILURE)
        normalized_class = _probe_failure_class_from_literal(failure_class)
        if normalized_class is None:
            return cls(ProbeFailureClass.UNEXPECTED_INTERNAL_FAILURE)
        normalized_phase = _probe_failure_phase_from_literal(phase) if type(phase) is str else None
        return cls(
            normalized_class,
            http_status if type(http_status) is int else None,
            normalized_phase,
        )

    @classmethod
    def unknown(cls) -> ProbeFailureDiagnostic:
        return cls(ProbeFailureClass.UNKNOWN)

    def as_dict(self) -> dict[str, object]:
        return {
            "failure_class": probe_failure_class_literal(self.failure_class),
            "http_status": self.http_status,
            "phase": probe_failure_phase_literal(self.phase),
        }


@dataclass(frozen=True, slots=True)
class ProviderProbeCheck:
    """One safe semantic assertion produced by an outward provider adapter."""

    category: ProbeCheckCategory
    passed: bool
    evidence: str

    def __post_init__(self) -> None:
        if type(self.category) is not ProbeCheckCategory:
            raise TypeError("provider check category must be a ProbeCheckCategory")
        if type(self.passed) is not bool:
            raise TypeError("provider check passed must be exact built-in bool")
        if not isinstance(self.evidence, str) or not self.evidence.strip():
            raise ValueError("provider check evidence must be non-empty")

    def as_dict(self) -> dict[str, object]:
        return {
            "evidence": self.evidence,
            "name": self.category.value,
            "passed": self.passed,
        }


@dataclass(frozen=True, slots=True)
class ProviderProbeProgress:
    """Atomic global accounting and verified partial-artifact evidence."""

    artifact_count: int
    artifact_manifest_sha256: str
    request_count: int
    response_bytes: int
    elapsed_seconds: float
    failure_diagnostic: ProbeFailureDiagnostic = field(
        default_factory=ProbeFailureDiagnostic.unknown
    )

    def __post_init__(self) -> None:
        for value, name in (
            (self.artifact_count, "artifact_count"),
            (self.request_count, "request_count"),
            (self.response_bytes, "response_bytes"),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a nonnegative integer")
        if (
            not isinstance(self.artifact_manifest_sha256, str)
            or len(self.artifact_manifest_sha256) != 64
            or any(
                character not in "0123456789abcdef" for character in self.artifact_manifest_sha256
            )
        ):
            raise ValueError("artifact_manifest_sha256 must be lowercase SHA-256 hexadecimal")
        if (
            isinstance(self.elapsed_seconds, bool)
            or not isinstance(self.elapsed_seconds, (int, float))
            or not math.isfinite(float(self.elapsed_seconds))
            or self.elapsed_seconds < 0
        ):
            raise ValueError("elapsed_seconds must be a finite nonnegative number")
        if type(self.failure_diagnostic) is not ProbeFailureDiagnostic:
            raise TypeError("failure_diagnostic must be an exact ProbeFailureDiagnostic")


@dataclass(frozen=True, slots=True)
class ProviderProbeEvidence:
    """Provider-neutral evidence and conservative bulk-size estimate."""

    checks: tuple[ProviderProbeCheck, ...]
    artifact_count: int
    artifact_manifest_sha256: str
    estimated_bulk_requests: int
    estimated_bulk_raw_bytes: int
    request_count: int
    response_bytes: int
    elapsed_seconds: float

    def __post_init__(self) -> None:
        if type(self.checks) is not tuple or not all(
            type(value) is ProviderProbeCheck for value in self.checks
        ):
            raise TypeError("provider evidence checks must be an exact tuple of typed checks")
        categories = tuple(value.category for value in self.checks)
        if len(set(categories)) != len(categories):
            raise ValueError("provider evidence contains a duplicate semantic category")
        if set(categories) != set(PROVIDER_PROBE_CATEGORIES):
            raise ValueError("provider evidence must contain every provider category exactly once")
        if any(not value.passed for value in self.checks):
            raise ValueError("provider evidence cannot contain a failed semantic category")
        if isinstance(self.artifact_count, bool) or not isinstance(self.artifact_count, int):
            raise TypeError("artifact_count must be an integer")
        if self.artifact_count <= 0:
            raise ValueError("artifact_count must be positive")
        if (
            not isinstance(self.artifact_manifest_sha256, str)
            or len(self.artifact_manifest_sha256) != 64
            or any(
                character not in "0123456789abcdef" for character in self.artifact_manifest_sha256
            )
        ):
            raise ValueError("artifact_manifest_sha256 must be lowercase SHA-256 hexadecimal")
        for value, name in (
            (self.estimated_bulk_requests, "estimated_bulk_requests"),
            (self.estimated_bulk_raw_bytes, "estimated_bulk_raw_bytes"),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        for value, name in (
            (self.request_count, "request_count"),
            (self.response_bytes, "response_bytes"),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a nonnegative integer")
        if (
            isinstance(self.elapsed_seconds, bool)
            or not isinstance(self.elapsed_seconds, (int, float))
            or not math.isfinite(float(self.elapsed_seconds))
            or self.elapsed_seconds < 0
        ):
            raise ValueError("elapsed_seconds must be a finite nonnegative number")


@dataclass(frozen=True, slots=True)
class FrozenProbeHorizon:
    """Typed, canonical authority for one immutable probe horizon."""

    generation_id: str
    calendar_version: str
    started_at: UtcTimestamp
    sessions: tuple[XnysSession, ...]
    state_sha256: str = field(init=False)

    def __post_init__(self) -> None:
        if (
            not isinstance(self.generation_id, str)
            or len(self.generation_id) != 32
            or any(character not in "0123456789abcdef" for character in self.generation_id)
        ):
            raise ValueError("generation_id must be lowercase UUID hexadecimal")
        if not isinstance(self.calendar_version, str) or not self.calendar_version.strip():
            raise ValueError("calendar_version must be non-empty")
        if type(self.started_at) is not UtcTimestamp:
            raise TypeError("started_at must be an exact UtcTimestamp")
        if type(self.sessions) is not tuple or not all(
            type(value) is XnysSession for value in self.sessions
        ):
            raise TypeError("sessions must be an exact tuple of XnysSession values")
        if len(self.sessions) != 500 or tuple(value.index for value in self.sessions) != tuple(
            range(500)
        ):
            raise ValueError("probe horizon must contain exactly 500 ordered sessions")
        object.__setattr__(self, "state_sha256", sha256(self.canonical_bytes()).hexdigest())

    def as_dict(self) -> dict[str, object]:
        return {
            "calendar_version": self.calendar_version,
            "generation_id": self.generation_id,
            "schema_version": 3,
            "sessions": [
                {
                    "closes_at": value.closes_at.value.isoformat().replace("+00:00", "Z"),
                    "early_close": value.early_close,
                    "index": value.index,
                    "opens_at": value.opens_at.value.isoformat().replace("+00:00", "Z"),
                    "session_date": value.session_date.isoformat(),
                }
                for value in self.sessions
            ],
            "started_at": self.started_at.value.isoformat().replace("+00:00", "Z"),
        }

    def canonical_bytes(self) -> bytes:
        return json.dumps(
            self.as_dict(), ensure_ascii=True, separators=(",", ":"), sort_keys=True
        ).encode("ascii")

    def validate_exact_semantics(self) -> None:
        """Require the independently reproducible calendar authority for this start time."""
        if self.calendar_version != CALENDAR_VERSION:
            raise ValueError("frozen probe horizon calendar version is not authoritative")
        if self.sessions != completed_xnys_sessions(self.started_at.value):
            raise ValueError("frozen probe horizon sessions do not match their start time")

    @classmethod
    def from_dict(cls, value: object) -> FrozenProbeHorizon:
        expected = {
            "calendar_version",
            "generation_id",
            "schema_version",
            "sessions",
            "started_at",
        }
        if type(value) is not dict or set(value) != expected:
            raise ValueError("frozen probe horizon fields are invalid")
        if value.get("schema_version") != 3:
            raise ValueError("frozen probe horizon schema is invalid")
        calendar_version = value.get("calendar_version")
        generation_id = value.get("generation_id")
        started_at = value.get("started_at")
        raw_sessions = value.get("sessions")
        if (
            type(generation_id) is not str
            or type(calendar_version) is not str
            or type(started_at) is not str
            or type(raw_sessions) is not list
        ):
            raise ValueError("frozen probe horizon content is invalid")
        sessions: list[XnysSession] = []
        for raw_session in raw_sessions:
            fields = {"closes_at", "early_close", "index", "opens_at", "session_date"}
            if type(raw_session) is not dict or set(raw_session) != fields:
                raise ValueError("frozen probe session fields are invalid")
            if (
                type(raw_session.get("index")) is not int
                or type(raw_session.get("early_close")) is not bool
                or type(raw_session.get("session_date")) is not str
                or type(raw_session.get("opens_at")) is not str
                or type(raw_session.get("closes_at")) is not str
            ):
                raise ValueError("frozen probe session content is invalid")
            sessions.append(
                XnysSession(
                    raw_session["index"],
                    datetime.fromisoformat(raw_session["session_date"]).date(),
                    UtcTimestamp(
                        datetime.fromisoformat(raw_session["opens_at"].replace("Z", "+00:00"))
                    ),
                    UtcTimestamp(
                        datetime.fromisoformat(raw_session["closes_at"].replace("Z", "+00:00"))
                    ),
                    raw_session["early_close"],
                )
            )
        result = cls(
            generation_id,
            calendar_version,
            UtcTimestamp(datetime.fromisoformat(started_at.replace("Z", "+00:00"))),
            tuple(sessions),
        )
        if value != result.as_dict():
            raise ValueError("frozen probe horizon is not canonical")
        return result


@dataclass(frozen=True, slots=True)
class PrivateProbeReport:
    """Digest-bound canonical private report publication request."""

    canonical_json: bytes
    report_sha256: str = field(init=False)

    def __post_init__(self) -> None:
        if type(self.canonical_json) is not bytes:
            raise TypeError("canonical_json must be exact bytes")
        try:
            value = json.loads(self.canonical_json)
            canonical = json.dumps(
                value, ensure_ascii=True, separators=(",", ":"), sort_keys=True
            ).encode("ascii")
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("probe report must be canonical ASCII JSON") from error
        if canonical != self.canonical_json or type(value) is not dict:
            raise ValueError("probe report must be a canonical JSON object")
        if value.get("schema_version") != 4:
            raise ValueError("probe report schema is invalid")
        object.__setattr__(self, "report_sha256", sha256(canonical).hexdigest())

    @classmethod
    def from_value(cls, value: object) -> PrivateProbeReport:
        return cls(
            json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
                "ascii"
            )
        )


class PrivateAvailabilityProbePort(Protocol):
    """Replaceable outward boundary; provider wire details never cross into the application."""

    @property
    def generation_id(self) -> str: ...

    @property
    def network_requests(self) -> int: ...

    @property
    def network_bytes(self) -> int: ...

    @property
    def elapsed_seconds(self) -> float: ...

    @property
    def minimum_request_interval_seconds(self) -> float: ...

    def exclusive_bundle(self) -> AbstractContextManager[None]: ...

    def persist_probe_horizon(self, horizon: FrozenProbeHorizon) -> None: ...

    def persist_probe_report(self, report: PrivateProbeReport) -> None: ...

    def abort_generation(self) -> None: ...

    def probe_availability(
        self, sessions: tuple[XnysSession, ...], budget: AcquisitionBudget
    ) -> ProviderProbeEvidence: ...

    def probe_progress(self, sessions: tuple[XnysSession, ...]) -> ProviderProbeProgress: ...

    def probe_failure_diagnostic(self) -> ProbeFailureDiagnostic: ...
