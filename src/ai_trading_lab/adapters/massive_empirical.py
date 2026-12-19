"""Concrete same-generation Massive ports for one private M7 empirical run."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext
from hashlib import sha256
from typing import cast
from zoneinfo import ZoneInfo

from ai_trading_lab.adapters.massive import (
    MassiveAcquisitionError,
    MassiveHttpsClient,
    MassiveResponseDriftError,
    _EmpiricalClaimBinding,
    _EmpiricalProbeBinding,
)
from ai_trading_lab.adapters.massive_membership import (
    MAXIMUM_MEMBERSHIP_PAGES,
    MassiveMembershipContractError,
    dated_spy_benchmark_request,
    dated_xnys_common_stock_membership_request,
    project_massive_membership_and_benchmark,
    validate_common_stock_membership,
    validate_spy_benchmark,
)
from ai_trading_lab.adapters.research_engines.lean import RealDataLeanValidationEngine
from ai_trading_lab.application.deferred_real_data_validation import (
    _compose_deferred_real_data_validation,
)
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
    _EmpiricalFailureClosureCoordinator,
)
from ai_trading_lab.application.empirical_primitives import (
    EmpiricalInstrumentSeries,
    EmpiricalSessionBar,
    build_private_bundle_source,
    build_private_holdout_source,
)
from ai_trading_lab.application.empirical_run_wiring import (
    EmpiricalRunController,
    _compose_empirical_run_controller,
)
from ai_trading_lab.application.ports.market_data_acquisition import (
    AcquiredArtifact,
    AcquiredPayload,
    HistoricalDataRequest,
)
from ai_trading_lab.domain.real_data_validation import (
    AcquisitionBudget,
    BulkAcquisitionReceipt,
    BulkArtifactPhase,
    BulkCheckpoint,
    CorporateActionType,
    FrozenUniverse,
    HoldoutReleaseReceipt,
    LiquidityObservation,
    PrivateArtifactManifest,
    PrivateBundleManifest,
    PrivateCorporateActionSource,
    RawArtifactIdentity,
    RawHoldoutSeal,
    SelectionAcquisitionPlan,
    SelectionAcquisitionReceipt,
    SessionRange,
    bulk_acquisition_plan_from_bytes,
    canonical_real_data_decimal,
    freeze_session_19_top_50,
    pre_holdout_commitment_from_bytes,
    real_data_decimal_context,
    selected_artifact_labels,
    selection_acquisition_plan_from_bytes,
    selection_artifact_labels,
)

_NEW_YORK = ZoneInfo("America/New_York")


@contextmanager
def _empirical_operation(
    coordinator: _EmpiricalFailureClosureCoordinator,
    operation: object,
) -> Iterator[None]:
    """Run one lower-layer operation inside coordinator-owned capture control flow."""
    with coordinator._operation(operation):
        yield


@contextmanager
def _acquisition_control_operation(
    coordinator: _EmpiricalFailureClosureCoordinator,
) -> Iterator[None]:
    with _empirical_operation(coordinator, _CONTROL_OPERATION):
        yield


@contextmanager
def _session0_membership_operation(
    coordinator: _EmpiricalFailureClosureCoordinator,
) -> Iterator[None]:
    with _empirical_operation(coordinator, _SESSION0_MEMBERSHIP_OPERATION):
        yield


@contextmanager
def _session0_benchmark_operation(
    coordinator: _EmpiricalFailureClosureCoordinator,
) -> Iterator[None]:
    with _empirical_operation(coordinator, _SESSION0_BENCHMARK_OPERATION):
        yield


@contextmanager
def _grouped_liquidity_operation(
    coordinator: _EmpiricalFailureClosureCoordinator,
) -> Iterator[None]:
    with _empirical_operation(coordinator, _GROUPED_LIQUIDITY_OPERATION):
        yield


@contextmanager
def _selection_finalization_operation(
    coordinator: _EmpiricalFailureClosureCoordinator,
) -> Iterator[None]:
    with _empirical_operation(coordinator, _SELECTION_FINALIZATION_OPERATION):
        yield


@contextmanager
def _selected_calendar_operation(
    coordinator: _EmpiricalFailureClosureCoordinator,
) -> Iterator[None]:
    with _empirical_operation(coordinator, _SELECTED_CALENDAR_OPERATION):
        yield


@contextmanager
def _selected_ticker_events_operation(
    coordinator: _EmpiricalFailureClosureCoordinator,
) -> Iterator[None]:
    with _empirical_operation(coordinator, _SELECTED_TICKER_EVENTS_OPERATION):
        yield


@contextmanager
def _selected_splits_operation(
    coordinator: _EmpiricalFailureClosureCoordinator,
) -> Iterator[None]:
    with _empirical_operation(coordinator, _SELECTED_SPLITS_OPERATION):
        yield


@contextmanager
def _selected_dividends_operation(
    coordinator: _EmpiricalFailureClosureCoordinator,
) -> Iterator[None]:
    with _empirical_operation(coordinator, _SELECTED_DIVIDENDS_OPERATION):
        yield


@contextmanager
def _selected_minutes_operation(
    coordinator: _EmpiricalFailureClosureCoordinator,
) -> Iterator[None]:
    with _empirical_operation(coordinator, _SELECTED_MINUTES_OPERATION):
        yield


@contextmanager
def _selected_finalization_operation(
    coordinator: _EmpiricalFailureClosureCoordinator,
) -> Iterator[None]:
    with _empirical_operation(coordinator, _SELECTED_FINALIZATION_OPERATION):
        yield


def _empirical_boundary[Result](
    coordinator: _EmpiricalFailureClosureCoordinator,
    operation: Callable[[], Result],
) -> Result:
    """Capture otherwise-unscoped adapter failures in the coordinator's control operation."""
    with coordinator._operation(_CONTROL_OPERATION):
        return operation()


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
        "ascii"
    )


def _combine_global_actions(
    splits: Sequence[Mapping[str, object]],
    dividends: Sequence[Mapping[str, object]],
) -> tuple[Mapping[str, object], ...]:
    actions = (*splits, *dividends)
    action_ids = [value.get("id") for value in actions]
    if any(type(action_id) is not str or not action_id for action_id in action_ids):
        raise MassiveResponseDriftError("global corporate action identity is invalid")
    if len(set(cast(list[str], action_ids))) != len(action_ids):
        raise MassiveResponseDriftError("global corporate actions contain duplicate identities")
    return actions


def _digest(value: object) -> str:
    return sha256(_canonical_bytes(value)).hexdigest()


def _normalized_provider_value(value: object) -> object:
    if type(value) is Decimal:
        return canonical_real_data_decimal(value)
    if type(value) is dict:
        return {
            cast(str, key): _normalized_provider_value(item)
            for key, item in cast(dict[object, object], value).items()
        }
    if type(value) is list:
        return [_normalized_provider_value(item) for item in cast(list[object], value)]
    if type(value) in {str, int, bool, type(None)}:
        return value
    raise MassiveResponseDriftError("provider value cannot cross the typed empirical boundary")


def _reject_duplicate_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise MassiveResponseDriftError("empirical provider JSON contains duplicate keys")
        result[key] = value
    return result


def _reject_nonfinite_number(value: str) -> object:
    del value
    raise MassiveResponseDriftError("empirical provider JSON contains a non-finite number")


