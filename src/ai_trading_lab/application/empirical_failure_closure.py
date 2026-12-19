"""Single-owner closure for one failed post-probe empirical acquisition."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import Lock

from ai_trading_lab.application.ports.empirical_diagnostics import (
    EmpiricalFailureDiagnostic,
    canonical_empirical_diagnostic,
)
from ai_trading_lab.application.ports.real_data_validation import (
    DurableEmpiricalAuthorityPort,
)

# These identity-only sentinels describe where the coordinator captured a raw failure. They carry
# no closure state and cannot authorize, prove, retry, or observe a closure.
_CONTROL_OPERATION = object()
_SESSION0_MEMBERSHIP_OPERATION = object()
_SESSION0_BENCHMARK_OPERATION = object()
_GROUPED_LIQUIDITY_OPERATION = object()
_SELECTION_FINALIZATION_OPERATION = object()
_SELECTED_CALENDAR_OPERATION = object()
_SELECTED_TICKER_EVENTS_OPERATION = object()
_SELECTED_SPLITS_OPERATION = object()
_SELECTED_DIVIDENDS_OPERATION = object()
_SELECTED_MINUTES_OPERATION = object()
_SELECTED_FINALIZATION_OPERATION = object()

_KNOWN_OPERATIONS = (
    _CONTROL_OPERATION,
    _SESSION0_MEMBERSHIP_OPERATION,
    _SESSION0_BENCHMARK_OPERATION,
    _GROUPED_LIQUIDITY_OPERATION,
    _SELECTION_FINALIZATION_OPERATION,
    _SELECTED_CALENDAR_OPERATION,
    _SELECTED_TICKER_EVENTS_OPERATION,
    _SELECTED_SPLITS_OPERATION,
    _SELECTED_DIVIDENDS_OPERATION,
    _SELECTED_MINUTES_OPERATION,
    _SELECTED_FINALIZATION_OPERATION,
)


class _EmpiricalFailureCaptured(RuntimeError):
    """Fixed internal unwind marker; all raw state remains in the coordinator."""

    __slots__ = ()

    def __init__(self) -> None:
        super().__init__("empirical acquisition failed closed")


def _destroy_raw_failure(error: BaseException) -> bool:
    """Sever traceback and chain references without invoking subclass setters."""
    destroyed = True
    for attribute in ("__traceback__", "__cause__", "__context__"):
        try:
            BaseException.__setattr__(error, attribute, None)
            destroyed = BaseException.__getattribute__(error, attribute) is None and destroyed
        except BaseException:
            destroyed = False
    return destroyed


class _EmpiricalFailureClosureCoordinator:
    """Own the complete one-way transition from raw failure to optional diagnostics."""

    __slots__ = (
        "_application_failed",
        "_classifier",
        "_durable_authority",
        "_lock",
        "_operation_identity",
        "_raw_failure",
        "_scope_identity",
        "_state",
    )

    _OPEN = "OPEN"
    _CLOSING = "CLOSING"
    _CLOSED = "CLOSED"

    def __init__(
        self,
        durable_authority: DurableEmpiricalAuthorityPort,
        classifier: Callable[[BaseException, object], object],
    ) -> None:
        self._durable_authority = durable_authority
        self._classifier = classifier
        self._lock = Lock()
        self._scope_identity: str | None = None
        self._application_failed = False
        self._raw_failure: BaseException | None = None
        self._operation_identity: object | None = None
        self._state = self._OPEN

    def _reserve_application_failure(
        self,
        scope_identity: str,
    ) -> None:
        """Bind the one application reservation before acquisition can begin."""
        if type(scope_identity) is not str:
            raise TypeError("empirical failure closure requires one application reservation")
        with self._lock:
            if self._state != self._OPEN or self._scope_identity is not None:
                raise RuntimeError("empirical failure closure reservation is already consumed")
            self._scope_identity = scope_identity

    def _application_reservation_is_live(self, scope_identity: str) -> bool:
        """Permit success only while this exact reservation has not entered closure."""
        with self._lock:
            return (
                self._state == self._OPEN
                and not self._application_failed
                and self._scope_identity == scope_identity
            )

    @contextmanager
    def _operation(self, operation_identity: object) -> Iterator[None]:
        """Capture one exact raw failure and replace it with a payload-free unwind marker."""
        if not any(operation_identity is candidate for candidate in _KNOWN_OPERATIONS):
            raise TypeError("empirical failure operation identity is not coordinator-owned")
        marker: _EmpiricalFailureCaptured | None = None
        try:
            yield
        except _EmpiricalFailureCaptured as captured:
            marker = captured
        except BaseException as error:
            retained = False
            with self._lock:
                if (
                    self._state == self._OPEN
                    and self._scope_identity is not None
                    and self._raw_failure is None
                ):
                    self._raw_failure = error
                    self._operation_identity = operation_identity
                    retained = True
            if not retained:
                _destroy_raw_failure(error)
            marker = _EmpiricalFailureCaptured()
        if marker is None:
            return
        marker.__traceback__ = None
        marker.__cause__ = None
        marker.__context__ = None
        raise marker from None

    def _discard_raw_failure(self) -> bool:
        with self._lock:
            error = self._raw_failure
            self._raw_failure = None
            self._operation_identity = None
        return error is None or _destroy_raw_failure(error)

    def _close_failure(self, *, failure_digest: str) -> EmpiricalFailureDiagnostic:
        """Execute the mandatory closure once, then optionally classify after CLOSED."""
        unknown = EmpiricalFailureDiagnostic.unknown()
        with self._lock:
            if (
                self._state != self._OPEN
                or self._raw_failure is None
                or self._operation_identity is None
                or self._scope_identity is None
            ):
                return unknown
            self._state = self._CLOSING
            raw_failure = self._raw_failure
            operation_identity = self._operation_identity
            scope_identity = self._scope_identity
            # Mandatory stage 1: permanently fail the application reservation. This trusted
            # private assignment is the sole application-side failure state.
            self._application_failed = True

        # Mandatory stages 2-5 are one durable command: consume/fail the exact scope, create its
        # generic tombstone, then exact-revalidate both scope and tombstone before returning.
        try:
            self._durable_authority.tombstone_acquisition(
                scope_identity,
                failure_digest=failure_digest,
            )
        except BaseException:
            self._discard_raw_failure()
            return unknown

        # Mandatory stage 6: abort the failed generation. No closure evidence crosses this port.
        try:
            self._durable_authority.abort_failed_generation()
        except BaseException:
            self._discard_raw_failure()
            return unknown

        # CLOSED is private coordinator state, assigned only after every mandatory stage succeeds.
        with self._lock:
            self._state = self._CLOSED

        # Everything explaining why the attempt failed is downstream of CLOSED and best-effort.
        try:
            diagnostic = canonical_empirical_diagnostic(
                self._classifier(raw_failure, operation_identity)
            )
        except BaseException:
            diagnostic = unknown
        if not self._discard_raw_failure():
            return unknown
        return diagnostic


__all__ = ()
