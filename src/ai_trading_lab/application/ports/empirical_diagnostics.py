"""Closed provider-neutral diagnostics for post-probe empirical acquisition failures."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class EmpiricalFailureClass(StrEnum):
    """Non-authoritative internal classification tokens."""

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


class EmpiricalFailurePhase(StrEnum):
    """Non-authoritative internal post-probe phase tokens."""

    ACQUISITION_CONTROL = "acquisition-control"
    SELECTION = "selection"
    SELECTED_ACQUISITION = "selected-acquisition"
    UNKNOWN = "UNKNOWN"


class EmpiricalFailureOperation(StrEnum):
    """Non-authoritative internal operation tokens."""

    CONTROL = "control"
    SESSION0_MEMBERSHIP = "session0-membership"
    SESSION0_BENCHMARK = "session0-benchmark"
    GROUPED_LIQUIDITY = "grouped-liquidity"
    SELECTION_FINALIZATION = "selection-finalization"
    SELECTED_CALENDAR = "selected-calendar"
    SELECTED_TICKER_EVENTS = "selected-ticker-events"
    SELECTED_SPLITS = "selected-splits"
    SELECTED_DIVIDENDS = "selected-dividends"
    SELECTED_MINUTES = "selected-minutes"
    SELECTED_FINALIZATION = "selected-finalization"
    UNKNOWN = "UNKNOWN"


def empirical_failure_class_literal(value: object) -> str:
    """Project a trusted token identity without observing any token attribute or behavior."""
    if value is EmpiricalFailureClass.CREDENTIAL_RESPONSE_REJECTION:
        return "credential-response-rejection"
    if value is EmpiricalFailureClass.DEADLINE_CAP_OR_POLICY:
        return "deadline-cap-or-policy"
    if value is EmpiricalFailureClass.LOCAL_ACCOUNTING_PERSISTENCE:
        return "local-accounting-persistence"
    if value is EmpiricalFailureClass.LOCAL_ARTIFACT_PERSISTENCE_OR_INTEGRITY:
        return "local-artifact-persistence-or-integrity"
    if value is EmpiricalFailureClass.PROVIDER_HTTP_STATUS_REJECTION:
        return "provider-http-status-rejection"
    if value is EmpiricalFailureClass.RESPONSE_CONTRACT_VALIDATION:
        return "response-contract-validation"
    if value is EmpiricalFailureClass.RETRYABLE_PROVIDER_HTTP_STATUS_EXHAUSTED:
        return "retryable-provider-http-status-exhausted"
    if value is EmpiricalFailureClass.TRANSPORT_FAILURE:
        return "transport-failure"
    if value is EmpiricalFailureClass.UNEXPECTED_INTERNAL_FAILURE:
        return "unexpected-internal-failure"
    return "UNKNOWN"


def empirical_failure_phase_literal(value: object) -> str:
    """Project a trusted phase token identity to one hardcoded primitive."""
    if value is EmpiricalFailurePhase.ACQUISITION_CONTROL:
        return "acquisition-control"
    if value is EmpiricalFailurePhase.SELECTION:
        return "selection"
    if value is EmpiricalFailurePhase.SELECTED_ACQUISITION:
        return "selected-acquisition"
    return "UNKNOWN"


def empirical_failure_operation_literal(value: object) -> str:
    """Project a trusted operation token identity to one hardcoded primitive."""
    if value is EmpiricalFailureOperation.CONTROL:
        return "control"
    if value is EmpiricalFailureOperation.SESSION0_MEMBERSHIP:
        return "session0-membership"
    if value is EmpiricalFailureOperation.SESSION0_BENCHMARK:
        return "session0-benchmark"
    if value is EmpiricalFailureOperation.GROUPED_LIQUIDITY:
        return "grouped-liquidity"
    if value is EmpiricalFailureOperation.SELECTION_FINALIZATION:
        return "selection-finalization"
    if value is EmpiricalFailureOperation.SELECTED_CALENDAR:
        return "selected-calendar"
    if value is EmpiricalFailureOperation.SELECTED_TICKER_EVENTS:
        return "selected-ticker-events"
    if value is EmpiricalFailureOperation.SELECTED_SPLITS:
        return "selected-splits"
    if value is EmpiricalFailureOperation.SELECTED_DIVIDENDS:
        return "selected-dividends"
    if value is EmpiricalFailureOperation.SELECTED_MINUTES:
        return "selected-minutes"
    if value is EmpiricalFailureOperation.SELECTED_FINALIZATION:
        return "selected-finalization"
    return "UNKNOWN"


_FAILURE_CLASS_LITERALS = frozenset(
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
        "UNKNOWN",
    }
)
_LEGAL_PHASE_OPERATIONS = frozenset(
    {
        ("acquisition-control", "control"),
        ("selection", "session0-membership"),
        ("selection", "session0-benchmark"),
        ("selection", "grouped-liquidity"),
        ("selection", "selection-finalization"),
        ("selected-acquisition", "selected-calendar"),
        ("selected-acquisition", "selected-ticker-events"),
        ("selected-acquisition", "selected-splits"),
        ("selected-acquisition", "selected-dividends"),
        ("selected-acquisition", "selected-minutes"),
        ("selected-acquisition", "selected-finalization"),
        ("UNKNOWN", "UNKNOWN"),
    }
)
_HTTP_STATUS_CLASS_LITERALS = frozenset(
    {
        "credential-response-rejection",
        "provider-http-status-rejection",
        "retryable-provider-http-status-exhausted",
    }
)


@dataclass(frozen=True, slots=True, eq=False)
class EmpiricalFailureDiagnostic:
    """Canonical four-field evidence containing exact built-in primitives only."""

    failure_class: str
    phase: str
    operation: str
    http_status: int | None = None

    def __post_init__(self) -> None:
        try:
            failure_class = object.__getattribute__(self, "failure_class")
            phase = object.__getattribute__(self, "phase")
            operation = object.__getattribute__(self, "operation")
            http_status = object.__getattribute__(self, "http_status")
            if (
                type(failure_class) is EmpiricalFailureClass
                and type(phase) is EmpiricalFailurePhase
                and type(operation) is EmpiricalFailureOperation
            ):
                failure_class = empirical_failure_class_literal(failure_class)
                phase = empirical_failure_phase_literal(phase)
                operation = empirical_failure_operation_literal(operation)
                object.__setattr__(self, "failure_class", failure_class)
                object.__setattr__(self, "phase", phase)
                object.__setattr__(self, "operation", operation)
            valid = (
                type(failure_class) is str
                and type(phase) is str
                and type(operation) is str
                and failure_class in _FAILURE_CLASS_LITERALS
                and (phase, operation) in _LEGAL_PHASE_OPERATIONS
                and (
                    http_status is None
                    or (
                        type(http_status) is int
                        and 100 <= http_status <= 599
                        and failure_class in _HTTP_STATUS_CLASS_LITERALS
                    )
                )
                and (
                    (failure_class, phase, operation, http_status)
                    == ("UNKNOWN", "UNKNOWN", "UNKNOWN", None)
                    or (
                        failure_class != "UNKNOWN" and phase != "UNKNOWN" and operation != "UNKNOWN"
                    )
                )
            )
        except BaseException:
            valid = False
        if valid:
            return
        object.__setattr__(self, "failure_class", "UNKNOWN")
        object.__setattr__(self, "phase", "UNKNOWN")
        object.__setattr__(self, "operation", "UNKNOWN")
        object.__setattr__(self, "http_status", None)

    @classmethod
    def from_tokens(
        cls,
        failure_class: object,
        phase: object,
        operation: object,
        http_status: object = None,
    ) -> EmpiricalFailureDiagnostic:
        """Convert trusted internal token identities through hardcoded literal projection."""
        return cls.from_values(
            empirical_failure_class_literal(failure_class),
            empirical_failure_phase_literal(phase),
            empirical_failure_operation_literal(operation),
            http_status,
        )

    @classmethod
    def from_values(
        cls,
        failure_class: object,
        phase: object,
        operation: object,
        http_status: object,
    ) -> EmpiricalFailureDiagnostic:
        """Canonicalize one untrusted primitive crossing or collapse it to all UNKNOWN."""
        if (
            type(failure_class) is not str
            or type(phase) is not str
            or type(operation) is not str
            or (http_status is not None and type(http_status) is not int)
        ):
            return cls.unknown()
        return cls(failure_class, phase, operation, http_status)

    @classmethod
    def unknown(cls) -> EmpiricalFailureDiagnostic:
        return cls("UNKNOWN", "UNKNOWN", "UNKNOWN", None)

    @staticmethod
    def recanonicalize(value: object) -> EmpiricalFailureDiagnostic:
        """Reconstruct a fresh primitive value without invoking untrusted behavior."""
        if type(value) is not EmpiricalFailureDiagnostic:
            return EmpiricalFailureDiagnostic.unknown()
        try:
            failure_class = object.__getattribute__(value, "failure_class")
            phase = object.__getattribute__(value, "phase")
            operation = object.__getattribute__(value, "operation")
            http_status = object.__getattribute__(value, "http_status")
        except BaseException:
            return EmpiricalFailureDiagnostic.unknown()
        return EmpiricalFailureDiagnostic.from_values(
            failure_class,
            phase,
            operation,
            http_status,
        )

    def as_dict(self) -> dict[str, object]:
        canonical = canonical_empirical_diagnostic(self)
        return {
            "failure_class": canonical.failure_class,
            "phase": canonical.phase,
            "operation": canonical.operation,
            "http_status": canonical.http_status,
        }

    def __eq__(self, other: object) -> bool:
        if type(other) is not EmpiricalFailureDiagnostic:
            return False
        return self.as_dict() == canonical_empirical_diagnostic(other).as_dict()

    def __hash__(self) -> int:
        canonical = canonical_empirical_diagnostic(self)
        return hash(
            (
                canonical.failure_class,
                canonical.phase,
                canonical.operation,
                canonical.http_status,
            )
        )

    def __repr__(self) -> str:
        canonical = canonical_empirical_diagnostic(self)
        return (
            "EmpiricalFailureDiagnostic("
            f"failure_class={canonical.failure_class!r}, phase={canonical.phase!r}, "
            f"operation={canonical.operation!r}, http_status={canonical.http_status!r})"
        )


def canonical_empirical_diagnostic(value: object) -> EmpiricalFailureDiagnostic:
    """Fail closed if canonical reconstruction itself faults at a boundary."""
    try:
        return EmpiricalFailureDiagnostic.recanonicalize(value)
    except BaseException:
        return EmpiricalFailureDiagnostic.unknown()


def unknown_empirical_observation() -> object:
    return EmpiricalFailureDiagnostic.unknown()


def empirical_observation_is_unknown(value: object) -> bool:
    return canonical_empirical_diagnostic(value) == EmpiricalFailureDiagnostic.unknown()


def empirical_observation_dict(value: object) -> dict[str, object]:
    return canonical_empirical_diagnostic(value).as_dict()


__all__ = (
    "EmpiricalFailureClass",
    "EmpiricalFailureDiagnostic",
    "EmpiricalFailureOperation",
    "EmpiricalFailurePhase",
    "canonical_empirical_diagnostic",
    "empirical_failure_class_literal",
    "empirical_failure_operation_literal",
    "empirical_failure_phase_literal",
    "empirical_observation_dict",
    "empirical_observation_is_unknown",
    "unknown_empirical_observation",
)