def _provider_json(content: bytes) -> Mapping[str, object]:
    try:
        value = json.loads(
            content,
            object_pairs_hook=_reject_duplicate_pairs,
            parse_float=Decimal,
            parse_int=int,
            parse_constant=_reject_nonfinite_number,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise MassiveResponseDriftError("empirical provider page is not strict JSON") from error
    if type(value) is not dict:
        raise MassiveResponseDriftError("empirical provider page is not an object")
    return cast(Mapping[str, object], value)


def _provider_decimal(value: object, *, field: str, positive: bool = True) -> Decimal:
    if type(value) not in {int, Decimal}:
        raise MassiveResponseDriftError(f"{field} is not a finite provider number")
    with localcontext(real_data_decimal_context()):
        result = Decimal(value) if type(value) is int else +cast(Decimal, value)
    if not result.is_finite() or (result <= 0 if positive else result < 0):
        raise MassiveResponseDriftError(f"{field} is not a finite decimal")
    return result


def _results(payload: Mapping[str, object], *, label: str) -> list[dict[str, object]]:
    values = payload.get("results")
    if type(values) is not list or any(type(value) is not dict for value in values):
        raise MassiveResponseDriftError(f"{label} has no exact results array")
    return cast(list[dict[str, object]], values)


def _sha256_identity(value: str, *, field: str) -> str:
    if (
        type(value) is not str
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise ValueError(f"{field} must be lowercase SHA-256 hexadecimal")
    return value


@dataclass(frozen=True, slots=True)
class _ProviderPage:
    request: HistoricalDataRequest
    artifact: AcquiredArtifact
    payload: Mapping[str, object]
    response_request_id: str


@dataclass(frozen=True, slots=True)
class _TickerInterval:
    ticker: str
    first_session_index: int
    last_session_index: int

    def __post_init__(self) -> None:
        if type(self.ticker) is not str or not self.ticker:
            raise ValueError("ticker interval requires one ticker")
        if (
            type(self.first_session_index) is not int
            or type(self.last_session_index) is not int
            or not 0 <= self.first_session_index <= self.last_session_index < 500
        ):
            raise ValueError("ticker interval escaped the fixed horizon")

    def contains(self, session_index: int) -> bool:
        return self.first_session_index <= session_index <= self.last_session_index


class MassiveDurableEmpiricalAuthority:
    """M7-only create-once filesystem authority; prior records are never adopted."""

    __slots__ = (
        "_bound_raw",
        "_client",
        "_raw_binding",
        "_release_binding",
        "_release_claimed",
        "_reserved_scope",
        "_scope_binding",
        "_scope_failed",
        "_scope_raw_binding",
        "_terminal",
        "_terminal_binding",
    )

    def __init__(self, client: MassiveHttpsClient) -> None:
        if type(client) is not MassiveHttpsClient:
            raise TypeError("durable empirical authority requires the exact Massive client")
        self._client = client
        self._reserved_scope: str | None = None
        self._bound_raw: str | None = None
        self._scope_binding: _EmpiricalClaimBinding | None = None
        self._raw_binding: _EmpiricalClaimBinding | None = None
        self._scope_raw_binding: _EmpiricalClaimBinding | None = None
        self._scope_failed = False
        self._release_binding: _EmpiricalClaimBinding | None = None
        self._terminal_binding: _EmpiricalClaimBinding | None = None
        self._release_claimed = False
        self._terminal = False

    @staticmethod
    def _record(kind: str, **values: object) -> bytes:
        return _canonical_bytes({"kind": kind, "schema_version": 1, **values})

    def reserve_acquisition(
        self,
        acquisition_scope_identity: str,
        *,
        generation_id: str,
        probe_summary_digest: str,
    ) -> None:
        scope = _sha256_identity(acquisition_scope_identity, field="acquisition scope")
        probe = _sha256_identity(probe_summary_digest, field="probe summary")
        if generation_id != self._client.generation_id:
            raise MassiveAcquisitionError(
                "durable acquisition scope does not bind the live provider generation"
            )
        if self._reserved_scope is not None or self._scope_failed:
            raise MassiveAcquisitionError("durable acquisition authority was already consumed")
        content = self._record(
            "acquisition-scope-reservation",
            acquisition_scope_identity=scope,
            generation_id=generation_id,
            probe_summary_digest=probe,
        )
        self._scope_binding = self._client._reserve_empirical_acquisition_scope(scope, content)
        self._reserved_scope = scope

    def tombstone_acquisition(
        self,
        acquisition_scope_identity: str,
        *,
        failure_digest: str,
    ) -> None:
        """Permanently consume one scope without accepting or invoking diagnostics."""
        scope = _sha256_identity(acquisition_scope_identity, field="acquisition scope")
        failure = _sha256_identity(failure_digest, field="failure digest")
        if self._scope_failed or self._reserved_scope != scope:
            raise MassiveAcquisitionError("durable acquisition tombstone lacks live authority")
        if self._scope_binding is None:
            raise MassiveAcquisitionError("durable acquisition tombstone lost its scope binding")
        scope_binding = self._scope_binding
        self._scope_failed = True
        self._reserved_scope = None
        self._scope_binding = None
        self._client._tombstone_empirical_scope(
            scope,
            self._record(
                "acquisition-failure-tombstone",
                acquisition_scope_identity=scope,
                failure_digest=failure,
            ),
            scope_binding,
        )

    def abort_failed_generation(self) -> None:
        """Abort the failed generation without accepting or returning closure evidence."""
        self._client.abort_generation()

    def _require_live_acquisition_scope(self) -> None:
        if self._scope_failed:
            raise MassiveAcquisitionError("tombstoned acquisition scope grants no authority")

    def bind_raw_holdout(
        self,
        acquisition_scope_identity: str,
        raw_holdout_identity: str,
        *,
        plan_digest: str,
        bundle_digest: str,
    ) -> None:
        self._require_live_acquisition_scope()
        scope = _sha256_identity(acquisition_scope_identity, field="acquisition scope")
        raw = _sha256_identity(raw_holdout_identity, field="raw holdout identity")
        plan = _sha256_identity(plan_digest, field="plan digest")
        bundle = _sha256_identity(bundle_digest, field="bundle digest")
        if self._reserved_scope != scope or self._bound_raw is not None:
            raise MassiveAcquisitionError("durable raw binding lacks one live scope")
        content = self._record(
            "raw-holdout-binding",
            acquisition_scope_identity=scope,
            bundle_digest=bundle,
            plan_digest=plan,
            raw_holdout_identity=raw,
        )
        if self._scope_binding is None:
            raise MassiveAcquisitionError("durable raw binding lost its scope binding")
        (
            self._scope_binding,
            self._raw_binding,
            self._scope_raw_binding,
        ) = self._client._bind_empirical_raw_holdout(
            scope,
            raw,
            content,
            self._scope_binding,
        )
        self._bound_raw = raw

    def claim_release(
        self,
        raw_holdout_identity: str,
        *,
        commitment_digest: str,
    ) -> None:
        self._require_live_acquisition_scope()
        raw = _sha256_identity(raw_holdout_identity, field="raw holdout identity")
        commitment = _sha256_identity(commitment_digest, field="commitment digest")
        if self._bound_raw != raw or self._release_claimed:
            raise MassiveAcquisitionError("durable release authority was already consumed")
        if (
            self._scope_binding is None
            or self._raw_binding is None
            or self._scope_raw_binding is None
        ):
            raise MassiveAcquisitionError("durable release authority lost its verified binding")
        (
            self._scope_binding,
            self._raw_binding,
            self._scope_raw_binding,
            self._release_binding,
        ) = self._client._claim_empirical_release(
            raw,
            self._record(
                "raw-holdout-release-claim",
                commitment_digest=commitment,
                raw_holdout_identity=raw,
            ),
            self._scope_binding,
            self._raw_binding,
            self._scope_raw_binding,
        )
        self._release_claimed = True

    def claim_terminal_attempt(
        self,
        raw_holdout_identity: str,
        *,
        release_identity: str,
        release_receipt_digest: str,
    ) -> None:
        self._require_live_acquisition_scope()
        raw = _sha256_identity(raw_holdout_identity, field="raw holdout identity")
        release = _sha256_identity(release_identity, field="release identity")
        receipt = _sha256_identity(release_receipt_digest, field="release receipt digest")
        if self._bound_raw != raw or not self._release_claimed or self._terminal:
            raise MassiveAcquisitionError("durable terminal authority was already consumed")
        if (
            self._scope_binding is None
            or self._raw_binding is None
            or self._scope_raw_binding is None
            or self._release_binding is None
        ):
            raise MassiveAcquisitionError("durable terminal authority lost its release binding")
        (
            self._scope_binding,
            self._raw_binding,
            self._scope_raw_binding,
            self._release_binding,
            self._terminal_binding,
        ) = self._client._claim_empirical_terminal(
            raw,
            self._record(
                "terminal-attempt-claim",
                raw_holdout_identity=raw,
                release_identity=release,
                release_receipt_digest=receipt,
            ),
            self._scope_binding,
            self._raw_binding,
            self._scope_raw_binding,
            self._release_binding,
        )
        self._terminal = True


def _stricter_budget(candidate: AcquisitionBudget, issued: AcquisitionBudget) -> bool:
    return (
        candidate.maximum_requests <= issued.maximum_requests
        and candidate.maximum_raw_bytes <= issued.maximum_raw_bytes
        and candidate.maximum_duration_seconds <= issued.maximum_duration_seconds
        and candidate.private_disk_reserve_bytes >= issued.private_disk_reserve_bytes
    )


@dataclass(slots=True)
class _PrivateState:
    client: MassiveHttpsClient
    binding: _EmpiricalProbeBinding
    failure_coordinator: _EmpiricalFailureClosureCoordinator
    stage: str = "fresh"
    selection: SelectionAcquisitionReceipt | None = None
    universe: FrozenUniverse | None = None
    membership_by_id: dict[str, tuple[str, str]] | None = None
    receipt: BulkAcquisitionReceipt | None = None
    selected_series: tuple[EmpiricalInstrumentSeries, ...] | None = None
    benchmark_series: EmpiricalInstrumentSeries | None = None
    pending_holdout_actions: tuple[tuple[str, tuple[dict[str, object], ...]], ...] | None = None
    raw_holdout: RawHoldoutSeal | None = None
    registered: bytes | None = None
    selected_configuration_id: str | None = None


class _MassiveEmpiricalBase:
    __slots__ = ("_state",)

    def __init__(self, state: _PrivateState) -> None:
        if type(state) is not _PrivateState:
            raise TypeError("Massive empirical adapters require exact shared private state")
        self._state = state

    def _admission(self, plan: SelectionAcquisitionPlan) -> _EmpiricalProbeBinding:
        binding = self._state.client._verified_empirical_probe_binding()
        if (
            binding != self._state.binding
            or plan.generation_id != binding.horizon.generation_id
            or plan.probe_summary_digest != binding.summary_digest
            or not _stricter_budget(plan.budget, binding.budget)
        ):
            raise MassiveResponseDriftError(
                "empirical plan does not bind the exact live persisted probe"
            )
        return binding

    def _acquire(
        self, request: HistoricalDataRequest, budget: AcquisitionBudget
    ) -> AcquiredPayload:
        with self._state.client.exclusive_bundle():
            return self._state.client._acquire_empirical_bounded(request, budget)

    def _acquire_ticker_events(
        self,
        request: HistoricalDataRequest,
        budget: AcquisitionBudget,
        *,
        expected_composite_figi: str,
    ) -> AcquiredPayload:
        with self._state.client.exclusive_bundle():
            return self._state.client._acquire_empirical_ticker_events_bounded(
                request,
                budget,
                expected_composite_figi=expected_composite_figi,
            )

    def _pages(
        self,
        first: HistoricalDataRequest,
        budget: AcquisitionBudget,
        *,
        maximum_pages: int | None = None,
    ) -> tuple[_ProviderPage, ...]:
        request = first
        pages: list[_ProviderPage] = []
        seen: set[str] = set()
        response_ids: set[str] = set()
        while True:
            if request.request_id in seen:
                raise MassiveResponseDriftError("empirical pagination repeated one request")
            seen.add(request.request_id)
            acquired = self._acquire(request, budget)
            payload = _provider_json(acquired.body)
            response_id = payload.get("request_id")
            if (
                payload.get("status") != "OK"
                or type(response_id) is not str
                or not response_id
                or not response_id.isascii()
                or len(response_id) > 128
                or response_id in response_ids
            ):
                raise MassiveResponseDriftError(
                    "empirical provider page lacks one unique successful response identity"
                )
            response_ids.add(response_id)
            pages.append(_ProviderPage(request, acquired.artifact, payload, response_id))
            next_url = payload.get("next_url")
            if next_url is None:
                return tuple(pages)
            if maximum_pages is not None and len(pages) >= maximum_pages:
                raise MassiveResponseDriftError("empirical pagination exceeded its fixed bound")
            if type(next_url) is not str or not next_url or next_url != next_url.strip():
                raise MassiveResponseDriftError("empirical pagination URL is invalid")
            request = self._state.client._scoped_pagination_request(next_url, first)

    def _ticker_event_pages(
        self,
        *,
        session0_ticker: str,
        expected_composite_figi: str,
        budget: AcquisitionBudget,
    ) -> tuple[_ProviderPage, ...]:
        """Acquire one identity-bound timeline with a narrowly gated locator fallback."""
        validated_ticker = MassiveHttpsClient._provider_ticker(
            session0_ticker, label="session-0 ticker-event locator"
        )
        if (
            not MassiveHttpsClient._valid_composite_figi(expected_composite_figi)
            or expected_composite_figi == validated_ticker
        ):
            raise MassiveResponseDriftError(
                "ticker-event acquisition lacks distinct authoritative identity and locator"
            )
        primary = HistoricalDataRequest(
            f"/vX/reference/tickers/{expected_composite_figi}/events",
            (("types", "ticker_change"),),
        )
        fallback = HistoricalDataRequest(
            f"/vX/reference/tickers/{validated_ticker}/events",
            (("types", "ticker_change"),),
        )
        first = primary
        request = primary
        pages: list[_ProviderPage] = []
        seen: set[str] = set()
        response_ids: set[str] = set()
        while True:
            if request.request_id in seen:
                raise MassiveResponseDriftError("empirical pagination repeated one request")
            seen.add(request.request_id)
            try:
                acquired = self._acquire_ticker_events(
                    request,
                    budget,
                    expected_composite_figi=expected_composite_figi,
                )
            except BaseException as error:
                if (
                    request == primary
                    and not pages
                    and MassiveHttpsClient._is_exact_http_not_found(
                        error,
                        expected_request=primary,
                    )
                ):
                    first = fallback
                    request = fallback
                    continue
                raise
            payload = _provider_json(acquired.body)
            response_id = payload.get("request_id")
            if (
                payload.get("status") != "OK"
                or type(response_id) is not str
                or not response_id
                or not response_id.isascii()
                or len(response_id) > 128
                or response_id in response_ids
            ):
                raise MassiveResponseDriftError(
                    "empirical ticker-event page lacks one unique successful response identity"
                )
            MassiveHttpsClient._validated_ticker_event_envelope(
                payload,
                expected_composite_figi=expected_composite_figi,
            )
            response_ids.add(response_id)
            pages.append(_ProviderPage(request, acquired.artifact, payload, response_id))
            next_url = payload.get("next_url")
            if next_url is None:
                return tuple(pages)
            if type(next_url) is not str or not next_url or next_url != next_url.strip():
                raise MassiveResponseDriftError("empirical pagination URL is invalid")
            request = self._state.client._scoped_pagination_request(next_url, first)

    @staticmethod
    def _counted_results(
        page: _ProviderPage,
        *,
        label: str,
        v2_counts: bool,
        page_limit: int,
    ) -> tuple[Mapping[str, object], ...]:
        values = tuple(_results(page.payload, label=label))
        fields = ("queryCount", "resultsCount", "count") if v2_counts else ("count",)
        for field in fields:
            count = page.payload.get(field)
            if type(count) is not int or count != len(values):
                raise MassiveResponseDriftError(f"{label} has an inconsistent {field}")
        if len(values) > page_limit:
            raise MassiveResponseDriftError(f"{label} exceeded its fixed page limit")
        if len(values) == page_limit and page.payload.get("next_url") is None:
            raise MassiveResponseDriftError(f"{label} has ambiguous incomplete pagination")
        return values

    def _grouped_values(
        self,
        pages: Sequence[_ProviderPage],
        *,
        session_index: int,
    ) -> tuple[Mapping[str, object], ...]:
        session = self._state.binding.horizon.sessions[session_index]
        values: list[Mapping[str, object]] = []
        seen: set[str] = set()
        for page in pages:
            if page.payload.get("adjusted") is not False:
                raise MassiveResponseDriftError("grouped selection is not explicitly unadjusted")
            for value in self._counted_results(
                page,
                label="grouped selection",
                v2_counts=True,
                page_limit=50000,
            ):
                ticker = value.get("T")
                timestamp = value.get("t")
                if type(ticker) is not str or ticker in seen or type(timestamp) is not int:
                    raise MassiveResponseDriftError("grouped selection identity is invalid")
                try:
                    observed = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=timestamp)
                except OverflowError as error:
                    raise MassiveResponseDriftError(
                        "grouped selection timestamp is invalid"
                    ) from error
                if observed.astimezone(_NEW_YORK).date() != session.session_date:
                    raise MassiveResponseDriftError(
                        "grouped selection escaped its requested session"
                    )
                _provider_decimal(value.get("c"), field="grouped close")
                volume = _provider_decimal(value.get("v"), field="grouped volume", positive=False)
                if volume != volume.to_integral_value():
                    raise MassiveResponseDriftError("grouped volume is not whole")
                seen.add(ticker)
                values.append(value)
        return tuple(values)

    def _minute_values(
        self,
        pages: Sequence[_ProviderPage],
        *,
        ticker: str,
        first_session: int,
        last_session: int,
    ) -> tuple[Mapping[str, object], ...]:
        values: list[Mapping[str, object]] = []
        prior_timestamp: int | None = None
        first_date = self._state.binding.horizon.sessions[first_session].session_date
        last_date = self._state.binding.horizon.sessions[last_session].session_date
        allowed_session_dates = {
            value.session_date
            for value in self._state.binding.horizon.sessions[first_session : last_session + 1]
        }
        for page in pages:
            if page.payload.get("ticker") != ticker or page.payload.get("adjusted") is not False:
                raise MassiveResponseDriftError("minute response substituted ticker or price basis")
            for value in self._counted_results(
                page,
                label=f"selected minutes {ticker}",
                v2_counts=True,
                page_limit=50000,
            ):
                timestamp = value.get("t")
                if type(timestamp) is not int or timestamp % 60_000:
                    raise MassiveResponseDriftError("selected minute timestamp is invalid")
                if prior_timestamp is not None and timestamp <= prior_timestamp:
                    raise MassiveResponseDriftError(
                        "selected minute pagination is duplicated or out of order"
                    )
                prior_timestamp = timestamp
                observed = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=timestamp)
                local_date = observed.astimezone(_NEW_YORK).date()
                if (
                    not first_date <= local_date <= last_date
                    or local_date not in allowed_session_dates
                ):
                    raise MassiveResponseDriftError("selected minute escaped its request range")
                for field in ("o", "h", "l", "c"):
                    _provider_decimal(value.get(field), field=f"minute {field}")
                opening = _provider_decimal(value.get("o"), field="minute open")
                high = _provider_decimal(value.get("h"), field="minute high")
                low = _provider_decimal(value.get("l"), field="minute low")
                close = _provider_decimal(value.get("c"), field="minute close")
                if low > min(opening, close) or high < max(opening, close) or low > high:
                    raise MassiveResponseDriftError("minute response has inconsistent OHLC")
                volume = _provider_decimal(value.get("v"), field="minute volume", positive=False)
                if volume != volume.to_integral_value():
                    raise MassiveResponseDriftError("minute volume is not whole")
                values.append(value)
        return tuple(values)

    def _manifest(
        self,
        phase: BulkArtifactPhase,
        label: str,
        sequence: int,
        value: object,
        sources: tuple[AcquiredArtifact, ...],
    ) -> PrivateArtifactManifest:
        relative, content = self._state.client._persist_empirical_artifact(
            phase=phase.value,
            sequence=sequence,
            semantic_label=label,
            value=value,
        )
        return PrivateArtifactManifest(
            phase,
            label,
            f"private/m7/{self._state.client.generation_id}/{relative}",
            _digest(
                {
                    "label": label,
                    "sources": [source.request_id for source in sources],
                }
            ),
            sha256(content).hexdigest(),
            len(content),
            sequence,
        )

    def _action_sources(
        self,
        stable_id: str,
        artifact: RawArtifactIdentity,
        values: list[dict[str, object]],
    ) -> tuple[PrivateCorporateActionSource, ...]:
        date_to_index = {
            value.session_date: value.index for value in self._state.binding.horizon.sessions
        }
        sources: list[PrivateCorporateActionSource] = []
        for value in values:
            kind = value.get("_kind")
            raw_date = value.get(
                "execution_date"
                if kind == "split"
                else "ex_dividend_date"
                if kind == "cash_dividend"
                else "date"
            )
            if type(raw_date) is not str:
                raise MassiveResponseDriftError("corporate action date is invalid")
            try:
                session_index = date_to_index[date.fromisoformat(raw_date)]
            except (KeyError, ValueError) as error:
                raise MassiveResponseDriftError("corporate action escaped the horizon") from error
            raw_action_id = value.get("id")
            if kind in {"split", "cash_dividend"}:
                if type(raw_action_id) is not str or not raw_action_id:
                    raise MassiveResponseDriftError("corporate action identity is invalid")
                action_id = _digest(
                    {
                        "kind": kind,
                        "provider_action_id": raw_action_id,
                    }
                )
            else:
                action_id = (
                    raw_action_id
                    if type(raw_action_id) is str and raw_action_id
                    else _digest(_normalized_provider_value(value))
                )
            if kind == "split":
                split_from = _provider_decimal(value.get("split_from"), field="split_from")
                split_to = _provider_decimal(value.get("split_to"), field="split_to")
                with localcontext(real_data_decimal_context()):
                    split_ratio = split_to / split_from
                sources.append(
                    PrivateCorporateActionSource(
                        artifact,
                        action_id,
                        stable_id,
                        session_index,
                        CorporateActionType.SPLIT,
                        split_ratio=split_ratio,
                    )
                )
            elif kind == "cash_dividend":
                if value.get("currency") != "USD":
                    raise MassiveResponseDriftError("cash dividend currency is not exact USD")
                sources.append(
                    PrivateCorporateActionSource(
                        artifact,
                        action_id,
                        stable_id,
                        session_index,
                        CorporateActionType.CASH_DIVIDEND,
                        cash_amount_per_share=_provider_decimal(
                            value.get("cash_amount"), field="cash dividend"
                        ),
                    )
                )
            elif kind == "ticker_change":
                change = value.get("ticker_change")
                if type(change) is not dict or type(change.get("ticker")) is not str:
                    raise MassiveResponseDriftError("ticker-change action is malformed")
                sources.append(
                    PrivateCorporateActionSource(
                        artifact,
                        action_id,
                        stable_id,
                        session_index,
                        CorporateActionType.TICKER_CHANGE,
                        new_ticker=cast(str, change["ticker"]),
                    )
                )
        return tuple(sources)


