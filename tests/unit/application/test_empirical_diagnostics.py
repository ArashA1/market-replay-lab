"""Closed-contract regressions for post-probe empirical diagnostics."""

from __future__ import annotations

from copy import copy
from dataclasses import FrozenInstanceError, fields

import pytest

from ai_trading_lab.adapters.massive import _MassiveTransportError
from ai_trading_lab.adapters.massive_empirical_failure_classifier import (
    _classify_massive_empirical_failure,
)
from ai_trading_lab.application.empirical_failure_closure import (
    _GROUPED_LIQUIDITY_OPERATION,
    _EmpiricalFailureCaptured,
    _EmpiricalFailureClosureCoordinator,
)
from ai_trading_lab.application.ports.empirical_diagnostics import (
    EmpiricalFailureClass,
    EmpiricalFailureDiagnostic,
    EmpiricalFailureOperation,
    EmpiricalFailurePhase,
    empirical_failure_class_literal,
    empirical_failure_operation_literal,
    empirical_failure_phase_literal,
)
from ai_trading_lab.application.ports.real_data_probe import (
    ProbeFailureClass,
    ProbeFailureDiagnostic,
    ProbeFailurePhase,
    probe_failure_class_literal,
    probe_failure_phase_literal,
)


class _DurableFailureCommands:
    def __init__(self, events: list[str], fail_at: str | None = None) -> None:
        self.events = events
        self.fail_at = fail_at
        self.tombstones = 0
        self.aborts = 0
        self.coordinator: _EmpiricalFailureClosureCoordinator | None = None

    def _record(self, event: str) -> None:
        self.events.append(event)
        if event == self.fail_at:
            raise OSError(event)

    def tombstone_acquisition(
        self, acquisition_scope_identity: str, *, failure_digest: str
    ) -> None:
        assert acquisition_scope_identity == "scope"
        assert failure_digest == "f" * 64
        assert self.coordinator is not None
        assert object.__getattribute__(self.coordinator, "_application_failed") is True
        self._record("app-failed")
        self.tombstones += 1
        for event in (
            "durable-scope-failed",
            "tombstone-created",
            "scope-revalidated",
            "tombstone-revalidated",
        ):
            self._record(event)

    def abort_failed_generation(self) -> None:
        self.aborts += 1
        self._record("generation-aborted")


def _coordinator(
    durable: _DurableFailureCommands,
    classifier: object = _classify_massive_empirical_failure,
) -> _EmpiricalFailureClosureCoordinator:
    coordinator = _EmpiricalFailureClosureCoordinator(durable, classifier)  # type: ignore[arg-type]
    durable.coordinator = coordinator
    coordinator._reserve_application_failure("scope")
    return coordinator


def _capture(
    coordinator: _EmpiricalFailureClosureCoordinator,
    raw: BaseException,
) -> None:
    with pytest.raises(_EmpiricalFailureCaptured):
        with coordinator._operation(_GROUPED_LIQUIDITY_OPERATION):
            raise raw


_LEGAL_PHASE_OPERATIONS = (
    (EmpiricalFailurePhase.ACQUISITION_CONTROL, EmpiricalFailureOperation.CONTROL),
    (EmpiricalFailurePhase.SELECTION, EmpiricalFailureOperation.SESSION0_MEMBERSHIP),
    (EmpiricalFailurePhase.SELECTION, EmpiricalFailureOperation.SESSION0_BENCHMARK),
    (EmpiricalFailurePhase.SELECTION, EmpiricalFailureOperation.GROUPED_LIQUIDITY),
    (EmpiricalFailurePhase.SELECTION, EmpiricalFailureOperation.SELECTION_FINALIZATION),
    (
        EmpiricalFailurePhase.SELECTED_ACQUISITION,
        EmpiricalFailureOperation.SELECTED_CALENDAR,
    ),
    (
        EmpiricalFailurePhase.SELECTED_ACQUISITION,
        EmpiricalFailureOperation.SELECTED_TICKER_EVENTS,
    ),
    (
        EmpiricalFailurePhase.SELECTED_ACQUISITION,
        EmpiricalFailureOperation.SELECTED_SPLITS,
    ),
    (
        EmpiricalFailurePhase.SELECTED_ACQUISITION,
        EmpiricalFailureOperation.SELECTED_DIVIDENDS,
    ),
    (
        EmpiricalFailurePhase.SELECTED_ACQUISITION,
        EmpiricalFailureOperation.SELECTED_MINUTES,
    ),
    (
        EmpiricalFailurePhase.SELECTED_ACQUISITION,
        EmpiricalFailureOperation.SELECTED_FINALIZATION,
    ),
)


