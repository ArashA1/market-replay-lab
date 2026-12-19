"""Admission and one-time-state regressions for the concrete Massive ports."""

from __future__ import annotations

import json
import os
import shutil
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from email.message import Message
from hashlib import sha256
from io import BytesIO
from itertools import pairwise
from multiprocessing import get_context
from pathlib import Path
from typing import Any, Self, cast
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from ai_trading_lab.adapters.massive import (
    MassiveAcquisitionError,
    MassiveHttpsClient,
    MassiveResponseDriftError,
    _EmpiricalClaimBinding,
    _EmpiricalProbeBinding,
    _MassiveProviderStatusError,
    _MassiveResponseContractError,
    _MassiveTransportError,
    _PrivateFileRead,
)
from ai_trading_lab.adapters.massive_empirical import (
    MassiveDurableEmpiricalAuthority,
    MassivePrivateBulkAcquisition,
    MassivePrivateHoldoutRelease,
    _acquisition_control_operation,
    _combine_global_actions,
    _empirical_boundary,
    _grouped_liquidity_operation,
    _PrivateState,
    _provider_decimal,
    _provider_json,
    _ProviderPage,
    _selected_calendar_operation,
    _selected_dividends_operation,
    _selected_finalization_operation,
    _selected_minutes_operation,
    _selected_splits_operation,
    _selected_ticker_events_operation,
    _selection_finalization_operation,
    _session0_benchmark_operation,
    _session0_membership_operation,
)
from ai_trading_lab.adapters.massive_empirical_failure_classifier import (
    _classify_massive_empirical_failure,
)
from ai_trading_lab.adapters.massive_membership import MISSING_COMPOSITE_FIGI_REASON
from ai_trading_lab.application.deferred_real_data_validation import (
    _compose_deferred_real_data_validation,
)
from ai_trading_lab.application.empirical_failure_closure import (
    _SELECTED_MINUTES_OPERATION,
    _EmpiricalFailureCaptured,
    _EmpiricalFailureClosureCoordinator,
)
from ai_trading_lab.application.empirical_run_wiring import _compose_empirical_run_controller
from ai_trading_lab.application.ports.empirical_diagnostics import (
    EmpiricalFailureClass,
    EmpiricalFailureDiagnostic,
    EmpiricalFailureOperation,
    EmpiricalFailurePhase,
    empirical_failure_class_literal,
    empirical_failure_operation_literal,
    empirical_failure_phase_literal,
)
from ai_trading_lab.application.ports.market_data_acquisition import HistoricalDataRequest
from ai_trading_lab.application.ports.real_data_probe import FrozenProbeHorizon
from ai_trading_lab.domain.real_data_validation import (
    CALENDAR_VERSION,
    AcquisitionBudget,
    BulkAcquisitionPlan,
    CorporateActionType,
    LiquidityObservation,
    PrivateValidationOutcome,
    RawArtifactIdentity,
    SelectionAcquisitionPlan,
    completed_xnys_sessions,
    freeze_session_19_top_50,
)
from ai_trading_lab.domain.temporal import UtcTimestamp

_STARTED = UtcTimestamp(datetime(2026, 8, 20, 23, tzinfo=UTC))
_HORIZON = FrozenProbeHorizon(
    "1" * 32,
    CALENDAR_VERSION,
    _STARTED,
    completed_xnys_sessions(_STARTED.value),
)
_BINDING = _EmpiricalProbeBinding(_HORIZON, "2" * 64, AcquisitionBudget())


class _Client:
    def __init__(self, binding: _EmpiricalProbeBinding = _BINDING) -> None:
        self.binding = binding
        self.calls: list[str] = []

    def _verified_empirical_probe_binding(self) -> _EmpiricalProbeBinding:
        self.calls.append("verify-persisted-pass")
        return self.binding

    def abort_generation(self) -> None:
        self.calls.append("abort")


class _RejectedClient(_Client):
    def __init__(self, reason: str) -> None:
        super().__init__()
        self.reason = reason

    def _verified_empirical_probe_binding(self) -> _EmpiricalProbeBinding:
        self.calls.append("verify-persisted-pass")
        raise RuntimeError(self.reason)


class _TestFailureCommands:
    def __init__(self, client: Any) -> None:
        self.client = client

    def tombstone_acquisition(self, *_: object, **__: object) -> None:
        pass

    def abort_failed_generation(self) -> None:
        pass


def _state(client: Any) -> _PrivateState:
    coordinator = _EmpiricalFailureClosureCoordinator(
        _TestFailureCommands(client),  # type: ignore[arg-type]
        _classify_massive_empirical_failure,
    )
    coordinator._reserve_application_failure("scope")
    return _PrivateState(cast(Any, client), _BINDING, coordinator)


def _membership_figi(index: int) -> str:
    prefix = f"BBG{index:08d}"
    checksum = 0
    for position, character in enumerate(prefix):
        numeric = int(character) if character.isdigit() else ord(character) - ord("A") + 10
        product = numeric * (1 if position % 2 == 0 else 2)
        checksum += product // 10 + product % 10
    return f"{prefix}{(-checksum) % 10}"


def _neutral_id(value: str) -> str:
    return f"sid-v1-{sha256(value.encode('ascii')).hexdigest()}"


class _NoNetwork:
    def open(self, *_: object, **__: object) -> object:
        raise AssertionError("durable authority must never perform provider I/O")


class _SyntheticResponse:
    def __init__(self, url: str, body: bytes) -> None:
        self.status = 200
        self.headers = {"Content-Type": "application/json; charset=utf-8"}
        self._url = url
        self._body = body
        self._position = 0

    def read(self, amount: int = -1) -> bytes:
        remaining = len(self._body) - self._position
        length = remaining if amount < 0 else min(amount, remaining)
        result = self._body[self._position : self._position + length]
        self._position += length
        return result

    def read1(self, amount: int = -1) -> bytes:
        return self.read(amount)

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: object | None,
    ) -> None:
        del exc_type, exc_value, traceback


class _SyntheticOpener:
    def __init__(self, response: _SyntheticResponse | HTTPError) -> None:
        self.response = response
        self.requests: list[Request] = []

    def open(self, request: Request, timeout: float | None = None) -> _SyntheticResponse:
        del timeout
        self.requests.append(request)
        if isinstance(self.response, HTTPError):
            raise self.response
        return self.response


