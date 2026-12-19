"""End-to-end local tests for sealed Milestone 6 research validation."""

from __future__ import annotations

import gc
import inspect
from collections.abc import Callable
from dataclasses import fields, is_dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from weakref import ReferenceType, ref

import pytest

import ai_trading_lab.application.research_validation as research_validation_application
from ai_trading_lab.application.historical_fixtures import (
    HistoricalFixtureSet,
    build_synthetic_fixture_set,
)
from ai_trading_lab.application.historical_snapshot_codec import (
    canonical_snapshot_bytes,
    snapshot_from_canonical_bytes,
)
from ai_trading_lab.application.parameter_screening import (
    ParameterScreeningService,
    build_parameter_screening_case,
)
from ai_trading_lab.application.ports.research_validation import HoldoutReleaseClaim
from ai_trading_lab.application.research_validation import (
    PreHoldoutResearchValidation,
    ResearchValidationService,
)
from ai_trading_lab.domain.data import (
    Availability,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    PointInTimeQuery,
    RevisionKind,
    RevisionMetadata,
)
from ai_trading_lab.domain.financial import CurrencyCode
from ai_trading_lab.domain.historical import (
    ConflictCriticality,
    CorporateAction,
    CriticalInstrumentConflict,
    DailyBar,
    HistoricalSnapshot,
    TradingSession,
    select_daily_bars_at,
)
from ai_trading_lab.domain.identifiers import (
    ConflictId,
    ExperimentId,
    InstrumentId,
    StrategyId,
    VersionRef,
)
from ai_trading_lab.domain.instruments import SymbolAssignment
from ai_trading_lab.domain.parameter_screening import (
    ParameterScreeningCase,
    decimal_parameter_screening,
    parameter_screening_case_from_bytes,
    parameter_screening_evidence_bytes,
)
from ai_trading_lab.domain.research_validation import (
    CanonicalConfiguration,
    ConfigurationParameter,
    HoldoutReleaseCommitment,
    ResearchCostPolicy,
    ResearchExperimentIntake,
    WalkForwardSplitPolicy,
)
from ai_trading_lab.domain.strategies import StrategyRef
from ai_trading_lab.domain.temporal import TimestampQuality, UtcTimestamp


def _split_policy() -> WalkForwardSplitPolicy:
    return WalkForwardSplitPolicy(
        version=VersionRef("walk-forward-v1"),
        train_sessions=25,
        validation_sessions=5,
        step_sessions=10,
        purge_sessions=5,
        embargo_sessions=5,
        holdout_sessions=10,
        label_horizon_sessions=5,
    )


def _cost_policy() -> ResearchCostPolicy:
    return ResearchCostPolicy(
        version=VersionRef("research-cost-v1"),
        currency=CurrencyCode("USD"),
        proportional_rate=Decimal("0.0005"),
        fixed_cost=Decimal("0.01"),
    )


def _intake(
    fixture: HistoricalFixtureSet,
    *,
    cutoffs: KnowledgeCutoffs | None = None,
    instrument_ids: tuple[InstrumentId, ...] = (InstrumentId("ccc"), InstrumentId("aaa")),
    configuration: CanonicalConfiguration | None = None,
) -> ResearchExperimentIntake:
    return ResearchExperimentIntake(
        experiment_id=ExperimentId("m6-research-validation-fixture"),
        snapshot_manifest_id=fixture.manifest.manifest_id,
        snapshot_digest=sha256(canonical_snapshot_bytes(fixture.snapshot)).hexdigest(),
        strategy=StrategyRef(StrategyId("synthetic-momentum"), VersionRef("strategy-v1")),
        instrument_ids=instrument_ids,
        configuration=configuration
        or CanonicalConfiguration(
            VersionRef("configuration-v1"),
            (
                ConfigurationParameter("minimum_volume", 100_000),
                ConfigurationParameter("threshold", Decimal("0.05")),
            ),
        ),
        data_version=fixture.manifest.data_version,
        code_version=VersionRef("0d22bb53-research-validation"),
        cost_policy_version=VersionRef("research-cost-v1"),
        split_policy_version=VersionRef("walk-forward-v1"),
        knowledge_cutoffs=cutoffs or fixture.query,
        created_at=UtcTimestamp(datetime(2022, 4, 5, 1, tzinfo=UTC)),
    )


_ORDER_NORMALIZED_SNAPSHOT_COLLECTIONS = (
    "sessions",
    "bars",
    "actions",
    "memberships",
    "identity_assignments",
    "observation_conflicts",
    "critical_conflicts",
)


def _canonical_snapshot_with_conflict_pair(snapshot: HistoricalSnapshot) -> HistoricalSnapshot:
    unresolved = snapshot.observation_conflicts[0]
    second_conflict = replace(
        unresolved,
        conflict_id=ConflictId("synthetic-bbb-second-order-test"),
        detail="Second synthetic unresolved conflict for canonical collection ordering coverage.",
    )
    second_link = CriticalInstrumentConflict(
        InstrumentId("bbb"),
        second_conflict.conflict_id,
        ConflictCriticality.CRITICAL,
    )
    enriched = replace(
        snapshot,
        observation_conflicts=(unresolved, second_conflict),
        critical_conflicts=(*snapshot.critical_conflicts, second_link),
    )
    return snapshot_from_canonical_bytes(canonical_snapshot_bytes(enriched))


def _reverse_snapshot_collection(
    snapshot: HistoricalSnapshot,
    collection_name: str,
) -> HistoricalSnapshot:
    if collection_name == "sessions":
        return replace(snapshot, sessions=tuple(reversed(snapshot.sessions)))
    if collection_name == "bars":
        return replace(snapshot, bars=tuple(reversed(snapshot.bars)))
    if collection_name == "actions":
        return replace(snapshot, actions=tuple(reversed(snapshot.actions)))
    if collection_name == "memberships":
        return replace(snapshot, memberships=tuple(reversed(snapshot.memberships)))
    if collection_name == "identity_assignments":
        return replace(
            snapshot,
            identity_assignments=tuple(reversed(snapshot.identity_assignments)),
        )
    if collection_name == "observation_conflicts":
        return replace(
            snapshot,
            observation_conflicts=tuple(reversed(snapshot.observation_conflicts)),
        )
    if collection_name == "critical_conflicts":
        return replace(
            snapshot,
            critical_conflicts=tuple(reversed(snapshot.critical_conflicts)),
        )
    raise AssertionError(f"unsupported canonical snapshot collection: {collection_name}")


def _reverse_all_snapshot_collections(snapshot: HistoricalSnapshot) -> HistoricalSnapshot:
    return replace(
        snapshot,
        sessions=tuple(reversed(snapshot.sessions)),
        bars=tuple(reversed(snapshot.bars)),
        actions=tuple(reversed(snapshot.actions)),
        memberships=tuple(reversed(snapshot.memberships)),
        identity_assignments=tuple(reversed(snapshot.identity_assignments)),
        observation_conflicts=tuple(reversed(snapshot.observation_conflicts)),
        critical_conflicts=tuple(reversed(snapshot.critical_conflicts)),
    )


SnapshotContentMutation = Callable[[HistoricalSnapshot], HistoricalSnapshot]


def _change_manifest_scalar(snapshot: HistoricalSnapshot) -> HistoricalSnapshot:
    return replace(
        snapshot,
        manifest=replace(snapshot.manifest, manifest_id="changed-source-manifest"),
    )


def _change_session_timestamp(snapshot: HistoricalSnapshot) -> HistoricalSnapshot:
    original = snapshot.sessions[0]
    changed = replace(
        original,
        closes_at=UtcTimestamp(original.closes_at.value + timedelta(seconds=1)),
    )
    return replace(
        snapshot,
        sessions=tuple(
            changed if session is original else session for session in snapshot.sessions
        ),
        bars=tuple(
            replace(bar, session=changed) if bar.session_date == original.session_date else bar
            for bar in snapshot.bars
        ),
    )


def _change_bar_content(snapshot: HistoricalSnapshot) -> HistoricalSnapshot:
    original = snapshot.bars[0]
    changed = replace(original, volume=original.volume + 1)
    return replace(
        snapshot,
        bars=tuple(changed if bar is original else bar for bar in snapshot.bars),
    )