class MassivePrivateBulkAcquisition(_MassiveEmpiricalBase):
    """Concrete two-phase bulk port on the exact probed client/generation."""

    def acquire_selection_inputs(self, plan_bytes: bytes) -> bytes:
        return _empirical_boundary(
            self._state.failure_coordinator, lambda: self._acquire_selection_inputs(plan_bytes)
        )

    def _acquire_selection_inputs(self, plan_bytes: bytes) -> bytes:
        with _acquisition_control_operation(self._state.failure_coordinator):
            plan = selection_acquisition_plan_from_bytes(bytes(plan_bytes))
            if self._state.stage != "fresh":
                raise MassiveAcquisitionError("empirical selection acquisition is already consumed")
            self._admission(plan)  # Deliberately immediately before the first bulk request.
            self._state.stage = "selection-started"
        starting_requests = self._state.client.network_requests
        starting_elapsed = self._state.client.elapsed_seconds
        try:
            with _session0_membership_operation(self._state.failure_coordinator):
                session0_date = self._state.binding.horizon.sessions[0].session_date
                membership_request = dated_xnys_common_stock_membership_request(session0_date)
                membership_pages = self._pages(
                    membership_request,
                    plan.budget,
                    maximum_pages=MAXIMUM_MEMBERSHIP_PAGES,
                )
                try:
                    membership_eligibility = validate_common_stock_membership(
                        tuple(page.payload for page in membership_pages),
                        session0=session0_date,
                        first_request=membership_request,
                    )
                except MassiveMembershipContractError as error:
                    raise MassiveResponseDriftError("session-0 membership failed closed") from error
                provider_identity_by_ticker = {
                    value.ticker: value.composite_figi for value in membership_eligibility.eligible
                }
            with _session0_benchmark_operation(self._state.failure_coordinator):
                benchmark_request = dated_spy_benchmark_request(session0_date)
                benchmark_pages = self._pages(
                    benchmark_request,
                    plan.budget,
                    maximum_pages=1,
                )
                if len(benchmark_pages) != 1:
                    raise MassiveResponseDriftError("SPY benchmark detail is not exactly one page")
                try:
                    benchmark_identity = validate_spy_benchmark(
                        benchmark_pages[0].payload,
                        session0=session0_date,
                        request=benchmark_request,
                        common_stock_composite_figis=tuple(provider_identity_by_ticker.values()),
                    )
                    projection = project_massive_membership_and_benchmark(
                        membership_eligibility,
                        benchmark_identity,
                    )
                except MassiveMembershipContractError as error:
                    raise MassiveResponseDriftError("session-0 benchmark failed closed") from error
            with _selection_finalization_operation(self._state.failure_coordinator):
                manifests = [
                    self._manifest(
                        BulkArtifactPhase.SELECTION,
                        selection_artifact_labels()[0],
                        0,
                        membership_eligibility.private_payload(),
                        tuple(page.artifact for page in membership_pages),
                    ),
                    self._manifest(
                        BulkArtifactPhase.SELECTION,
                        selection_artifact_labels()[1],
                        1,
                        benchmark_identity.payload(),
                        (benchmark_pages[0].artifact,),
                    ),
                ]
            identity_by_ticker = dict(projection.stable_id_by_ticker)
            by_id: dict[str, list[LiquidityObservation]] = {}
            for index, session in enumerate(self._state.binding.horizon.sessions[:20]):
                with _grouped_liquidity_operation(self._state.failure_coordinator):
                    request = HistoricalDataRequest(
                        f"/v2/aggs/grouped/locale/us/market/stocks/{session.session_date}",
                        (("adjusted", "false"), ("include_otc", "false")),
                    )
                    grouped_pages = self._pages(request, plan.budget)
                    normalized: list[dict[str, object]] = []
                    for value in self._grouped_values(grouped_pages, session_index=index):
                        ticker = value.get("T")
                        if type(ticker) is not str or ticker not in identity_by_ticker:
                            continue
                        close = _provider_decimal(value.get("c"), field="grouped close")
                        raw_volume = _provider_decimal(
                            value.get("v"), field="grouped volume", positive=False
                        )
                        if raw_volume != raw_volume.to_integral_value():
                            raise MassiveResponseDriftError("grouped volume is not whole")
                        observation = LiquidityObservation(
                            identity_by_ticker[ticker],
                            ticker,
                            index,
                            close,
                            int(raw_volume),
                            ticker == "SPY",
                        )
                        by_id.setdefault(observation.stable_instrument_id, []).append(observation)
                        normalized.append(observation.payload())
                    manifests.append(
                        self._manifest(
                            BulkArtifactPhase.SELECTION,
                            selection_artifact_labels()[index + 2],
                            index + 2,
                            sorted(
                                normalized,
                                key=lambda item: cast(str, item["stable_instrument_id"]),
                            ),
                            tuple(page.artifact for page in grouped_pages),
                        )
                    )
            with _selection_finalization_operation(self._state.failure_coordinator):
                observations = tuple(
                    observation
                    for stable_id in sorted(by_id)
                    if len(by_id[stable_id]) == 20
                    for observation in by_id[stable_id]
                )
                requests = self._state.client.network_requests - starting_requests
                checkpoint = BulkCheckpoint(
                    plan.generation_id,
                    BulkArtifactPhase.SELECTION,
                    plan.digest,
                    tuple(manifests),
                    requests,
                    sum(value.byte_length for value in manifests),
                    math.ceil(max(0.0, self._state.client.elapsed_seconds - starting_elapsed)),
                    True,
                )
                receipt = SelectionAcquisitionReceipt(
                    plan.digest,
                    checkpoint,
                    projection.membership_audit,
                    projection.benchmark_selection,
                    observations,
                )
                self._state.selection = receipt
                self._state.universe = freeze_session_19_top_50(observations)
                ticker_by_stable_id = {
                    stable_id: ticker for ticker, stable_id in projection.stable_id_by_ticker
                }
                self._state.membership_by_id = {
                    stable_id: (ticker_by_stable_id[stable_id], private_identity)
                    for stable_id, private_identity in projection.composite_figi_by_stable_id
                }
                self._state.stage = "selection-complete"
                return receipt.canonical_bytes()
        except BaseException:
            self._state.stage = "failure-pending"
            raise

    def acquire_selected_data(self, plan_bytes: bytes) -> bytes:
        return _empirical_boundary(
            self._state.failure_coordinator, lambda: self._acquire_selected_data(plan_bytes)
        )

    def _acquire_selected_data(self, plan_bytes: bytes) -> bytes:
        with _acquisition_control_operation(self._state.failure_coordinator):
            plan = bulk_acquisition_plan_from_bytes(bytes(plan_bytes))
            selection = self._state.selection
            universe = self._state.universe
            membership_by_id = self._state.membership_by_id
            if (
                self._state.stage != "selection-complete"
                or selection is None
                or universe is None
                or membership_by_id is None
                or plan.frozen_universe != universe
                or plan.selection_receipt_digest != selection.digest
            ):
                raise MassiveAcquisitionError(
                    "selected acquisition lacks exact selection authority"
                )
            if not _stricter_budget(plan.budget, self._state.binding.budget):
                raise MassiveAcquisitionError("selected acquisition budget is not stricter")
            self._state.stage = "selected-started"
        starting_requests = self._state.client.network_requests
        starting_elapsed = self._state.client.elapsed_seconds
        try:
            with _selected_calendar_operation(self._state.failure_coordinator):
                identities = (*universe.selected_instrument_ids, universe.benchmark_instrument_id)
                if set(identities) - set(membership_by_id):
                    raise MassiveResponseDriftError(
                        "frozen universe is not bound to the in-memory typed membership authority"
                    )
                calendar_value = {
                    "calendar_version": self._state.binding.horizon.calendar_version,
                    "sessions": [
                        {
                            "closes_at": value.closes_at.value.isoformat(),
                            "early_close": value.early_close,
                            "index": value.index,
                            "opens_at": value.opens_at.value.isoformat(),
                            "session_date": value.session_date.isoformat(),
                        }
                        for value in self._state.binding.horizon.sessions
                    ],
                }
                manifests: list[PrivateArtifactManifest] = [
                    self._manifest(
                        BulkArtifactPhase.SELECTED,
                        selected_artifact_labels(universe)[0],
                        0,
                        calendar_value,
                        (),
                    )
                ]
            event_pages_by_id: dict[str, tuple[_ProviderPage, ...]] = {}
            events_by_id: dict[str, tuple[Mapping[str, object], ...]] = {}
            intervals_by_id: dict[str, tuple[_TickerInterval, ...]] = {}
            with _selected_ticker_events_operation(self._state.failure_coordinator):
                for stable_id in identities:
                    current_ticker, provider_identity = membership_by_id[stable_id]
                    pages = self._ticker_event_pages(
                        session0_ticker=current_ticker,
                        expected_composite_figi=provider_identity,
                        budget=plan.budget,
                    )
                    events = self._event_values(
                        pages,
                        expected_composite_figi=provider_identity,
                    )
                    intervals = self._ticker_intervals(current_ticker, events)
                    event_pages_by_id[stable_id] = pages
                    events_by_id[stable_id] = events
                    intervals_by_id[stable_id] = intervals
                self._reject_interval_collisions(intervals_by_id)
            with _selected_splits_operation(self._state.failure_coordinator):
                split_artifacts, splits = self._acquire_global_action(plan.budget, kind="split")
            with _selected_dividends_operation(self._state.failure_coordinator):
                dividend_artifacts, dividends = self._acquire_global_action(
                    plan.budget, kind="cash_dividend"
                )
            with _selected_finalization_operation(self._state.failure_coordinator):
                all_actions_artifacts = (*split_artifacts, *dividend_artifacts)
                all_actions = _combine_global_actions(splits, dividends)
            series: list[EmpiricalInstrumentSeries] = []
            action_sources: list[PrivateCorporateActionSource] = []
            pending_holdout_actions: list[tuple[str, tuple[dict[str, object], ...]]] = []
            for offset, stable_id in enumerate(identities):
                event_pages = event_pages_by_id[stable_id]
                events = events_by_id[stable_id]
                intervals = intervals_by_id[stable_id]
                with _selected_minutes_operation(self._state.failure_coordinator):
                    minute_artifacts: list[AcquiredArtifact] = []
                    minute_values: list[Mapping[str, object]] = []
                    for interval in intervals:
                        pages = self._pages(
                            HistoricalDataRequest(
                                (
                                    f"/v2/aggs/ticker/{interval.ticker}/range/1/minute/"
                                    f"{self._state.binding.horizon.sessions[interval.first_session_index].session_date}/"
                                    f"{self._state.binding.horizon.sessions[interval.last_session_index].session_date}"
                                ),
                                (
                                    ("adjusted", "false"),
                                    ("limit", "50000"),
                                    ("sort", "asc"),
                                ),
                            ),
                            plan.budget,
                        )
                        minute_artifacts.extend(page.artifact for page in pages)
                        minute_values.extend(
                            self._minute_values(
                                pages,
                                ticker=interval.ticker,
                                first_session=interval.first_session_index,
                                last_session=interval.last_session_index,
                            )
                        )
                    empirical_series, normalized_minutes = self._normalize_minutes(
                        stable_id, minute_values
                    )
                with _selected_finalization_operation(self._state.failure_coordinator):
                    series.append(empirical_series)
                    filtered_actions = self._actions_for(
                        stable_id,
                        intervals,
                        all_actions,
                        events,
                    )
                    base = 1 + offset * 3
                    minute_manifest = self._manifest(
                        BulkArtifactPhase.SELECTED,
                        f"selected:minutes:{stable_id}",
                        base,
                        normalized_minutes,
                        tuple(minute_artifacts),
                    )
                    action_manifest = self._manifest(
                        BulkArtifactPhase.SELECTED,
                        f"selected:actions:{stable_id}",
                        base + 1,
                        _normalized_provider_value(filtered_actions),
                        (
                            *all_actions_artifacts,
                            *(page.artifact for page in event_pages),
                        ),
                    )
                    event_manifest = self._manifest(
                        BulkArtifactPhase.SELECTED,
                        f"selected:ticker-events:{stable_id}",
                        base + 2,
                        _normalized_provider_value(list(events)),
                        tuple(page.artifact for page in event_pages),
                    )
                    manifests.extend((minute_manifest, action_manifest, event_manifest))
                    action_identity = RawArtifactIdentity(
                        action_manifest.semantic_label,
                        action_manifest.content_sha256,
                        action_manifest.byte_length,
                    )
                    action_sources.extend(
                        self._action_sources(stable_id, action_identity, filtered_actions)
                    )
                    pending_holdout_actions.append(
                        (stable_id, tuple(dict(value) for value in filtered_actions))
                    )
            with _selected_finalization_operation(self._state.failure_coordinator):
                checkpoint = BulkCheckpoint(
                    plan.generation_id,
                    BulkArtifactPhase.SELECTED,
                    plan.digest,
                    tuple(manifests),
                    self._state.client.network_requests - starting_requests,
                    sum(value.byte_length for value in manifests),
                    math.ceil(max(0.0, self._state.client.elapsed_seconds - starting_elapsed)),
                    True,
                )
                all_manifests = (*selection.checkpoint.completed_artifacts, *manifests)
                artifact_digest = _digest([value.payload() for value in all_manifests])
                dataset_identity = _digest(
                    {"artifacts": artifact_digest, "generation": plan.generation_id}
                )
                bundle_manifest = PrivateBundleManifest(
                    plan.generation_id,
                    plan.probe_summary_digest,
                    _digest({"dataset": dataset_identity, "selection": selection.digest}),
                    dataset_identity,
                    universe.digest,
                    selection.digest,
                    selection.checkpoint.digest,
                    checkpoint.digest,
                    artifact_digest,
                    len(all_manifests),
                )
                receipt = BulkAcquisitionReceipt(bundle_manifest, selection.checkpoint, checkpoint)
                raw_holdout = RawHoldoutSeal(
                    dataset_identity,
                    universe.digest,
                    SessionRange(400, 404),
                    SessionRange(405, 499),
                    tuple(
                        RawArtifactIdentity(
                            value.semantic_label.replace("selected:", "holdout:", 1),
                            value.content_sha256,
                            value.byte_length,
                        )
                        for value in manifests[1:]
                    ),
                )
                selected_series = tuple(series[:-1])
                benchmark_series = series[-1]
                pre_selected = tuple(
                    EmpiricalInstrumentSeries(value.stable_instrument_id, value.bars[:400])
                    for value in selected_series
                )
                pre_benchmark = EmpiricalInstrumentSeries(
                    benchmark_series.stable_instrument_id, benchmark_series.bars[:400]
                )
                source = build_private_bundle_source(
                    receipt,
                    universe,
                    pre_selected,
                    pre_benchmark,
                    tuple(action_sources),
                    raw_holdout,
                )
                self._state.receipt = receipt
                self._state.selected_series = selected_series
                self._state.benchmark_series = benchmark_series
                self._state.pending_holdout_actions = tuple(pending_holdout_actions)
                self._state.raw_holdout = raw_holdout
                self._state.stage = "selected-complete"
                return source.canonical_bytes()
        except BaseException:
            self._state.stage = "failure-pending"
            raise

    def _acquire_global_action(
        self, budget: AcquisitionBudget, *, kind: str
    ) -> tuple[tuple[AcquiredArtifact, ...], tuple[Mapping[str, object], ...]]:
        artifacts: list[AcquiredArtifact] = []
        values: list[Mapping[str, object]] = []
        first = self._state.binding.horizon.sessions[0].session_date.isoformat()
        last = self._state.binding.horizon.sessions[-1].session_date.isoformat()
        try:
            path, lower, upper, sort = {
                "split": (
                    "split",
                    "/v3/reference/splits",
                    "execution_date.gte",
                    "execution_date.lte",
                    "execution_date",
                )[1:],
                "cash_dividend": (
                    "cash_dividend",
                    "/v3/reference/dividends",
                    "ex_dividend_date.gte",
                    "ex_dividend_date.lte",
                    "ex_dividend_date",
                )[1:],
            }[kind]
        except KeyError as error:
            raise ValueError("global action kind is not allowlisted") from error
        prior_action_date: date | None = None
        pages = self._pages(
            HistoricalDataRequest(
                path,
                (
                    (lower, first),
                    (upper, last),
                    ("limit", "1000"),
                    ("order", "asc"),
                    ("sort", sort),
                ),
            ),
            budget,
        )
        for page in pages:
            artifacts.append(page.artifact)
            for value in self._counted_results(
                page,
                label=kind,
                v2_counts=False,
                page_limit=1000,
            ):
                raw_date = value.get(sort)
                ticker = value.get("ticker")
                try:
                    action_date = date.fromisoformat(cast(str, raw_date))
                except (TypeError, ValueError) as error:
                    raise MassiveResponseDriftError(f"{kind} date is not canonical") from error
                if (
                    type(raw_date) is not str
                    or action_date.isoformat() != raw_date
                    or not date.fromisoformat(first) <= action_date <= date.fromisoformat(last)
                    or type(ticker) is not str
                    or not ticker
                ):
                    raise MassiveResponseDriftError(
                        f"{kind} escaped its exact ticker/date request scope"
                    )
                if prior_action_date is not None and action_date < prior_action_date:
                    raise MassiveResponseDriftError(
                        f"{kind} pagination is not in the requested date order"
                    )
                prior_action_date = action_date
                if kind == "split":
                    split_from = _provider_decimal(value.get("split_from"), field="split_from")
                    split_to = _provider_decimal(value.get("split_to"), field="split_to")
                    if split_from == split_to:
                        raise MassiveResponseDriftError("split ratio is a no-op")
                else:
                    if value.get("currency") != "USD":
                        raise MassiveResponseDriftError("cash dividend currency is not exact USD")
                    _provider_decimal(value.get("cash_amount"), field="cash dividend")
                action_id = value.get("id")
                if type(action_id) is not str or not action_id:
                    raise MassiveResponseDriftError(
                        f"{kind} lacks one stable provider action identity"
                    )
                values.append({**value, "_kind": kind})
        action_ids = [cast(str, value["id"]) for value in values]
        if len(set(action_ids)) != len(action_ids):
            raise MassiveResponseDriftError("global corporate actions contain duplicate identities")
        return tuple(artifacts), tuple(values)

    @staticmethod
    def _event_values(
        pages: Sequence[_ProviderPage],
        *,
        expected_composite_figi: str,
    ) -> tuple[Mapping[str, object], ...]:
        values: list[Mapping[str, object]] = []
        seen_dates: set[date] = set()
        seen_tickers: set[str] = set()
        prior_event_date: date | None = None
        expected_path: str | None = None
        if not MassiveHttpsClient._valid_composite_figi(expected_composite_figi):
            raise MassiveResponseDriftError(
                "ticker-event decoder lacks its authoritative stable provider identity"
            )
        for page_index, page in enumerate(pages):
            path_parts = page.request.path.split("/")
            query = dict(page.request.query)
            if (
                len(path_parts) != 6
                or path_parts[:4] != ["", "vX", "reference", "tickers"]
                or path_parts[-1] != "events"
            ):
                raise MassiveResponseDriftError(
                    "ticker-event page escaped its stable-identity request scope"
                )
            if page_index == 0:
                if query != {"types": "ticker_change"}:
                    raise MassiveResponseDriftError(
                        "ticker-event page escaped its stable-identity request scope"
                    )
                locator = path_parts[-2]
                if locator != expected_composite_figi:
                    try:
                        MassiveHttpsClient._provider_ticker(
                            locator, label="ticker-event fallback locator"
                        )
                    except MassiveResponseDriftError as error:
                        raise MassiveResponseDriftError(
                            "ticker-event page escaped its stable-identity request scope"
                        ) from error
                expected_path = page.request.path
            elif (
                page.request.path != expected_path
                or set(query) != {"cursor"}
                or not query.get("cursor")
            ):
                raise MassiveResponseDriftError(
                    "ticker-event page escaped its stable-identity request scope"
                )
            events = MassiveHttpsClient._validated_ticker_event_envelope(
                page.payload,
                expected_composite_figi=expected_composite_figi,
            )
            if len(events) > 1000 or (len(events) == 1000 and page.payload.get("next_url") is None):
                raise MassiveResponseDriftError(
                    "ticker events have ambiguous incomplete pagination"
                )
            if page.payload.get("next_url") is not None and len(events) != 1000:
                raise MassiveResponseDriftError("ticker events have a truncated continuation page")
            for item in events:
                if type(item) is not dict or item.get("type") != "ticker_change":
                    raise MassiveResponseDriftError("ticker-event payload has a non-change event")
                raw_date = item.get("date")
                change = item.get("ticker_change")
                try:
                    event_date = date.fromisoformat(cast(str, raw_date))
                except (TypeError, ValueError) as error:
                    raise MassiveResponseDriftError("ticker-event date is invalid") from error
                if type(change) is not dict:
                    raise MassiveResponseDriftError(
                        "ticker-event timeline is duplicate, conflicting, or malformed"
                    )
                ticker = MassiveHttpsClient._provider_ticker(
                    change.get("ticker"), label="ticker-change event"
                )
                if (
                    type(raw_date) is not str
                    or event_date.isoformat() != raw_date
                    or event_date in seen_dates
                    or ticker in seen_tickers
                    or (prior_event_date is not None and event_date <= prior_event_date)
                ):
                    raise MassiveResponseDriftError(
                        "ticker-event timeline is duplicate, conflicting, or malformed"
                    )
                seen_dates.add(event_date)
                seen_tickers.add(ticker)
                prior_event_date = event_date
                values.append(cast(Mapping[str, object], item))
        return tuple(values)

    def _ticker_intervals(
        self,
        current: str,
        events: Sequence[Mapping[str, object]],
    ) -> tuple[_TickerInterval, ...]:
        sessions = self._state.binding.horizon.sessions
        date_to_index = {value.session_date: value.index for value in sessions}
        first_date = sessions[0].session_date
        last_date = sessions[-1].session_date
        session_zero = [
            value for value in events if date.fromisoformat(cast(str, value["date"])) == first_date
        ]
        if session_zero:
            change = cast(Mapping[str, object], session_zero[0]["ticker_change"])
            if change.get("ticker") != current:
                raise MassiveResponseDriftError(
                    "session-0 ticker event contradicts the date-scoped membership ticker"
                )
        boundaries: list[tuple[int, str]] = [(0, current)]
        for event in events:
            event_date = date.fromisoformat(cast(str, event["date"]))
            if event_date <= first_date:
                continue
            if event_date > last_date or event_date not in date_to_index:
                raise MassiveResponseDriftError(
                    "ticker change escaped or cannot bind the completed-session horizon"
                )
            change = cast(Mapping[str, object], event["ticker_change"])
            ticker = cast(str, change["ticker"])
            if ticker == boundaries[-1][1]:
                raise MassiveResponseDriftError("ticker-change timeline contains a no-op")
            boundaries.append((date_to_index[event_date], ticker))
        intervals = tuple(
            _TickerInterval(
                ticker,
                start,
                (boundaries[index + 1][0] - 1) if index + 1 < len(boundaries) else 499,
            )
            for index, (start, ticker) in enumerate(boundaries)
        )
        if intervals[0].first_session_index != 0 or intervals[-1].last_session_index != 499:
            raise MassiveResponseDriftError("ticker intervals do not cover the complete horizon")
        return intervals

    @staticmethod
    def _reject_interval_collisions(
        values: Mapping[str, tuple[_TickerInterval, ...]],
    ) -> None:
        occupied: dict[str, list[tuple[int, int, str]]] = {}
        for stable_id, intervals in values.items():
            for interval in intervals:
                for first, last, _existing_id in occupied.get(interval.ticker, []):
                    if max(first, interval.first_session_index) <= min(
                        last, interval.last_session_index
                    ):
                        raise MassiveResponseDriftError(
                            "ticker alias overlaps two stable identities in the same session"
                        )
                occupied.setdefault(interval.ticker, []).append(
                    (interval.first_session_index, interval.last_session_index, stable_id)
                )

    def _normalize_minutes(
        self, stable_id: str, values: list[Mapping[str, object]]
    ) -> tuple[EmpiricalInstrumentSeries, list[dict[str, object]]]:
        by_session: dict[int, list[tuple[int, Mapping[str, object]]]] = {}
        session_by_date = {
            value.session_date: value for value in self._state.binding.horizon.sessions
        }
        for value in values:
            timestamp = value.get("t")
            if type(timestamp) is not int or timestamp % 60_000:
                raise MassiveResponseDriftError("selected minute timestamp is invalid")
            instant = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=timestamp)
            local_date = instant.astimezone(_NEW_YORK).date()
            session = session_by_date.get(local_date)
            if session is not None and session.opens_at.value <= instant < session.closes_at.value:
                by_session.setdefault(session.index, []).append((timestamp, value))
        bars: list[EmpiricalSessionBar] = []
        normalized: list[dict[str, object]] = []
        for session_index in range(500):
            minute_values = sorted(by_session.get(session_index, ()))
            if not minute_values:
                raise MassiveResponseDriftError("selected series lacks a regular-session minute")
            if len({value[0] for value in minute_values}) != len(minute_values):
                raise MassiveResponseDriftError("selected minute timestamps are duplicated")
            first = minute_values[0][1]
            last = minute_values[-1][1]
            with localcontext(real_data_decimal_context()):
                volume = sum(
                    int(_provider_decimal(value.get("v"), field="minute volume", positive=False))
                    for _, value in minute_values
                )
            open_reference_volume = int(
                _provider_decimal(first.get("v"), field="open volume", positive=False)
            )
            close_reference_volume = int(
                _provider_decimal(last.get("v"), field="close volume", positive=False)
            )
            if volume <= 0 or open_reference_volume <= 0 or close_reference_volume <= 0:
                raise MassiveResponseDriftError(
                    "selected session lacks positive authoritative trade volume"
                )
            bar = EmpiricalSessionBar(
                session_index,
                _provider_decimal(first.get("o"), field="minute open"),
                _provider_decimal(last.get("c"), field="minute close"),
                volume,
                open_reference_volume,
                close_reference_volume,
            )
            bars.append(bar)
            normalized.append(
                {
                    "close": str(bar.raw_close),
                    "close_reference_volume": bar.close_reference_volume,
                    "open": str(bar.raw_open),
                    "open_reference_volume": bar.open_reference_volume,
                    "session_index": session_index,
                    "stable_instrument_id": stable_id,
                    "volume": bar.volume,
                }
            )
        return EmpiricalInstrumentSeries(stable_id, tuple(bars)), normalized

    def _actions_for(
        self,
        stable_id: str,
        intervals: tuple[_TickerInterval, ...],
        global_actions: tuple[Mapping[str, object], ...],
        events: tuple[Mapping[str, object], ...],
    ) -> list[dict[str, object]]:
        date_to_index = {
            value.session_date: value.index for value in self._state.binding.horizon.sessions
        }
        values: list[dict[str, object]] = []
        for value in global_actions:
            raw_date = value.get(
                "execution_date" if value.get("_kind") == "split" else "ex_dividend_date"
            )
            if type(raw_date) is not str:
                raise MassiveResponseDriftError("corporate action date is invalid")
            try:
                session_index = date_to_index[date.fromisoformat(raw_date)]
            except (KeyError, ValueError) as error:
                raise MassiveResponseDriftError("corporate action escaped the horizon") from error
            matching = tuple(interval for interval in intervals if interval.contains(session_index))
            if len(matching) != 1:
                raise MassiveResponseDriftError(
                    "corporate action lacks one effective ticker interval"
                )
            if value.get("ticker") == matching[0].ticker:
                values.append(dict(value))
        values.extend(
            {**dict(value), "_kind": "ticker_change"}
            for value in events
            if date.fromisoformat(cast(str, value["date"])) in date_to_index
        )
        return [{**value, "stable_instrument_id": stable_id} for value in values]