class _Clock:
    def __init__(self) -> None:
        self.value = 0.0

    def monotonic(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += seconds


def _massive_client(root: Path) -> MassiveHttpsClient:
    private = root / "private"
    repository = root / "repository"
    private.mkdir(exist_ok=True)
    repository.mkdir(exist_ok=True)
    clock = _Clock()
    return MassiveHttpsClient(
        api_key="synthetic-unit-test-key",
        private_root=private,
        repository_root=repository,
        opener=cast(Any, _NoNetwork()),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=lambda: datetime(2026, 8, 20, 23, tzinfo=UTC),
    )


def _acquiring_client(root: Path, opener: _SyntheticOpener) -> MassiveHttpsClient:
    private = root / "private"
    repository = root / "repository"
    private.mkdir(exist_ok=True)
    repository.mkdir(exist_ok=True)
    clock = _Clock()
    return MassiveHttpsClient(
        api_key="synthetic-unit-test-key",
        private_root=private,
        repository_root=repository,
        opener=cast(Any, opener),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=lambda: datetime(2026, 8, 20, 23, tzinfo=UTC),
        maximum_attempts=1,
    )


def _exact_length_json(value: object, length: int) -> bytes:
    content = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")
    assert len(content) <= length
    return content + b" " * (length - len(content))


def _reserve_in_fresh_process(root: str, scope: str, results: Any) -> None:
    try:
        client = _massive_client(Path(root))
        MassiveDurableEmpiricalAuthority(client).reserve_acquisition(
            scope,
            generation_id=client.generation_id,
            probe_summary_digest="b" * 64,
        )
    except BaseException as error:
        results.put((type(error).__name__, str(error)))
    else:
        results.put(("SUCCESS", ""))


def test_durable_scope_reservation_survives_a_fresh_client_process_model(
    tmp_path: Path,
) -> None:
    first = _massive_client(tmp_path)
    scope = "a" * 64
    MassiveDurableEmpiricalAuthority(first).reserve_acquisition(
        scope,
        generation_id=first.generation_id,
        probe_summary_digest="b" * 64,
    )
    second = _massive_client(tmp_path)

    with pytest.raises(MassiveAcquisitionError, match="already consumed"):
        MassiveDurableEmpiricalAuthority(second).reserve_acquisition(
            scope,
            generation_id=second.generation_id,
            probe_summary_digest="c" * 64,
        )

    claim = tmp_path / "private" / "m7-empirical-authority-v1" / "scopes" / "aa" / scope
    assert (claim / "record.json").is_file()
    assert not any(path.is_symlink() for path in claim.parents if path != tmp_path.parent)


def test_empirical_tombstone_contains_generic_record_only(tmp_path: Path) -> None:
    client = _massive_client(tmp_path)
    authority = MassiveDurableEmpiricalAuthority(client)
    scope = "6" * 64
    authority.reserve_acquisition(
        scope,
        generation_id=client.generation_id,
        probe_summary_digest="7" * 64,
    )

    authority.tombstone_acquisition(scope, failure_digest="8" * 64)

    failure = (
        tmp_path / "private" / "m7-empirical-authority-v1" / "scopes" / "66" / scope / "failure"
    )
    assert tuple(path.name for path in failure.iterdir()) == ("record.json",)
    assert json.loads((failure / "record.json").read_bytes()) == {
        "acquisition_scope_identity": scope,
        "failure_digest": "8" * 64,
        "kind": "acquisition-failure-tombstone",
        "schema_version": 1,
    }
    assert not hasattr(authority, "publish_acquisition_diagnostic")
    assert not hasattr(client, "_persist_empirical_failure_diagnostic")
    assert not hasattr(client, "_empirical_failure_closure")


def test_durable_failure_commands_expose_no_transferable_closure(tmp_path: Path) -> None:
    client = _massive_client(tmp_path)
    authority = MassiveDurableEmpiricalAuthority(client)
    scope = "e" * 64
    authority.reserve_acquisition(
        scope,
        generation_id=client.generation_id,
        probe_summary_digest="f" * 64,
    )
    authority.tombstone_acquisition(scope, failure_digest="1" * 64)
    authority.abort_failed_generation()
    assert not hasattr(authority, "closure")
    assert not hasattr(authority, "receipt")
    assert not hasattr(MassivePrivateBulkAcquisition, "abort_current_generation")


def test_tombstoned_scope_remains_permanently_non_retryable(tmp_path: Path) -> None:
    client = _massive_client(tmp_path)
    authority = MassiveDurableEmpiricalAuthority(client)
    scope = "8" * 64
    authority.reserve_acquisition(
        scope,
        generation_id=client.generation_id,
        probe_summary_digest="a" * 64,
    )
    authority.tombstone_acquisition(scope, failure_digest="b" * 64)

    replacement = _massive_client(tmp_path)
    with pytest.raises(MassiveAcquisitionError, match="already consumed"):
        MassiveDurableEmpiricalAuthority(replacement).reserve_acquisition(
            scope,
            generation_id=replacement.generation_id,
            probe_summary_digest="c" * 64,
        )


@pytest.mark.parametrize("blocked_transition", ("raw-binding", "release", "terminal"))
def test_tombstoned_scope_blocks_every_downstream_durable_transition_before_io(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    blocked_transition: str,
) -> None:
    client = _massive_client(tmp_path)
    authority = MassiveDurableEmpiricalAuthority(client)
    scope = "1" * 64
    raw = "2" * 64
    authority.reserve_acquisition(
        scope,
        generation_id=client.generation_id,
        probe_summary_digest="3" * 64,
    )
    if blocked_transition in {"release", "terminal"}:
        authority.bind_raw_holdout(
            scope,
            raw,
            plan_digest="4" * 64,
            bundle_digest="5" * 64,
        )
    if blocked_transition == "terminal":
        authority.claim_release(raw, commitment_digest="6" * 64)

    authority.tombstone_acquisition(
        scope,
        failure_digest="7" * 64,
    )
    downstream_called = False

    def reject_downstream(*_: object, **__: object) -> Any:
        nonlocal downstream_called
        downstream_called = True
        raise AssertionError("tombstoned scope reached downstream durable I/O")

    if blocked_transition == "raw-binding":
        monkeypatch.setattr(MassiveHttpsClient, "_bind_empirical_raw_holdout", reject_downstream)
        forbidden = tmp_path / "private" / "m7-empirical-authority-v1" / "raw"
        with pytest.raises(MassiveAcquisitionError, match="tombstoned"):
            authority.bind_raw_holdout(
                scope,
                raw,
                plan_digest="4" * 64,
                bundle_digest="5" * 64,
            )
    elif blocked_transition == "release":
        monkeypatch.setattr(MassiveHttpsClient, "_claim_empirical_release", reject_downstream)
        forbidden = (
            tmp_path / "private" / "m7-empirical-authority-v1" / "raw" / raw[:2] / raw / "release"
        )
        with pytest.raises(MassiveAcquisitionError, match="tombstoned"):
            authority.claim_release(raw, commitment_digest="6" * 64)
    else:
        monkeypatch.setattr(MassiveHttpsClient, "_claim_empirical_terminal", reject_downstream)
        forbidden = (
            tmp_path / "private" / "m7-empirical-authority-v1" / "raw" / raw[:2] / raw / "terminal"
        )
        with pytest.raises(MassiveAcquisitionError, match="tombstoned"):
            authority.claim_terminal_attempt(
                raw,
                release_identity="8" * 64,
                release_receipt_digest="9" * 64,
            )

    assert not downstream_called
    assert not forbidden.exists()


def test_copied_failed_scope_binding_cannot_bypass_durable_tombstone_guard(
    tmp_path: Path,
) -> None:
    client = _massive_client(tmp_path)
    authority = MassiveDurableEmpiricalAuthority(client)
    scope = "a" * 64
    raw = "b" * 64
    authority.reserve_acquisition(
        scope,
        generation_id=client.generation_id,
        probe_summary_digest="c" * 64,
    )
    copied_live_binding = cast(_EmpiricalClaimBinding, authority._scope_binding)
    authority.tombstone_acquisition(
        scope,
        failure_digest="d" * 64,
    )
    with client.exclusive_bundle():
        copied_failed_binding = client._revalidate_empirical_claim_binding(
            copied_live_binding,
            entries=(*copied_live_binding.entries, "failure"),
        )

    with pytest.raises(MassiveAcquisitionError, match="tombstoned"):
        client._bind_empirical_raw_holdout(
            scope,
            raw,
            authority._record(
                "raw-holdout-binding",
                acquisition_scope_identity=scope,
                bundle_digest="e" * 64,
                plan_digest="f" * 64,
                raw_holdout_identity=raw,
            ),
            copied_failed_binding,
        )

    assert not (tmp_path / "private" / "m7-empirical-authority-v1" / "raw").exists()


@pytest.mark.parametrize(
    ("scenario", "expected_class", "expected_status"),
    (
        ("provider", EmpiricalFailureClass.PROVIDER_HTTP_STATUS_REJECTION, 418),
        (
            "retryable",
            EmpiricalFailureClass.RETRYABLE_PROVIDER_HTTP_STATUS_EXHAUSTED,
            503,
        ),
        ("semantic", EmpiricalFailureClass.RESPONSE_CONTRACT_VALIDATION, None),
        ("accounting", EmpiricalFailureClass.LOCAL_ACCOUNTING_PERSISTENCE, None),
        (
            "artifact",
            EmpiricalFailureClass.LOCAL_ARTIFACT_PERSISTENCE_OR_INTEGRITY,
            None,
        ),
    ),
)
def test_same_111_byte_real_acquisition_accounting_yields_distinct_failure_classes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    expected_class: EmpiricalFailureClass,
    expected_status: int | None,
) -> None:
    url = (
        "https://api.massive.com/v2/aggs/grouped/locale/us/market/stocks/2026-01-02?adjusted=false"
    )
    if scenario in {"provider", "retryable"}:
        status = 418 if scenario == "provider" else 503
        headers = Message()
        response: _SyntheticResponse | HTTPError = HTTPError(
            url,
            status,
            "private provider detail",
            headers,
            BytesIO(b"x" * 111),
        )
    else:
        status_value = "NOT_OK" if scenario == "semantic" else "OK"
        response = _SyntheticResponse(
            url,
            _exact_length_json(
                {"count": 0, "request_id": "safe-response", "results": [], "status": status_value},
                111,
            ),
        )
    client = _acquiring_client(tmp_path, _SyntheticOpener(response))
    state = _state(client)
    adapter = MassivePrivateBulkAcquisition(state)
    if scenario == "artifact":
        original_freeze = MassiveHttpsClient._freeze

        def fail_artifact(
            self: MassiveHttpsClient,
            request: HistoricalDataRequest,
            body: bytes,
            status_code: int,
        ) -> Any:
            if self is client and self.network_bytes == 111:
                raise OSError("private artifact persistence path")
            return original_freeze(self, request, body, status_code)

        monkeypatch.setattr(MassiveHttpsClient, "_freeze", fail_artifact)
    if scenario == "accounting":
        original_atomic_replace = MassiveHttpsClient._atomic_replace

        def fail_accounting(
            self: MassiveHttpsClient,
            target: Path,
            content: bytes,
        ) -> None:
            original_atomic_replace(self, target, content)
            if (
                self is client
                and target.name == "acquisition-metrics.json"
                and self.network_bytes == 111
            ):
                raise OSError("private accounting persistence path")

        monkeypatch.setattr(MassiveHttpsClient, "_atomic_replace", fail_accounting)

    request = HistoricalDataRequest(
        "/v2/aggs/grouped/locale/us/market/stocks/2026-01-02",
        (("adjusted", "false"),),
    )

    def acquire_real_page() -> None:
        with _grouped_liquidity_operation(state.failure_coordinator):
            adapter._pages(request, AcquisitionBudget())

    with pytest.raises(_EmpiricalFailureCaptured) as captured:
        _empirical_boundary(state.failure_coordinator, acquire_real_page)

    assert client.network_bytes == 111
    persisted = json.loads(
        (client._private_root / "state" / "acquisition-metrics.json").read_bytes()
    )
    assert persisted["network_bytes"] == 111
    assert not hasattr(captured.value, "diagnostic")
    diagnostic = state.failure_coordinator._close_failure(failure_digest="f" * 64)
    assert diagnostic.failure_class == empirical_failure_class_literal(expected_class)
    assert diagnostic.http_status == expected_status


def test_transport_wrapper_and_local_oserror_are_not_conflated() -> None:
    transport = _classify_massive_empirical_failure(
        _MassiveTransportError("socket secret"), _SELECTED_MINUTES_OPERATION
    )
    persistence = _classify_massive_empirical_failure(
        OSError("/private/secret path"), _SELECTED_MINUTES_OPERATION
    )

    assert transport.failure_class == "transport-failure"
    assert persistence.failure_class == "local-artifact-persistence-or-integrity"


