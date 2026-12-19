"""Focused synthetic tests for the fixed empirical-run controller."""

from __future__ import annotations

from typing import Any, cast

import pytest

from ai_trading_lab.application.deferred_real_data_validation import (
    DeferredRealDataValidationFailure,
)
from ai_trading_lab.application.empirical_run_wiring import (
    EmpiricalRunController,
    EmpiricalRunEvidence,
)
from ai_trading_lab.application.ports.empirical_diagnostics import (
    EmpiricalFailureClass,
    EmpiricalFailureDiagnostic,
    EmpiricalFailureOperation,
    EmpiricalFailurePhase,
)
from ai_trading_lab.domain.real_data_validation import (
    AcquisitionBudget,
    PrivateValidationOutcome,
    SelectionAcquisitionPlan,
    TerminalValidationEvidence,
)


class _Service:
    def __init__(self, *, fail_at: str | None = None) -> None:
        self.fail_at = fail_at
        self.calls: list[str] = []

    def _call(self, name: str, result: object) -> object:
        self.calls.append(name)
        if self.fail_at == name:
            raise RuntimeError("private/path secret raw-payload")
        return result

    def acquire_bulk_after_probe(self, plan: object) -> object:
        return self._call("bulk", object())

    def prepare_pre_holdout_selection(self, *, bundle: object) -> object:
        return self._call("prepare", object())

    def release_holdout_once(self, selection: object) -> object:
        return self._call("release", object())

    def validate_released_holdout(self, *, selection: object, release: object) -> object:
        terminal = object.__new__(TerminalValidationEvidence)
        object.__setattr__(terminal, "outcome", PrivateValidationOutcome.WATCH)
        return self._call("lean-twice-and-reconcile", terminal)


def _controller(service: _Service) -> EmpiricalRunController:
    controller = object.__new__(EmpiricalRunController)
    controller._service = cast(Any, service)
    controller._plan = SelectionAcquisitionPlan("generation", "0" * 64, AcquisitionBudget())
    controller._started = False
    return controller


def test_success_runs_fixed_order_and_reaches_watch() -> None:
    service = _Service()

    result = _controller(service).run()

    assert result.outcome is PrivateValidationOutcome.WATCH
    assert service.calls == ["bulk", "prepare", "release", "lean-twice-and-reconcile"]


def test_pre_holdout_failure_never_releases_and_is_sanitized() -> None:
    service = _Service(fail_at="prepare")

    result = _controller(service).run()

    assert result.outcome is PrivateValidationOutcome.REJECT
    assert service.calls == ["bulk", "prepare"]
    assert result.as_dict() == {
        "blocker": "pre-release validation failed closed",
        "failure_class": "UNKNOWN",
        "http_status": None,
        "operation": "UNKNOWN",
        "outcome": "REJECT",
        "phase": "UNKNOWN",
        "schema_version": 1,
        "terminal": None,
        "trading_enabled": False,
    }
    assert "private/path" not in str(result.as_dict())


def test_failed_release_or_terminal_route_is_reject_and_controller_cannot_retry() -> None:
    service = _Service(fail_at="release")
    controller = _controller(service)

    first = controller.run()
    second = controller.run()

    assert first.outcome is PrivateValidationOutcome.REJECT
    assert second.outcome is PrivateValidationOutcome.REJECT
    assert service.calls == ["bulk", "prepare", "release"]