class MassivePrivateHoldoutRelease(_MassiveEmpiricalBase):
    """Configuration-independent one-time claim over the shared private source."""

    def register_pre_holdout(self, commitment_bytes: bytes) -> bytes:
        commitment = pre_holdout_commitment_from_bytes(bytes(commitment_bytes))
        state = self._state
        if (
            state.stage != "selected-complete"
            or state.raw_holdout is None
            or commitment.holdout_identity != state.raw_holdout.raw_identity
            or state.registered is not None
        ):
            raise MassiveAcquisitionError("holdout registration failed closed")
        canonical = commitment.canonical_bytes()
        state.registered = bytes(canonical)
        state.selected_configuration_id = commitment.selected_configuration_id
        state.stage = "registered"
        return bytes(canonical)

    def claim_holdout_once(self, commitment_bytes: bytes) -> bytes:
        state = self._state
        supplied = bytes(commitment_bytes)
        if state.stage != "registered" or state.registered != supplied:
            raise MassiveAcquisitionError("holdout claim failed closed")
        # Consume the configuration-independent claim before any fallible decode/read/build.
        state.stage = "claimed"
        commitment = pre_holdout_commitment_from_bytes(supplied)
        if (
            state.receipt is None
            or state.universe is None
            or state.selected_series is None
            or state.benchmark_series is None
            or state.pending_holdout_actions is None
            or state.raw_holdout is None
            or state.selected_configuration_id is None
        ):
            raise MassiveAcquisitionError("claimed holdout source is incomplete")
        release_identity = _digest(
            {
                "commitment_digest": commitment.digest,
                "holdout_identity": state.raw_holdout.raw_identity,
                "release_ordinal": 1,
            }
        )
        receipt = HoldoutReleaseReceipt(
            commitment.digest,
            commitment.bundle_identity,
            commitment.bundle_manifest_digest,
            commitment.dataset_identity,
            commitment.frozen_universe_digest,
            state.raw_holdout.raw_identity,
            SessionRange(400, 404),
            state.raw_holdout.artifact_digest,
            SessionRange(405, 499),
            1,
            release_identity,
        )
        holdout_artifacts = {value.semantic_label: value for value in state.raw_holdout.artifacts}
        holdout_action_sources = tuple(
            source
            for stable_id, values in state.pending_holdout_actions
            for source in self._action_sources(
                stable_id,
                holdout_artifacts[f"holdout:actions:{stable_id}"],
                list(values),
            )
            if source.session_index >= 405
        )
        state.pending_holdout_actions = None
        source = build_private_holdout_source(
            receipt,
            state.universe,
            state.selected_series,
            state.benchmark_series,
            holdout_action_sources,
            state.selected_configuration_id,
        )
        state.stage = "released"
        return source.canonical_bytes()