def test_split_and_dividend_provider_action_ids_are_globally_unique() -> None:
    state = _state(_Client())

    def combine_collision() -> None:
        with _selected_finalization_operation(state.failure_coordinator):
            _combine_global_actions(
                ({"_kind": "split", "id": "shared-provider-action-id"},),
                ({"_kind": "cash_dividend", "id": "shared-provider-action-id"},),
            )

    with pytest.raises(_EmpiricalFailureCaptured) as captured:
        _empirical_boundary(state.failure_coordinator, combine_collision)

    assert not hasattr(captured.value, "diagnostic")
    assert state.failure_coordinator._close_failure(
        failure_digest="f" * 64
    ) == EmpiricalFailureDiagnostic(
        EmpiricalFailureClass.RESPONSE_CONTRACT_VALIDATION,
        EmpiricalFailurePhase.SELECTED_ACQUISITION,
        EmpiricalFailureOperation.SELECTED_FINALIZATION,
    )
    assert captured.value.__cause__ is None
    assert captured.value.__context__ is None


@pytest.mark.parametrize(
    ("wrapper", "phase", "operation"),
    (
        (
            _acquisition_control_operation,
            EmpiricalFailurePhase.ACQUISITION_CONTROL,
            EmpiricalFailureOperation.CONTROL,
        ),
        (
            _session0_membership_operation,
            EmpiricalFailurePhase.SELECTION,
            EmpiricalFailureOperation.SESSION0_MEMBERSHIP,
        ),
        (
            _session0_benchmark_operation,
            EmpiricalFailurePhase.SELECTION,
            EmpiricalFailureOperation.SESSION0_BENCHMARK,
        ),
        (
            _grouped_liquidity_operation,
            EmpiricalFailurePhase.SELECTION,
            EmpiricalFailureOperation.GROUPED_LIQUIDITY,
        ),
        (
            _selection_finalization_operation,
            EmpiricalFailurePhase.SELECTION,
            EmpiricalFailureOperation.SELECTION_FINALIZATION,
        ),
        (
            _selected_calendar_operation,
            EmpiricalFailurePhase.SELECTED_ACQUISITION,
            EmpiricalFailureOperation.SELECTED_CALENDAR,
        ),
        (
            _selected_ticker_events_operation,
            EmpiricalFailurePhase.SELECTED_ACQUISITION,
            EmpiricalFailureOperation.SELECTED_TICKER_EVENTS,
        ),
        (
            _selected_splits_operation,
            EmpiricalFailurePhase.SELECTED_ACQUISITION,
            EmpiricalFailureOperation.SELECTED_SPLITS,
        ),
        (
            _selected_dividends_operation,
            EmpiricalFailurePhase.SELECTED_ACQUISITION,
            EmpiricalFailureOperation.SELECTED_DIVIDENDS,
        ),
        (
            _selected_minutes_operation,
            EmpiricalFailurePhase.SELECTED_ACQUISITION,
            EmpiricalFailureOperation.SELECTED_MINUTES,
        ),
        (
            _selected_finalization_operation,
            EmpiricalFailurePhase.SELECTED_ACQUISITION,
            EmpiricalFailureOperation.SELECTED_FINALIZATION,
        ),
    ),
)
def test_every_empirical_operation_wrapper_destroys_hostile_exception_context(
    wrapper: Any,
    phase: EmpiricalFailurePhase,
    operation: EmpiricalFailureOperation,
) -> None:
    hostile = "MASSIVE_API_KEY=secret /private/TICKER/FIGI request-id payload"
    state = _state(_Client())

    def raise_hostile() -> None:
        with wrapper(state.failure_coordinator):
            raise _MassiveResponseContractError(hostile)

    with pytest.raises(_EmpiricalFailureCaptured) as captured:
        _empirical_boundary(state.failure_coordinator, raise_hostile)

    failure = captured.value
    assert failure.__cause__ is None
    assert failure.__context__ is None
    assert not hasattr(failure, "diagnostic")
    assert hostile not in str(failure)
    diagnostic = state.failure_coordinator._close_failure(failure_digest="f" * 64)
    assert diagnostic.phase == empirical_failure_phase_literal(phase)
    assert diagnostic.operation == empirical_failure_operation_literal(operation)
    assert hostile not in repr(diagnostic.as_dict())


def test_post_closure_failure_reaches_current_run_reject_and_generic_tombstone_only(
    tmp_path: Path,
) -> None:
    client = _massive_client(tmp_path)
    horizon = FrozenProbeHorizon(
        client.generation_id,
        CALENDAR_VERSION,
        _STARTED,
        completed_xnys_sessions(_STARTED.value),
    )
    binding = _EmpiricalProbeBinding(horizon, "2" * 64, AcquisitionBudget())
    hostile = (
        "ticker=SECRET FIGI=BBGPRIVATE https://private/endpoint request-id=ordinal-7 "
        "payload=credential"
    )

    class ClassifiedFailureBulk(MassivePrivateBulkAcquisition):
        def _admission(self, plan: SelectionAcquisitionPlan) -> _EmpiricalProbeBinding:
            assert plan.generation_id == binding.horizon.generation_id
            return binding

        def _pages(
            self,
            first: HistoricalDataRequest,
            budget: AcquisitionBudget,
            *,
            maximum_pages: int | None = None,
        ) -> tuple[_ProviderPage, ...]:
            del first, budget, maximum_pages
            raise _MassiveResponseContractError(hostile)

    class ForbiddenHoldout:
        def register_pre_holdout(self, commitment_bytes: bytes) -> bytes:
            del commitment_bytes
            raise AssertionError("failed acquisition reached holdout registration")

        def claim_holdout_once(self, commitment_bytes: bytes) -> bytes:
            del commitment_bytes
            raise AssertionError("failed acquisition reached holdout release")

    class ForbiddenLean:
        def execute(self, case_bytes: bytes) -> bytes:
            del case_bytes
            raise AssertionError("failed acquisition reached LEAN")

    diagnostic = EmpiricalFailureDiagnostic(
        EmpiricalFailureClass.RESPONSE_CONTRACT_VALIDATION,
        EmpiricalFailurePhase.SELECTION,
        EmpiricalFailureOperation.SESSION0_MEMBERSHIP,
    )
    authority = MassiveDurableEmpiricalAuthority(client)
    coordinator = _EmpiricalFailureClosureCoordinator(
        authority,
        _classify_massive_empirical_failure,
    )
    service = _compose_deferred_real_data_validation(
        ClassifiedFailureBulk(_PrivateState(client, binding, coordinator)),
        ForbiddenHoldout(),
        ForbiddenLean(),
        authority,
        coordinator,
        frozen_horizon=horizon,
        probe_summary_digest=binding.summary_digest,
    )
    controller = _compose_empirical_run_controller(
        service,
        generation_id=horizon.generation_id,
        probe_summary_digest=binding.summary_digest,
        budget=binding.budget,
    )

    result = controller.run()

    assert result.outcome is PrivateValidationOutcome.REJECT
    assert result.blocker == "pre-release validation failed closed"
    assert result.failure_diagnostic == diagnostic
    assert result.as_dict() == {
        "blocker": "pre-release validation failed closed",
        "failure_class": "response-contract-validation",
        "http_status": None,
        "operation": "session0-membership",
        "outcome": "REJECT",
        "phase": "selection",
        "schema_version": 1,
        "terminal": None,
        "trading_enabled": False,
    }
    scope_directories = tuple(
        (tmp_path / "private" / "m7-empirical-authority-v1" / "scopes").glob("*/*")
    )
    assert len(scope_directories) == 1
    failure = scope_directories[0] / "failure"
    assert tuple(path.name for path in failure.iterdir()) == ("record.json",)
    assert json.loads((failure / "record.json").read_bytes())["kind"] == (
        "acquisition-failure-tombstone"
    )
    assert not (tmp_path / "private" / "m7-empirical-authority-v1" / "raw").exists()
    assert hostile not in repr(result.as_dict())


def test_scope_reservation_survives_the_claiming_process_exit(tmp_path: Path) -> None:
    context = get_context("spawn")
    results = context.Queue()
    scope = "c" * 64
    process = context.Process(
        target=_reserve_in_fresh_process,
        args=(str(tmp_path), scope, results),
    )
    process.start()
    process.join(timeout=20)

    assert process.exitcode == 0
    assert results.get(timeout=5) == ("SUCCESS", "")
    replacement = _massive_client(tmp_path)
    with pytest.raises(MassiveAcquisitionError, match="already consumed"):
        MassiveDurableEmpiricalAuthority(replacement).reserve_acquisition(
            scope,
            generation_id=replacement.generation_id,
            probe_summary_digest="d" * 64,
        )


def test_ambiguous_scope_publication_leaves_a_permanent_crash_tombstone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _massive_client(tmp_path)
    original = MassiveHttpsClient._publish_claim_record
    failed = False

    def fail_after_link(descriptor: int, name: str, content: bytes) -> None:
        nonlocal failed
        original(descriptor, name, content)
        if name == "record.json" and not failed:
            failed = True
            raise OSError("synthetic post-link durability ambiguity")

    monkeypatch.setattr(
        MassiveHttpsClient,
        "_publish_claim_record",
        staticmethod(fail_after_link),
    )
    with pytest.raises(OSError, match="ambiguity"):
        MassiveDurableEmpiricalAuthority(first).reserve_acquisition(
            "d" * 64,
            generation_id=first.generation_id,
            probe_summary_digest="e" * 64,
        )
    second = _massive_client(tmp_path)
    with pytest.raises(MassiveAcquisitionError, match="already consumed"):
        MassiveDurableEmpiricalAuthority(second).reserve_acquisition(
            "d" * 64,
            generation_id=second.generation_id,
            probe_summary_digest="f" * 64,
        )