def _change_corporate_action_content(snapshot: HistoricalSnapshot) -> HistoricalSnapshot:
    original = next(action for action in snapshot.actions if action.split_ratio is not None)
    if original.split_ratio is None:
        raise AssertionError("fixture requires one split action")
    changed = replace(original, split_ratio=original.split_ratio + Decimal("0.01"))
    return replace(
        snapshot,
        actions=tuple(changed if action is original else action for action in snapshot.actions),
    )


def _change_membership_content(snapshot: HistoricalSnapshot) -> HistoricalSnapshot:
    original = snapshot.memberships[0]
    changed = replace(original, universe_id=f"{original.universe_id}-changed")
    return replace(
        snapshot,
        memberships=tuple(
            changed if membership is original else membership for membership in snapshot.memberships
        ),
    )


def _change_identity_assignment_content(snapshot: HistoricalSnapshot) -> HistoricalSnapshot:
    original = next(
        assignment
        for assignment in snapshot.identity_assignments
        if isinstance(assignment, SymbolAssignment)
    )
    changed = replace(original, symbol=f"{original.symbol}_CHANGED")
    return replace(
        snapshot,
        identity_assignments=tuple(
            changed if assignment is original else assignment
            for assignment in snapshot.identity_assignments
        ),
    )


def _change_observation_conflict_content(snapshot: HistoricalSnapshot) -> HistoricalSnapshot:
    original = snapshot.observation_conflicts[0]
    changed = replace(original, detail=f"{original.detail} Changed.")
    return replace(
        snapshot,
        observation_conflicts=tuple(
            changed if conflict is original else conflict
            for conflict in snapshot.observation_conflicts
        ),
    )


def _change_critical_conflict_content(snapshot: HistoricalSnapshot) -> HistoricalSnapshot:
    original = snapshot.critical_conflicts[0]
    changed_conflict_id = ConflictId(f"{original.conflict_id.value}-changed")
    changed_link = replace(original, conflict_id=changed_conflict_id)
    changed_conflict = replace(
        next(
            conflict
            for conflict in snapshot.observation_conflicts
            if conflict.conflict_id == original.conflict_id
        ),
        conflict_id=changed_conflict_id,
    )
    return replace(
        snapshot,
        observation_conflicts=tuple(
            changed_conflict if conflict.conflict_id == original.conflict_id else conflict
            for conflict in snapshot.observation_conflicts
        ),
        critical_conflicts=tuple(
            changed_link if conflict is original else conflict
            for conflict in snapshot.critical_conflicts
        ),
    )


class _ReleaseLedger:
    def __init__(self) -> None:
        self.commitments: dict[str, HoldoutReleaseCommitment] = {}
        self.claims: dict[str, HoldoutReleaseClaim] = {}

    def register_canonical_commitment(self, commitment: HoldoutReleaseCommitment) -> bool:
        existing = self.commitments.get(commitment.holdout_identity)
        if existing is None:
            self.commitments[commitment.holdout_identity] = commitment
            return True
        return existing == commitment

    def claim_matching_release(
        self,
        commitment: HoldoutReleaseCommitment,
        claim: HoldoutReleaseClaim,
    ) -> bool:
        if self.commitments.get(claim.holdout_identity) != commitment:
            return False
        if claim.holdout_identity in self.claims:
            return False
        self.claims[claim.holdout_identity] = claim
        return True


class _RejectingLedger(_ReleaseLedger):
    def register_canonical_commitment(self, commitment: HoldoutReleaseCommitment) -> bool:
        return False


class _RaisingLedger(_ReleaseLedger):
    def register_canonical_commitment(self, commitment: HoldoutReleaseCommitment) -> bool:
        raise RuntimeError("synthetic commitment failure")


class _RecordingLedger(_ReleaseLedger):
    def __init__(self) -> None:
        super().__init__()
        self.registration_calls: list[HoldoutReleaseCommitment] = []

    def register_canonical_commitment(self, commitment: HoldoutReleaseCommitment) -> bool:
        self.registration_calls.append(commitment)
        return super().register_canonical_commitment(commitment)


class _SourceMutatingLedger(_RecordingLedger):
    def __init__(self, source_snapshot: HistoricalSnapshot) -> None:
        super().__init__()
        self.source_snapshot = source_snapshot

    def register_canonical_commitment(self, commitment: HoldoutReleaseCommitment) -> bool:
        accepted = super().register_canonical_commitment(commitment)
        source_bar = self.source_snapshot.bars[0]
        object.__setattr__(source_bar, "close", source_bar.close + Decimal("0.01"))
        return accepted


class _CommitmentGraphMutatingLedger(_RecordingLedger):
    """Mutate all nested outward value objects after observing the exact commitment."""

    def register_canonical_commitment(self, commitment: HoldoutReleaseCommitment) -> bool:
        self.registration_calls.append(commitment)
        for version_name in (
            "code_version",
            "data_version",
            "cost_policy_version",
            "split_policy_version",
        ):
            version = getattr(commitment, version_name)
            object.__setattr__(version, "value", f"ledger-mutated-{version_name}")
        for cutoff_name in (
            "source_availability_cutoff",
            "local_ingestion_cutoff",
            "revision_availability_cutoff",
            "normalized_parsing_cutoff",
            "recording_cutoff",
        ):
            cutoff = getattr(commitment.knowledge_cutoffs, cutoff_name)
            object.__setattr__(cutoff, "value", cutoff.value + timedelta(days=365))
        object.__setattr__(commitment, "intake_digest", "0" * 64)
        object.__setattr__(commitment, "holdout_identity", "1" * 64)
        return True