def test_empirical_contract_is_separate_frozen_and_probe_vocabulary_compatible() -> None:
    assert id(EmpiricalFailureClass) != id(ProbeFailureClass)
    assert {empirical_failure_class_literal(value) for value in EmpiricalFailureClass} == {
        probe_failure_class_literal(value) for value in ProbeFailureClass
    }
    assert tuple(value.name for value in fields(EmpiricalFailureDiagnostic)) == (
        "failure_class",
        "phase",
        "operation",
        "http_status",
    )
    diagnostic = EmpiricalFailureDiagnostic(
        EmpiricalFailureClass.TRANSPORT_FAILURE,
        EmpiricalFailurePhase.SELECTION,
        EmpiricalFailureOperation.GROUPED_LIQUIDITY,
    )
    assert type(diagnostic.failure_class) is str
    assert type(diagnostic.phase) is str
    assert type(diagnostic.operation) is str
    with pytest.raises(FrozenInstanceError):
        diagnostic.http_status = 500  # type: ignore[misc]


@pytest.mark.parametrize(("phase", "operation"), _LEGAL_PHASE_OPERATIONS)
def test_every_legal_empirical_operation_is_exact_and_safe(
    phase: EmpiricalFailurePhase,
    operation: EmpiricalFailureOperation,
) -> None:
    diagnostic = EmpiricalFailureDiagnostic(
        EmpiricalFailureClass.RESPONSE_CONTRACT_VALIDATION,
        phase,
        operation,
    )

    assert diagnostic.as_dict() == {
        "failure_class": "response-contract-validation",
        "phase": empirical_failure_phase_literal(phase),
        "operation": empirical_failure_operation_literal(operation),
        "http_status": None,
    }


@pytest.mark.parametrize("status", (True, 99, 600, "503", object()))
def test_malformed_http_status_reduces_to_canonical_all_unknown(status: object) -> None:
    diagnostic = EmpiricalFailureDiagnostic.from_values(
        "provider-http-status-rejection",
        "selection",
        "session0-membership",
        status,
    )

    assert diagnostic == EmpiricalFailureDiagnostic.unknown()


def test_http_status_is_allowed_only_for_exact_provider_status_classes() -> None:
    accepted = EmpiricalFailureDiagnostic(
        EmpiricalFailureClass.PROVIDER_HTTP_STATUS_REJECTION,
        EmpiricalFailurePhase.SELECTION,
        EmpiricalFailureOperation.SESSION0_MEMBERSHIP,
        418,
    )
    rejected = EmpiricalFailureDiagnostic(
        EmpiricalFailureClass.RESPONSE_CONTRACT_VALIDATION,
        EmpiricalFailurePhase.SELECTION,
        EmpiricalFailureOperation.SESSION0_MEMBERSHIP,
        418,
    )

    assert accepted.http_status == 418
    assert rejected == EmpiricalFailureDiagnostic.unknown()


@pytest.mark.parametrize(
    ("failure_class", "phase", "operation"),
    (
        ("made-up", "selection", "session0-membership"),
        ("transport-failure", "UNKNOWN", "session0-membership"),
        ("transport-failure", "selection", "selected-minutes"),
        ("UNKNOWN", "selection", "selection-finalization"),
    ),
)
def test_malformed_or_conflicting_values_reduce_to_canonical_all_unknown(
    failure_class: str,
    phase: str,
    operation: str,
) -> None:
    assert (
        EmpiricalFailureDiagnostic.from_values(failure_class, phase, operation, None)
        == EmpiricalFailureDiagnostic.unknown()
    )