def test_empirical_claim_rejects_displaced_canonical_root_before_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _massive_client(tmp_path)
    private = tmp_path / "private"
    displaced = tmp_path / "private-displaced"
    original = MassiveHttpsClient._publish_claim_record
    rebound = False

    def displace_after_record(descriptor: int, name: str, content: bytes) -> None:
        nonlocal rebound
        original(descriptor, name, content)
        if name == "record.json" and not rebound:
            rebound = True
            private.replace(displaced)
            shutil.copytree(displaced, private)

    monkeypatch.setattr(
        MassiveHttpsClient,
        "_publish_claim_record",
        staticmethod(displace_after_record),
    )

    with pytest.raises(MassiveResponseDriftError, match=r"root|canonical|binding"):
        MassiveDurableEmpiricalAuthority(client).reserve_acquisition(
            "f" * 64,
            generation_id=client.generation_id,
            probe_summary_digest="e" * 64,
        )

    assert rebound
    assert (displaced / "m7-empirical-authority-v1" / "scopes" / "ff" / ("f" * 64)).is_dir()


def test_empirical_claim_rejects_same_inode_record_mutation_before_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _massive_client(tmp_path)
    original = MassiveHttpsClient._read_bound_regular_at
    corrupted = False

    def corrupt_after_record_read(
        self: MassiveHttpsClient, parent_descriptor: int, name: str
    ) -> _PrivateFileRead:
        nonlocal corrupted
        result = original(self, parent_descriptor, name)
        if name == "record.json" and not corrupted:
            corrupted = True
            descriptor = os.open(name, os.O_WRONLY, dir_fd=parent_descriptor)
            try:
                os.ftruncate(descriptor, 0)
                os.write(descriptor, b"X" * len(result.content))
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        return result

    monkeypatch.setattr(MassiveHttpsClient, "_read_bound_regular_at", corrupt_after_record_read)

    with pytest.raises(MassiveResponseDriftError, match=r"record|verification|binding"):
        MassiveDurableEmpiricalAuthority(client).reserve_acquisition(
            "0" * 64,
            generation_id=client.generation_id,
            probe_summary_digest="1" * 64,
        )

    assert corrupted


