"""Adversarial application tests for the M7 Slice 2 private authority boundary."""

from __future__ import annotations

import gc
import inspect
import itertools
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal, DefaultContext, getcontext, localcontext, setcontext
from hashlib import sha256

import pytest

import ai_trading_lab.application.deferred_real_data_validation as deferred_application
from ai_trading_lab.adapters.massive import _MassiveTransportError
from ai_trading_lab.adapters.massive_empirical_failure_classifier import (
    _classify_massive_empirical_failure,
)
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
from ai_trading_lab.application.ports.empirical_diagnostics import (
    EmpiricalFailureDiagnostic,
)
from ai_trading_lab.application.ports.real_data_probe import FrozenProbeHorizon
from ai_trading_lab.application.real_data_validation import (
    AcquiredPrivateBundle,
    DeferredRealDataValidation,
    DeferredRealDataValidationFailure,
)
from ai_trading_lab.domain.parameter_screening import canonical_screening_configurations
from ai_trading_lab.domain.real_data_validation import (
    CALENDAR_VERSION,
    NEUTRAL_MEMBERSHIP_IDENTITY_POLICY_VERSION,
    STARTING_EQUITY,
    AccountingSnapshot,
    AcquisitionBudget,
    BenchmarkSelection,
    BulkAcquisitionReceipt,
    BulkArtifactPhase,
    BulkCheckpoint,
    CloseValuation,
    CompletedRoundTrip,
    CorporateActionEvent,
    CorporateActionType,
    ExecutedFill,
    FeeEvent,
    FillSide,
    FoldPrimitiveSource,
    FrozenUniverse,
    HoldoutReleaseReceipt,
    LiquidityObservation,
    MembershipEligibilityAudit,
    MembershipIdentityExclusion,
    OpaqueSourceProvenance,
    OrderInstruction,
    PortfolioPrimitiveEvidence,
    PortfolioRole,
    PreHoldoutCommitment,
    PrivateArtifactManifest,
    PrivateBundleManifest,
    PrivateBundleSource,
    PrivateCorporateActionSource,
    PrivateHoldoutSource,
    PrivateValidationOutcome,
    RawArtifactIdentity,
    RawHoldoutSeal,
    RealDataLeanEvidence,
    ScheduledFillEvent,
    SelectionAcquisitionPlan,
    SelectionAcquisitionReceipt,
    SessionRange,
    SlippageEvent,
    bulk_acquisition_plan_from_bytes,
    completed_xnys_sessions,
    neutral_benchmark_identity_projection_sha256,
    neutral_membership_eligibility_projection_sha256,
    pre_holdout_commitment_from_bytes,
    private_bundle_source_from_bytes,
    private_holdout_source_from_bytes,
    real_data_decimal_context,
    real_data_lean_case_from_bytes,
    selected_artifact_labels,
    selection_acquisition_plan_from_bytes,
    selection_acquisition_receipt_from_bytes,
    selection_artifact_labels,
)
from ai_trading_lab.domain.temporal import UtcTimestamp

_DIGEST = sha256(b"m7-deferred").hexdigest()
_SEEDS = itertools.count()
_TEST_HORIZON_STARTED_AT = UtcTimestamp(datetime(2026, 8, 20, 23, tzinfo=UTC))
_TEST_HORIZON = FrozenProbeHorizon(
    "0" * 32,
    CALENDAR_VERSION,
    _TEST_HORIZON_STARTED_AT,
    completed_xnys_sessions(_TEST_HORIZON_STARTED_AT.value),
)
_TEST_PROBE_SUMMARY_DIGEST = sha256(b"issued-live-probe-summary").hexdigest()