def test_safe_failure_marker_has_fixed_text_and_no_private_payload() -> None:
    hostile = "MASSIVE_API_KEY=secret /private/ticker/FIGI request-id payload"
    failure = _EmpiricalFailureCaptured()

    assert str(failure) == "empirical acquisition failed closed"
    assert not hasattr(failure, "diagnostic")
    assert not hasattr(failure, "failure")
    assert not hasattr(failure, "handle")
    assert hostile not in repr(failure.args)


def test_recanonicalization_rebuilds_copies_and_rejects_subclasses() -> None:
    diagnostic = EmpiricalFailureDiagnostic(
        EmpiricalFailureClass.TRANSPORT_FAILURE,
        EmpiricalFailurePhase.SELECTION,
        EmpiricalFailureOperation.GROUPED_LIQUIDITY,
    )
    copied = copy(diagnostic)

    canonical = EmpiricalFailureDiagnostic.recanonicalize(copied)

    assert canonical == diagnostic
    assert canonical is not copied

    class DiagnosticSubclass(EmpiricalFailureDiagnostic):
        pass

    forged = DiagnosticSubclass(
        EmpiricalFailureClass.TRANSPORT_FAILURE,
        EmpiricalFailurePhase.SELECTION,
        EmpiricalFailureOperation.GROUPED_LIQUIDITY,
    )
    assert EmpiricalFailureDiagnostic.recanonicalize(forged) == (
        EmpiricalFailureDiagnostic.unknown()
    )


def test_post_construction_mutation_becomes_unknown_before_serialization() -> None:
    hostile = "/private/TICKER/FIGI?api_key=SECRET&request_id=ordinal-7"
    diagnostic = EmpiricalFailureDiagnostic(
        EmpiricalFailureClass.TRANSPORT_FAILURE,
        EmpiricalFailurePhase.SELECTION,
        EmpiricalFailureOperation.GROUPED_LIQUIDITY,
    )
    object.__setattr__(diagnostic, "phase", hostile)

    assert EmpiricalFailureDiagnostic.recanonicalize(diagnostic) == (
        EmpiricalFailureDiagnostic.unknown()
    )
    assert diagnostic.as_dict() == EmpiricalFailureDiagnostic.unknown().as_dict()
    assert hostile not in repr(diagnostic.as_dict())


class _HostileValue:
    def __str__(self) -> str:
        raise AssertionError("hostile string conversion was invoked")

    def __repr__(self) -> str:
        raise AssertionError("hostile representation was invoked")

    def __eq__(self, other: object) -> bool:
        del other
        raise AssertionError("hostile equality was invoked")

    def __hash__(self) -> int:
        raise AssertionError("hostile hash was invoked")


def test_token_projection_ignores_poisoned_value_and_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = EmpiricalFailureClass.TRANSPORT_FAILURE
    phase = EmpiricalFailurePhase.SELECTION
    operation = EmpiricalFailureOperation.GROUPED_LIQUIDITY
    for token in (failure, phase, operation):
        monkeypatch.setattr(token, "_value_", _HostileValue())
        monkeypatch.setattr(token, "_name_", _HostileValue())

    diagnostic = EmpiricalFailureDiagnostic.from_tokens(failure, phase, operation)

    assert diagnostic.as_dict() == {
        "failure_class": "transport-failure",
        "phase": "selection",
        "operation": "grouped-liquidity",
        "http_status": None,
    }


def test_token_projection_ignores_deleted_value_and_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = EmpiricalFailureClass.RESPONSE_CONTRACT_VALIDATION
    phase = EmpiricalFailurePhase.SELECTED_ACQUISITION
    operation = EmpiricalFailureOperation.SELECTED_MINUTES
    for token in (failure, phase, operation):
        monkeypatch.delattr(token, "_value_")
        monkeypatch.delattr(token, "_name_")

    assert EmpiricalFailureDiagnostic.from_tokens(failure, phase, operation).as_dict() == {
        "failure_class": "response-contract-validation",
        "phase": "selected-acquisition",
        "operation": "selected-minutes",
        "http_status": None,
    }