def compose_massive_empirical_run(client: MassiveHttpsClient) -> EmpiricalRunController:
    """Derive the only empirical controller from one exact live probed client."""
    if type(client) is not MassiveHttpsClient:
        raise TypeError("empirical composition requires the exact MassiveHttpsClient")
    binding = client._verified_empirical_probe_binding()
    durable_authority = MassiveDurableEmpiricalAuthority(client)
    from ai_trading_lab.adapters.massive_empirical_failure_classifier import (
        _classify_massive_empirical_failure,
    )

    failure_coordinator = _EmpiricalFailureClosureCoordinator(
        durable_authority,
        _classify_massive_empirical_failure,
    )
    state = _PrivateState(client, binding, failure_coordinator)
    bulk = MassivePrivateBulkAcquisition(state)
    holdout = MassivePrivateHoldoutRelease(state)
    lean = RealDataLeanValidationEngine()
    service = _compose_deferred_real_data_validation(
        bulk,
        holdout,
        lean,
        durable_authority,
        failure_coordinator,
        frozen_horizon=binding.horizon,
        probe_summary_digest=binding.summary_digest,
    )
    return _compose_empirical_run_controller(
        service,
        generation_id=binding.horizon.generation_id,
        probe_summary_digest=binding.summary_digest,
        budget=binding.budget,
    )


__all__ = (
    "MassiveDurableEmpiricalAuthority",
    "MassivePrivateBulkAcquisition",
    "MassivePrivateHoldoutRelease",
    "compose_massive_empirical_run",
)