def test_raw_binding_rejects_scope_substitution_between_its_two_claims(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _massive_client(tmp_path)
    authority = MassiveDurableEmpiricalAuthority(client)
    scope = "2" * 64
    raw = "3" * 64
    authority.reserve_acquisition(
        scope,
        generation_id=client.generation_id,
        probe_summary_digest="4" * 64,
    )
    scope_path = tmp_path / "private" / "m7-empirical-authority-v1" / "scopes" / "22" / scope
    displaced = scope_path.with_name(f"{scope}-displaced")
    original = MassiveHttpsClient._create_empirical_claim_directory
    replaced = False

    def replace_scope_after_raw_claim(
        self: MassiveHttpsClient,
        *,
        parent_components: tuple[str, ...],
        claim_name: str,
        content: bytes,
        expected_parent: _EmpiricalClaimBinding | None = None,
    ) -> _EmpiricalClaimBinding:
        nonlocal replaced
        result = original(
            self,
            parent_components=parent_components,
            claim_name=claim_name,
            content=content,
            expected_parent=expected_parent,
        )
        if claim_name == raw and not replaced:
            replaced = True
            scope_path.replace(displaced)
            shutil.copytree(displaced, scope_path)
        return result

    monkeypatch.setattr(
        MassiveHttpsClient,
        "_create_empirical_claim_directory",
        replace_scope_after_raw_claim,
    )

    with pytest.raises(MassiveResponseDriftError, match=r"inode|binding|canonical"):
        authority.bind_raw_holdout(
            scope,
            raw,
            plan_digest="5" * 64,
            bundle_digest="6" * 64,
        )

    assert replaced
    assert not (scope_path / "raw-binding").exists()


def test_release_rejects_substituted_raw_prerequisite(
    tmp_path: Path,
) -> None:
    client = _massive_client(tmp_path)
    authority = MassiveDurableEmpiricalAuthority(client)
    scope = "7" * 64
    raw = "8" * 64
    authority.reserve_acquisition(
        scope,
        generation_id=client.generation_id,
        probe_summary_digest="9" * 64,
    )
    authority.bind_raw_holdout(
        scope,
        raw,
        plan_digest="a" * 64,
        bundle_digest="b" * 64,
    )
    raw_path = tmp_path / "private" / "m7-empirical-authority-v1" / "raw" / "88" / raw
    displaced = raw_path.with_name(f"{raw}-displaced")
    raw_path.replace(displaced)
    shutil.copytree(displaced, raw_path)

    with pytest.raises(MassiveResponseDriftError, match=r"inode|binding|canonical"):
        authority.claim_release(raw, commitment_digest="c" * 64)

    assert not (raw_path / "release").exists()


@pytest.mark.parametrize("prerequisite", ["scope", "scope-raw"])
def test_release_lease_retains_every_scope_prerequisite(
    tmp_path: Path,
    prerequisite: str,
) -> None:
    client = _massive_client(tmp_path)
    authority = MassiveDurableEmpiricalAuthority(client)
    scope = "4" * 64
    raw = "5" * 64
    authority.reserve_acquisition(
        scope,
        generation_id=client.generation_id,
        probe_summary_digest="6" * 64,
    )
    authority.bind_raw_holdout(
        scope,
        raw,
        plan_digest="7" * 64,
        bundle_digest="8" * 64,
    )
    scope_path = tmp_path / "private" / "m7-empirical-authority-v1" / "scopes" / "44" / scope
    target = scope_path if prerequisite == "scope" else scope_path / "raw-binding"
    displaced = target.with_name(f"{target.name}-displaced")
    target.replace(displaced)
    shutil.copytree(displaced, target)

    with pytest.raises(MassiveResponseDriftError, match=r"inode|binding|canonical"):
        authority.claim_release(raw, commitment_digest="9" * 64)

    raw_path = tmp_path / "private" / "m7-empirical-authority-v1" / "raw" / "55" / raw
    assert not (raw_path / "release").exists()
    assert not authority._release_claimed


def test_empirical_transition_rechecks_generation_open_after_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _massive_client(tmp_path)
    original = MassiveHttpsClient._create_empirical_claim_directory
    invalidated = False

    def invalidate_after_claim(
        self: MassiveHttpsClient,
        *,
        parent_components: tuple[str, ...],
        claim_name: str,
        content: bytes,
        expected_parent: _EmpiricalClaimBinding | None = None,
    ) -> _EmpiricalClaimBinding:
        nonlocal invalidated
        result = original(
            self,
            parent_components=parent_components,
            claim_name=claim_name,
            content=content,
            expected_parent=expected_parent,
        )
        if not invalidated:
            invalidated = True
            (self._private_root / "state" / "generation-tombstone.json").write_bytes(b"{}")
        return result

    monkeypatch.setattr(
        MassiveHttpsClient,
        "_create_empirical_claim_directory",
        invalidate_after_claim,
    )

    with pytest.raises(MassiveResponseDriftError, match="permanently invalid"):
        MassiveDurableEmpiricalAuthority(client).reserve_acquisition(
            "d" * 64,
            generation_id=client.generation_id,
            probe_summary_digest="e" * 64,
        )

    assert invalidated


def test_empirical_claim_reopens_canonical_path_after_final_ancestry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _massive_client(tmp_path)
    scope = "f" * 64
    claim = tmp_path / "private" / "m7-empirical-authority-v1" / "scopes" / "ff" / scope
    displaced = claim.with_name(f"{scope}-displaced")
    original = MassiveHttpsClient._bundle_ancestry_binding
    replaced = False

    def replace_claim_during_ancestry(self: MassiveHttpsClient) -> object:
        nonlocal replaced
        result = original(self)
        if claim.exists() and not replaced:
            replaced = True
            claim.replace(displaced)
            shutil.copytree(displaced, claim)
        return result

    monkeypatch.setattr(
        MassiveHttpsClient,
        "_bundle_ancestry_binding",
        replace_claim_during_ancestry,
    )

    with pytest.raises(MassiveResponseDriftError, match=r"inode|binding|canonical"):
        MassiveDurableEmpiricalAuthority(client).reserve_acquisition(
            scope,
            generation_id=client.generation_id,
            probe_summary_digest="0" * 64,
        )

    assert replaced


def test_empirical_final_lease_rejects_claim_rebinding_after_record_content_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _massive_client(tmp_path)
    authority = MassiveDurableEmpiricalAuthority(client)
    scope = "a" * 64
    claim = tmp_path / "private" / "m7-empirical-authority-v1" / "scopes" / "aa" / scope
    displaced = claim.with_name(f"{scope}-final-displaced")
    original = MassiveHttpsClient._open_final_boundary_file
    rebound = False

    def rebind_after_record_content(
        self: MassiveHttpsClient, parent_descriptor: int, expected: Any
    ) -> Any:
        nonlocal rebound
        result = original(self, parent_descriptor, expected)
        if expected.label == "durable empirical claim record" and not rebound:
            rebound = True
            claim.replace(displaced)
            shutil.copytree(displaced, claim)
        return result

    monkeypatch.setattr(
        MassiveHttpsClient, "_open_final_boundary_file", rebind_after_record_content
    )

    with pytest.raises(MassiveResponseDriftError, match=r"canonical|binding|ancestry"):
        authority.reserve_acquisition(
            scope,
            generation_id=client.generation_id,
            probe_summary_digest="b" * 64,
        )

    assert rebound
    assert authority._reserved_scope is None
    assert authority._scope_binding is None


def test_empirical_transition_rejects_invalidation_during_final_ancestry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _massive_client(tmp_path)
    original_create = MassiveHttpsClient._create_empirical_claim_directory
    original_ancestry = MassiveHttpsClient._bundle_ancestry_binding
    armed = False
    invalidated = False

    def arm_after_claim(
        self: MassiveHttpsClient,
        *,
        parent_components: tuple[str, ...],
        claim_name: str,
        content: bytes,
        expected_parent: _EmpiricalClaimBinding | None = None,
    ) -> _EmpiricalClaimBinding:
        nonlocal armed
        result = original_create(
            self,
            parent_components=parent_components,
            claim_name=claim_name,
            content=content,
            expected_parent=expected_parent,
        )
        armed = True
        return result

    def invalidate_during_ancestry(self: MassiveHttpsClient) -> object:
        nonlocal invalidated
        result = original_ancestry(self)
        if armed and not invalidated:
            invalidated = True
            (self._private_root / "state" / "generation-tombstone.json").write_bytes(b"{}")
        return result

    monkeypatch.setattr(MassiveHttpsClient, "_create_empirical_claim_directory", arm_after_claim)
    monkeypatch.setattr(MassiveHttpsClient, "_bundle_ancestry_binding", invalidate_during_ancestry)

    with pytest.raises(MassiveResponseDriftError, match="permanently invalid"):
        MassiveDurableEmpiricalAuthority(client).reserve_acquisition(
            "1" * 64,
            generation_id=client.generation_id,
            probe_summary_digest="2" * 64,
        )

    assert invalidated


def test_raw_release_and_terminal_claims_are_create_once_and_non_resettable(
    tmp_path: Path,
) -> None:
    client = _massive_client(tmp_path)
    authority = MassiveDurableEmpiricalAuthority(client)
    scope = "1" * 64
    raw = "2" * 64
    authority.reserve_acquisition(
        scope,
        generation_id=client.generation_id,
        probe_summary_digest="3" * 64,
    )
    authority.bind_raw_holdout(
        scope,
        raw,
        plan_digest="4" * 64,
        bundle_digest="5" * 64,
    )
    authority.claim_release(raw, commitment_digest="6" * 64)
    authority.claim_terminal_attempt(
        raw,
        release_identity="7" * 64,
        release_receipt_digest="8" * 64,
    )

    raw_root = tmp_path / "private" / "m7-empirical-authority-v1" / "raw" / "22" / raw
    assert (raw_root / "record.json").is_file()
    assert (raw_root / "release" / "record.json").is_file()
    assert (raw_root / "terminal" / "record.json").is_file()
    assert not any(hasattr(authority, name) for name in ("delete", "reset", "resume", "adopt"))
    with pytest.raises(MassiveAcquisitionError, match="already consumed"):
        authority.claim_release(raw, commitment_digest="6" * 64)
    with pytest.raises(MassiveAcquisitionError, match="already consumed"):
        authority.claim_terminal_attempt(
            raw,
            release_identity="7" * 64,
            release_receipt_digest="8" * 64,
        )
    replacement = MassiveDurableEmpiricalAuthority(_massive_client(tmp_path))
    with pytest.raises(MassiveAcquisitionError, match="already consumed"):
        replacement.claim_release(raw, commitment_digest="6" * 64)
    with pytest.raises(MassiveAcquisitionError, match="already consumed"):
        replacement.claim_terminal_attempt(
            raw,
            release_identity="7" * 64,
            release_receipt_digest="8" * 64,
        )
    replacement_client = _massive_client(tmp_path)
    with pytest.raises(MassiveAcquisitionError, match="already consumed"):
        replacement_client._claim_empirical_release(raw, b'{"replacement":true}')
    with pytest.raises(MassiveAcquisitionError, match="already consumed"):
        replacement_client._claim_empirical_terminal(raw, b'{"replacement":true}')


def test_one_raw_identity_cannot_bind_two_durable_scopes(tmp_path: Path) -> None:
    first_client = _massive_client(tmp_path)
    first = MassiveDurableEmpiricalAuthority(first_client)
    first.reserve_acquisition(
        "9" * 64,
        generation_id=first_client.generation_id,
        probe_summary_digest="a" * 64,
    )
    first.bind_raw_holdout(
        "9" * 64,
        "b" * 64,
        plan_digest="c" * 64,
        bundle_digest="d" * 64,
    )
    second_client = _massive_client(tmp_path)
    second = MassiveDurableEmpiricalAuthority(second_client)
    second.reserve_acquisition(
        "e" * 64,
        generation_id=second_client.generation_id,
        probe_summary_digest="f" * 64,
    )

    with pytest.raises(MassiveAcquisitionError, match="already consumed"):
        second.bind_raw_holdout(
            "e" * 64,
            "b" * 64,
            plan_digest="0" * 64,
            bundle_digest="1" * 64,
        )


def test_generic_writer_cannot_bypass_typed_empirical_artifact_authority(
    tmp_path: Path,
) -> None:
    client = _massive_client(tmp_path)

    with pytest.raises(MassiveAcquisitionError, match="reserved"):
        client.write_private_json(
            "empirical/selection/000.json",
            {"substituted": True},
            replace=False,
        )


def test_typed_empirical_artifact_is_create_once_and_never_replaced(tmp_path: Path) -> None:
    client = _massive_client(tmp_path)
    relative, original = client._persist_empirical_artifact(
        phase="selection",
        sequence=0,
        semantic_label="selection:dated-membership",
        value={"identity": "first"},
    )

    with pytest.raises(MassiveAcquisitionError):
        client._persist_empirical_artifact(
            phase="selection",
            sequence=0,
            semantic_label="selection:dated-membership",
            value={"identity": "substituted"},
        )

    assert relative == "empirical/selection/000.json"
    with client.exclusive_bundle():
        assert client._read_private_bytes(relative) == original


def test_provider_decimal_transport_never_constructs_authority_from_binary_float() -> None:
    payload = _provider_json(b'{"price":0.100000000000000005,"volume":9007199254740993}')

    assert payload["price"] == Decimal("0.100000000000000005")
    assert payload["volume"] == 9_007_199_254_740_993
    for field in (
        "price",
        "volume",
        "split_from",
        "split_to",
        "cash_amount",
        "performance",
        "ranking",
        "reconciliation",
    ):
        with pytest.raises(Exception, match="provider number"):
            _provider_decimal(0.1, field=field)


def test_massive_private_exclusion_reason_remains_exact() -> None:
    assert MISSING_COMPOSITE_FIGI_REASON == "missing_composite_figi"


def test_corporate_action_economics_remain_exact_and_provider_ids_are_canonicalized() -> None:
    adapter = MassivePrivateBulkAcquisition(_state(_Client()))
    stable_id = _neutral_id("stable-id")
    artifact = RawArtifactIdentity(f"selected:actions:{stable_id}", "a" * 64, 1)
    session_date = _HORIZON.sessions[10].session_date.isoformat()
    sources = adapter._action_sources(
        stable_id,
        artifact,
        [
            {
                "_kind": "split",
                "execution_date": session_date,
                "id": "PROVIDER/SPLIT/IDENTITY",
                "split_from": Decimal("3"),
                "split_to": Decimal("7"),
            },
            {
                "_kind": "cash_dividend",
                "cash_amount": Decimal("0.100000000000000005"),
                "currency": "USD",
                "ex_dividend_date": session_date,
                "id": "PROVIDER/DIVIDEND/IDENTITY",
            },
        ],
    )

    assert sources[0].action_type is CorporateActionType.SPLIT
    assert sources[0].split_ratio == Decimal("7") / Decimal("3")
    assert sources[1].cash_amount_per_share == Decimal("0.100000000000000005")
    assert all(len(value.action_id) == 64 and value.action_id.islower() for value in sources)

    with pytest.raises(Exception, match="provider number"):
        adapter._action_sources(
            stable_id,
            artifact,
            [
                {
                    "_kind": "cash_dividend",
                    "cash_amount": 0.1,
                    "currency": "USD",
                    "ex_dividend_date": session_date,
                    "id": "FLOAT-CONTAMINATION",
                }
            ],
        )

    with pytest.raises(Exception, match="currency"):
        adapter._action_sources(
            stable_id,
            artifact,
            [
                {
                    "_kind": "cash_dividend",
                    "cash_amount": Decimal("0.10"),
                    "currency": "EUR",
                    "ex_dividend_date": session_date,
                    "id": "NON-USD-DIVIDEND",
                }
            ],
        )


def test_full_provider_page_without_cursor_fails_as_incomplete_pagination() -> None:
    payload: dict[str, object] = {
        "count": 1000,
        "request_id": "synthetic-page",
        "results": [{} for _ in range(1000)],
        "status": "OK",
    }
    page = _ProviderPage(cast(Any, object()), cast(Any, object()), payload, "synthetic-page")

    with pytest.raises(Exception, match="incomplete pagination"):
        MassivePrivateBulkAcquisition._counted_results(
            page,
            label="synthetic actions",
            v2_counts=False,
            page_limit=1000,
        )


def test_minute_decoder_rejects_non_session_dates_inside_the_calendar_range() -> None:
    adapter = MassivePrivateBulkAcquisition(_state(_Client()))
    sessions = _HORIZON.sessions
    first_index, last_index = next(
        (left.index, right.index)
        for left, right in pairwise(sessions)
        if (right.session_date - left.session_date).days > 1
    )
    non_session = sessions[first_index].session_date + timedelta(days=1)
    timestamp = int(
        datetime(
            non_session.year,
            non_session.month,
            non_session.day,
            16,
            tzinfo=UTC,
        ).timestamp()
        * 1000
    )
    payload: dict[str, object] = {
        "adjusted": False,
        "count": 1,
        "queryCount": 1,
        "request_id": "non-session-minute",
        "results": [
            {
                "c": Decimal("10"),
                "h": Decimal("10"),
                "l": Decimal("10"),
                "o": Decimal("10"),
                "t": timestamp,
                "v": 1000,
            }
        ],
        "resultsCount": 1,
        "status": "OK",
        "ticker": "AAA",
    }
    page = _ProviderPage(cast(Any, object()), cast(Any, object()), payload, "non-session-minute")

    with pytest.raises(Exception, match="escaped its request range"):
        adapter._minute_values(
            (page,),
            ticker="AAA",
            first_session=first_index,
            last_session=last_index,
        )


def test_ticker_event_pages_require_full_continuations_and_strict_date_order() -> None:
    composite_figi = _membership_figi(0)

    def event(event_date: str, ticker: str) -> dict[str, object]:
        return {
            "date": event_date,
            "ticker_change": {"ticker": ticker},
            "type": "ticker_change",
        }

    def page(
        events: list[dict[str, object]],
        response_id: str,
        *,
        continued: bool = False,
        cursor: str | None = None,
        request_identity: str = composite_figi,
        response_identity: str = composite_figi,
    ) -> _ProviderPage:
        payload: dict[str, object] = {
            "request_id": response_id,
            "results": {
                "cik": "0000000001",
                "composite_figi": response_identity,
                "events": events,
                "name": "Synthetic issuer",
            },
            "status": "OK",
        }
        if continued:
            payload["next_url"] = "https://api.massive.com/vX/reference/tickers/AAA/events?cursor=x"
        return _ProviderPage(
            HistoricalDataRequest(
                f"/vX/reference/tickers/{request_identity}/events",
                (("cursor", cursor),) if cursor is not None else (("types", "ticker_change"),),
            ),
            cast(Any, object()),
            payload,
            response_id,
        )

    assert (
        MassivePrivateBulkAcquisition._event_values(
            (page([], "empty"),), expected_composite_figi=composite_figi
        )
        == ()
    )

    with pytest.raises(Exception, match="unsafe or missing ticker"):
        MassivePrivateBulkAcquisition._event_values(
            (page([event("2025-01-02", "EVIL/SEGMENT")], "unsafe-ticker"),),
            expected_composite_figi=composite_figi,
        )

    with pytest.raises(Exception, match="truncated continuation"):
        MassivePrivateBulkAcquisition._event_values(
            (page([event("2025-01-02", "BBB")], "one", continued=True),),
            expected_composite_figi=composite_figi,
        )
    with pytest.raises(Exception, match="duplicate, conflicting, or malformed"):
        MassivePrivateBulkAcquisition._event_values(
            (
                page([event("2025-01-03", "CCC")], "one"),
                page([event("2025-01-02", "BBB")], "two", cursor="x"),
            ),
            expected_composite_figi=composite_figi,
        )

    first_events = [
        event(
            (datetime(2020, 1, 1, tzinfo=UTC) + timedelta(days=index)).date().isoformat(),
            f"T{index}",
        )
        for index in range(1000)
    ]
    continued_values = MassivePrivateBulkAcquisition._event_values(
        (
            page(first_events, "first", continued=True),
            page([event("2022-09-27", "T1000")], "second", cursor="x"),
        ),
        expected_composite_figi=composite_figi,
    )
    assert len(continued_values) == 1001

    with pytest.raises(Exception, match="stable-identity request scope"):
        MassivePrivateBulkAcquisition._event_values(
            (
                page(first_events, "first", continued=True),
                page(
                    [event("2022-09-27", "T1000")],
                    "second",
                    cursor="x",
                    request_identity=_membership_figi(1),
                ),
            ),
            expected_composite_figi=composite_figi,
        )

    with pytest.raises(Exception, match="result envelope"):
        MassivePrivateBulkAcquisition._event_values(
            (
                page(first_events, "first", continued=True),
                page(
                    [event("2022-09-27", "T1000")],
                    "second",
                    cursor="x",
                    response_identity=_membership_figi(1),
                ),
            ),
            expected_composite_figi=composite_figi,
        )


def test_ticker_event_pages_reject_every_malformed_envelope_field() -> None:
    composite_figi = _membership_figi(0)
    request = HistoricalDataRequest(
        f"/vX/reference/tickers/{composite_figi}/events",
        (("types", "ticker_change"),),
    )
    exact_results: dict[str, object] = {
        "cik": "0000000001",
        "composite_figi": composite_figi,
        "events": [],
        "name": "Synthetic issuer",
    }
    missing_name = exact_results.copy()
    del missing_name["name"]
    malformed_results = (
        {**exact_results, "composite_figi": _membership_figi(1)},
        {**exact_results, "unexpected": "metadata"},
        missing_name,
        {**exact_results, "cik": "not-digits"},
        {**exact_results, "name": ""},
        {**exact_results, "events": {}},
    )
    cases = (
        *((request, results) for results in malformed_results),
        (
            HistoricalDataRequest(
                "/vX/reference/tickers/not-a-stable-identity/events",
                (("types", "ticker_change"),),
            ),
            exact_results,
        ),
    )

    for page_request, results in cases:
        page = _ProviderPage(
            page_request,
            cast(Any, object()),
            {"request_id": "one", "results": results, "status": "OK"},
            "one",
        )
        with pytest.raises(MassiveResponseDriftError, match="ticker-event"):
            MassivePrivateBulkAcquisition._event_values(
                (page,), expected_composite_figi=composite_figi
            )


class _TickerEventSequenceClient(_Client):
    @staticmethod
    def _scoped_pagination_request(
        value: str, original: HistoricalDataRequest
    ) -> HistoricalDataRequest:
        if value != f"https://api.massive.com{original.path}?cursor=next":
            raise AssertionError("unexpected synthetic ticker-event continuation")
        return HistoricalDataRequest(original.path, (("cursor", "next"),))


class _TickerEventSequenceAdapter(MassivePrivateBulkAcquisition):
    def __init__(self, responses: list[object]) -> None:
        super().__init__(_state(_TickerEventSequenceClient()))
        self.responses = responses
        self.requests: list[HistoricalDataRequest] = []

    def _acquire_ticker_events(
        self,
        request: HistoricalDataRequest,
        budget: AcquisitionBudget,
        *,
        expected_composite_figi: str,
    ) -> Any:
        del budget, expected_composite_figi
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response

        class Acquired:
            artifact = cast(Any, object())
            body = cast(bytes, response)

        return Acquired()


def _ticker_event_page_body(
    composite_figi: str | None,
    *,
    status: str = "OK",
    next_url: str | None = None,
) -> bytes:
    results: dict[str, object] = {
        "cik": "0000000001",
        "events": [],
        "name": "Synthetic issuer",
    }
    if composite_figi is not None:
        results["composite_figi"] = composite_figi
    payload: dict[str, object] = {
        "request_id": "synthetic-response",
        "results": results,
        "status": status,
    }
    if next_url is not None:
        payload["next_url"] = next_url
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")


def _bound_ticker_event_status_error(
    composite_figi: str,
    status: int,
    *,
    request_attempt: int = 1,
) -> _MassiveProviderStatusError:
    request = HistoricalDataRequest(
        f"/vX/reference/tickers/{composite_figi}/events",
        (("types", "ticker_change"),),
    )
    return _MassiveProviderStatusError(
        f"synthetic status {status}",
        status,
        request_attempt=request_attempt,
        final_destination=MassiveHttpsClient._massive_url(request),
    )


def test_figi_ticker_event_success_never_uses_locator_fallback() -> None:
    composite_figi = _membership_figi(0)
    adapter = _TickerEventSequenceAdapter([_ticker_event_page_body(composite_figi)])

    pages = adapter._ticker_event_pages(
        session0_ticker="AAA",
        expected_composite_figi=composite_figi,
        budget=AcquisitionBudget(),
    )

    assert len(pages) == 1
    assert adapter.requests == [
        HistoricalDataRequest(
            f"/vX/reference/tickers/{composite_figi}/events",
            (("types", "ticker_change"),),
        )
    ]
    assert adapter._event_values(pages, expected_composite_figi=composite_figi) == ()


def test_exact_primary_404_uses_session0_ticker_locator_and_accepts_exact_figi() -> None:
    composite_figi = _membership_figi(0)
    adapter = _TickerEventSequenceAdapter(
        [
            _bound_ticker_event_status_error(composite_figi, 404),
            _ticker_event_page_body(composite_figi),
        ]
    )

    pages = adapter._ticker_event_pages(
        session0_ticker="AAA",
        expected_composite_figi=composite_figi,
        budget=AcquisitionBudget(),
    )

    assert [request.path for request in adapter.requests] == [
        f"/vX/reference/tickers/{composite_figi}/events",
        "/vX/reference/tickers/AAA/events",
    ]
    assert adapter._event_values(pages, expected_composite_figi=composite_figi) == ()


@pytest.mark.parametrize("returned_identity", [_membership_figi(1), None])
def test_ticker_locator_fallback_fails_closed_on_mismatched_or_missing_figi(
    returned_identity: str | None,
) -> None:
    composite_figi = _membership_figi(0)
    adapter = _TickerEventSequenceAdapter(
        [
            _bound_ticker_event_status_error(composite_figi, 404),
            _ticker_event_page_body(returned_identity),
        ]
    )

    with pytest.raises(MassiveResponseDriftError, match="result envelope"):
        adapter._ticker_event_pages(
            session0_ticker="AAA",
            expected_composite_figi=composite_figi,
            budget=AcquisitionBudget(),
        )
    assert len(adapter.requests) == 2


@pytest.mark.parametrize(
    "failure",
    [
        _MassiveProviderStatusError("fallback 404", 404),
        _MassiveProviderStatusError("fallback non-404", 418),
        _MassiveTransportError("fallback transport failure"),
    ],
)
def test_ticker_locator_fallback_failure_never_becomes_empty_history(
    failure: BaseException,
) -> None:
    composite_figi = _membership_figi(0)
    adapter = _TickerEventSequenceAdapter(
        [_bound_ticker_event_status_error(composite_figi, 404), failure]
    )

    with pytest.raises(type(failure)):
        adapter._ticker_event_pages(
            session0_ticker="AAA",
            expected_composite_figi=composite_figi,
            budget=AcquisitionBudget(),
        )
    assert len(adapter.requests) == 2


def test_primary_non_404_rejection_never_uses_ticker_locator_fallback() -> None:
    composite_figi = _membership_figi(0)
    adapter = _TickerEventSequenceAdapter([_bound_ticker_event_status_error(composite_figi, 418)])

    with pytest.raises(_MassiveProviderStatusError):
        adapter._ticker_event_pages(
            session0_ticker="AAA",
            expected_composite_figi=composite_figi,
            budget=AcquisitionBudget(),
        )
    assert len(adapter.requests) == 1


@pytest.mark.parametrize("prior_failure", ["retryable HTTP", "transport"])
def test_terminal_primary_404_after_prior_failure_never_uses_locator_fallback(
    prior_failure: str,
) -> None:
    composite_figi = _membership_figi(0)
    adapter = _TickerEventSequenceAdapter(
        [
            _bound_ticker_event_status_error(composite_figi, 404, request_attempt=2),
            _ticker_event_page_body(composite_figi),
        ]
    )

    with pytest.raises(_MassiveProviderStatusError):
        adapter._ticker_event_pages(
            session0_ticker="AAA",
            expected_composite_figi=composite_figi,
            budget=AcquisitionBudget(),
        )
    assert len(adapter.requests) == 1


def test_http_not_found_predicate_rejects_non_exact_status_and_attempt_values() -> None:
    class EqualityConfusable:
        def __eq__(self, other: object) -> bool:
            del other
            raise AssertionError("non-integer equality must not be evaluated")

    composite_figi = _membership_figi(0)
    expected_request = HistoricalDataRequest(
        f"/vX/reference/tickers/{composite_figi}/events",
        (("types", "ticker_change"),),
    )
    malformed_status = _bound_ticker_event_status_error(composite_figi, 404)
    malformed_status.status = cast(Any, EqualityConfusable())
    malformed_attempt = _bound_ticker_event_status_error(composite_figi, 404)
    malformed_attempt.request_attempt = cast(Any, EqualityConfusable())
    malformed_destination = _bound_ticker_event_status_error(composite_figi, 404)
    malformed_destination.final_destination = cast(Any, EqualityConfusable())

    assert not MassiveHttpsClient._is_exact_http_not_found(
        malformed_status, expected_request=expected_request
    )
    assert not MassiveHttpsClient._is_exact_http_not_found(
        malformed_attempt, expected_request=expected_request
    )
    assert not MassiveHttpsClient._is_exact_http_not_found(
        malformed_destination, expected_request=expected_request
    )


def test_accepted_primary_page_before_later_404_prohibits_fallback() -> None:
    composite_figi = _membership_figi(0)
    primary_path = f"/vX/reference/tickers/{composite_figi}/events"
    adapter = _TickerEventSequenceAdapter(
        [
            _ticker_event_page_body(
                composite_figi,
                next_url=f"https://api.massive.com{primary_path}?cursor=next",
            ),
            _MassiveProviderStatusError("later continuation 404", 404),
        ]
    )

    with pytest.raises(_MassiveProviderStatusError):
        adapter._ticker_event_pages(
            session0_ticker="AAA",
            expected_composite_figi=composite_figi,
            budget=AcquisitionBudget(),
        )
    assert [request.path for request in adapter.requests] == [primary_path, primary_path]
    assert adapter.requests[1].query == (("cursor", "next"),)


def test_http_200_undocumented_not_found_status_is_not_fallback_eligible() -> None:
    composite_figi = _membership_figi(0)
    adapter = _TickerEventSequenceAdapter(
        [_ticker_event_page_body(composite_figi, status="NOT_FOUND")]
    )

    with pytest.raises(MassiveResponseDriftError, match="successful response identity"):
        adapter._ticker_event_pages(
            session0_ticker="AAA",
            expected_composite_figi=composite_figi,
            budget=AcquisitionBudget(),
        )
    assert len(adapter.requests) == 1


def test_corporate_action_pages_must_preserve_requested_date_order() -> None:
    first_date = _HORIZON.sessions[10].session_date.isoformat()
    earlier_date = _HORIZON.sessions[9].session_date.isoformat()

    def page(results: list[dict[str, object]], response_id: str) -> _ProviderPage:
        payload: dict[str, object] = {
            "count": len(results),
            "request_id": response_id,
            "results": results,
            "status": "OK",
        }
        return _ProviderPage(cast(Any, object()), cast(Any, object()), payload, response_id)

    class ActionPagesAdapter(MassivePrivateBulkAcquisition):
        __slots__ = ("_action_pages",)

        def __init__(self) -> None:
            super().__init__(_state(_Client()))
            self._action_pages = [
                (
                    page(
                        [
                            {
                                "execution_date": first_date,
                                "id": "split-later",
                                "split_from": 1,
                                "split_to": 2,
                                "ticker": "AAA",
                            },
                            {
                                "execution_date": earlier_date,
                                "id": "split-earlier",
                                "split_from": 1,
                                "split_to": 2,
                                "ticker": "AAA",
                            },
                        ],
                        "split-page",
                    ),
                ),
                (page([], "dividend-page"),),
            ]

        def _pages(
            self,
            first: HistoricalDataRequest,
            budget: AcquisitionBudget,
            *,
            maximum_pages: int | None = None,
        ) -> tuple[_ProviderPage, ...]:
            del first, budget, maximum_pages
            return self._action_pages.pop(0)

    with pytest.raises(Exception, match="requested date order"):
        ActionPagesAdapter()._acquire_global_action(AcquisitionBudget(), kind="split")


def test_corporate_action_acquisition_rejects_non_usd_cash_dividends() -> None:
    action_date = _HORIZON.sessions[10].session_date.isoformat()

    def page(results: list[dict[str, object]], response_id: str) -> _ProviderPage:
        payload: dict[str, object] = {
            "count": len(results),
            "request_id": response_id,
            "results": results,
            "status": "OK",
        }
        return _ProviderPage(cast(Any, object()), cast(Any, object()), payload, response_id)

    class ActionPagesAdapter(MassivePrivateBulkAcquisition):
        __slots__ = ("_action_pages",)

        def __init__(self) -> None:
            super().__init__(_state(_Client()))
            self._action_pages = [
                (page([], "split-page"),),
                (
                    page(
                        [
                            {
                                "cash_amount": Decimal("0.10"),
                                "currency": "EUR",
                                "ex_dividend_date": action_date,
                                "id": "non-usd-dividend",
                                "ticker": "AAA",
                            }
                        ],
                        "dividend-page",
                    ),
                ),
            ]

        def _pages(
            self,
            first: HistoricalDataRequest,
            budget: AcquisitionBudget,
            *,
            maximum_pages: int | None = None,
        ) -> tuple[_ProviderPage, ...]:
            del first, budget, maximum_pages
            return self._action_pages.pop(0)

    adapter = ActionPagesAdapter()
    adapter._acquire_global_action(AcquisitionBudget(), kind="split")
    with pytest.raises(Exception, match="currency"):
        adapter._acquire_global_action(AcquisitionBudget(), kind="cash_dividend")


def test_grouped_selection_accepts_complete_pages_and_rejects_cross_page_duplicates() -> None:
    adapter = MassivePrivateBulkAcquisition(_state(_Client()))
    timestamp = int(_HORIZON.sessions[0].opens_at.value.timestamp() * 1000)

    def page(ticker: str, response_id: str) -> _ProviderPage:
        payload: dict[str, object] = {
            "adjusted": False,
            "count": 1,
            "queryCount": 1,
            "request_id": response_id,
            "results": [{"T": ticker, "c": Decimal("10.25"), "t": timestamp, "v": 1000}],
            "resultsCount": 1,
            "status": "OK",
        }
        return _ProviderPage(cast(Any, object()), cast(Any, object()), payload, response_id)

    assert (
        len(adapter._grouped_values((page("AAA", "one"), page("BBB", "two")), session_index=0)) == 2
    )
    with pytest.raises(Exception, match="identity"):
        adapter._grouped_values((page("AAA", "one"), page("AAA", "two")), session_index=0)


def test_strictly_pre_horizon_ticker_text_cannot_override_membership_or_rerank() -> None:
    state = _state(_Client())
    observations = tuple(
        LiquidityObservation(
            _neutral_id(f"id-{instrument}"),
            "SPY" if instrument == 50 else f"S{instrument:02d}",
            session,
            Decimal("10"),
            1_000 + instrument,
            instrument == 50,
        )
        for instrument in range(51)
        for session in range(20)
    )
    state.universe = freeze_session_19_top_50(observations)
    universe_before = state.universe
    adapter = MassivePrivateBulkAcquisition(state)
    event = {
        "date": (_HORIZON.sessions[0].session_date - timedelta(days=1)).isoformat(),
        "ticker_change": {"ticker": "HISTORICAL"},
        "type": "ticker_change",
    }

    intervals = adapter._ticker_intervals("MEMBERSHIP", (event,))

    assert tuple(
        (value.ticker, value.first_session_index, value.last_session_index) for value in intervals
    ) == (("MEMBERSHIP", 0, 499),)
    assert state.universe is universe_before


def test_session_zero_ticker_event_must_agree_with_membership() -> None:
    adapter = MassivePrivateBulkAcquisition(_state(_Client()))
    event = {
        "date": _HORIZON.sessions[0].session_date.isoformat(),
        "ticker_change": {"ticker": "CONTRADICTION"},
        "type": "ticker_change",
    }

    with pytest.raises(Exception, match="session-0 ticker event contradicts"):
        adapter._ticker_intervals("MEMBERSHIP", (event,))

    agreeing = {**event, "ticker_change": {"ticker": "MEMBERSHIP"}}
    assert adapter._ticker_intervals("MEMBERSHIP", (agreeing,))[0].ticker == "MEMBERSHIP"


def test_post_session_zero_ticker_timeline_remains_strict() -> None:
    adapter = MassivePrivateBulkAcquisition(_state(_Client()))
    event_date = _HORIZON.sessions[1].session_date.isoformat()
    no_op = {
        "date": event_date,
        "ticker_change": {"ticker": "MEMBERSHIP"},
        "type": "ticker_change",
    }
    off_calendar = {
        "date": (_HORIZON.sessions[-1].session_date + timedelta(days=1)).isoformat(),
        "ticker_change": {"ticker": "SUCCESSOR"},
        "type": "ticker_change",
    }

    with pytest.raises(Exception, match="no-op"):
        adapter._ticker_intervals("MEMBERSHIP", (no_op,))
    with pytest.raises(Exception, match="escaped or cannot bind"):
        adapter._ticker_intervals("MEMBERSHIP", (off_calendar,))


def test_ticker_event_envelope_rejects_cross_identity_substitution() -> None:
    requested_identity = _membership_figi(0)
    substituted_identity = _membership_figi(1)
    request = HistoricalDataRequest(
        f"/vX/reference/tickers/{requested_identity}/events",
        (("types", "ticker_change"),),
    )
    page = _ProviderPage(
        request,
        cast(Any, object()),
        {
            "request_id": "one",
            "results": {
                "cik": "0000000001",
                "composite_figi": substituted_identity,
                "events": [],
                "name": "Synthetic issuer",
            },
            "status": "OK",
        },
        "one",
    )

    with pytest.raises(MassiveResponseDriftError, match="ticker-event result envelope"):
        MassivePrivateBulkAcquisition._event_values(
            (page,), expected_composite_figi=requested_identity
        )


def test_exact_same_generation_persisted_pass_is_checked_before_any_bulk_request() -> None:
    client = _Client()
    adapter = MassivePrivateBulkAcquisition(_state(client))
    plan = SelectionAcquisitionPlan(
        _HORIZON.generation_id, _BINDING.summary_digest, AcquisitionBudget()
    )

    assert adapter._admission(plan) == _BINDING
    assert client.calls == ["verify-persisted-pass"]


def test_49_identity_eligible_names_fail_before_benchmark_or_grouped_requests() -> None:
    class CountingClient(_Client):
        network_requests = 0
        elapsed_seconds = 0.0

    class MembershipOnlyAdapter(MassivePrivateBulkAcquisition):
        def __init__(self, state: _PrivateState) -> None:
            super().__init__(state)
            self.request_paths: list[str] = []

        def _pages(
            self,
            first: HistoricalDataRequest,
            budget: AcquisitionBudget,
            *,
            maximum_pages: int | None = None,
        ) -> tuple[_ProviderPage, ...]:
            del budget, maximum_pages
            self.request_paths.append(first.path)
            rows = [
                {
                    "active": True,
                    "composite_figi": _membership_figi(index),
                    "primary_exchange": "XNYS",
                    "ticker": f"T{index:02d}",
                    "type": "CS",
                }
                for index in range(49)
            ]
            return (
                _ProviderPage(
                    first,
                    cast(Any, object()),
                    {"count": 49, "results": rows, "status": "OK"},
                    "membership",
                ),
            )

    client = CountingClient()
    adapter = MembershipOnlyAdapter(_state(client))
    plan = SelectionAcquisitionPlan(
        _HORIZON.generation_id, _BINDING.summary_digest, AcquisitionBudget()
    )

    with pytest.raises(_EmpiricalFailureCaptured) as captured:
        adapter.acquire_selection_inputs(plan.canonical_bytes())

    assert not hasattr(captured.value, "diagnostic")
    assert adapter.request_paths == ["/v3/reference/tickers"]
    assert client.calls == ["verify-persisted-pass"]
    assert adapter._state.stage == "failure-pending"


class _BenchmarkAccepted(RuntimeError):
    """Test sentinel reached only after shared benchmark validation succeeds."""


@pytest.mark.parametrize(
    ("next_url_mode", "accepted"),
    (("absent", True), ("null", True), ("non-null", False)),
)
def test_empirical_spy_detail_enforces_shared_single_response_semantics(
    next_url_mode: str,
    accepted: bool,
) -> None:
    class CountingClient(_Client):
        network_requests = 0
        elapsed_seconds = 0.0

    class BenchmarkOnlyAdapter(MassivePrivateBulkAcquisition):
        def _pages(
            self,
            first: HistoricalDataRequest,
            budget: AcquisitionBudget,
            *,
            maximum_pages: int | None = None,
        ) -> tuple[_ProviderPage, ...]:
            del budget, maximum_pages
            if first.path == "/v3/reference/tickers":
                rows = [
                    {
                        "active": True,
                        "composite_figi": _membership_figi(index),
                        "primary_exchange": "XNYS",
                        "ticker": f"T{index:04d}",
                        "type": "CS",
                    }
                    for index in range(50)
                ]
                payload: dict[str, object] = {
                    "count": 50,
                    "results": rows,
                    "status": "OK",
                }
            elif first.path == "/v3/reference/tickers/SPY":
                payload = {
                    "results": {
                        "active": True,
                        "composite_figi": _membership_figi(9_000),
                        "primary_exchange": "ARCX",
                        "ticker": "SPY",
                        "type": "ETF",
                    },
                    "status": "OK",
                }
                if next_url_mode == "null":
                    payload["next_url"] = None
                elif next_url_mode == "non-null":
                    payload["next_url"] = (
                        "https://api.massive.com/v3/reference/tickers/SPY?cursor=unexpected"
                    )
            else:
                raise AssertionError("grouped acquisition began before benchmark test sentinel")
            return (_ProviderPage(first, cast(Any, object()), payload, "synthetic-response"),)

        def _manifest(
            self,
            phase: Any,
            label: str,
            sequence: int,
            value: object,
            sources: tuple[Any, ...],
        ) -> Any:
            del phase, label, sequence, value, sources
            raise _BenchmarkAccepted

    client = CountingClient()
    adapter = BenchmarkOnlyAdapter(_state(client))
    plan = SelectionAcquisitionPlan(
        _HORIZON.generation_id,
        _BINDING.summary_digest,
        AcquisitionBudget(),
    )

    with pytest.raises(_EmpiricalFailureCaptured) as captured:
        adapter.acquire_selection_inputs(plan.canonical_bytes())
    assert not hasattr(captured.value, "diagnostic")
    assert client.calls == ["verify-persisted-pass"]
    assert adapter._state.stage == "failure-pending"


@pytest.mark.parametrize(
    ("generation", "summary"),
    (("old-generation", "2" * 64), (_HORIZON.generation_id, "3" * 64)),
)
def test_missing_altered_or_old_probe_binding_fails_before_bulk(
    generation: str, summary: str
) -> None:
    client = _Client()
    adapter = MassivePrivateBulkAcquisition(_state(client))
    plan = SelectionAcquisitionPlan(generation, summary, AcquisitionBudget())

    with pytest.raises(Exception, match="exact live persisted probe"):
        adapter._admission(plan)

    assert client.calls == ["verify-persisted-pass"]


@pytest.mark.parametrize("reason", ("failed", "missing", "incomplete", "altered"))
def test_rejected_persisted_probe_evidence_performs_zero_bulk_requests(reason: str) -> None:
    client = _RejectedClient(reason)
    adapter = MassivePrivateBulkAcquisition(_state(client))
    plan = SelectionAcquisitionPlan(
        _HORIZON.generation_id, _BINDING.summary_digest, AcquisitionBudget()
    )

    with pytest.raises(RuntimeError, match=reason):
        adapter._admission(plan)

    assert client.calls == ["verify-persisted-pass"]


def test_selected_acquisition_cannot_start_before_selection() -> None:
    client = _Client()
    adapter = MassivePrivateBulkAcquisition(_state(client))
    observations = tuple(
        LiquidityObservation(
            _neutral_id(f"id-{instrument}"),
            "SPY" if instrument == 50 else f"S{instrument:02d}",
            session,
            Decimal("10"),
            1_000 + instrument,
            instrument == 50,
        )
        for instrument in range(51)
        for session in range(20)
    )
    universe = freeze_session_19_top_50(observations)
    plan = BulkAcquisitionPlan(
        _HORIZON.generation_id,
        _BINDING.summary_digest,
        "4" * 64,
        "5" * 64,
        universe,
        AcquisitionBudget(),
    )

    with pytest.raises(_EmpiricalFailureCaptured) as captured:
        adapter.acquire_selected_data(plan.canonical_bytes())

    assert not hasattr(captured.value, "diagnostic")
    assert client.calls == []


def test_second_selection_or_refetch_surface_is_rejected() -> None:
    client = _Client()
    state = _state(client)
    state.stage = "selection-complete"
    adapter = MassivePrivateBulkAcquisition(state)
    plan = SelectionAcquisitionPlan(
        _HORIZON.generation_id, _BINDING.summary_digest, AcquisitionBudget()
    )

    with pytest.raises(_EmpiricalFailureCaptured) as captured:
        adapter.acquire_selection_inputs(plan.canonical_bytes())

    assert not hasattr(captured.value, "diagnostic")
    assert not hasattr(adapter, "refetch")
    assert client.calls == []


def test_holdout_claim_is_consumed_before_fallible_commitment_decode() -> None:
    client = _Client()
    state = _state(client)
    state.stage = "registered"
    state.registered = b"malformed-private-commitment"
    adapter = MassivePrivateHoldoutRelease(state)

    with pytest.raises(ValueError):
        adapter.claim_holdout_once(b"malformed-private-commitment")

    assert state.stage == "claimed"
    with pytest.raises(Exception, match="failed closed"):
        adapter.claim_holdout_once(b"malformed-private-commitment")