@pytest.fixture(autouse=True)
def _fresh_application_issuance(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each unit test models one fresh empirical process; production has no reset surface."""
    monkeypatch.setattr(deferred_application, "_ISSUANCE", deferred_application._IssuanceBoundary())


def _canonical_digest(value: object) -> str:
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")
    ).hexdigest()


def _stable_id(value: object) -> str:
    return f"sid-v1-{_canonical_digest(value)}"


def _observations() -> tuple[LiquidityObservation, ...]:
    return tuple(
        LiquidityObservation(
            _stable_id("spy" if candidate == 60 else f"id-{candidate:02d}"),
            "spy" if candidate == 60 else f"s{candidate:02d}",
            session,
            Decimal("10"),
            1_000_000 - candidate,
            candidate == 60,
        )
        for candidate in range(61)
        for session in range(20)
    )


def _membership_audit() -> MembershipEligibilityAudit:
    eligible = tuple(sorted(_stable_id(f"id-{candidate:02d}") for candidate in range(60)))
    session0_date = _TEST_HORIZON.sessions[0].session_date
    projection_digest = neutral_membership_eligibility_projection_sha256(
        policy_version=NEUTRAL_MEMBERSHIP_IDENTITY_POLICY_VERSION,
        session0_date=session0_date,
        page_count=1,
        total_count=len(eligible),
        eligible_instrument_ids=eligible,
        exclusions=(),
    )
    return MembershipEligibilityAudit(
        NEUTRAL_MEMBERSHIP_IDENTITY_POLICY_VERSION,
        session0_date,
        OpaqueSourceProvenance(sha256(b"membership-request").hexdigest()),
        projection_digest,
        1,
        len(eligible),
        eligible,
        (),
    )


def _benchmark_selection() -> BenchmarkSelection:
    stable_id = _stable_id("spy")
    session0_date = _TEST_HORIZON.sessions[0].session_date
    return BenchmarkSelection(
        stable_id,
        session0_date,
        OpaqueSourceProvenance(sha256(b"benchmark-request").hexdigest()),
        neutral_benchmark_identity_projection_sha256(
            stable_instrument_id=stable_id,
            session0_date=session0_date,
            ticker="SPY",
            security_kind="ETF",
            benchmark_only=True,
        ),
    )


def _artifacts(
    phase: BulkArtifactPhase, labels: tuple[str, ...], seed: bytes
) -> tuple[PrivateArtifactManifest, ...]:
    return tuple(
        PrivateArtifactManifest(
            phase,
            label,
            f"private/m7/{phase.value}-{index:03d}.json",
            sha256(seed + f"request:{phase.value}:{index}".encode()).hexdigest(),
            sha256(seed + f"content:{phase.value}:{index}".encode()).hexdigest(),
            10,
            index,
        )
        for index, label in enumerate(labels)
    )


def test_bulk_checkpoint_counts_provider_requests_not_typed_derivations() -> None:
    artifacts = _artifacts(
        BulkArtifactPhase.SELECTION,
        selection_artifact_labels()[:2],
        b"shared-provider-response",
    )

    checkpoint = BulkCheckpoint(
        "generation",
        BulkArtifactPhase.SELECTION,
        _DIGEST,
        artifacts,
        1,
        sum(value.byte_length for value in artifacts),
        1,
        True,
    )

    assert checkpoint.cumulative_requests == 1
    with pytest.raises(ValueError, match="require provider request evidence"):
        BulkCheckpoint(
            "generation",
            BulkArtifactPhase.SELECTION,
            _DIGEST,
            artifacts,
            0,
            sum(value.byte_length for value in artifacts),
            1,
            True,
        )


def _selection_checkpoint(plan_digest: str = _DIGEST) -> BulkCheckpoint:
    artifacts = _artifacts(
        BulkArtifactPhase.SELECTION,
        selection_artifact_labels(),
        b"membership-contract",
    )
    return BulkCheckpoint(
        _TEST_HORIZON.generation_id,
        BulkArtifactPhase.SELECTION,
        plan_digest,
        artifacts,
        len(artifacts),
        sum(value.byte_length for value in artifacts),
        1,
        True,
    )


def test_identity_exclusion_cannot_be_revived_by_high_price_or_liquidity() -> None:
    eligible = tuple(sorted(_stable_id(f"id-{candidate:02d}") for candidate in range(60)))
    exclusions = (
        MembershipIdentityExclusion(
            sha256(b"excluded-row").hexdigest(),
            "EXCLUDED",
            "identity_evidence_unavailable",
        ),
    )
    session0_date = _TEST_HORIZON.sessions[0].session_date
    audit = MembershipEligibilityAudit(
        NEUTRAL_MEMBERSHIP_IDENTITY_POLICY_VERSION,
        session0_date,
        OpaqueSourceProvenance(sha256(b"membership-request-with-exclusion").hexdigest()),
        neutral_membership_eligibility_projection_sha256(
            policy_version=NEUTRAL_MEMBERSHIP_IDENTITY_POLICY_VERSION,
            session0_date=session0_date,
            page_count=1,
            total_count=61,
            eligible_instrument_ids=eligible,
            exclusions=exclusions,
        ),
        1,
        61,
        eligible,
        exclusions,
    )
    payload = audit.payload()
    assert payload["eligible_count"] == 60
    assert payload["excluded_count"] == 1
    assert payload["total_count"] == 61
    assert payload["reason_counts"] == {"identity_evidence_unavailable": 1}
    with pytest.raises(ValueError, match="not allowlisted"):
        MembershipIdentityExclusion(
            sha256(b"private-provider-reason").hexdigest(),
            "EXCLUDED",
            "missing_composite_figi",
        )
    excluded_prices = tuple(
        LiquidityObservation(
            _stable_id("excluded-id"),
            "EXCLUDED",
            session,
            Decimal("1000000"),
            1_000_000_000,
            False,
        )
        for session in range(20)
    )

    with pytest.raises(ValueError, match="escaped identity-eligible membership"):
        SelectionAcquisitionReceipt(
            _DIGEST,
            _selection_checkpoint(),
            audit,
            _benchmark_selection(),
            (*_observations(), *excluded_prices),
        )


def test_old_selection_source_schema_cannot_satisfy_repaired_receipt() -> None:
    receipt = SelectionAcquisitionReceipt(
        _DIGEST,
        _selection_checkpoint(),
        _membership_audit(),
        _benchmark_selection(),
        _observations(),
    )
    for old_schema in (
        "m7-private-selection-source-v1",
        "m7-private-selection-source-v2",
    ):
        payload = json.loads(receipt.canonical_bytes())
        payload["schema"] = old_schema
        old = json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
            "ascii"
        )

        with pytest.raises(ValueError, match="selection source schema"):
            selection_acquisition_receipt_from_bytes(old)


def test_current_selection_round_trip_rejects_provider_private_serialized_shapes() -> None:
    receipt = SelectionAcquisitionReceipt(
        _DIGEST,
        _selection_checkpoint(),
        _membership_audit(),
        _benchmark_selection(),
        _observations(),
    )
    raw = receipt.canonical_bytes()
    assert selection_acquisition_receipt_from_bytes(raw) == receipt

    def encoded(payload: dict[str, object]) -> bytes:
        return json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
            "ascii"
        )

    mutations: list[dict[str, object]] = []

    private_policy = json.loads(raw)
    private_policy["membership_audit"]["policy_version"] = "m7-xnys-cs-composite-figi-v2"
    mutations.append(private_policy)

    private_reason = json.loads(raw)
    private_reason["membership_audit"]["reason_counts"] = {"missing_composite_figi": 0}
    mutations.append(private_reason)

    raw_membership_identity = json.loads(raw)
    raw_membership_identity["membership_audit"]["eligible_instrument_ids"][0] = "BBG000000016"
    mutations.append(raw_membership_identity)

    raw_benchmark_identity = json.loads(raw)
    raw_benchmark_identity["benchmark_selection"]["stable_instrument_id"] = "BBG000000025"
    mutations.append(raw_benchmark_identity)

    provider_named_field = json.loads(raw)
    benchmark = provider_named_field["benchmark_selection"]
    benchmark["provider_type"] = benchmark.pop("security_kind")
    mutations.append(provider_named_field)

    private_membership_digest = json.loads(raw)
    membership_audit = private_membership_digest["membership_audit"]
    membership_audit["eligibility_projection_sha256"] = membership_audit["source_provenance"][
        "evidence_sha256"
    ]
    mutations.append(private_membership_digest)

    private_benchmark_digest = json.loads(raw)
    benchmark = private_benchmark_digest["benchmark_selection"]
    benchmark["identity_projection_sha256"] = benchmark["source_provenance"]["evidence_sha256"]
    mutations.append(private_benchmark_digest)

    for payload in mutations:
        with pytest.raises(ValueError):
            selection_acquisition_receipt_from_bytes(encoded(payload))


def test_neutral_projection_digests_are_recomputed_but_private_provenance_is_opaque() -> None:
    audit = _membership_audit()
    benchmark = _benchmark_selection()

    assert audit.source_provenance.evidence_sha256 == sha256(b"membership-request").hexdigest()
    assert benchmark.source_provenance.evidence_sha256 == sha256(b"benchmark-request").hexdigest()
    with pytest.raises(ValueError, match="membership eligibility projection digest"):
        replace(
            audit,
            eligibility_projection_sha256=audit.source_provenance.evidence_sha256,
        )
    with pytest.raises(ValueError, match="benchmark identity projection digest"):
        replace(
            benchmark,
            identity_projection_sha256=benchmark.source_provenance.evidence_sha256,
        )


def _core_evidence(
    session_range: SessionRange,
    universe: FrozenUniverse,
    *,
    round_trips: int,
    exit_price: Decimal = Decimal("102"),
    role: PortfolioRole = PortfolioRole.STRATEGY,
) -> PortfolioPrimitiveEvidence:
    if role is PortfolioRole.BENCHMARK:
        round_trips = 1
    orders: list[OrderInstruction] = []
    fills: list[ExecutedFill] = []
    held_by_session: dict[int, str] = {}
    for index in range(round_trips):
        entry_session = session_range.start + 2 * index
        exit_session = session_range.end if role is PortfolioRole.BENCHMARK else entry_session + 1
        stable_id = (
            universe.benchmark_instrument_id
            if role is PortfolioRole.BENCHMARK
            else universe.selected_instrument_ids[index]
        )
        entry = OrderInstruction(
            f"decision-entry-{index:02d}",
            f"order-entry-{index:02d}",
            stable_id,
            entry_session,
            ScheduledFillEvent.ENTRY,
            FillSide.BUY,
            190,
            Decimal("100"),
            Decimal("100"),
            1_000_000,
        )
        exit_order = OrderInstruction(
            f"decision-exit-{index:02d}",
            f"order-exit-{index:02d}",
            stable_id,
            exit_session,
            ScheduledFillEvent.EXIT,
            FillSide.SELL,
            190,
            exit_price,
            exit_price,
            1_000_000,
        )
        orders.extend((entry, exit_order))
        fills.extend(
            (
                ExecutedFill(
                    f"fill-entry-{index:02d}",
                    entry.order_id,
                    stable_id,
                    entry_session,
                    ScheduledFillEvent.ENTRY,
                    FillSide.BUY,
                    190,
                    Decimal("100"),
                ),
                ExecutedFill(
                    f"fill-exit-{index:02d}",
                    exit_order.order_id,
                    stable_id,
                    exit_session,
                    ScheduledFillEvent.EXIT,
                    FillSide.SELL,
                    190,
                    exit_price,
                ),
            )
        )
        held_by_session[entry_session] = stable_id
    valuations: list[CloseValuation] = []
    for session in range(session_range.start, session_range.end + 1):
        idle_id = (
            universe.benchmark_instrument_id
            if role is PortfolioRole.BENCHMARK
            else universe.selected_instrument_ids[-1]
        )
        valuations.append(CloseValuation(session, idle_id, Decimal("100")))
        held_id = held_by_session.get(session)
        if held_id is not None and held_id != idle_id:
            valuations.append(CloseValuation(session, held_id, Decimal("100")))
    return PortfolioPrimitiveEvidence(
        session_range,
        role,
        universe.digest,
        universe.benchmark_instrument_id,
        tuple(orders),
        tuple(fills),
        (),
        tuple(valuations),
    )


def _fold_sources(universe: FrozenUniverse) -> tuple[FoldPrimitiveSource, ...]:
    values: list[FoldPrimitiveSource] = []
    ranges = (SessionRange(245, 319), SessionRange(325, 399))
    for index, configuration in enumerate(canonical_screening_configurations()):
        for fold_index, validation in enumerate(ranges):
            values.append(
                FoldPrimitiveSource(
                    configuration.configuration_id,
                    fold_index,
                    _core_evidence(
                        validation,
                        universe,
                        round_trips=15,
                        exit_price=Decimal("102") + Decimal(index),
                    ),
                    _core_evidence(
                        validation,
                        universe,
                        round_trips=1,
                        exit_price=Decimal("100"),
                        role=PortfolioRole.BENCHMARK,
                    ),
                )
            )
    return tuple(values)


def _lean_evidence(core: PortfolioPrimitiveEvidence) -> PortfolioPrimitiveEvidence:
    engine_fills: list[ExecutedFill] = []
    fees: list[FeeEvent] = []
    slippage: list[SlippageEvent] = []
    for order in core.orders:
        share = min(Decimal(order.quantity) / order.reference_volume, Decimal("0.025"))
        per_share = (order.slippage_reference_price * Decimal("0.1") * share * share).quantize(
            Decimal("0.000000000000000001")
        )
        price = (
            order.base_execution_price + per_share
            if order.side is FillSide.BUY
            else order.base_execution_price - per_share
        ).quantize(Decimal("0.000000000000000001"))
        original = next(value for value in core.fills if value.order_id == order.order_id)
        engine_fills.append(
            ExecutedFill(
                original.fill_id,
                original.order_id,
                original.stable_instrument_id,
                original.session_index,
                original.event,
                original.side,
                original.quantity,
                price,
            )
        )
        fill_value = (price * order.quantity).quantize(Decimal("0.000000000000000001"))
        fees.append(
            FeeEvent(
                order.order_id,
                min(
                    max(Decimal(order.quantity) * Decimal("0.005"), Decimal("1")),
                    fill_value * Decimal("0.01"),
                ).quantize(Decimal("0.000000000000000001")),
            )
        )
        slippage.append(
            SlippageEvent(
                order.order_id,
                (per_share * order.quantity).quantize(Decimal("0.000000000000000001")),
            )
        )
    fill_by_order = {value.order_id: value for value in engine_fills}
    fee_by_order = {value.order_id: value.amount for value in fees}
    valuation = {
        (value.session_index, value.stable_instrument_id): value.raw_close
        for value in core.close_valuations
    }
    cash = STARTING_EQUITY
    holdings: dict[str, int] = {}
    entries: dict[str, str] = {}
    snapshots: list[AccountingSnapshot] = []
    trips: list[CompletedRoundTrip] = []
    orders_by_session = {value.session_index: value for value in core.orders}
    for session in range(core.evaluation_range.start, core.evaluation_range.end + 1):
        session_order = orders_by_session.get(session)
        if session_order is not None:
            fill = fill_by_order[session_order.order_id]
            if session_order.event is ScheduledFillEvent.ENTRY:
                cash -= fill.execution_price * fill.quantity
                holdings[session_order.stable_instrument_id] = fill.quantity
                entries[session_order.stable_instrument_id] = session_order.order_id
            else:
                cash += fill.execution_price * fill.quantity
                holdings[session_order.stable_instrument_id] = 0
                trips.append(
                    CompletedRoundTrip(
                        session_order.stable_instrument_id,
                        entries.pop(session_order.stable_instrument_id),
                        session_order.order_id,
                    )
                )
            cash -= fee_by_order[session_order.order_id]
        held = tuple(sorted((key, value) for key, value in holdings.items() if value))
        equity = cash + sum(
            Decimal(quantity) * valuation[(session, stable_id)] for stable_id, quantity in held
        )
        snapshots.append(AccountingSnapshot(session, cash, held, equity))
    return PortfolioPrimitiveEvidence(
        core.evaluation_range,
        core.portfolio_role,
        core.frozen_universe_digest,
        core.benchmark_instrument_id,
        core.orders,
        tuple(engine_fills),
        core.corporate_actions,
        core.close_valuations,
        tuple(fees),
        tuple(slippage),
        tuple(snapshots),
        tuple(trips),
    )


class _Bulk:
    def __init__(self, *, seed: bytes | None = None, wrong_generation: bool = False) -> None:
        self.seed = seed if seed is not None else f"seed-{next(_SEEDS)}".encode()
        self.wrong_generation = wrong_generation
        self.calls: list[str] = []
        self.aborted = False
        self.selection: SelectionAcquisitionReceipt | None = None
        self.source: PrivateBundleSource | None = None

    def acquire_selection_inputs(self, plan_bytes: bytes) -> bytes:
        self.calls.append("selection")
        plan = selection_acquisition_plan_from_bytes(plan_bytes)
        generation = "wrong-generation" if self.wrong_generation else plan.generation_id
        artifacts = _artifacts(BulkArtifactPhase.SELECTION, selection_artifact_labels(), self.seed)
        checkpoint = BulkCheckpoint(
            generation,
            BulkArtifactPhase.SELECTION,
            plan.digest,
            artifacts,
            len(artifacts),
            sum(value.byte_length for value in artifacts),
            13,
            True,
        )
        self.selection = SelectionAcquisitionReceipt(
            plan.digest,
            checkpoint,
            _membership_audit(),
            _benchmark_selection(),
            _observations(),
        )
        return self.selection.canonical_bytes()

    def acquire_selected_data(self, plan_bytes: bytes) -> bytes:
        self.calls.append("selected")
        plan = bulk_acquisition_plan_from_bytes(plan_bytes)
        assert self.selection is not None
        artifacts = _artifacts(
            BulkArtifactPhase.SELECTED, selected_artifact_labels(plan.frozen_universe), self.seed
        )
        checkpoint = BulkCheckpoint(
            plan.generation_id,
            BulkArtifactPhase.SELECTED,
            plan.digest,
            artifacts,
            len(artifacts),
            sum(value.byte_length for value in artifacts),
            13,
            True,
        )
        all_artifacts = (*self.selection.checkpoint.completed_artifacts, *artifacts)
        manifest = PrivateBundleManifest(
            plan.generation_id,
            plan.probe_summary_digest,
            sha256(self.seed + b":bundle").hexdigest(),
            sha256(self.seed + b":dataset").hexdigest(),
            plan.frozen_universe.digest,
            self.selection.digest,
            self.selection.checkpoint.digest,
            checkpoint.digest,
            _canonical_digest([value.payload() for value in all_artifacts]),
            len(all_artifacts),
        )
        receipt = BulkAcquisitionReceipt(manifest, self.selection.checkpoint, checkpoint)
        raw_artifacts = tuple(
            RawArtifactIdentity(
                value.semantic_label.replace("selected:", "holdout:", 1),
                value.content_sha256,
                value.byte_length,
            )
            for value in artifacts[1:]
        )
        self.source = PrivateBundleSource(
            receipt,
            plan.frozen_universe,
            "code-v1",
            "cost-v1",
            "split-v1",
            _fold_sources(plan.frozen_universe),
            (),
            RawHoldoutSeal(
                manifest.dataset_identity,
                plan.frozen_universe.digest,
                SessionRange(400, 404),
                SessionRange(405, 499),
                raw_artifacts,
            ),
        )
        return self.source.canonical_bytes()


class _Holdout:
    def __init__(
        self,
        bulk: _Bulk,
        *,
        claim_error: bool = False,
        invalid_core: bool = False,
        invalid_benchmark: bool = False,
        orphan_cash_in_lieu: bool = False,
        malformed_terminal_source: str | None = None,
    ) -> None:
        self.bulk = bulk
        self.claim_error = claim_error
        self.invalid_core = invalid_core
        self.invalid_benchmark = invalid_benchmark
        self.orphan_cash_in_lieu = orphan_cash_in_lieu
        self.malformed_terminal_source = malformed_terminal_source
        self.register_calls = 0
        self.claim_calls = 0
        self.registered: PreHoldoutCommitment | None = None

    def register_pre_holdout(self, commitment_bytes: bytes) -> bytes:
        self.register_calls += 1
        self.registered = pre_holdout_commitment_from_bytes(commitment_bytes)
        return memoryview(commitment_bytes).tobytes()

    def claim_holdout_once(self, commitment_bytes: bytes) -> bytes:
        self.claim_calls += 1
        if self.claim_error:
            raise RuntimeError("release failed")
        commitment = pre_holdout_commitment_from_bytes(commitment_bytes)
        assert self.registered == commitment
        assert self.bulk.source is not None
        source = self.bulk.source
        release_identity = _canonical_digest(
            {
                "commitment_digest": commitment.digest,
                "holdout_identity": commitment.holdout_identity,
                "release_ordinal": 1,
            }
        )
        receipt = HoldoutReleaseReceipt(
            commitment.digest,
            commitment.bundle_identity,
            commitment.bundle_manifest_digest,
            commitment.dataset_identity,
            commitment.frozen_universe_digest,
            commitment.holdout_identity,
            SessionRange(400, 404),
            source.raw_holdout.artifact_digest,
            SessionRange(405, 499),
            1,
            release_identity,
        )
        strategy = _core_evidence(SessionRange(405, 499), source.frozen_universe, round_trips=20)
        if self.invalid_core:
            object.__setattr__(
                strategy,
                "close_valuations",
                tuple(
                    value
                    for value in strategy.close_valuations
                    if value.stable_instrument_id
                    == source.frozen_universe.selected_instrument_ids[-1]
                ),
            )
        action_sources: tuple[PrivateCorporateActionSource, ...] = ()
        if self.orphan_cash_in_lieu:
            stable_id = strategy.orders[0].stable_instrument_id
            session_index = strategy.orders[0].session_index
            artifact = next(
                value
                for value in source.raw_holdout.artifacts
                if value.semantic_label == f"holdout:actions:{stable_id}"
            )
            private_action = PrivateCorporateActionSource(
                artifact,
                "orphan-cash-in-lieu",
                stable_id,
                session_index,
                CorporateActionType.CASH_IN_LIEU,
                cash_amount_per_share=Decimal("100"),
            )
            object.__setattr__(
                strategy,
                "corporate_actions",
                (
                    CorporateActionEvent(
                        private_action.action_id,
                        stable_id,
                        session_index,
                        CorporateActionType.CASH_IN_LIEU,
                        cash_amount_per_share=Decimal("100"),
                        economics_digest=private_action.source_artifact.content_sha256,
                    ),
                ),
            )
            action_sources = (private_action,)
        benchmark = _core_evidence(
            SessionRange(405, 499),
            source.frozen_universe,
            round_trips=1,
            exit_price=Decimal("100"),
            role=PortfolioRole.BENCHMARK,
        )
        if self.invalid_benchmark:
            object.__setattr__(
                benchmark,
                "close_valuations",
                benchmark.close_valuations[1:],
            )
        result = PrivateHoldoutSource(
            receipt,
            source.raw_holdout.raw_identity,
            source.raw_holdout.artifact_digest,
            action_sources,
            strategy,
            benchmark,
        ).canonical_bytes()
        if self.malformed_terminal_source:
            if self.malformed_terminal_source == "overflow-float":
                changed = result.replace(
                    b'"base_execution_price":"100"',
                    b'"base_execution_price":1e400',
                    1,
                )
                assert changed != result
                return changed
            payload = json.loads(result)
            if self.malformed_terminal_source == "malformed-dict":
                payload["strategy"] = {"malformed": True}
            elif self.malformed_terminal_source == "non-dict":
                payload["strategy"] = []
            elif self.malformed_terminal_source == "missing":
                del payload["benchmark"]
            elif self.malformed_terminal_source == "schema":
                payload["schema"] = "substituted-terminal-schema"
            elif self.malformed_terminal_source == "float":
                payload["strategy"]["orders"][0]["base_execution_price"] = 100.0
            else:
                raise AssertionError("unknown terminal source mutation")
            return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
        return result


class _Lean:
    def __init__(
        self,
        *,
        fail: bool = False,
        base_fail: bool = False,
        malformed: bool = False,
    ) -> None:
        self.calls = 0
        self.fail = fail
        self.base_fail = base_fail
        self.malformed = malformed

    def execute(self, case_bytes: bytes) -> bytes:
        self.calls += 1
        if self.base_fail:
            raise KeyboardInterrupt("LEAN interrupted")
        if self.fail:
            raise RuntimeError("LEAN failed")
        if self.malformed:
            return b'{"schema":"malformed-lean-evidence"}'
        case = real_data_lean_case_from_bytes(case_bytes)
        with localcontext(real_data_decimal_context()):
            return RealDataLeanEvidence(
                case.digest,
                case.decisions_digest,
                _lean_evidence(case.core_strategy),
                _lean_evidence(case.core_benchmark),
            ).canonical_bytes()


def _plan(
    seed: str = "default",
    *,
    generation_id: str | None = None,
    probe_summary_digest: str | None = None,
) -> SelectionAcquisitionPlan:
    _ = seed
    return SelectionAcquisitionPlan(
        _TEST_HORIZON.generation_id if generation_id is None else generation_id,
        (_TEST_PROBE_SUMMARY_DIGEST if probe_summary_digest is None else probe_summary_digest),
        AcquisitionBudget(),
    )


def _service(
    bulk: _Bulk,
    holdout: _Holdout,
    lean: _Lean,
    *,
    scope_seed: str,
) -> DeferredRealDataValidation:
    _ = scope_seed  # Test spelling must never influence the application-owned scope.

    class Durable:
        def reserve_acquisition(self, *_: object, **__: object) -> None:
            pass

        def tombstone_acquisition(self, *_: object, **__: object) -> None:
            pass

        def abort_failed_generation(self) -> None:
            bulk.aborted = True

        def bind_raw_holdout(self, *_: object, **__: object) -> None:
            pass

        def claim_release(self, *_: object, **__: object) -> None:
            pass

        def claim_terminal_attempt(self, *_: object, **__: object) -> None:
            pass

    durable = Durable()
    coordinator = _EmpiricalFailureClosureCoordinator(
        durable,
        _classify_massive_empirical_failure,
    )
    return _compose_deferred_real_data_validation(
        bulk,
        holdout,
        lean,
        durable,
        coordinator,
        frozen_horizon=_TEST_HORIZON,
        probe_summary_digest=_TEST_PROBE_SUMMARY_DIGEST,
    )


def _workflow(
    *,
    seed: bytes | None = None,
    lean: _Lean | None = None,
    claim_error: bool = False,
    invalid_core: bool = False,
    invalid_benchmark: bool = False,
    orphan_cash_in_lieu: bool = False,
    malformed_terminal_source: str | None = None,
    scope_seed: str | None = None,
) -> tuple[DeferredRealDataValidation, _Bulk, _Holdout, _Lean]:
    bulk = _Bulk(seed=seed)
    holdout = _Holdout(
        bulk,
        claim_error=claim_error,
        invalid_core=invalid_core,
        invalid_benchmark=invalid_benchmark,
        orphan_cash_in_lieu=orphan_cash_in_lieu,
        malformed_terminal_source=malformed_terminal_source,
    )
    engine = lean if lean is not None else _Lean()
    authorized_scope = bulk.seed.decode() if scope_seed is None else scope_seed
    return (
        _service(bulk, holdout, engine, scope_seed=authorized_scope),
        bulk,
        holdout,
        engine,
    )


def test_failure_closes_every_stage_before_observation() -> None:
    order: list[str] = []
    classification_calls = 0

    def classify(error: BaseException, operation: object) -> object:
        nonlocal classification_calls
        classification_calls += 1
        order.append("classify")
        return _classify_massive_empirical_failure(error, operation)

    class FailingBulk(_Bulk):
        def __init__(self, coordinator: _EmpiricalFailureClosureCoordinator) -> None:
            super().__init__()
            self.coordinator = coordinator

        def acquire_selection_inputs(self, plan_bytes: bytes) -> bytes:
            del plan_bytes
            order.append("capture-failure")
            with self.coordinator._operation(_GROUPED_LIQUIDITY_OPERATION):
                raise _MassiveTransportError("MASSIVE_API_KEY=secret /private/provider")

    class Durable:
        def reserve_acquisition(
            self,
            acquisition_scope_identity: str,
            *,
            generation_id: str,
            probe_summary_digest: str,
        ) -> None:
            del acquisition_scope_identity, generation_id, probe_summary_digest
            order.append("reserve")

        def tombstone_acquisition(
            self, acquisition_scope_identity: str, *, failure_digest: str
        ) -> None:
            del failure_digest
            reservation = deferred_application._ISSUANCE._acquisition_scopes[
                acquisition_scope_identity
            ]
            assert reservation.stage == "reserved"
            assert reservation.failure_coordinator is coordinator
            assert object.__getattribute__(coordinator, "_application_failed") is True
            order.append("application-failed")
            assert classification_calls == 0
            order.append("scope-consumed")
            assert classification_calls == 0
            order.append("tombstone-created")
            order.append("scope-revalidated")
            assert classification_calls == 0
            order.append("tombstone-revalidated")
            assert classification_calls == 0

        def abort_failed_generation(self) -> None:
            assert classification_calls == 0
            order.append("abort")

        def bind_raw_holdout(
            self,
            acquisition_scope_identity: str,
            raw_holdout_identity: str,
            *,
            plan_digest: str,
            bundle_digest: str,
        ) -> None:
            del acquisition_scope_identity, raw_holdout_identity, plan_digest, bundle_digest
            raise AssertionError("failed scope reached raw binding")

        def claim_release(self, raw_holdout_identity: str, *, commitment_digest: str) -> None:
            del raw_holdout_identity, commitment_digest
            raise AssertionError("failed scope reached release")

        def claim_terminal_attempt(
            self,
            raw_holdout_identity: str,
            *,
            release_identity: str,
            release_receipt_digest: str,
        ) -> None:
            del raw_holdout_identity, release_identity, release_receipt_digest
            raise AssertionError("failed scope reached terminal")

    durable = Durable()
    coordinator = _EmpiricalFailureClosureCoordinator(durable, classify)
    bulk = FailingBulk(coordinator)
    service = _compose_deferred_real_data_validation(
        bulk,
        _Holdout(bulk),
        _Lean(),
        durable,
        coordinator,
        frozen_horizon=_TEST_HORIZON,
        probe_summary_digest=_TEST_PROBE_SUMMARY_DIGEST,
    )

    with pytest.raises(DeferredRealDataValidationFailure) as captured:
        service.acquire_bulk_after_probe(_plan())

    assert order == [
        "reserve",
        "capture-failure",
        "application-failed",
        "scope-consumed",
        "tombstone-created",
        "scope-revalidated",
        "tombstone-revalidated",
        "abort",
        "classify",
    ]
    assert classification_calls == 1
    assert captured.value.observation == EmpiricalFailureDiagnostic(
        "transport-failure", "selection", "grouped-liquidity", None
    )
    assert captured.value.__cause__ is None
    assert captured.value.__context__ is None


@pytest.mark.parametrize(
    "operation_token",
    (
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
    ),
)
def test_every_acquisition_operation_is_unclassified_until_exact_closure(
    operation_token: object,
) -> None:
    order: list[str] = []
    classifier_calls = 0

    class FailingBulk(_Bulk):
        def __init__(self, coordinator: _EmpiricalFailureClosureCoordinator) -> None:
            super().__init__()
            self.coordinator = coordinator

        def acquire_selection_inputs(self, plan_bytes: bytes) -> bytes:
            del plan_bytes
            order.append("failure")
            with self.coordinator._operation(operation_token):
                raise _MassiveTransportError("private")

    class Durable:
        def reserve_acquisition(self, *_: object, **__: object) -> None:
            pass

        def tombstone_acquisition(self, *_: object, **__: object) -> None:
            assert classifier_calls == 0
            order.append("tombstone")

        def abort_failed_generation(self) -> None:
            assert classifier_calls == 0
            order.append("abort")

        def bind_raw_holdout(self, *_: object, **__: object) -> None:
            raise AssertionError("failed scope reached raw binding")

        def claim_release(self, *_: object, **__: object) -> None:
            raise AssertionError("failed scope reached release")

        def claim_terminal_attempt(self, *_: object, **__: object) -> None:
            raise AssertionError("failed scope reached terminal")

    def classify(error: BaseException, operation: object) -> object:
        nonlocal classifier_calls
        classifier_calls += 1
        order.append("classify")
        return _classify_massive_empirical_failure(error, operation)

    durable = Durable()
    coordinator = _EmpiricalFailureClosureCoordinator(durable, classify)
    bulk = FailingBulk(coordinator)
    service = _compose_deferred_real_data_validation(
        bulk,
        _Holdout(bulk),
        _Lean(),
        durable,
        coordinator,
        frozen_horizon=_TEST_HORIZON,
        probe_summary_digest=_TEST_PROBE_SUMMARY_DIGEST,
    )

    with pytest.raises(DeferredRealDataValidationFailure):
        service.acquire_bulk_after_probe(_plan())

    assert classifier_calls == 1
    assert order == ["failure", "tombstone", "abort", "classify"]


@pytest.mark.parametrize("failed_step", ("tombstone", "abort"))
def test_tombstone_or_abort_failure_discards_without_observation(failed_step: str) -> None:
    classifier_calls = 0

    class FailingBulk(_Bulk):
        def __init__(self, coordinator: _EmpiricalFailureClosureCoordinator) -> None:
            super().__init__()
            self.coordinator = coordinator

        def acquire_selection_inputs(self, plan_bytes: bytes) -> bytes:
            del plan_bytes
            with self.coordinator._operation(_GROUPED_LIQUIDITY_OPERATION):
                raise _MassiveTransportError("MASSIVE_API_KEY=secret /private")

    class Durable:
        def reserve_acquisition(self, *_: object, **__: object) -> None:
            pass

        def tombstone_acquisition(self, *_: object, **__: object) -> None:
            if failed_step == "tombstone":
                raise OSError("tombstone failed")

        def abort_failed_generation(self) -> None:
            if failed_step == "abort":
                raise OSError("abort failed")

        def bind_raw_holdout(self, *_: object, **__: object) -> None:
            pass

        def claim_release(self, *_: object, **__: object) -> None:
            pass

        def claim_terminal_attempt(self, *_: object, **__: object) -> None:
            pass

    def classify(_error: BaseException, _operation: object) -> object:
        nonlocal classifier_calls
        classifier_calls += 1
        return EmpiricalFailureDiagnostic.unknown()

    durable = Durable()
    coordinator = _EmpiricalFailureClosureCoordinator(durable, classify)
    bulk = FailingBulk(coordinator)
    service = _compose_deferred_real_data_validation(
        bulk,
        _Holdout(bulk),
        _Lean(),
        durable,
        coordinator,
        frozen_horizon=_TEST_HORIZON,
        probe_summary_digest=_TEST_PROBE_SUMMARY_DIGEST,
    )

    with pytest.raises(DeferredRealDataValidationFailure) as captured:
        service.acquire_bulk_after_probe(_plan())

    assert captured.value.observation == EmpiricalFailureDiagnostic.unknown()
    assert classifier_calls == 0


def test_ports_and_application_eligibility_accept_no_caller_financial_graphs() -> None:
    assert tuple(SelectionAcquisitionPlan.__dataclass_fields__) == (
        "generation_id",
        "probe_summary_digest",
        "budget",
    )
    assert tuple(
        inspect.signature(DeferredRealDataValidation.prepare_pre_holdout_selection).parameters
    ) == (
        "self",
        "bundle",
    )
    assert tuple(
        inspect.signature(DeferredRealDataValidation.validate_released_holdout).parameters
    ) == (
        "self",
        "selection",
        "release",
    )
    with pytest.raises(TypeError, match="application composition"):
        DeferredRealDataValidation(object(), object(), object())


def test_complete_two_phase_source_is_strict_and_application_derived() -> None:
    workflow, bulk, _, _ = _workflow()
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)

    assert bulk.calls == ["selection", "selected"]
    assert len(selection.configurations) == 6
    assert all(len(value.folds) == 2 for value in selection.configurations)
    assert selection.selected is selection.configurations[-1]
    assert selection.frozen_universe.benchmark_instrument_id == _stable_id("spy")
    assert not hasattr(bundle.receipt, "selection_checkpoint")
    assert not hasattr(bundle.receipt, "selected_checkpoint")
    assert not hasattr(bundle.receipt, "canonical_private_path")


def _escaped_traceback_locals(error: BaseException) -> tuple[dict[str, object], ...]:
    result: list[dict[str, object]] = []
    traceback = error.__traceback__
    while traceback is not None:
        result.append(dict(traceback.tb_frame.f_locals))
        traceback = traceback.tb_next
    return tuple(result)


def _assert_traceback_has_no_private_ledger_state(error: BaseException) -> None:
    for values in _escaped_traceback_locals(error):
        assert not {"record", "source", "source_bytes"}.intersection(values)
        assert not any(
            type(value)
            in {
                deferred_application._BundleRecord,
                deferred_application._SelectionRecord,
                deferred_application._ReleaseRecord,
                PrivateBundleSource,
            }
            for value in values.values()
        )
        assert not any(
            type(value) is bytes and b"raw_holdout_identity" in value for value in values.values()
        )


@pytest.mark.parametrize("registration_result", ("mismatch", "exception"))
def test_failed_registration_never_escapes_private_traceback_or_installs_selection(
    registration_result: str,
) -> None:
    class FailedRegistrationHoldout(_Holdout):
        def register_pre_holdout(self, commitment_bytes: bytes) -> bytes:
            super().register_pre_holdout(commitment_bytes)
            if registration_result == "mismatch":
                return b"mismatched-registration"
            raise RuntimeError("ambiguous registration failure")

    bulk = _Bulk()
    holdout = FailedRegistrationHoldout(bulk)
    workflow = _service(bulk, holdout, _Lean(), scope_seed=bulk.seed.decode())
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))

    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed") as raised:
        workflow.prepare_pre_holdout_selection(bundle=bundle)

    _assert_traceback_has_no_private_ledger_state(raised.value)
    assert holdout.register_calls == 1
    assert holdout.claim_calls == 0


def test_public_plan_is_snapshotted_once_before_scope_reservation_and_io() -> None:
    plan = _plan(f"snapshot-{next(_SEEDS)}")
    original_generation = plan.generation_id

    class MutatingBulk(_Bulk):
        def acquire_selection_inputs(self, plan_bytes: bytes) -> bytes:
            object.__setattr__(plan, "generation_id", "mutated-generation")
            return super().acquire_selection_inputs(plan_bytes)

    bulk = MutatingBulk()
    workflow = _service(bulk, _Holdout(bulk), _Lean(), scope_seed=bulk.seed.decode())
    bundle = workflow.acquire_bulk_after_probe(plan)

    assert plan.generation_id == "mutated-generation"
    assert bundle.receipt.manifest.generation_id == original_generation


def test_malformed_noncanonical_and_substituted_sources_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class NoncanonicalBulk(_Bulk):
        def acquire_selection_inputs(self, plan_bytes: bytes) -> bytes:
            raw = super().acquire_selection_inputs(plan_bytes)
            return raw + b" "

    bulk = NoncanonicalBulk()
    workflow = _service(bulk, _Holdout(bulk), _Lean(), scope_seed=bulk.seed.decode())
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    assert bulk.aborted is True
    monkeypatch.setattr(
        deferred_application,
        "_ISSUANCE",
        deferred_application._IssuanceBoundary(),
    )

    class DuplicateKeyBulk(_Bulk):
        def acquire_selection_inputs(self, plan_bytes: bytes) -> bytes:
            super().acquire_selection_inputs(plan_bytes)
            return b'{"schema":"x","schema":"x"}'

    duplicate = DuplicateKeyBulk()
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        _service(
            duplicate,
            _Holdout(duplicate),
            _Lean(),
            scope_seed=duplicate.seed.decode(),
        ).acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    assert duplicate.aborted is True
    monkeypatch.setattr(
        deferred_application,
        "_ISSUANCE",
        deferred_application._IssuanceBoundary(),
    )

    class SubstitutedRawBulk(_Bulk):
        def acquire_selected_data(self, plan_bytes: bytes) -> bytes:
            raw = super().acquire_selected_data(plan_bytes)
            payload = json.loads(raw)
            payload["raw_holdout"]["artifacts"][0]["content_sha256"] = _DIGEST
            return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")

    substituted = SubstitutedRawBulk()
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        _service(
            substituted,
            _Holdout(substituted),
            _Lean(),
            scope_seed=substituted.seed.decode(),
        ).acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    assert substituted.aborted is True


def test_fold_action_must_bind_exact_issued_action_artifact() -> None:
    class UnboundActionBulk(_Bulk):
        def acquire_selected_data(self, plan_bytes: bytes) -> bytes:
            super().acquire_selected_data(plan_bytes)
            assert self.source is not None
            primitive = self.source.fold_sources[0].strategy
            object.__setattr__(
                primitive,
                "corporate_actions",
                (
                    CorporateActionEvent(
                        "invented-dividend",
                        primitive.orders[0].stable_instrument_id,
                        primitive.evaluation_range.start,
                        CorporateActionType.CASH_DIVIDEND,
                        cash_amount_per_share=Decimal("1000"),
                        economics_digest=_DIGEST,
                    ),
                ),
            )
            return self.source.canonical_bytes()

    bulk = UnboundActionBulk()
    workflow = _service(bulk, _Holdout(bulk), _Lean(), scope_seed=bulk.seed.decode())
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))

    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.prepare_pre_holdout_selection(bundle=bundle)


def test_fold_action_rejects_fabricated_economics_with_exact_artifact_digest() -> None:
    class FabricatedEconomicsBulk(_Bulk):
        def acquire_selected_data(self, plan_bytes: bytes) -> bytes:
            super().acquire_selected_data(plan_bytes)
            assert self.source is not None
            primitive = self.source.fold_sources[0].strategy
            stable_id = primitive.orders[0].stable_instrument_id
            artifact = next(
                value
                for value in self.source.receipt.selected_checkpoint.completed_artifacts
                if value.semantic_label == f"selected:actions:{stable_id}"
            )
            source_artifact = RawArtifactIdentity(
                artifact.semantic_label,
                artifact.content_sha256,
                artifact.byte_length,
            )
            private_source = PrivateCorporateActionSource(
                source_artifact,
                "issued-dividend",
                stable_id,
                primitive.evaluation_range.start,
                CorporateActionType.CASH_DIVIDEND,
                cash_amount_per_share=Decimal("1"),
            )
            object.__setattr__(self.source, "action_sources", (private_source,))
            object.__setattr__(
                primitive,
                "corporate_actions",
                (
                    CorporateActionEvent(
                        private_source.action_id,
                        stable_id,
                        private_source.session_index,
                        CorporateActionType.CASH_DIVIDEND,
                        cash_amount_per_share=Decimal("1000"),
                        economics_digest=source_artifact.content_sha256,
                    ),
                ),
            )
            return self.source.canonical_bytes()

    bulk = FabricatedEconomicsBulk()
    workflow = _service(bulk, _Holdout(bulk), _Lean(), scope_seed=bulk.seed.decode())
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))

    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.prepare_pre_holdout_selection(bundle=bundle)


def test_fold_action_rejects_omitted_source_action_for_traded_identity() -> None:
    class OmittedActionBulk(_Bulk):
        def acquire_selected_data(self, plan_bytes: bytes) -> bytes:
            super().acquire_selected_data(plan_bytes)
            assert self.source is not None
            primitive = self.source.fold_sources[0].strategy
            stable_id = primitive.orders[0].stable_instrument_id
            artifact = next(
                value
                for value in self.source.receipt.selected_checkpoint.completed_artifacts
                if value.semantic_label == f"selected:actions:{stable_id}"
            )
            object.__setattr__(
                self.source,
                "action_sources",
                (
                    PrivateCorporateActionSource(
                        RawArtifactIdentity(
                            artifact.semantic_label,
                            artifact.content_sha256,
                            artifact.byte_length,
                        ),
                        "omitted-dividend",
                        stable_id,
                        primitive.evaluation_range.start,
                        CorporateActionType.CASH_DIVIDEND,
                        cash_amount_per_share=Decimal("1"),
                    ),
                ),
            )
            return self.source.canonical_bytes()

    bulk = OmittedActionBulk()
    workflow = _service(bulk, _Holdout(bulk), _Lean(), scope_seed=bulk.seed.decode())
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))

    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.prepare_pre_holdout_selection(bundle=bundle)


def test_holdout_action_rejects_fabricated_economics_with_exact_artifact_digest() -> None:
    class FabricatedEconomicsHoldout(_Holdout):
        def claim_holdout_once(self, commitment_bytes: bytes) -> bytes:
            raw = super().claim_holdout_once(commitment_bytes)
            source = private_holdout_source_from_bytes(raw)
            stable_id = source.strategy.orders[0].stable_instrument_id
            assert self.bulk.source is not None
            source_artifact = next(
                value
                for value in self.bulk.source.raw_holdout.artifacts
                if value.semantic_label == f"holdout:actions:{stable_id}"
            )
            private_source = PrivateCorporateActionSource(
                source_artifact,
                "holdout-dividend",
                stable_id,
                source.strategy.evaluation_range.start,
                CorporateActionType.CASH_DIVIDEND,
                cash_amount_per_share=Decimal("1"),
            )
            object.__setattr__(source, "action_sources", (private_source,))
            object.__setattr__(
                source.strategy,
                "corporate_actions",
                (
                    CorporateActionEvent(
                        private_source.action_id,
                        stable_id,
                        private_source.session_index,
                        CorporateActionType.CASH_DIVIDEND,
                        cash_amount_per_share=Decimal("1000"),
                        economics_digest=source_artifact.content_sha256,
                    ),
                ),
            )
            return source.canonical_bytes()

    bulk = _Bulk()
    holdout = FabricatedEconomicsHoldout(bulk)
    lean = _Lean()
    workflow = _service(bulk, holdout, lean, scope_seed=bulk.seed.decode())
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    release = workflow.release_holdout_once(selection)

    terminal = workflow.validate_released_holdout(selection=selection, release=release)

    assert terminal.outcome is PrivateValidationOutcome.REJECT
    assert lean.calls == 0


def test_holdout_action_rejects_omitted_source_action_for_traded_identity() -> None:
    class OmittedActionHoldout(_Holdout):
        def claim_holdout_once(self, commitment_bytes: bytes) -> bytes:
            raw = super().claim_holdout_once(commitment_bytes)
            source = private_holdout_source_from_bytes(raw)
            stable_id = source.strategy.orders[0].stable_instrument_id
            assert self.bulk.source is not None
            source_artifact = next(
                value
                for value in self.bulk.source.raw_holdout.artifacts
                if value.semantic_label == f"holdout:actions:{stable_id}"
            )
            object.__setattr__(
                source,
                "action_sources",
                (
                    PrivateCorporateActionSource(
                        source_artifact,
                        "omitted-holdout-dividend",
                        stable_id,
                        source.strategy.evaluation_range.start,
                        CorporateActionType.CASH_DIVIDEND,
                        cash_amount_per_share=Decimal("1"),
                    ),
                ),
            )
            return source.canonical_bytes()

    bulk = _Bulk()
    holdout = OmittedActionHoldout(bulk)
    lean = _Lean()
    workflow = _service(bulk, holdout, lean, scope_seed=bulk.seed.decode())
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    release = workflow.release_holdout_once(selection)

    terminal = workflow.validate_released_holdout(selection=selection, release=release)

    assert terminal.outcome is PrivateValidationOutcome.REJECT
    assert lean.calls == 0


@pytest.mark.parametrize("session_index", (400, 405))
def test_pre_holdout_bundle_rejects_purge_and_holdout_action_sources(
    session_index: int,
) -> None:
    class ContaminatedBulk(_Bulk):
        def acquire_selected_data(self, plan_bytes: bytes) -> bytes:
            super().acquire_selected_data(plan_bytes)
            assert self.source is not None
            stable_id = self.source.frozen_universe.selected_instrument_ids[0]
            artifact = next(
                value
                for value in self.source.receipt.selected_checkpoint.completed_artifacts
                if value.semantic_label == f"selected:actions:{stable_id}"
            )
            object.__setattr__(
                self.source,
                "action_sources",
                (
                    PrivateCorporateActionSource(
                        RawArtifactIdentity(
                            artifact.semantic_label,
                            artifact.content_sha256,
                            artifact.byte_length,
                        ),
                        f"contaminated-{session_index}",
                        stable_id,
                        session_index,
                        CorporateActionType.CASH_DIVIDEND,
                        cash_amount_per_share=Decimal("999"),
                    ),
                ),
            )
            return self.source.canonical_bytes()

    bulk = ContaminatedBulk()
    holdout = _Holdout(bulk)
    workflow = _service(bulk, holdout, _Lean(), scope_seed=bulk.seed.decode())

    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))

    assert holdout.register_calls == 0
    assert bulk.aborted is True


def test_exact_artifact_untraded_holdout_action_source_is_retained_without_event() -> None:
    class UntradedActionHoldout(_Holdout):
        def claim_holdout_once(self, commitment_bytes: bytes) -> bytes:
            raw = super().claim_holdout_once(commitment_bytes)
            source = private_holdout_source_from_bytes(raw)
            assert self.bulk.source is not None
            stable_id = self.bulk.source.frozen_universe.selected_instrument_ids[-2]
            raw_artifact = next(
                value
                for value in self.bulk.source.raw_holdout.artifacts
                if value.semantic_label == f"holdout:actions:{stable_id}"
            )
            object.__setattr__(
                source,
                "action_sources",
                (
                    PrivateCorporateActionSource(
                        raw_artifact,
                        "issued-untraded-dividend",
                        stable_id,
                        405,
                        CorporateActionType.CASH_DIVIDEND,
                        cash_amount_per_share=Decimal("999"),
                    ),
                ),
            )
            return source.canonical_bytes()

    bulk = _Bulk()
    holdout = UntradedActionHoldout(bulk)
    lean = _Lean()
    workflow = _service(bulk, holdout, lean, scope_seed=bulk.seed.decode())
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    release = workflow.release_holdout_once(selection)

    terminal = workflow.validate_released_holdout(selection=selection, release=release)

    assert terminal.outcome is PrivateValidationOutcome.WATCH
    assert lean.calls == 2


def test_complete_bundle_rejects_cross_phase_path_and_request_aliases() -> None:
    universe = FrozenUniverse(
        tuple(_stable_id(f"id-{index:02d}") for index in range(50)),
        _stable_id("spy"),
    )
    selection_artifacts = _artifacts(
        BulkArtifactPhase.SELECTION,
        selection_artifact_labels(),
        b"cross-phase-selection",
    )
    selected_artifacts = list(
        _artifacts(
            BulkArtifactPhase.SELECTED,
            selected_artifact_labels(universe),
            b"cross-phase-selected",
        )
    )
    original = selected_artifacts[0]
    selected_artifacts[0] = PrivateArtifactManifest(
        original.phase,
        original.semantic_label,
        selection_artifacts[0].canonical_private_path,
        selection_artifacts[0].request_identity,
        original.content_sha256,
        original.byte_length,
        original.sequence,
    )
    selection_checkpoint = BulkCheckpoint(
        "cross-phase-generation",
        BulkArtifactPhase.SELECTION,
        _DIGEST,
        selection_artifacts,
        len(selection_artifacts),
        sum(value.byte_length for value in selection_artifacts),
        13,
        True,
    )
    selected_checkpoint = BulkCheckpoint(
        "cross-phase-generation",
        BulkArtifactPhase.SELECTED,
        _DIGEST,
        tuple(selected_artifacts),
        len(selected_artifacts),
        sum(value.byte_length for value in selected_artifacts),
        13,
        True,
    )
    all_artifacts = (*selection_artifacts, *selected_artifacts)
    manifest = PrivateBundleManifest(
        "cross-phase-generation",
        _DIGEST,
        _DIGEST,
        _DIGEST,
        universe.digest,
        _DIGEST,
        selection_checkpoint.digest,
        selected_checkpoint.digest,
        _canonical_digest([value.payload() for value in all_artifacts]),
        len(all_artifacts),
    )

    with pytest.raises(ValueError, match="cross-phase alias"):
        BulkAcquisitionReceipt(manifest, selection_checkpoint, selected_checkpoint)


@pytest.mark.parametrize(
    "path",
    (
        "private/m7/./selection-000.json",
        "private/m7//selection-000.json",
        "private/m7/../selection-000.json",
        "private/m7/SELECTION-000.json",
        "private\\m7\\selection-000.json",
        "private/m7/selection-000.json\x00",
    ),
)
def test_private_artifact_paths_reject_filesystem_alias_spellings(path: str) -> None:
    with pytest.raises(ValueError, match="canonical private M7 path"):
        PrivateArtifactManifest(
            BulkArtifactPhase.SELECTED,
            "selected:calendar:500-sessions",
            path,
            _DIGEST,
            _DIGEST,
            10,
            0,
        )


def test_public_copy_cross_service_and_nested_mutation_are_inert() -> None:
    workflow, _, _, _ = _workflow()
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    copied = object.__new__(AcquiredPrivateBundle)
    object.__setattr__(copied, "receipt", bundle.receipt)
    object.__setattr__(copied, "frozen_universe", bundle.frozen_universe)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.prepare_pre_holdout_selection(bundle=copied)

    other, _, _, _ = _workflow()
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        other.prepare_pre_holdout_selection(bundle=bundle)

    object.__setattr__(bundle.receipt.manifest, "dataset_identity", _DIGEST)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed") as raised:
        workflow.prepare_pre_holdout_selection(bundle=bundle)
    _assert_traceback_has_no_private_ledger_state(raised.value)


def test_second_plan_generation_same_scope_is_rejected_before_port_io() -> None:
    scope = f"shared-scope-{next(_SEEDS)}"
    seed = scope.encode()
    first_plan = _plan("first-generation")
    second_plan = _plan("second-generation", generation_id="different-generation")
    assert first_plan.digest != second_plan.digest
    first, _, _, _ = _workflow(seed=seed, scope_seed=scope)
    second, second_bulk, _, _ = _workflow(seed=seed, scope_seed=scope)

    first.acquire_bulk_after_probe(first_plan)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        second.acquire_bulk_after_probe(second_plan)

    assert second_bulk.calls == []


@pytest.mark.parametrize("substitution", ("generation", "probe-summary"))
def test_first_plan_must_match_exact_composed_live_probe_before_io(
    substitution: str,
) -> None:
    workflow, bulk, _, _ = _workflow()
    plan = (
        _plan(generation_id="foreign-generation")
        if substitution == "generation"
        else _plan(probe_summary_digest=sha256(b"foreign-probe").hexdigest())
    )

    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.acquire_bulk_after_probe(plan)

    assert bulk.calls == []


def test_service_scope_field_rebinding_cannot_change_private_pre_io_authority() -> None:
    scope = f"scope-rebind-{next(_SEEDS)}"
    seed = scope.encode()
    first, _, _, _ = _workflow(seed=seed, scope_seed=scope)
    second, second_bulk, _, _ = _workflow(seed=seed, scope_seed=scope)
    first.acquire_bulk_after_probe(_plan("scope-rebind-first"))

    with pytest.raises(AttributeError):
        object.__setattr__(second, "_acquisition_scope_identity", _DIGEST)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        second.acquire_bulk_after_probe(_plan("scope-rebind-second"))

    assert second_bulk.calls == []


def test_issued_provider_port_cannot_be_rebound_after_application_composition() -> None:
    workflow, issued_bulk, _, _ = _workflow()
    substituted_bulk = _Bulk(seed=issued_bulk.seed)

    with pytest.raises(AttributeError):
        object.__setattr__(workflow, "_bulk", substituted_bulk)
    workflow.acquire_bulk_after_probe(_plan("port-rebind"))

    assert issued_bulk.calls == ["selection", "selected"]
    assert substituted_bulk.calls == []


def test_dead_service_identity_records_do_not_block_new_service_composition() -> None:
    for index in range(100):
        bulk = _Bulk(seed=f"service-lifetime-{index}".encode())
        service = _service(
            bulk,
            _Holdout(bulk),
            _Lean(),
            scope_seed=f"service-lifetime-{index}",
        )
        del service


def test_acquisition_scope_reservation_race_has_exactly_one_io_winner() -> None:
    scope = f"race-scope-{next(_SEEDS)}"
    seed = scope.encode()
    first, first_bulk, _, _ = _workflow(seed=seed, scope_seed=scope)
    second, second_bulk, _, _ = _workflow(seed=seed, scope_seed=scope)
    plans = (
        _plan("race-generation-a"),
        _plan("race-generation-b"),
    )

    def acquire(item: tuple[DeferredRealDataValidation, SelectionAcquisitionPlan]) -> bool:
        workflow, plan = item
        try:
            workflow.acquire_bulk_after_probe(plan)
        except DeferredRealDataValidationFailure:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = tuple(executor.map(acquire, ((first, plans[0]), (second, plans[1]))))

    assert sorted(outcomes) == [False, True]
    assert sorted((first_bulk.calls, second_bulk.calls), key=len) == [
        [],
        ["selection", "selected"],
    ]


def test_failed_acquisition_permanently_consumes_scope_before_retry_io() -> None:
    scope = f"failed-scope-{next(_SEEDS)}"

    class FailingBulk(_Bulk):
        def acquire_selection_inputs(self, plan_bytes: bytes) -> bytes:
            super().acquire_selection_inputs(plan_bytes)
            raise RuntimeError("ambiguous acquisition")

    first_bulk = FailingBulk(seed=scope.encode())
    first = _service(first_bulk, _Holdout(first_bulk), _Lean(), scope_seed=scope)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        first.acquire_bulk_after_probe(_plan("failed-first"))
    assert first_bulk.calls == ["selection"]
    assert first_bulk.aborted is True

    second, second_bulk, _, _ = _workflow(seed=scope.encode(), scope_seed=scope)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        second.acquire_bulk_after_probe(_plan("failed-retry"))
    assert second_bulk.calls == []


def test_v5_source_contract_issues_one_scope_while_v1_through_v4_remain_inert(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scope = f"revised-source-contract-{next(_SEEDS)}"
    source_contract_v1 = "m7-private-root-source-contract-v1"
    source_contract_v2 = "m7-private-root-source-contract-v2"
    source_contract_v3 = "m7-private-root-source-contract-v3"
    source_contract_v4 = "m7-private-root-source-contract-v4"
    source_contract_v5 = "m7-private-root-source-contract-v5"

    assert deferred_application._PRIVATE_ROOT_SOURCE_CONTRACT == source_contract_v5

    class FailingBulk(_Bulk):
        def acquire_selection_inputs(self, plan_bytes: bytes) -> bytes:
            super().acquire_selection_inputs(plan_bytes)
            raise RuntimeError("pre-release engineering failure")

    monkeypatch.setattr(
        deferred_application,
        "_PRIVATE_ROOT_SOURCE_CONTRACT",
        source_contract_v1,
    )
    first_bulk = FailingBulk(seed=scope.encode())
    first = _service(first_bulk, _Holdout(first_bulk), _Lean(), scope_seed=scope)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        first.acquire_bulk_after_probe(_plan("source-contract-v1"))
    assert first_bulk.calls == ["selection"]

    monkeypatch.setattr(
        deferred_application,
        "_PRIVATE_ROOT_SOURCE_CONTRACT",
        source_contract_v2,
    )
    second_bulk = FailingBulk(seed=scope.encode())
    second = _service(second_bulk, _Holdout(second_bulk), _Lean(), scope_seed=scope)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        second.acquire_bulk_after_probe(_plan("source-contract-v2"))
    assert second_bulk.calls == ["selection"]

    monkeypatch.setattr(
        deferred_application,
        "_PRIVATE_ROOT_SOURCE_CONTRACT",
        source_contract_v3,
    )
    third_bulk = FailingBulk(seed=scope.encode())
    third = _service(third_bulk, _Holdout(third_bulk), _Lean(), scope_seed=scope)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        third.acquire_bulk_after_probe(_plan("source-contract-v3"))
    assert third_bulk.calls == ["selection"]

    monkeypatch.setattr(
        deferred_application,
        "_PRIVATE_ROOT_SOURCE_CONTRACT",
        source_contract_v4,
    )
    fourth_bulk = FailingBulk(seed=scope.encode())
    fourth = _service(fourth_bulk, _Holdout(fourth_bulk), _Lean(), scope_seed=scope)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        fourth.acquire_bulk_after_probe(_plan("source-contract-v4"))
    assert fourth_bulk.calls == ["selection"]

    fifth, fifth_bulk, _, _ = _workflow(seed=scope.encode(), scope_seed=scope)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        fifth.acquire_bulk_after_probe(_plan("source-contract-v4-retry"))
    assert fifth_bulk.calls == []

    monkeypatch.setattr(
        deferred_application,
        "_PRIVATE_ROOT_SOURCE_CONTRACT",
        source_contract_v5,
    )
    v5, v5_bulk, _, _ = _workflow(seed=scope.encode(), scope_seed=scope)
    v5.acquire_bulk_after_probe(_plan("source-contract-v5"))
    assert v5_bulk.calls == ["selection", "selected"]

    v5_retry, v5_retry_bulk, _, _ = _workflow(seed=scope.encode(), scope_seed=scope)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        v5_retry.acquire_bulk_after_probe(_plan("source-contract-v5-retry"))
    assert v5_retry_bulk.calls == []

    monkeypatch.setattr(
        deferred_application,
        "_PRIVATE_ROOT_SOURCE_CONTRACT",
        source_contract_v1,
    )
    sixth, sixth_bulk, _, _ = _workflow(seed=scope.encode(), scope_seed=scope)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        sixth.acquire_bulk_after_probe(_plan("source-contract-v1-retry"))
    assert sixth_bulk.calls == []

    monkeypatch.setattr(
        deferred_application,
        "_PRIVATE_ROOT_SOURCE_CONTRACT",
        source_contract_v2,
    )
    seventh, seventh_bulk, _, _ = _workflow(seed=scope.encode(), scope_seed=scope)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        seventh.acquire_bulk_after_probe(_plan("source-contract-v2-retry"))
    assert seventh_bulk.calls == []

    monkeypatch.setattr(
        deferred_application,
        "_PRIVATE_ROOT_SOURCE_CONTRACT",
        source_contract_v3,
    )
    eighth, eighth_bulk, _, _ = _workflow(seed=scope.encode(), scope_seed=scope)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        eighth.acquire_bulk_after_probe(_plan("source-contract-v3-retry"))
    assert eighth_bulk.calls == []


def test_each_reservation_and_raw_identity_bind_exactly_once() -> None:
    raw_seed = f"one-raw-{next(_SEEDS)}".encode()
    first, _, _, _ = _workflow(seed=raw_seed, scope_seed="raw-scope-a")
    first.acquire_bulk_after_probe(_plan("raw-scope-a"))

    second, second_bulk, _, _ = _workflow(seed=raw_seed, scope_seed="raw-scope-b")
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        second.acquire_bulk_after_probe(_plan("raw-scope-b"))
    assert second_bulk.calls == []

    retry, retry_bulk, _, _ = _workflow(seed=raw_seed, scope_seed="raw-scope-b")
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        retry.acquire_bulk_after_probe(_plan("raw-scope-b-retry"))
    assert retry_bulk.calls == []


def test_equal_horizon_with_different_generation_cannot_rekey_scope() -> None:
    seed = f"generation-alias-{next(_SEEDS)}".encode()
    first, _, _, _ = _workflow(seed=seed, scope_seed="first-spelling")
    first.acquire_bulk_after_probe(_plan("first-generation"))
    alternate_horizon = FrozenProbeHorizon(
        "1" * 32,
        _TEST_HORIZON.calendar_version,
        _TEST_HORIZON.started_at,
        _TEST_HORIZON.sessions,
    )
    second_bulk = _Bulk(seed=seed)
    second = _compose_deferred_real_data_validation(
        second_bulk,
        _Holdout(second_bulk),
        _Lean(),
        frozen_horizon=alternate_horizon,
        probe_summary_digest=_TEST_PROBE_SUMMARY_DIGEST,
    )

    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        second.acquire_bulk_after_probe(
            _plan("alternate-generation", generation_id=alternate_horizon.generation_id)
        )

    assert second_bulk.calls == []


def test_claim_is_irreversible_before_fallible_release_and_blocks_refetch() -> None:
    seed = f"claim-error-{next(_SEEDS)}".encode()
    plan = _plan(seed.decode())
    workflow, bulk, holdout, _ = _workflow(seed=seed, claim_error=True)
    bundle = workflow.acquire_bulk_after_probe(plan)
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.release_holdout_once(selection)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.release_holdout_once(selection)
    calls = tuple(bulk.calls)
    second, second_bulk, _, _ = _workflow(seed=seed)
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        second.acquire_bulk_after_probe(plan)
    assert tuple(bulk.calls) == calls
    assert second_bulk.calls == []
    assert holdout.claim_calls == 1


def test_release_and_terminal_are_source_derived_and_single_attempt() -> None:
    workflow, _, holdout, lean = _workflow()
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    release = workflow.release_holdout_once(selection)
    terminal = workflow.validate_released_holdout(selection=selection, release=release)

    assert holdout.register_calls == 1
    assert holdout.claim_calls == 1
    assert lean.calls == 2
    assert terminal.outcome is PrivateValidationOutcome.WATCH
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.validate_released_holdout(selection=selection, release=release)


def test_complete_neutral_serialization_chain_has_no_provider_private_terminology() -> None:
    class CapturingHoldout(_Holdout):
        raw_source: bytes | None = None

        def claim_holdout_once(self, commitment_bytes: bytes) -> bytes:
            result = super().claim_holdout_once(commitment_bytes)
            self.raw_source = result
            return result

    class CapturingLean(_Lean):
        def __init__(self) -> None:
            super().__init__()
            self.cases: list[bytes] = []
            self.evidence: list[bytes] = []

        def execute(self, case_bytes: bytes) -> bytes:
            self.cases.append(case_bytes)
            result = super().execute(case_bytes)
            self.evidence.append(result)
            return result

    bulk = _Bulk()
    holdout = CapturingHoldout(bulk)
    lean = CapturingLean()
    workflow = _service(bulk, holdout, lean, scope_seed=bulk.seed.decode())
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    release = workflow.release_holdout_once(selection)
    workflow.validate_released_holdout(selection=selection, release=release)

    assert bulk.selection is not None
    assert bulk.source is not None
    assert holdout.raw_source is not None
    payloads = (
        bulk.selection.canonical_bytes(),
        bulk.source.canonical_bytes(),
        selection.commitment.canonical_bytes(),
        holdout.raw_source,
        *lean.cases,
        *lean.evidence,
    )
    forbidden = (
        b"massive",
        b"figi",
        b"composite_figi",
        b"missing_composite_figi",
        b"m7-xnys-cs-composite-figi-v2",
        b"provider_type",
        b"bbg000000016",
    )
    for raw in payloads:
        lowered = raw.lower()
        assert all(value not in lowered for value in forbidden)

    assert private_bundle_source_from_bytes(bulk.source.canonical_bytes()) == bulk.source
    assert private_holdout_source_from_bytes(holdout.raw_source).canonical_bytes() == (
        holdout.raw_source
    )

    old_bundle = json.loads(bulk.source.canonical_bytes())
    old_bundle["schema"] = "m7-private-bundle-source-v2"
    with pytest.raises(ValueError, match="bundle source schema"):
        private_bundle_source_from_bytes(
            json.dumps(old_bundle, sort_keys=True, separators=(",", ":")).encode("ascii")
        )

    old_holdout = json.loads(holdout.raw_source)
    old_holdout["schema"] = "m7-private-holdout-source-v2"
    with pytest.raises(ValueError, match="holdout source schema"):
        private_holdout_source_from_bytes(
            json.dumps(old_holdout, sort_keys=True, separators=(",", ":")).encode("ascii")
        )

    raw_identity_bundle = json.loads(bulk.source.canonical_bytes())
    raw_identity_bundle["frozen_universe"]["selected_instrument_ids"][0] = "BBG000000016"
    with pytest.raises(ValueError, match="opaque neutral stable identity"):
        private_bundle_source_from_bytes(
            json.dumps(raw_identity_bundle, sort_keys=True, separators=(",", ":")).encode("ascii")
        )


def test_equal_release_reconstruction_and_source_substitution_are_inert() -> None:
    workflow, _, _, _ = _workflow()
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    release = workflow.release_holdout_once(selection)
    forged = HoldoutReleaseReceipt(
        release.commitment_digest,
        release.bundle_identity,
        release.bundle_manifest_digest,
        release.dataset_identity,
        release.frozen_universe_digest,
        release.holdout_identity,
        release.holdout_purge_range,
        release.raw_holdout_digest,
        release.session_range,
        release.release_ordinal,
        release.release_identity,
    )
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.validate_released_holdout(selection=selection, release=forged)


def test_equal_nested_release_range_replacement_is_inert_before_terminal() -> None:
    workflow, _, _, lean = _workflow()
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    release = workflow.release_holdout_once(selection)
    original_range = release.session_range
    replacement = SessionRange(405, 499)
    assert replacement == original_range
    assert replacement is not original_range
    object.__setattr__(release, "session_range", replacement)

    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed") as raised:
        workflow.validate_released_holdout(selection=selection, release=release)

    _assert_traceback_has_no_private_ledger_state(raised.value)
    assert lean.calls == 0
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.validate_released_holdout(selection=selection, release=release)


def test_equal_commitment_replacement_cannot_claim_issued_selection() -> None:
    workflow, _, holdout, _ = _workflow()
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    replacement = pre_holdout_commitment_from_bytes(selection.commitment.canonical_bytes())
    assert replacement == selection.commitment
    assert replacement is not selection.commitment
    object.__setattr__(selection, "commitment", replacement)

    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.release_holdout_once(selection)

    assert holdout.claim_calls == 0


def test_stale_bundle_checkpoint_or_selection_manifest_cannot_claim_release() -> None:
    workflow, bulk, holdout, _ = _workflow()
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    assert bulk.source is not None
    replacement_source = private_bundle_source_from_bytes(bulk.source.canonical_bytes())
    object.__setattr__(
        bundle.receipt,
        "manifest",
        replacement_source.receipt.manifest,
    )
    object.__setattr__(selection, "manifest", None)

    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.release_holdout_once(selection)

    assert holdout.claim_calls == 0


def test_live_bundle_checkpoint_scalar_drift_blocks_preparation() -> None:
    workflow, _, holdout, _ = _workflow()
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    object.__setattr__(bundle.receipt.manifest, "selected_checkpoint_digest", _DIGEST)

    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.prepare_pre_holdout_selection(bundle=bundle)

    assert holdout.register_calls == 0


def test_live_fold_range_scalar_drift_blocks_holdout_claim() -> None:
    workflow, _, holdout, _ = _workflow()
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    object.__setattr__(selection.configurations[0].folds[0].binding.train_range, "start", 1)

    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.release_holdout_once(selection)

    assert holdout.claim_calls == 0


def test_terminal_attempt_is_consumed_before_lean_failure() -> None:
    workflow, _, _, lean = _workflow(lean=_Lean(fail=True))
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    release = workflow.release_holdout_once(selection)
    terminal = workflow.validate_released_holdout(selection=selection, release=release)
    assert terminal.outcome is PrivateValidationOutcome.REJECT
    assert lean.calls == 1
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.validate_released_holdout(selection=selection, release=release)


def test_malformed_lean_evidence_is_terminal_reject_and_cannot_retry() -> None:
    workflow, _, _, lean = _workflow(lean=_Lean(malformed=True))
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    release = workflow.release_holdout_once(selection)

    terminal = workflow.validate_released_holdout(selection=selection, release=release)

    assert terminal.outcome is PrivateValidationOutcome.REJECT
    assert terminal.reasons == ("LEAN primitive evidence is malformed or noncanonical",)
    assert lean.calls == 2
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.validate_released_holdout(selection=selection, release=release)


def test_primitive_reconstruction_failure_is_terminal_reject_without_retry() -> None:
    workflow, _, _, lean = _workflow(invalid_core=True)
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    release = workflow.release_holdout_once(selection)

    terminal = workflow.validate_released_holdout(selection=selection, release=release)

    assert terminal.outcome is PrivateValidationOutcome.REJECT
    assert terminal.core_holdout is None
    assert terminal.core_spy_relative_return is None
    assert terminal.reconciliation.status.value == "MISMATCH"
    assert terminal.reasons == ("terminal validation failed closed: ValueError",)
    assert lean.calls == 0
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.validate_released_holdout(selection=selection, release=release)


def test_orphan_cash_in_lieu_is_terminal_reject_before_lean_and_cannot_retry() -> None:
    workflow, _, _, lean = _workflow(orphan_cash_in_lieu=True)
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    release = workflow.release_holdout_once(selection)

    terminal = workflow.validate_released_holdout(selection=selection, release=release)

    assert terminal.outcome is PrivateValidationOutcome.REJECT
    assert terminal.reasons == ("terminal validation failed closed: ValueError",)
    assert lean.calls == 0
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.validate_released_holdout(selection=selection, release=release)


def test_partial_benchmark_failure_normalizes_to_total_terminal_reject() -> None:
    workflow, _, _, lean = _workflow(invalid_benchmark=True)
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    release = workflow.release_holdout_once(selection)

    terminal = workflow.validate_released_holdout(selection=selection, release=release)

    assert terminal.outcome is PrivateValidationOutcome.REJECT
    assert terminal.core_holdout is None
    assert terminal.core_spy_relative_return is None
    assert terminal.reasons == ("terminal validation failed closed: ValueError",)
    assert lean.calls == 0
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.validate_released_holdout(selection=selection, release=release)


@pytest.mark.parametrize(
    "mutation",
    (
        "malformed-dict",
        "non-dict",
        "missing",
        "schema",
        "float",
        "overflow-float",
    ),
)
def test_terminal_source_schema_failure_is_reject_and_cannot_retry(mutation: str) -> None:
    workflow, _, _, lean = _workflow(malformed_terminal_source=mutation)
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    release = workflow.release_holdout_once(selection)

    terminal = workflow.validate_released_holdout(selection=selection, release=release)

    assert terminal.outcome is PrivateValidationOutcome.REJECT
    assert terminal.reasons == ("terminal validation failed closed: ValueError",)
    assert lean.calls == 0
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.validate_released_holdout(selection=selection, release=release)


def test_terminal_base_exception_is_reject_and_cannot_retry() -> None:
    workflow, _, _, lean = _workflow(lean=_Lean(base_fail=True))
    bundle = workflow.acquire_bulk_after_probe(_plan(str(next(_SEEDS))))
    selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
    release = workflow.release_holdout_once(selection)

    terminal = workflow.validate_released_holdout(selection=selection, release=release)

    assert terminal.outcome is PrivateValidationOutcome.REJECT
    assert terminal.reasons == ("terminal validation failed closed: KeyboardInterrupt",)
    assert lean.calls == 1
    with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
        workflow.validate_released_holdout(selection=selection, release=release)


def test_gc_and_hostile_decimal_context_cannot_revive_or_change_outcome() -> None:
    saved = getcontext().copy()
    saved_default = DefaultContext.copy()
    try:
        hostile = getcontext().copy()
        hostile.prec = 4
        hostile.rounding = ROUND_DOWN
        setcontext(hostile)
        DefaultContext.prec = 3
        DefaultContext.rounding = ROUND_DOWN
        seed = f"gc-{next(_SEEDS)}".encode()
        plan = _plan(seed.decode())
        workflow, _, _, _ = _workflow(seed=seed)
        bundle = workflow.acquire_bulk_after_probe(plan)
        selection = workflow.prepare_pre_holdout_selection(bundle=bundle)
        release = workflow.release_holdout_once(selection)
        raw_identity = selection.commitment.holdout_identity
        assert (
            workflow.validate_released_holdout(selection=selection, release=release).outcome
            is PrivateValidationOutcome.WATCH
        )
        del release, selection, bundle, workflow
        gc.collect()

        second, second_bulk, _, _ = _workflow(seed=seed)
        assert raw_identity
        with pytest.raises(DeferredRealDataValidationFailure, match="failed closed"):
            second.acquire_bulk_after_probe(plan)
        assert second_bulk.calls == []
        del second
    finally:
        setcontext(saved)
        DefaultContext.prec = saved_default.prec
        DefaultContext.rounding = saved_default.rounding
