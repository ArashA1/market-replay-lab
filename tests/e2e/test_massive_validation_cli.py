"""Fixed-command and sanitized-output regressions for the Massive interface."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

import ai_trading_lab.interfaces.massive_validation as interface
from ai_trading_lab.adapters.massive import MassiveHttpsClient
from ai_trading_lab.application.deferred_real_data_validation import (
    DeferredRealDataValidationFailure,
)
from ai_trading_lab.application.empirical_run_wiring import EmpiricalRunController
from ai_trading_lab.application.ports.empirical_diagnostics import (
    EmpiricalFailureClass,
    EmpiricalFailureDiagnostic,
    EmpiricalFailureOperation,
    EmpiricalFailurePhase,
)
from ai_trading_lab.application.ports.real_data_probe import (
    ProbeFailureClass,
    ProbeFailureDiagnostic,
)
from ai_trading_lab.domain.real_data_validation import AcquisitionBudget, SelectionAcquisitionPlan


def test_empirical_command_runs_probe_then_fixed_controller(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[str] = []
    client = object()

    def fresh_client(**_: object) -> object:
        calls.append("fresh-client")
        return client

    monkeypatch.setattr(
        MassiveHttpsClient,
        "from_environment",
        fresh_client,
    )

    class Probe:
        def __init__(self, exact_client: object, **_: object) -> None:
            assert exact_client is client

        def run(self) -> object:
            calls.append("mandatory-probe")
            return SimpleNamespace(passed=True)

    class Controller:
        def run(self) -> object:
            calls.append("empirical-controller")
            return SimpleNamespace(
                as_dict=lambda: {
                    "blocker": None,
                    "outcome": "WATCH",
                    "schema_version": 1,
                    "trading_enabled": False,
                }
            )

    monkeypatch.setattr(interface, "MassiveAvailabilityProbe", Probe)
    monkeypatch.setattr(
        interface,
        "compose_massive_empirical_run",
        lambda exact_client: Controller() if exact_client is client else None,
    )

    assert interface.main(["empirical-run"]) == 0
    assert calls == ["fresh-client", "mandatory-probe", "empirical-controller"]
    assert json.loads(capsys.readouterr().out)["outcome"] == "WATCH"


def test_empirical_command_sanitizes_credentials_paths_raw_bytes_and_tracebacks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(**_: Any) -> object:
        raise RuntimeError("MASSIVE_API_KEY=secret /private/raw payload traceback locals")

    monkeypatch.setattr(MassiveHttpsClient, "from_environment", fail)

    assert interface.main(["empirical-run"]) == 2
    output = capsys.readouterr().out
    assert json.loads(output) == {
        "blocker": "empirical run failed closed",
        "failure_class": "UNKNOWN",
        "http_status": None,
        "operation": "UNKNOWN",
        "outcome": "REJECT",
        "phase": "UNKNOWN",
        "schema_version": 1,
        "trading_enabled": False,
    }
    assert not any(value in output for value in ("secret", "/private", "raw", "traceback"))


@pytest.mark.parametrize("failure_class", tuple(ProbeFailureClass))
def test_empirical_cli_exposes_only_structured_bounded_probe_diagnostic(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure_class: ProbeFailureClass,
) -> None:
    client = object()
    status = (
        503 if failure_class is ProbeFailureClass.RETRYABLE_PROVIDER_HTTP_STATUS_EXHAUSTED else None
    )
    diagnostic = ProbeFailureDiagnostic(failure_class, status)
    monkeypatch.setattr(MassiveHttpsClient, "from_environment", lambda **_: client)

    class BlockedProbe:
        def __init__(self, exact_client: object, **_: object) -> None:
            assert exact_client is client

        def run(self) -> object:
            return SimpleNamespace(
                artifact_count=None,
                artifact_manifest_sha256=None,
                elapsed_seconds=None,
                failure_diagnostic=diagnostic,
                passed=False,
                progress_snapshot_available=False,
                request_count=None,
                response_bytes=None,
            )

    monkeypatch.setattr(interface, "MassiveAvailabilityProbe", BlockedProbe)

    assert interface.main(["empirical-run"]) == 2
    output = capsys.readouterr().out
    assert json.loads(output) == {
        "blocker": "mandatory same-generation probe failed closed",
        "http_status": status,
        "outcome": "REJECT",
        "probe_failure_class": failure_class.value,
        "schema_version": 1,
        "trading_enabled": False,
    }
    assert not any(
        marker in output
        for marker in (
            "https://",
            "api_key",
            "request-id",
            "headers",
            "payload",
            "provider-identity",
            "/private",
            "traceback",
        )
    )


def test_probe_command_remains_available(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(interface, "_empirical_run", lambda: 99)
    with pytest.raises(SystemExit):
        interface._parser().parse_args(["unknown"])
    assert interface._parser().parse_args(["probe"]).command == "probe"
    assert interface._parser().parse_args(["empirical-run"]).command == "empirical-run"


def test_post_probe_cli_diagnostic_exposes_only_four_safe_fields(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    client = object()
    monkeypatch.setattr(MassiveHttpsClient, "from_environment", lambda **_: client)

    class PassedProbe:
        def __init__(self, exact_client: object, **_: object) -> None:
            assert exact_client is client

        def run(self) -> object:
            return SimpleNamespace(passed=True)

    diagnostic = EmpiricalFailureDiagnostic(
        EmpiricalFailureClass.PROVIDER_HTTP_STATUS_REJECTION,
        EmpiricalFailurePhase.SELECTED_ACQUISITION,
        EmpiricalFailureOperation.SELECTED_MINUTES,
        429,
    )

    class FailedService:
        def acquire_bulk_after_probe(self, plan: object) -> object:
            del plan
            raise DeferredRealDataValidationFailure(
                "bulk acquisition failed closed", diagnostic
            ) from None

    controller = object.__new__(EmpiricalRunController)
    controller._service = FailedService()  # type: ignore[assignment]
    controller._plan = SelectionAcquisitionPlan(
        "synthetic-generation", "0" * 64, AcquisitionBudget()
    )
    controller._started = False

    monkeypatch.setattr(interface, "MassiveAvailabilityProbe", PassedProbe)
    monkeypatch.setattr(interface, "compose_massive_empirical_run", lambda _: controller)

    assert interface.main(["empirical-run"]) == 2
    serialized = capsys.readouterr().out
    output = json.loads(serialized)
    diagnostic_fields = {"failure_class", "phase", "operation", "http_status"}
    assert {key: output[key] for key in diagnostic_fields} == diagnostic.as_dict()
    assert type(output["failure_class"]) is str
    assert type(output["phase"]) is str
    assert type(output["operation"]) is str
    assert output["http_status"] is None or type(output["http_status"]) is int
    assert set(output) == {
        "blocker",
        "failure_class",
        "http_status",
        "operation",
        "outcome",
        "phase",
        "schema_version",
        "terminal",
        "trading_enabled",
    }
    lowered = serialized.casefold()
    assert not any(
        marker in lowered
        for marker in (
            "ticker",
            "figi",
            "http://",
            "https://",
            "url",
            "endpoint",
            "path",
            "request_id",
            "request-id",
            "ordinal",
            "payload",
            "body",
            "/private",
            "traceback",
            "exception",
            "credential",
            "api_key",
            "massive_api_key",
            "scope",
            "tombstone",
            "digest",
        )
    )


def test_post_probe_cli_recanonicalizes_mutated_diagnostic(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    client = object()
    hostile = "/private/TICKER/FIGI?api_key=SECRET&request_id=ordinal-7&payload=body"
    monkeypatch.setattr(MassiveHttpsClient, "from_environment", lambda **_: client)

    class PassedProbe:
        def __init__(self, exact_client: object, **_: object) -> None:
            assert exact_client is client

        def run(self) -> object:
            return SimpleNamespace(passed=True)

    diagnostic = EmpiricalFailureDiagnostic(
        EmpiricalFailureClass.TRANSPORT_FAILURE,
        EmpiricalFailurePhase.SELECTION,
        EmpiricalFailureOperation.GROUPED_LIQUIDITY,
    )
    object.__setattr__(diagnostic, "phase", hostile)

    class FailedService:
        def acquire_bulk_after_probe(self, plan: object) -> object:
            del plan
            raise DeferredRealDataValidationFailure(
                "bulk acquisition failed closed", diagnostic
            ) from None

    controller = object.__new__(EmpiricalRunController)
    controller._service = FailedService()  # type: ignore[assignment]
    controller._plan = SelectionAcquisitionPlan(
        "synthetic-generation", "0" * 64, AcquisitionBudget()
    )
    controller._started = False
    monkeypatch.setattr(interface, "MassiveAvailabilityProbe", PassedProbe)
    monkeypatch.setattr(interface, "compose_massive_empirical_run", lambda _: controller)

    assert interface.main(["empirical-run"]) == 2
    serialized = capsys.readouterr().out
    output = json.loads(serialized)
    assert {
        key: output[key] for key in ("failure_class", "phase", "operation", "http_status")
    } == EmpiricalFailureDiagnostic.unknown().as_dict()
    assert hostile not in serialized
    assert not any(
        marker in serialized.casefold()
        for marker in ("ticker", "figi", "/private", "request_id", "payload", "api_key")
    )


def test_cli_boundary_collapses_canonicalization_exception_to_exact_unknown(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    client = object()
    monkeypatch.setattr(MassiveHttpsClient, "from_environment", lambda **_: client)

    class PassedProbe:
        def __init__(self, exact_client: object, **_: object) -> None:
            assert exact_client is client

        def run(self) -> object:
            return SimpleNamespace(passed=True)

    diagnostic = EmpiricalFailureDiagnostic(
        EmpiricalFailureClass.TRANSPORT_FAILURE,
        EmpiricalFailurePhase.SELECTION,
        EmpiricalFailureOperation.GROUPED_LIQUIDITY,
    )

    class Evidence:
        failure_diagnostic = diagnostic

        @staticmethod
        def as_dict() -> dict[str, object]:
            return {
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

    class Controller:
        @staticmethod
        def run() -> Evidence:
            return Evidence()

    def fail(_: object) -> EmpiricalFailureDiagnostic:
        raise AssertionError("synthetic CLI crossing failure")

    monkeypatch.setattr(interface, "MassiveAvailabilityProbe", PassedProbe)
    monkeypatch.setattr(interface, "compose_massive_empirical_run", lambda _: Controller())
    monkeypatch.setattr(EmpiricalFailureDiagnostic, "recanonicalize", staticmethod(fail))

    assert interface.main(["empirical-run"]) == 2
    output = json.loads(capsys.readouterr().out)
    assert {key: output[key] for key in ("failure_class", "phase", "operation", "http_status")} == {
        "failure_class": "UNKNOWN",
        "phase": "UNKNOWN",
        "operation": "UNKNOWN",
        "http_status": None,
    }
