"""Stateless Massive classification for an already-CLOSED empirical failure."""

from __future__ import annotations

from ai_trading_lab.adapters.massive import (
    MassiveAcquisitionError,
    MassiveAuthorizationError,
    MassiveRateLimitError,
    MassiveResponseDriftError,
    _MassiveCredentialResponseError,
    _MassiveLocalArtifactIntegrityError,
    _MassiveMetricsPersistenceError,
    _MassiveProviderStatusError,
    _MassiveResponseContractError,
    _MassiveRetryableProviderStatusError,
    _MassiveTransportError,
)
from ai_trading_lab.adapters.massive_membership import MassiveMembershipContractError
from ai_trading_lab.application.empirical_failure_closure import (
    _CONTROL_OPERATION,
    _GROUPED_LIQUIDITY_OPERATION,
    _SELECTED_CALENDAR_OPERATION,
    _SELECTED_DIVIDENDS_OPERATION,
    _SELECTED_FINALIZATION_OPERATION,
    _SELECTED_MINUTES_OPERATION,
    _SELECTED_SPLITS_OPERATION,
    _SELECTED_TICKER_EVENTS_OPERATION,
    _SELECTION_FINALIZATION_OPERATION,
    _SESSION0_BENCHMARK_OPERATION,
    _SESSION0_MEMBERSHIP_OPERATION,
)
from ai_trading_lab.application.ports.empirical_diagnostics import EmpiricalFailureDiagnostic


def _operation_primitives(operation: object) -> tuple[str, str] | None:
    if operation is _CONTROL_OPERATION:
        return "acquisition-control", "control"
    if operation is _SESSION0_MEMBERSHIP_OPERATION:
        return "selection", "session0-membership"
    if operation is _SESSION0_BENCHMARK_OPERATION:
        return "selection", "session0-benchmark"
    if operation is _GROUPED_LIQUIDITY_OPERATION:
        return "selection", "grouped-liquidity"
    if operation is _SELECTION_FINALIZATION_OPERATION:
        return "selection", "selection-finalization"
    if operation is _SELECTED_CALENDAR_OPERATION:
        return "selected-acquisition", "selected-calendar"
    if operation is _SELECTED_TICKER_EVENTS_OPERATION:
        return "selected-acquisition", "selected-ticker-events"
    if operation is _SELECTED_SPLITS_OPERATION:
        return "selected-acquisition", "selected-splits"
    if operation is _SELECTED_DIVIDENDS_OPERATION:
        return "selected-acquisition", "selected-dividends"
    if operation is _SELECTED_MINUTES_OPERATION:
        return "selected-acquisition", "selected-minutes"
    if operation is _SELECTED_FINALIZATION_OPERATION:
        return "selected-acquisition", "selected-finalization"
    return None


def _trusted_status(error: BaseException) -> int | None:
    try:
        candidate = object.__getattribute__(error, "status")
    except BaseException:
        return None
    return candidate if type(candidate) is int and 100 <= candidate <= 599 else None


def _failure_primitives(error: BaseException) -> tuple[str, int | None]:
    error_type = type(error)
    if error_type is _MassiveCredentialResponseError:
        return "credential-response-rejection", _trusted_status(error)
    if error_type is _MassiveRetryableProviderStatusError:
        status = _trusted_status(error)
        return (
            ("retryable-provider-http-status-exhausted", status)
            if status is not None
            else ("response-contract-validation", None)
        )
    if error_type is _MassiveProviderStatusError:
        status = _trusted_status(error)
        return (
            ("provider-http-status-rejection", status)
            if status is not None
            else ("response-contract-validation", None)
        )
    if error_type is _MassiveTransportError:
        return "transport-failure", None
    if error_type in {_MassiveResponseContractError, MassiveResponseDriftError}:
        return "response-contract-validation", None
    if error_type is _MassiveMetricsPersistenceError:
        return "local-accounting-persistence", None
    if error_type in {_MassiveLocalArtifactIntegrityError, OSError}:
        return "local-artifact-persistence-or-integrity", None
    if error_type is MassiveAuthorizationError:
        return "credential-response-rejection", None
    if error_type is MassiveRateLimitError:
        return "retryable-provider-http-status-exhausted", None
    if error_type is MassiveAcquisitionError:
        return "deadline-cap-or-policy", None
    if error_type in {TypeError, ValueError, KeyError, MassiveMembershipContractError}:
        return "response-contract-validation", None
    return "unexpected-internal-failure", None


def _classify_massive_empirical_failure(
    error: BaseException,
    operation: object,
) -> EmpiricalFailureDiagnostic:
    """Return four canonical primitives; closure state is neither accepted nor observable."""
    phase_operation = _operation_primitives(operation)
    if phase_operation is None:
        return EmpiricalFailureDiagnostic.unknown()
    failure_class, status = _failure_primitives(error)
    phase, operation_literal = phase_operation
    return EmpiricalFailureDiagnostic.from_values(
        failure_class,
        phase,
        operation_literal,
        status,
    )