@pytest.mark.parametrize("field", ("failure_class", "phase", "operation", "http_status"))
def test_deleted_diagnostic_field_recanonicalizes_to_all_unknown(field: str) -> None:
    diagnostic = EmpiricalFailureDiagnostic(
        "transport-failure",
        "selection",
        "grouped-liquidity",
        None,
    )
    object.__delattr__(diagnostic, field)

    assert EmpiricalFailureDiagnostic.recanonicalize(diagnostic).as_dict() == {
        "failure_class": "UNKNOWN",
        "phase": "UNKNOWN",
        "operation": "UNKNOWN",
        "http_status": None,
    }


@pytest.mark.parametrize(
    ("failure_class", "phase", "operation", "status"),
    (
        (
            type("StringSubclass", (str,), {})("transport-failure"),
            "selection",
            "grouped-liquidity",
            None,
        ),
        (
            "transport-failure",
            type("StringSubclass", (str,), {})("selection"),
            "grouped-liquidity",
            None,
        ),
        (
            "transport-failure",
            "selection",
            type("StringSubclass", (str,), {})("grouped-liquidity"),
            None,
        ),
        (
            "provider-http-status-rejection",
            "selection",
            "grouped-liquidity",
            type("IntegerSubclass", (int,), {})(418),
        ),
    ),
)
def test_primitive_subclasses_reduce_to_all_unknown(
    failure_class: object,
    phase: object,
    operation: object,
    status: object,
) -> None:
    assert (
        EmpiricalFailureDiagnostic.from_values(failure_class, phase, operation, status)
        == EmpiricalFailureDiagnostic.unknown()
    )


def test_hostile_fields_never_invoke_string_equality_hash_or_representation() -> None:
    hostile = _HostileValue()
    diagnostic = object.__new__(EmpiricalFailureDiagnostic)
    object.__setattr__(diagnostic, "failure_class", hostile)
    object.__setattr__(diagnostic, "phase", hostile)
    object.__setattr__(diagnostic, "operation", hostile)
    object.__setattr__(diagnostic, "http_status", hostile)

    canonical = EmpiricalFailureDiagnostic.recanonicalize(diagnostic)

    assert canonical.as_dict() == EmpiricalFailureDiagnostic.unknown().as_dict()
    assert hash(diagnostic) == hash(EmpiricalFailureDiagnostic.unknown())
    assert repr(diagnostic) == repr(EmpiricalFailureDiagnostic.unknown())


def test_probe_diagnostic_projection_preserves_legacy_bytes_when_tokens_are_poisoned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = ProbeFailureClass.TRANSPORT_FAILURE
    phase = ProbeFailurePhase.POSTCOMMIT_VERIFICATION
    expected = b'{"failure_class":"transport-failure","http_status":null,"phase":"postcommit-verification"}'
    diagnostic = ProbeFailureDiagnostic(failure, None, phase)
    for token in (failure, phase):
        monkeypatch.setattr(token, "_value_", _HostileValue())
        monkeypatch.setattr(token, "_name_", _HostileValue())

    rendered = (
        __import__("json")
        .dumps(diagnostic.as_dict(), ensure_ascii=True, separators=(",", ":"), sort_keys=True)
        .encode("ascii")
    )

    assert rendered == expected
    assert probe_failure_phase_literal(phase) == "postcommit-verification"


def test_single_owner_runs_the_exact_full_sequence_and_destroys_raw_state() -> None:
    events: list[str] = []
    durable = _DurableFailureCommands(events)

    def classifier(error: BaseException, operation: object) -> object:
        assert type(error) is _MassiveTransportError
        assert operation is _GROUPED_LIQUIDITY_OPERATION
        events.append("classifier-called")
        return _classify_massive_empirical_failure(error, operation)

    coordinator = _coordinator(durable, classifier)
    raw = _MassiveTransportError("MASSIVE_API_KEY=secret /private/provider/path")
    _capture(coordinator, raw)
    assert object.__getattribute__(coordinator, "_raw_failure") is raw
    events.append("raw-captured")

    diagnostic = coordinator._close_failure(failure_digest="f" * 64)

    assert events == [
        "raw-captured",
        "app-failed",
        "durable-scope-failed",
        "tombstone-created",
        "scope-revalidated",
        "tombstone-revalidated",
        "generation-aborted",
        "classifier-called",
    ]
    assert object.__getattribute__(coordinator, "_state") == "CLOSED"
    assert diagnostic == EmpiricalFailureDiagnostic(
        "transport-failure", "selection", "grouped-liquidity", None
    )
    assert raw.__traceback__ is None
    assert raw.__cause__ is None
    assert raw.__context__ is None