def test_current_run_post_closure_diagnostic_exposes_only_four_safe_fields() -> None:
    diagnostic = EmpiricalFailureDiagnostic(
        EmpiricalFailureClass.TRANSPORT_FAILURE,
        EmpiricalFailurePhase.SELECTION,
        EmpiricalFailureOperation.GROUPED_LIQUIDITY,
    )

    class FailedAcquisition(_Service):
        def acquire_bulk_after_probe(self, plan: object) -> object:
            del plan
            raise DeferredRealDataValidationFailure(
                "bulk acquisition failed closed", diagnostic
            ) from None

    result = _controller(FailedAcquisition()).run()
    failure_diagnostic = cast(EmpiricalFailureDiagnostic, result.failure_diagnostic)

    assert result.failure_diagnostic == diagnostic
    assert type(failure_diagnostic.failure_class) is str
    assert type(failure_diagnostic.phase) is str
    assert type(failure_diagnostic.operation) is str
    assert failure_diagnostic.http_status is None or type(failure_diagnostic.http_status) is int
    assert result.as_dict() == {
        "blocker": "pre-release validation failed closed",
        "failure_class": "transport-failure",
        "http_status": None,
        "operation": "grouped-liquidity",
        "outcome": "REJECT",
        "phase": "selection",
        "schema_version": 1,
        "terminal": None,
        "trading_enabled": False,
    }


def test_mutated_diagnostic_becomes_unknown_at_controller_and_public_evidence() -> None:
    hostile = "/private/TICKER/FIGI?api_key=SECRET&request_id=ordinal-7"
    diagnostic = EmpiricalFailureDiagnostic(
        EmpiricalFailureClass.TRANSPORT_FAILURE,
        EmpiricalFailurePhase.SELECTION,
        EmpiricalFailureOperation.GROUPED_LIQUIDITY,
    )
    object.__setattr__(diagnostic, "operation", hostile)

    class FailedAcquisition(_Service):
        def acquire_bulk_after_probe(self, plan: object) -> object:
            del plan
            raise DeferredRealDataValidationFailure(
                "bulk acquisition failed closed", diagnostic
            ) from None

    result = _controller(FailedAcquisition()).run()

    assert result.failure_diagnostic == EmpiricalFailureDiagnostic.unknown()
    assert result.as_dict() == {
        "blocker": "pre-release validation failed closed",
        "failure_class": "UNKNOWN",
        "http_status": None,
        "operation": "UNKNOWN",
        "outcome": "REJECT",
        "phase": "UNKNOWN",
        "schema_version": 1,
        "terminal": None,
        "trading_enabled": False,
    }
    assert hostile not in repr(result.as_dict())

    exposed = EmpiricalRunEvidence(
        PrivateValidationOutcome.REJECT,
        "pre-release validation failed closed",
        EmpiricalFailureDiagnostic(
            EmpiricalFailureClass.TRANSPORT_FAILURE,
            EmpiricalFailurePhase.SELECTION,
            EmpiricalFailureOperation.GROUPED_LIQUIDITY,
        ),
    )
    object.__setattr__(exposed.failure_diagnostic, "failure_class", hostile)
    assert {
        key: exposed.as_dict()[key]
        for key in ("failure_class", "phase", "operation", "http_status")
    } == EmpiricalFailureDiagnostic.unknown().as_dict()
    assert hostile not in repr(exposed.as_dict())


def test_evidence_boundary_collapses_canonicalization_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    diagnostic = EmpiricalFailureDiagnostic(
        EmpiricalFailureClass.TRANSPORT_FAILURE,
        EmpiricalFailurePhase.SELECTION,
        EmpiricalFailureOperation.GROUPED_LIQUIDITY,
    )

    def fail(_: object) -> EmpiricalFailureDiagnostic:
        raise AssertionError("synthetic evidence crossing failure")

    monkeypatch.setattr(EmpiricalFailureDiagnostic, "recanonicalize", staticmethod(fail))
    evidence = EmpiricalRunEvidence(
        PrivateValidationOutcome.REJECT,
        "pre-release validation failed closed",
        diagnostic,
    )

    assert {
        key: evidence.as_dict()[key]
        for key in ("failure_class", "phase", "operation", "http_status")
    } == {
        "failure_class": "UNKNOWN",
        "phase": "UNKNOWN",
        "operation": "UNKNOWN",
        "http_status": None,
    }