class _PostCommitDigestExplodingLedger(_RecordingLedger):
    """Reject any issuance-scalar computation after accepting the commitment."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__()
        self.monkeypatch = monkeypatch
        self.original_digest_helper = research_validation_application._issuance_scalar_anchor_digest
        self.post_commit_digest_calls = 0

    def register_canonical_commitment(self, commitment: HoldoutReleaseCommitment) -> bool:
        accepted = super().register_canonical_commitment(commitment)
        assert accepted is True

        def explode_after_commitment(*args: object, **kwargs: object) -> str:
            self.post_commit_digest_calls += 1
            raise AssertionError("issuance scalar digest ran after commitment")

        self.monkeypatch.setattr(
            research_validation_application,
            "_issuance_scalar_anchor_digest",
            explode_after_commitment,
        )
        return True

    def restore_digest_helper(self) -> None:
        self.monkeypatch.setattr(
            research_validation_application,
            "_issuance_scalar_anchor_digest",
            self.original_digest_helper,
        )


class _NeverScreenAdapter:
    def __init__(self) -> None:
        self.calls = 0

    def execute(self, case_bytes: bytes) -> bytes:
        self.calls += 1
        raise AssertionError("unissued preparation must fail before adapter invocation")


class _DecimalScreenAdapter:
    def execute(self, case_bytes: bytes) -> bytes:
        screening_case = parameter_screening_case_from_bytes(case_bytes)
        assert type(screening_case) is ParameterScreeningCase
        content = parameter_screening_evidence_bytes(decimal_parameter_screening(screening_case))
        return memoryview(content).tobytes()


class _AuthorityReachabilityInspectingAdapter:
    """Inspect imported authority internals before returning valid bounded evidence."""

    def __init__(self, preparation_id: int, holdout_dates: frozenset[date]) -> None:
        self.preparation_id = preparation_id
        self.holdout_dates = holdout_dates
        self.calls = 0
        self.reachable_snapshot_lengths: list[int] = []
        self.reachable_dates: set[date] = set()

    def execute(self, case_bytes: bytes) -> bytes:
        screening_case = parameter_screening_case_from_bytes(case_bytes)
        assert type(screening_case) is ParameterScreeningCase
        self.calls += 1
        authority = research_validation_application._PREPARATION_ISSUANCE_AUTHORITY
        roots: tuple[object, ...] = (
            authority._records[self.preparation_id],
            authority._identity_anchors[self.preparation_id],
        )
        seen: set[int] = set()

        def visit(value: object) -> None:
            if id(value) in seen:
                return
            seen.add(id(value))
            if type(value) is date:
                self.reachable_dates.add(value)
                return
            if isinstance(value, ReferenceType):
                target = value()
                if target is not None:
                    visit(target)
                return
            if type(value) is tuple:
                for item in value:
                    visit(item)
                return
            if not is_dataclass(value):
                return
            if type(value) is HistoricalSnapshot:
                self.reachable_snapshot_lengths.append(len(value.sessions))
            for record_field in fields(value):
                visit(getattr(value, record_field.name))

        for root in roots:
            visit(root)

        assert self.reachable_snapshot_lengths
        assert set(self.reachable_snapshot_lengths) == {55}
        assert not self.holdout_dates & self.reachable_dates
        assert all(not hasattr(root, "source_snapshot") for root in roots)
        assert all(not hasattr(root, "source_bytes") for root in roots)
        return memoryview(
            parameter_screening_evidence_bytes(decimal_parameter_screening(screening_case))
        ).tobytes()


def _prepared_from_traceback(error: BaseException) -> PreHoldoutResearchValidation:
    traceback = error.__traceback__
    while traceback is not None:
        if traceback.tb_frame.f_code.co_name == "_prepare_research_validation":
            prepared = traceback.tb_frame.f_locals.get("prepared")
            assert type(prepared) is PreHoldoutResearchValidation
            return prepared
        traceback = traceback.tb_next
    raise AssertionError("preparation local was not retained in the traceback")


def _prepared() -> tuple[
    HistoricalFixtureSet,
    ResearchExperimentIntake,
    ResearchCostPolicy,
    WalkForwardSplitPolicy,
    PreHoldoutResearchValidation,
    ResearchValidationService,
    _ReleaseLedger,
]:
    fixture = build_synthetic_fixture_set()
    intake = _intake(fixture)
    cost_policy = _cost_policy()
    split_policy = _split_policy()
    ledger = _ReleaseLedger()
    service = ResearchValidationService(ledger)
    prepared = service.prepare_research_validation(
        fixture.snapshot, intake, cost_policy, split_policy
    )
    return fixture, intake, cost_policy, split_policy, prepared, service, ledger


def _issuance(
    prepared: PreHoldoutResearchValidation,
) -> research_validation_application._IssuedPreparationRecord:
    return research_validation_application._PREPARATION_ISSUANCE_AUTHORITY.require_issued(prepared)


@pytest.mark.parametrize(
    ("ledger", "expected_error"),
    ((_RejectingLedger(), ValueError), (_RaisingLedger(), RuntimeError)),
)
def test_failed_commitment_registration_never_issues_traceback_exposed_preparation(
    ledger: _ReleaseLedger,
    expected_error: type[Exception],
) -> None:
    fixture = build_synthetic_fixture_set()
    intake = _intake(fixture)
    with pytest.raises(expected_error) as caught:
        ResearchValidationService(ledger).prepare_research_validation(
            fixture.snapshot,
            intake,
            _cost_policy(),
            _split_policy(),
        )
    prepared = _prepared_from_traceback(caught.value)
    requested_at = UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC))

    for operation in (
        lambda: prepared.pre_holdout_snapshot,
        lambda: prepared.release_request(requested_at),
        lambda: build_parameter_screening_case(prepared),
        lambda: ParameterScreeningService(_NeverScreenAdapter()).screen(prepared),
    ):
        with pytest.raises(ValueError, match="not issued"):
            operation()


def test_exact_nested_source_type_failure_precedes_commitment_registration() -> None:
    fixture = build_synthetic_fixture_set()
    original = fixture.snapshot.bars[0]

    class _DailyBarSubclass(DailyBar):
        pass

    substituted = _DailyBarSubclass(
        *(getattr(original, record_field.name) for record_field in fields(DailyBar))
    )
    snapshot = replace(
        fixture.snapshot,
        bars=(substituted, *fixture.snapshot.bars[1:]),
    )
    ledger = _RecordingLedger()

    with pytest.raises(TypeError, match="exact application-owned frozen/slotted type"):
        ResearchValidationService(ledger).prepare_research_validation(
            snapshot,
            _intake(fixture),
            _cost_policy(),
            _split_policy(),
        )

    assert ledger.registration_calls == []
    assert ledger.commitments == {}


def test_exact_top_level_source_type_failure_precedes_commitment_registration() -> None:
    fixture = build_synthetic_fixture_set()

    class _HistoricalSnapshotSubclass(HistoricalSnapshot):
        pass

    snapshot = _HistoricalSnapshotSubclass(
        *(
            getattr(fixture.snapshot, record_field.name)
            for record_field in fields(HistoricalSnapshot)
        )
    )
    ledger = _RecordingLedger()

    with pytest.raises(TypeError, match="exact HistoricalSnapshot"):
        ResearchValidationService(ledger).prepare_research_validation(
            snapshot,
            _intake(fixture),
            _cost_policy(),
            _split_policy(),
        )

    assert ledger.registration_calls == []
    assert ledger.commitments == {}


def test_valid_preflight_registers_once_then_issues_preparation() -> None:
    fixture = build_synthetic_fixture_set()
    ledger = _RecordingLedger()

    prepared = ResearchValidationService(ledger).prepare_research_validation(
        fixture.snapshot,
        _intake(fixture),
        _cost_policy(),
        _split_policy(),
    )

    assert len(ledger.registration_calls) == 1
    assert ledger.commitments == {
        ledger.registration_calls[0].holdout_identity: ledger.registration_calls[0]
    }
    issuance = _issuance(prepared)
    assert not hasattr(issuance, "source_snapshot")
    assert not hasattr(issuance, "source_bytes")
    assert issuance.pre_holdout_snapshot is not prepared._pre_holdout_snapshot
    assert issuance.returned_pre_holdout_snapshot is prepared._pre_holdout_snapshot
    assert len(issuance.pre_holdout_snapshot.sessions) == 55
    assert issuance.source_attestation.source_session_count == 65


def test_install_uses_preflight_digest_without_post_commit_scalar_computation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = build_synthetic_fixture_set()
    ledger = _PostCommitDigestExplodingLedger(monkeypatch)

    prepared = ResearchValidationService(ledger).prepare_research_validation(
        fixture.snapshot,
        _intake(fixture),
        _cost_policy(),
        _split_policy(),
    )

    assert ledger.post_commit_digest_calls == 0
    assert len(ledger.registration_calls) == 1
    commitment = ledger.registration_calls[0]
    assert ledger.commitments == {commitment.holdout_identity: commitment}
    authority = research_validation_application._PREPARATION_ISSUANCE_AUTHORITY
    assert id(prepared) in authority._records
    assert id(prepared) in authority._identity_anchors

    ledger.restore_digest_helper()
    issuance = _issuance(prepared)
    assert prepared.pre_holdout_snapshot is issuance.returned_pre_holdout_snapshot
    assert build_parameter_screening_case(prepared)


def test_accepted_ledger_source_mutation_cannot_change_precomputed_issuance() -> None:
    fixture = build_synthetic_fixture_set()
    original_source_bytes = canonical_snapshot_bytes(fixture.snapshot)
    ledger = _SourceMutatingLedger(fixture.snapshot)

    prepared = ResearchValidationService(ledger).prepare_research_validation(
        fixture.snapshot,
        _intake(fixture),
        _cost_policy(),
        _split_policy(),
    )
    issuance = _issuance(prepared)

    assert len(ledger.registration_calls) == 1
    assert canonical_snapshot_bytes(fixture.snapshot) != original_source_bytes
    assert issuance.source_digest == sha256(original_source_bytes).hexdigest()
    assert issuance.source_attestation.source_digest == issuance.source_digest
    assert not hasattr(issuance.source_attestation, "snapshot")
    assert not hasattr(issuance, "source_bytes")
    assert prepared.pre_holdout_snapshot is issuance.returned_pre_holdout_snapshot
    result = ParameterScreeningService(_DecimalScreenAdapter()).screen(prepared)
    result.__post_init__()


def test_ledger_commitment_graph_mutation_cannot_corrupt_authority_or_return_graph() -> None:
    fixture = build_synthetic_fixture_set()
    intake = _intake(fixture)
    ledger = _CommitmentGraphMutatingLedger()
    prepared = ResearchValidationService(ledger).prepare_research_validation(
        fixture.snapshot,
        intake,
        _cost_policy(),
        _split_policy(),
    )
    issuance = _issuance(prepared)
    commitment = ledger.registration_calls[0]

    research_validation_application._require_graph_disjoint(
        issuance.pre_holdout_snapshot,
        prepared,
        commitment,
        fixture.snapshot,
    )
    assert commitment.intake_digest == "0" * 64
    assert commitment.code_version.value == "ledger-mutated-code_version"
    assert prepared.intake.digest != commitment.intake_digest
    assert issuance.source_attestation.source_digest == prepared.binding.snapshot_digest
    assert prepared.pre_holdout_snapshot is issuance.returned_pre_holdout_snapshot

    result = ParameterScreeningService(_DecimalScreenAdapter()).screen(prepared)
    result.__post_init__()


def test_screening_adapter_cannot_reach_full_source_or_holdout_dates_through_authority() -> None:
    fixture, _, _, _, prepared, _, _ = _prepared()
    holdout_dates = frozenset(session.session_date for session in fixture.sessions[55:65])
    adapter = _AuthorityReachabilityInspectingAdapter(id(prepared), holdout_dates)

    result = ParameterScreeningService(adapter).screen(prepared)

    assert adapter.calls == 2
    assert set(adapter.reachable_snapshot_lengths) == {55}
    assert not holdout_dates & adapter.reachable_dates
    result.__post_init__()


def test_prepare_exposes_no_untouched_holdout_observations() -> None:
    fixture, intake, _, _, prepared, _, _ = _prepared()
    holdout_dates = {session.session_date for session in fixture.sessions[55:65]}
    pre_snapshot = prepared.pre_holdout_snapshot

    assert prepared.intake.instrument_ids == (InstrumentId("aaa"), InstrumentId("ccc"))
    assert prepared.split_plan.untouched_holdout.start == 55
    assert len(pre_snapshot.sessions) == 55
    assert not holdout_dates & {session.session_date for session in pre_snapshot.sessions}
    assert not holdout_dates & {bar.session_date for bar in pre_snapshot.bars}
    assert {bar.instrument.instrument_id for bar in pre_snapshot.bars} == set(intake.instrument_ids)
    assert {action.action_id for action in pre_snapshot.actions} == {"synthetic-split-aaa"}
    assert pre_snapshot.memberships
    assert pre_snapshot.identity_assignments
    assert prepared.holdout_seal.holdout_identity not in {
        prepared.pre_holdout_digest,
        prepared.binding.fingerprint,
    }

    assert prepared._pre_holdout_snapshot is pre_snapshot
    assert not hasattr(prepared, "_source_snapshot")
    assert not hasattr(prepared, "_source_attestation")
    assert not hasattr(prepared, "_preparation_guard")
    source_bar = prepared._pre_holdout_snapshot.bars[0]
    object.__setattr__(
        prepared._pre_holdout_snapshot,
        "bars",
        (
            replace(source_bar, close=source_bar.close + Decimal("0.01")),
            *prepared._pre_holdout_snapshot.bars[1:],
        ),
    )
    with pytest.raises(ValueError, match=r"pre-holdout digest|projection content"):
        _ = prepared.pre_holdout_snapshot


def test_returned_preparation_graph_contains_only_pre_holdout_observations() -> None:
    fixture, _, _, _, prepared, _, _ = _prepared()
    holdout_dates = {session.session_date for session in fixture.sessions[55:65]}
    graph: list[object] = []
    seen: set[int] = set()

    def visit(value: object) -> None:
        if id(value) in seen:
            return
        seen.add(id(value))
        if type(value) is tuple:
            for item in value:
                visit(item)
            return
        if not is_dataclass(value):
            return
        graph.append(value)
        for record_field in fields(value):
            visit(getattr(value, record_field.name))

    visit(prepared)

    assert not holdout_dates & {node.session_date for node in graph if type(node) is TradingSession}
    assert not holdout_dates & {node.session_date for node in graph if type(node) is DailyBar}
    assert not holdout_dates & {
        node.effective_session for node in graph if type(node) is CorporateAction
    }
    assert len(prepared._pre_holdout_snapshot.sessions) == 55


def test_authority_retains_only_projection_and_scalar_full_source_attestation() -> None:
    fixture, _, _, _, prepared, _, _ = _prepared()
    issuance = _issuance(prepared)
    prepared_fields = {record_field.name for record_field in fields(prepared)}

    assert {"_source_snapshot", "_source_attestation"}.isdisjoint(prepared_fields)
    assert not hasattr(issuance, "source_snapshot")
    assert not hasattr(issuance, "source_bytes")
    assert not hasattr(issuance.source_attestation, "snapshot")
    assert (
        issuance.source_attestation.source_digest
        == sha256(canonical_snapshot_bytes(fixture.snapshot)).hexdigest()
    )
    assert issuance.source_attestation.source_session_count == 65
    assert issuance.pre_holdout_snapshot is not prepared._pre_holdout_snapshot
    assert issuance.returned_pre_holdout_snapshot is prepared._pre_holdout_snapshot
    assert len(issuance.pre_holdout_snapshot.sessions) == 55


def test_equal_content_prepared_projection_replacement_is_rejected() -> None:
    _, _, _, _, prepared, _, _ = _prepared()
    issuance = _issuance(prepared)
    equal_projection = replace(prepared._pre_holdout_snapshot)
    assert equal_projection == prepared._pre_holdout_snapshot
    assert equal_projection is not prepared._pre_holdout_snapshot

    object.__setattr__(prepared, "_pre_holdout_snapshot", equal_projection)
    prepared.__post_init__()

    assert issuance.pre_holdout_snapshot is not equal_projection
    with pytest.raises(ValueError, match="pre-holdout projection identity"):
        prepared._validate_integrity()
    with pytest.raises(ValueError, match="pre-holdout projection identity"):
        _ = prepared.pre_holdout_snapshot
    with pytest.raises(ValueError, match="pre-holdout projection identity"):
        prepared.release_request(UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC)))


def test_application_issuance_accepts_independent_equal_content_preparations() -> None:
    first = _prepared()[4]
    second = _prepared()[4]
    third = _prepared()[4]
    issuances = tuple(_issuance(value) for value in (first, second, third))

    assert len({id(value) for value in (first, second, third)}) == 3
    assert len({id(value.pre_holdout_snapshot) for value in issuances}) == 3
    assert len({id(value.returned_pre_holdout_snapshot) for value in issuances}) == 3
    assert len({id(value.source_attestation) for value in issuances}) == 3
    assert (
        canonical_snapshot_bytes(issuances[0].pre_holdout_snapshot)
        == canonical_snapshot_bytes(issuances[1].pre_holdout_snapshot)
        == canonical_snapshot_bytes(issuances[2].pre_holdout_snapshot)
    )
    assert all(len(value.pre_holdout_snapshot.sessions) == 55 for value in (first, second, third))


def test_coordinated_authority_projection_and_attestation_replacement_is_rejected() -> None:
    first = _prepared()[4]
    second = _prepared()[4]
    first_record = _issuance(first)
    second_record = _issuance(second)
    assert first_record.source_digest == second_record.source_digest
    assert canonical_snapshot_bytes(first_record.pre_holdout_snapshot) == canonical_snapshot_bytes(
        second_record.pre_holdout_snapshot
    )

    object.__setattr__(first_record, "source_attestation", second_record.source_attestation)
    object.__setattr__(first_record, "pre_holdout_snapshot", second_record.pre_holdout_snapshot)
    object.__setattr__(
        first_record,
        "returned_pre_holdout_snapshot",
        second_record.returned_pre_holdout_snapshot,
    )
    object.__setattr__(first, "_pre_holdout_snapshot", second._pre_holdout_snapshot)

    with pytest.raises(ValueError, match=r"attestation identity|projection anchor"):
        build_parameter_screening_case(first)
    assert build_parameter_screening_case(second)


def _replace_issued_strategy(prepared: PreHoldoutResearchValidation) -> None:
    object.__setattr__(
        prepared.intake,
        "strategy",
        StrategyRef(
            StrategyId("coordinated-replacement-strategy"),
            VersionRef("coordinated-strategy-v2"),
        ),
    )


def _replace_issued_configuration(prepared: PreHoldoutResearchValidation) -> None:
    object.__setattr__(
        prepared.intake,
        "configuration",
        CanonicalConfiguration(
            VersionRef("coordinated-configuration-v2"),
            (
                ConfigurationParameter("minimum_volume", 200_000),
                ConfigurationParameter("threshold", Decimal("0.10")),
            ),
        ),
    )


def _replace_issued_cost_policy(prepared: PreHoldoutResearchValidation) -> None:
    object.__setattr__(
        prepared,
        "cost_policy",
        ResearchCostPolicy(
            VersionRef("coordinated-research-cost-v2"),
            CurrencyCode("USD"),
            Decimal("0.0010"),
            Decimal("0.02"),
        ),
    )
    object.__setattr__(
        prepared.intake,
        "cost_policy_version",
        VersionRef("coordinated-research-cost-v2"),
    )


@pytest.mark.parametrize(
    "replace_authoritative_input",
    (
        _replace_issued_strategy,
        _replace_issued_configuration,
        _replace_issued_cost_policy,
    ),
    ids=("strategy", "configuration", "cost-policy"),
)
def test_issuance_scalar_anchor_rejects_coordinated_authoritative_mutation_before_adapter(
    replace_authoritative_input: Callable[[PreHoldoutResearchValidation], None],
) -> None:
    """A coherent binding/seal/shared-attestation rewrite remains permanently unissued."""
    prepared = _prepared()[4]
    issuance = _issuance(prepared)
    replace_authoritative_input(prepared)
    replacement_binding = research_validation_application._binding(
        prepared.intake,
        issuance.source_digest,
        prepared.cost_policy,
        prepared.split_plan.policy,
        prepared.split_plan,
    )
    replacement_seal = replace(
        prepared.holdout_seal,
        experiment_fingerprint=replacement_binding.fingerprint,
    )
    object.__setattr__(prepared, "binding", replacement_binding)
    object.__setattr__(prepared, "holdout_seal", replacement_seal)
    object.__setattr__(
        issuance.source_attestation,
        "holdout_seal_digest",
        replacement_seal.digest,
    )
    prepared.__post_init__()

    with pytest.raises(ValueError, match="screening scalar anchor"):
        build_parameter_screening_case(prepared)

    adapter = _NeverScreenAdapter()
    with pytest.raises(ValueError, match="screening scalar anchor"):
        ParameterScreeningService(adapter).screen(prepared)
    assert adapter.calls == 0


def test_whole_installed_record_replacement_is_rejected_by_independent_anchor() -> None:
    prepared = _prepared()[4]
    authority = research_validation_application._PREPARATION_ISSUANCE_AUTHORITY
    original = _issuance(prepared)
    authority._records[id(prepared)] = replace(original)

    with pytest.raises(ValueError, match="not issued"):
        build_parameter_screening_case(prepared)


def test_cross_preparation_installed_record_substitution_is_rejected() -> None:
    first = _prepared()[4]
    second = _prepared()[4]
    authority = research_validation_application._PREPARATION_ISSUANCE_AUTHORITY
    authority._records[id(first)] = _issuance(second)

    with pytest.raises(ValueError, match="not issued"):
        build_parameter_screening_case(first)
    assert build_parameter_screening_case(second)


def test_issuance_weakref_cleanup_removes_record_and_identity_anchor() -> None:
    authority = research_validation_application._PREPARATION_ISSUANCE_AUTHORITY
    prepared = _prepared()[4]
    preparation_id = id(prepared)
    preparation_ref = ref(prepared)
    assert preparation_id in authority._records
    assert preparation_id in authority._identity_anchors

    del prepared
    gc.collect()

    assert preparation_ref() is None
    assert preparation_id not in authority._records
    assert preparation_id not in authority._identity_anchors


def test_direct_and_dataclass_replace_preparations_are_unissued() -> None:
    _, _, _, _, prepared, _, _ = _prepared()
    direct = PreHoldoutResearchValidation(
        prepared.intake,
        prepared.cost_policy,
        prepared.split_plan,
        prepared.binding,
        prepared.holdout_seal,
        prepared.pre_holdout_identity,
        prepared.pre_holdout_digest,
        prepared._pre_holdout_snapshot,
    )
    clone = replace(prepared)

    for unissued in (direct, clone):
        unissued.__post_init__()
        with pytest.raises(
            ValueError, match="not issued by the application-owned source authority"
        ):
            _ = unissued.pre_holdout_snapshot
        with pytest.raises(
            ValueError, match="not issued by the application-owned source authority"
        ):
            unissued.release_request(UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC)))


def test_coordinated_equal_content_projection_swap_is_rejected() -> None:
    fixture, intake, cost_policy, split_policy, prepared, service, ledger = _prepared()
    replacement = _prepared()[4]
    request = prepared.release_request(UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC)))
    original_claims = dict(ledger.claims)

    assert canonical_snapshot_bytes(replacement._pre_holdout_snapshot) == canonical_snapshot_bytes(
        prepared._pre_holdout_snapshot
    )
    object.__setattr__(prepared, "_pre_holdout_snapshot", replacement._pre_holdout_snapshot)
    prepared.__post_init__()

    with pytest.raises(ValueError, match="pre-holdout projection identity"):
        prepared._validate_integrity()
    with pytest.raises(ValueError, match="pre-holdout projection identity"):
        _ = prepared.pre_holdout_snapshot
    with pytest.raises(ValueError, match="pre-holdout projection identity"):
        service.release_untouched_holdout(
            prepared,
            request,
            fixture.snapshot,
            intake,
            cost_policy,
            split_policy,
        )
    assert ledger.claims == original_claims


def test_release_revalidates_fingerprint_then_exposes_only_untouched_holdout() -> None:
    fixture, intake, cost_policy, split_policy, prepared, service, _ = _prepared()
    released_at = UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC))

    released = service.release_untouched_holdout(
        prepared,
        prepared.release_request(released_at),
        fixture.snapshot,
        intake,
        cost_policy,
        split_policy,
    )

    assert released.binding == prepared.binding
    assert released.seal == prepared.holdout_seal
    assert released.holdout_snapshot.sessions == fixture.sessions[55:65]
    assert {bar.session_date for bar in released.holdout_snapshot.bars} == {
        session.session_date for session in fixture.sessions[55:65]
    }
    assert {bar.instrument.instrument_id for bar in released.holdout_snapshot.bars} == set(
        intake.instrument_ids
    )
    assert released.released_at == released_at


@pytest.mark.parametrize(
    "collection_name",
    _ORDER_NORMALIZED_SNAPSHOT_COLLECTIONS,
)
def test_release_accepts_unchanged_noncanonical_order_for_every_codec_collection(
    collection_name: str,
) -> None:
    fixture = build_synthetic_fixture_set()
    canonical_source = _canonical_snapshot_with_conflict_pair(fixture.snapshot)
    noncanonical_source = _reverse_snapshot_collection(canonical_source, collection_name)
    assert noncanonical_source != canonical_source
    assert canonical_snapshot_bytes(noncanonical_source) == canonical_snapshot_bytes(
        canonical_source
    )
    noncanonical_fixture = replace(
        fixture,
        manifest=noncanonical_source.manifest,
        snapshot=noncanonical_source,
    )
    intake = _intake(noncanonical_fixture)
    cost_policy = _cost_policy()
    split_policy = _split_policy()
    ledger = _ReleaseLedger()
    service = ResearchValidationService(ledger)
    prepared = service.prepare_research_validation(
        noncanonical_source,
        intake,
        cost_policy,
        split_policy,
    )

    released = service.release_untouched_holdout(
        prepared,
        prepared.release_request(UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC))),
        noncanonical_source,
        intake,
        cost_policy,
        split_policy,
    )

    assert prepared.pre_holdout_snapshot == snapshot_from_canonical_bytes(
        canonical_snapshot_bytes(prepared.pre_holdout_snapshot)
    )
    assert released.holdout_snapshot == snapshot_from_canonical_bytes(
        canonical_snapshot_bytes(released.holdout_snapshot)
    )
    assert ledger.claims == {
        prepared.holdout_seal.holdout_identity: next(iter(ledger.claims.values()))
    }


def test_canonical_and_noncanonical_inputs_have_consistent_projections_and_digests() -> None:
    fixture = build_synthetic_fixture_set()
    canonical_source = _canonical_snapshot_with_conflict_pair(fixture.snapshot)
    noncanonical_source = _reverse_all_snapshot_collections(canonical_source)
    assert noncanonical_source != canonical_source
    assert canonical_snapshot_bytes(noncanonical_source) == canonical_snapshot_bytes(
        canonical_source
    )
    canonical_fixture = replace(
        fixture,
        manifest=canonical_source.manifest,
        snapshot=canonical_source,
    )
    intake = _intake(canonical_fixture)
    cost_policy = _cost_policy()
    split_policy = _split_policy()
    canonical_service = ResearchValidationService(_ReleaseLedger())
    noncanonical_service = ResearchValidationService(_ReleaseLedger())
    canonical_prepared = canonical_service.prepare_research_validation(
        canonical_source,
        intake,
        cost_policy,
        split_policy,
    )
    noncanonical_prepared = noncanonical_service.prepare_research_validation(
        noncanonical_source,
        intake,
        cost_policy,
        split_policy,
    )

    assert canonical_prepared.pre_holdout_snapshot == noncanonical_prepared.pre_holdout_snapshot
    assert canonical_snapshot_bytes(
        canonical_prepared.pre_holdout_snapshot
    ) == canonical_snapshot_bytes(noncanonical_prepared.pre_holdout_snapshot)
    assert canonical_prepared.pre_holdout_digest == noncanonical_prepared.pre_holdout_digest
    assert canonical_prepared.pre_holdout_identity == noncanonical_prepared.pre_holdout_identity
    assert canonical_prepared.binding == noncanonical_prepared.binding
    assert canonical_prepared.holdout_seal == noncanonical_prepared.holdout_seal

    released_at = UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC))
    canonical_release = canonical_service.release_untouched_holdout(
        canonical_prepared,
        canonical_prepared.release_request(released_at),
        canonical_source,
        intake,
        cost_policy,
        split_policy,
    )
    noncanonical_release = noncanonical_service.release_untouched_holdout(
        noncanonical_prepared,
        noncanonical_prepared.release_request(released_at),
        noncanonical_source,
        intake,
        cost_policy,
        split_policy,
    )

    assert canonical_release.holdout_snapshot == noncanonical_release.holdout_snapshot
    assert canonical_release.holdout_digest == noncanonical_release.holdout_digest


@pytest.mark.parametrize(
    "mutate_source",
    (
        _change_manifest_scalar,
        _change_session_timestamp,
        _change_bar_content,
        _change_corporate_action_content,
        _change_membership_content,
        _change_identity_assignment_content,
        _change_observation_conflict_content,
        _change_critical_conflict_content,
    ),
    ids=(
        "manifest-scalar",
        "session-timestamp",
        "bar",
        "corporate-action",
        "membership",
        "identity-assignment",
        "observation-conflict",
        "critical-conflict",
    ),
)
def test_release_rejects_actual_codec_covered_content_changes(
    mutate_source: SnapshotContentMutation,
) -> None:
    fixture = build_synthetic_fixture_set()
    source = _canonical_snapshot_with_conflict_pair(fixture.snapshot)
    source_fixture = replace(fixture, manifest=source.manifest, snapshot=source)
    intake = _intake(source_fixture)
    cost_policy = _cost_policy()
    split_policy = _split_policy()
    ledger = _ReleaseLedger()
    service = ResearchValidationService(ledger)
    prepared = service.prepare_research_validation(
        source,
        intake,
        cost_policy,
        split_policy,
    )
    request = prepared.release_request(UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC)))
    changed_source = mutate_source(source)
    changed_source.__post_init__()
    assert canonical_snapshot_bytes(changed_source) != canonical_snapshot_bytes(source)

    with pytest.raises(ValueError, match="snapshot digest"):
        service.release_untouched_holdout(
            prepared,
            request,
            changed_source,
            intake,
            cost_policy,
            split_policy,
        )

    assert ledger.claims == {}


Mutation = Callable[
    [
        HistoricalFixtureSet,
        ResearchExperimentIntake,
        ResearchCostPolicy,
        WalkForwardSplitPolicy,
        PreHoldoutResearchValidation,
    ],
    tuple[
        HistoricalFixtureSet,
        ResearchExperimentIntake,
        ResearchCostPolicy,
        WalkForwardSplitPolicy,
        PreHoldoutResearchValidation,
    ],
]


def _changed_intake(
    fixture: HistoricalFixtureSet,
    intake: ResearchExperimentIntake,
    cost_policy: ResearchCostPolicy,
    split_policy: WalkForwardSplitPolicy,
    prepared: PreHoldoutResearchValidation,
) -> tuple[
    HistoricalFixtureSet,
    ResearchExperimentIntake,
    ResearchCostPolicy,
    WalkForwardSplitPolicy,
    PreHoldoutResearchValidation,
]:
    return (
        fixture,
        replace(intake, experiment_id=ExperimentId("changed-experiment")),
        cost_policy,
        split_policy,
        prepared,
    )


def _changed_configuration(
    fixture: HistoricalFixtureSet,
    intake: ResearchExperimentIntake,
    cost_policy: ResearchCostPolicy,
    split_policy: WalkForwardSplitPolicy,
    prepared: PreHoldoutResearchValidation,
) -> tuple[
    HistoricalFixtureSet,
    ResearchExperimentIntake,
    ResearchCostPolicy,
    WalkForwardSplitPolicy,
    PreHoldoutResearchValidation,
]:
    configuration = CanonicalConfiguration(
        intake.configuration.version,
        (*intake.configuration.parameters, ConfigurationParameter("changed", True)),
    )
    return (
        fixture,
        replace(intake, configuration=configuration),
        cost_policy,
        split_policy,
        prepared,
    )


def _changed_code_version(
    fixture: HistoricalFixtureSet,
    intake: ResearchExperimentIntake,
    cost_policy: ResearchCostPolicy,
    split_policy: WalkForwardSplitPolicy,
    prepared: PreHoldoutResearchValidation,
) -> tuple[
    HistoricalFixtureSet,
    ResearchExperimentIntake,
    ResearchCostPolicy,
    WalkForwardSplitPolicy,
    PreHoldoutResearchValidation,
]:
    return (
        fixture,
        replace(intake, code_version=VersionRef("changed-code")),
        cost_policy,
        split_policy,
        prepared,
    )


def _changed_snapshot(
    fixture: HistoricalFixtureSet,
    intake: ResearchExperimentIntake,
    cost_policy: ResearchCostPolicy,
    split_policy: WalkForwardSplitPolicy,
    prepared: PreHoldoutResearchValidation,
) -> tuple[
    HistoricalFixtureSet,
    ResearchExperimentIntake,
    ResearchCostPolicy,
    WalkForwardSplitPolicy,
    PreHoldoutResearchValidation,
]:
    first = fixture.snapshot.bars[0]
    changed_bar = replace(first, close=first.close + Decimal("0.01"))
    snapshot = replace(fixture.snapshot, bars=(changed_bar, *fixture.snapshot.bars[1:]))
    return replace(fixture, snapshot=snapshot), intake, cost_policy, split_policy, prepared


def _changed_cost_policy(
    fixture: HistoricalFixtureSet,
    intake: ResearchExperimentIntake,
    cost_policy: ResearchCostPolicy,
    split_policy: WalkForwardSplitPolicy,
    prepared: PreHoldoutResearchValidation,
) -> tuple[
    HistoricalFixtureSet,
    ResearchExperimentIntake,
    ResearchCostPolicy,
    WalkForwardSplitPolicy,
    PreHoldoutResearchValidation,
]:
    return fixture, intake, replace(cost_policy, fixed_cost=Decimal("0.02")), split_policy, prepared


def _changed_split_policy(
    fixture: HistoricalFixtureSet,
    intake: ResearchExperimentIntake,
    cost_policy: ResearchCostPolicy,
    split_policy: WalkForwardSplitPolicy,
    prepared: PreHoldoutResearchValidation,
) -> tuple[
    HistoricalFixtureSet,
    ResearchExperimentIntake,
    ResearchCostPolicy,
    WalkForwardSplitPolicy,
    PreHoldoutResearchValidation,
]:
    return fixture, intake, cost_policy, replace(split_policy, label_horizon_sessions=4), prepared


def _changed_pre_holdout_digest(
    fixture: HistoricalFixtureSet,
    intake: ResearchExperimentIntake,
    cost_policy: ResearchCostPolicy,
    split_policy: WalkForwardSplitPolicy,
    prepared: PreHoldoutResearchValidation,
) -> tuple[
    HistoricalFixtureSet,
    ResearchExperimentIntake,
    ResearchCostPolicy,
    WalkForwardSplitPolicy,
    PreHoldoutResearchValidation,
]:
    object.__setattr__(prepared, "pre_holdout_digest", "0" * 64)
    return fixture, intake, cost_policy, split_policy, prepared


@pytest.mark.parametrize(
    "mutation",
    [
        _changed_intake,
        _changed_configuration,
        _changed_code_version,
        _changed_snapshot,
        _changed_cost_policy,
        _changed_split_policy,
        _changed_pre_holdout_digest,
    ],
    ids=[
        "intake",
        "configuration",
        "code-version",
        "snapshot",
        "cost-policy",
        "split-policy",
        "pre-holdout-digest",
    ],
)
def test_release_fails_closed_when_any_sealed_input_changes(mutation: Mutation) -> None:
    fixture, intake, cost_policy, split_policy, prepared, service, _ = _prepared()
    fixture, intake, cost_policy, split_policy, prepared = mutation(
        fixture, intake, cost_policy, split_policy, prepared
    )

    with pytest.raises(ValueError):
        service.release_untouched_holdout(
            prepared,
            prepared.release_request(UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC))),
            fixture.snapshot,
            intake,
            cost_policy,
            split_policy,
        )


@pytest.mark.parametrize(
    ("cutoff_field", "evidence_at"),
    [
        (
            "source_availability_cutoff",
            lambda fixture: fixture.sessions[0].knowledge.availability.source_available_at,
        ),
        (
            "local_ingestion_cutoff",
            lambda fixture: fixture.sessions[0].knowledge.availability.ingested_at,
        ),
        (
            "revision_availability_cutoff",
            lambda fixture: fixture.sessions[0].revision.revision_available_at,
        ),
        (
            "normalized_parsing_cutoff",
            lambda fixture: fixture.sessions[0].knowledge.parsed_at,
        ),
        (
            "recording_cutoff",
            lambda fixture: fixture.sessions[0].knowledge.recorded_at,
        ),
    ],
)
def test_each_knowledge_cutoff_is_enforced_independently(
    cutoff_field: str,
    evidence_at: Callable[[HistoricalFixtureSet], UtcTimestamp],
) -> None:
    fixture = build_synthetic_fixture_set()
    too_early = UtcTimestamp(evidence_at(fixture).value - timedelta(microseconds=1))
    intake = _intake(fixture, cutoffs=replace(fixture.query, **{cutoff_field: too_early}))

    with pytest.raises(ValueError, match="all five intake cutoffs"):
        ResearchValidationService(_ReleaseLedger()).prepare_research_validation(
            fixture.snapshot, intake, _cost_policy(), _split_policy()
        )


def test_trading_cannot_be_enabled_for_intake_or_release() -> None:
    fixture, intake, cost_policy, split_policy, prepared, service, _ = _prepared()
    with pytest.raises(ValueError, match="trading_enabled=False"):
        replace(_intake(fixture), trading_enabled=True)
    with pytest.raises(ValueError, match="trading_enabled=False"):
        replace(
            prepared.release_request(UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC))),
            trading_enabled=True,
        )
    request = prepared.release_request(UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC)))
    object.__setattr__(request, "trading_enabled", True)
    with pytest.raises(ValueError, match="trading_enabled=False"):
        service.release_untouched_holdout(
            prepared,
            request,
            fixture.snapshot,
            intake,
            cost_policy,
            split_policy,
        )


def test_same_raw_holdout_identity_can_be_released_only_once_across_configurations() -> None:
    fixture, intake, cost_policy, split_policy, prepared, service, ledger = _prepared()
    released_at = UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC))
    service.release_untouched_holdout(
        prepared,
        prepared.release_request(released_at),
        fixture.snapshot,
        intake,
        cost_policy,
        split_policy,
    )

    changed_configuration = CanonicalConfiguration(
        intake.configuration.version,
        (*intake.configuration.parameters, ConfigurationParameter("post_holdout_tuning", True)),
    )
    changed_intake = _intake(fixture, configuration=changed_configuration)
    original_commitments = dict(ledger.commitments)
    with pytest.raises(ValueError, match="conflicting canonical"):
        service.prepare_research_validation(
            fixture.snapshot,
            changed_intake,
            cost_policy,
            split_policy,
        )
    assert ledger.commitments == original_commitments


def test_missing_canonical_commitment_fails_closed_without_releasing_holdout() -> None:
    fixture, intake, cost_policy, split_policy, prepared, _, _ = _prepared()
    ledger_without_commitment = _ReleaseLedger()
    service_without_commitment = ResearchValidationService(ledger_without_commitment)

    with pytest.raises(ValueError, match="commitment is missing"):
        service_without_commitment.release_untouched_holdout(
            prepared,
            prepared.release_request(UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC))),
            fixture.snapshot,
            intake,
            cost_policy,
            split_policy,
        )
    assert ledger_without_commitment.claims == {}


def test_conflicting_canonical_commitment_cannot_replace_original() -> None:
    fixture, intake, cost_policy, split_policy, prepared, service, ledger = _prepared()
    original_commitments = dict(ledger.commitments)
    changed_configuration = CanonicalConfiguration(
        intake.configuration.version,
        (*intake.configuration.parameters, ConfigurationParameter("changed", True)),
    )

    with pytest.raises(ValueError, match="conflicting canonical"):
        service.prepare_research_validation(
            fixture.snapshot,
            _intake(fixture, configuration=changed_configuration),
            cost_policy,
            split_policy,
        )

    assert ledger.commitments == original_commitments
    released = service.release_untouched_holdout(
        prepared,
        prepared.release_request(UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC))),
        fixture.snapshot,
        intake,
        cost_policy,
        split_policy,
    )
    assert released.holdout_snapshot.sessions == fixture.sessions[55:65]


def test_coordinated_snapshot_digest_and_partition_replacement_is_rejected() -> None:
    fixture, _, cost_policy, split_policy, prepared, trusted_service, trusted_ledger = _prepared()
    first_pre_holdout_bar = fixture.snapshot.bars[0]
    changed_bar = replace(
        first_pre_holdout_bar, close=first_pre_holdout_bar.close + Decimal("0.01")
    )
    changed_snapshot = replace(fixture.snapshot, bars=(changed_bar, *fixture.snapshot.bars[1:]))
    changed_fixture = replace(fixture, snapshot=changed_snapshot)
    changed_intake = _intake(changed_fixture)
    diagnostic_service = ResearchValidationService(_ReleaseLedger())
    changed_prepared = diagnostic_service.prepare_research_validation(
        changed_snapshot,
        changed_intake,
        cost_policy,
        split_policy,
    )

    assert changed_prepared.pre_holdout_snapshot != prepared.pre_holdout_snapshot
    assert changed_prepared.binding.snapshot_digest != prepared.binding.snapshot_digest
    assert changed_prepared.pre_holdout_identity != prepared.pre_holdout_identity
    assert changed_prepared.holdout_seal.holdout_identity == prepared.holdout_seal.holdout_identity
    with pytest.raises(ValueError, match="commitment is missing, mismatched"):
        trusted_service.release_untouched_holdout(
            changed_prepared,
            changed_prepared.release_request(UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC))),
            changed_snapshot,
            changed_intake,
            cost_policy,
            split_policy,
        )
    assert trusted_ledger.claims == {}


def test_pre_holdout_only_change_cannot_disguise_a_second_raw_holdout_release() -> None:
    fixture, _, cost_policy, split_policy, prepared, trusted_service, trusted_ledger = _prepared()

    first_pre_holdout_bar = fixture.snapshot.bars[0]
    changed_bar = replace(
        first_pre_holdout_bar, close=first_pre_holdout_bar.close + Decimal("0.01")
    )
    changed_snapshot = replace(fixture.snapshot, bars=(changed_bar, *fixture.snapshot.bars[1:]))
    changed_fixture = replace(fixture, snapshot=changed_snapshot)
    changed_intake = _intake(changed_fixture)
    changed_prepared = ResearchValidationService(_ReleaseLedger()).prepare_research_validation(
        changed_snapshot, changed_intake, cost_policy, split_policy
    )

    assert changed_prepared.binding.snapshot_digest != prepared.binding.snapshot_digest
    assert changed_prepared.holdout_seal.holdout_identity == prepared.holdout_seal.holdout_identity
    original_commitments = dict(trusted_ledger.commitments)
    with pytest.raises(ValueError, match="conflicting canonical"):
        trusted_service.prepare_research_validation(
            changed_snapshot,
            changed_intake,
            cost_policy,
            split_policy,
        )
    assert trusted_ledger.commitments == original_commitments


def test_exact_release_is_one_time_even_when_repeated_unchanged() -> None:
    fixture, intake, cost_policy, split_policy, prepared, service, _ = _prepared()
    request = prepared.release_request(UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC)))
    released = service.release_untouched_holdout(
        prepared,
        request,
        fixture.snapshot,
        intake,
        cost_policy,
        split_policy,
    )
    assert released.holdout_snapshot.sessions == fixture.sessions[55:65]

    with pytest.raises(ValueError, match="already released"):
        service.release_untouched_holdout(
            prepared,
            request,
            fixture.snapshot,
            intake,
            cost_policy,
            split_policy,
        )


def test_release_api_cannot_accept_a_substitute_ledger() -> None:
    fixture, intake, cost_policy, split_policy, prepared, service, _ = _prepared()
    parameters = inspect.signature(ResearchValidationService.release_untouched_holdout).parameters

    assert "release_ledger" not in parameters
    with pytest.raises(TypeError):
        service.release_untouched_holdout(
            prepared,
            prepared.release_request(UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC))),
            fixture.snapshot,
            intake,
            cost_policy,
            split_policy,
            _ReleaseLedger(),  # type: ignore[call-arg]
        )


def test_separate_services_sharing_authoritative_ledger_cannot_release_twice() -> None:
    fixture, intake, cost_policy, split_policy, prepared, first_service, ledger = _prepared()
    second_service = ResearchValidationService(ledger)
    same_prepared = second_service.prepare_research_validation(
        fixture.snapshot, intake, cost_policy, split_policy
    )
    requested_at = UtcTimestamp(datetime(2022, 4, 5, 2, tzinfo=UTC))

    first_service.release_untouched_holdout(
        prepared,
        prepared.release_request(requested_at),
        fixture.snapshot,
        intake,
        cost_policy,
        split_policy,
    )
    with pytest.raises(ValueError, match="already released"):
        second_service.release_untouched_holdout(
            same_prepared,
            same_prepared.release_request(requested_at),
            fixture.snapshot,
            intake,
            cost_policy,
            split_policy,
        )


def test_holdout_identity_changes_when_exact_holdout_content_changes() -> None:
    fixture, _, cost_policy, split_policy, prepared, _, _ = _prepared()
    first_holdout_date = fixture.sessions[55].session_date
    holdout_bar = next(
        bar
        for bar in fixture.snapshot.bars
        if bar.session_date == first_holdout_date
        and bar.instrument.instrument_id == InstrumentId("aaa")
    )
    changed_bar = replace(holdout_bar, close=holdout_bar.close + Decimal("0.01"))
    changed_bars = tuple(
        changed_bar if bar is holdout_bar else bar for bar in fixture.snapshot.bars
    )
    changed_snapshot = replace(fixture.snapshot, bars=changed_bars)
    changed_fixture = replace(fixture, snapshot=changed_snapshot)
    changed_prepared = ResearchValidationService(_ReleaseLedger()).prepare_research_validation(
        changed_snapshot,
        _intake(changed_fixture),
        cost_policy,
        split_policy,
    )

    assert changed_prepared.holdout_seal.holdout_identity != prepared.holdout_seal.holdout_identity


def test_unresolved_critical_requested_instrument_fails_closed() -> None:
    fixture = build_synthetic_fixture_set()
    intake = _intake(fixture, instrument_ids=(InstrumentId("bbb"),))

    with pytest.raises(ValueError, match="unresolved critical data conflict"):
        ResearchValidationService(_ReleaseLedger()).prepare_research_validation(
            fixture.snapshot, intake, _cost_policy(), _split_policy()
        )


def test_projection_selects_terminal_bar_revision_and_retains_actions() -> None:
    fixture = build_synthetic_fixture_set()
    original = next(
        bar
        for bar in fixture.bars
        if bar.instrument.instrument_id == InstrumentId("aaa")
        and bar.session_date == fixture.sessions[10].session_date
    )
    correction = replace(
        original,
        close=original.close + Decimal("0.01"),
        revision=RevisionMetadata(
            RevisionKind.CORRECTION,
            VersionRef("aaa-session-10-correction"),
            original.revision.version_id,
            original.revision.revision_available_at,
        ),
    )
    snapshot = replace(
        fixture.snapshot,
        manifest=replace(fixture.manifest, bar_count=fixture.manifest.bar_count + 1),
        bars=(*fixture.bars, correction),
    )
    changed_fixture = replace(fixture, snapshot=snapshot)

    prepared = ResearchValidationService(_ReleaseLedger()).prepare_research_validation(
        snapshot, _intake(changed_fixture), _cost_policy(), _split_policy()
    )
    retained_history = [
        bar
        for bar in prepared.pre_holdout_snapshot.bars
        if bar.instrument.instrument_id == InstrumentId("aaa")
        and bar.session_date == original.session_date
    ]

    assert {bar.revision.version_id: bar for bar in retained_history} == {
        original.revision.version_id: original,
        correction.revision.version_id: correction,
    }
    selected = select_daily_bars_at(
        prepared.pre_holdout_snapshot.bars,
        PointInTimeQuery(fixture.query, fixture.sessions[54].closes_at),
    )
    assert [
        bar
        for bar in selected.bars
        if bar.instrument.instrument_id == InstrumentId("aaa")
        and bar.session_date == original.session_date
    ] == [correction]
    assert {action.action_id for action in prepared.pre_holdout_snapshot.actions} == {
        "synthetic-split-aaa"
    }


def test_cutoff_invisible_requested_action_fails_closed() -> None:
    fixture = build_synthetic_fixture_set()
    split = next(
        action
        for action in fixture.actions
        if action.instrument.instrument_id == InstrumentId("aaa")
    )
    late_at = UtcTimestamp(fixture.query.recording_cutoff.value + timedelta(seconds=1))
    late_action = replace(
        split,
        knowledge=KnowledgeTimeline(
            Availability(late_at, TimestampQuality.KNOWN, late_at), late_at, late_at
        ),
        revision=replace(split.revision, revision_available_at=late_at),
    )
    snapshot = replace(
        fixture.snapshot,
        actions=tuple(
            late_action if action.action_id == split.action_id else action
            for action in fixture.actions
        ),
    )
    changed_fixture = replace(fixture, snapshot=snapshot)

    with pytest.raises(ValueError, match="cutoff-visible version"):
        ResearchValidationService(_ReleaseLedger()).prepare_research_validation(
            snapshot,
            _intake(changed_fixture),
            _cost_policy(),
            _split_policy(),
        )