@pytest.mark.parametrize(
    "fail_at",
    (
        "app-failed",
        "durable-scope-failed",
        "tombstone-created",
        "scope-revalidated",
        "tombstone-revalidated",
        "generation-aborted",
    ),
)
def test_every_preclosed_failpoint_skips_classifier_and_destroys_raw(
    fail_at: str,
) -> None:
    events: list[str] = []
    durable = _DurableFailureCommands(events, fail_at)
    classifier_calls = 0

    def classifier(_error: BaseException, _operation: object) -> object:
        nonlocal classifier_calls
        classifier_calls += 1
        return EmpiricalFailureDiagnostic.unknown()

    coordinator = _coordinator(durable, classifier)
    raw = _MassiveTransportError("private")
    _capture(coordinator, raw)

    assert coordinator._close_failure(failure_digest="f" * 64) == (
        EmpiricalFailureDiagnostic.unknown()
    )
    assert classifier_calls == 0
    assert object.__getattribute__(coordinator, "_state") != "CLOSED"
    assert object.__getattribute__(coordinator, "_raw_failure") is None
    assert raw.__traceback__ is None
    assert raw.__cause__ is None
    assert raw.__context__ is None


@pytest.mark.parametrize("mode", ("raises", "malformed"))
def test_postclosed_diagnostic_failure_cannot_repeat_or_change_closure(mode: str) -> None:
    events: list[str] = []
    durable = _DurableFailureCommands(events)
    calls = 0

    def classifier(_error: BaseException, _operation: object) -> object:
        nonlocal calls
        calls += 1
        if mode == "raises":
            raise RuntimeError("classifier failed")
        return object()

    coordinator = _coordinator(durable, classifier)
    _capture(coordinator, ValueError("private"))

    assert coordinator._close_failure(failure_digest="f" * 64) == (
        EmpiricalFailureDiagnostic.unknown()
    )
    assert object.__getattribute__(coordinator, "_state") == "CLOSED"
    assert coordinator._close_failure(failure_digest="f" * 64) == (
        EmpiricalFailureDiagnostic.unknown()
    )
    assert calls == 1
    assert durable.tombstones == 1
    assert durable.aborts == 1


def test_two_coordinators_cannot_transfer_failure_or_observation() -> None:
    first = _coordinator(_DurableFailureCommands([]))
    second = _coordinator(_DurableFailureCommands([]))
    _capture(first, _MassiveTransportError("private"))

    assert second._close_failure(failure_digest="f" * 64) == (EmpiricalFailureDiagnostic.unknown())
    assert first._close_failure(failure_digest="f" * 64) == EmpiricalFailureDiagnostic(
        "transport-failure", "selection", "grouped-liquidity"
    )


def test_untrusted_operation_cannot_enter_coordinator_state() -> None:
    coordinator = _coordinator(_DurableFailureCommands([]))
    with pytest.raises(TypeError, match="coordinator-owned"):
        with coordinator._operation(object()):
            raise ValueError("private")
    assert object.__getattribute__(coordinator, "_raw_failure") is None


def test_hostile_exception_setter_cannot_prevent_verified_cleanup() -> None:
    class HostileFailure(RuntimeError):
        def __setattr__(self, name: str, value: object) -> None:
            if name in {"__traceback__", "__cause__", "__context__"}:
                raise AssertionError("instance cleanup was intercepted")
            super().__setattr__(name, value)

    coordinator = _coordinator(_DurableFailureCommands([]))
    raw = HostileFailure("private")
    _capture(coordinator, raw)

    diagnostic = coordinator._close_failure(failure_digest="f" * 64)

    assert diagnostic == EmpiricalFailureDiagnostic(
        "unexpected-internal-failure", "selection", "grouped-liquidity", None
    )
    assert BaseException.__getattribute__(raw, "__traceback__") is None
    assert BaseException.__getattribute__(raw, "__cause__") is None
    assert BaseException.__getattribute__(raw, "__context__") is None
