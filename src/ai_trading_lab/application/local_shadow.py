"""Compose existing recommendation, ranking, and journal modules for local synthetic shadow.

This application service is a Milestone 8 precursor. It replays only the locked Milestone 5
synthetic earnings fixtures, keeps ``trading_enabled=False``, and performs no provider, alert,
broker, or execution work. Score values are the same synthetic constants used by Milestone 5
replay tests; this module does not introduce a new scorer or actionability policy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from ai_trading_lab.application.candidate_ranking import RankResearchCandidates
from ai_trading_lab.application.earnings_analysis import EarningsRecommendationService
from ai_trading_lab.application.ports.journals import JournalStore
from ai_trading_lab.application.ports.recommendations import RecommendationStore
from ai_trading_lab.domain.data import (
    Availability,
    ContentIdentity,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    QualityAssessment,
    QualityStatus,
    RawArtifact,
    RevisionKind,
    RevisionMetadata,
    SourceReference,
)
from ai_trading_lab.domain.earnings import (
    ActionabilityInputs,
    ActionabilityPolicy,
    EarningsReactionState,
    ReactionAssessment,
    ReactionSignal,
    ReactionTransition,
    assess_actionability,
    evidence_reference_for_span,
)
from ai_trading_lab.domain.experiments import DataSnapshotRef
from ai_trading_lab.domain.identifiers import (
    DataSnapshotId,
    EvidenceId,
    InstrumentId,
    JournalEntryId,
    ProvenanceId,
    PublicDocumentId,
    RankingPolicyId,
    RawArtifactId,
    RecommendationId,
    ResearchCandidateId,
    StrategyId,
    VersionRef,
)
from ai_trading_lab.domain.instruments import AssetClass, InstrumentRef
from ai_trading_lab.domain.journals import JournalEntry, JournalEventKind
from ai_trading_lab.domain.public_signals import (
    AcquisitionMetadata,
    PublicDocumentEnvelope,
    PublicSourcePolicy,
    public_source_policy_definition,
)
from ai_trading_lab.domain.ranking import (
    CandidateRankingPolicy,
    DimensionOrder,
    RankedCandidate,
    RankedCandidateSet,
    RankingDimensionRule,
    ResearchCandidate,
)
from ai_trading_lab.domain.recommendations import Recommendation, RecommendationAction
from ai_trading_lab.domain.scoring import DimensionScore, Scorecard, ScoreDimension, ScoreScale
from ai_trading_lab.domain.strategies import StrategyRef, TradingHorizon
from ai_trading_lab.domain.temporal import TimestampQuality, UtcTimestamp
from ai_trading_lab.domain.timing import (
    DecisionHorizon,
    EvidenceSpan,
    EvidenceTiming,
    RecommendationEvidenceContext,
    ValidityWindow,
)

_SYMBOL_PATTERN = re.compile(rb'symbol="([^"]+)"')
_REQUIRED_FIXTURE_NAMES = (
    "mixed-earnings.xml",
    "negative-earnings.xml",
    "positive-earnings.xml",
)
_SYNTHETIC_SCORE = Decimal("0.20")
_SYNTHETIC_ATTAINABLE_ENTRY = Decimal("10.25")
_SYNTHETIC_LIQUIDITY = Decimal("2000000")
_SYNTHETIC_SPREAD = Decimal("0.01")
_SYNTHETIC_SLIPPAGE = Decimal("0.02")
_SYNTHETIC_CONSUMED_MOVE = Decimal("0.05")
_RANKING_POLICY = CandidateRankingPolicy(
    RankingPolicyId("m5-synthetic-shadow-ranking"),
    VersionRef("ranking-v1"),
    (
        RankingDimensionRule(ScoreDimension.DIRECTION, DimensionOrder.HIGHER_FIRST),
        RankingDimensionRule(ScoreDimension.RESEARCH_STRENGTH, DimensionOrder.HIGHER_FIRST),
    ),
)
_ACTIONABILITY_POLICY = ActionabilityPolicy(
    Decimal("1000000"), Decimal("0.03"), Decimal("0.03"), Decimal("0.10")
)
_FIXTURE_REACTION_STATES: dict[str, EarningsReactionState] = {
    "mixed-earnings.xml": EarningsReactionState.CANDIDATE,
    "negative-earnings.xml": EarningsReactionState.INVALIDATED,
    "positive-earnings.xml": EarningsReactionState.CONFIRMED,
}
_FIXTURE_EVIDENCE_TEXT: dict[str, str] = {
    "mixed-earnings.xml": "0.80",
    "negative-earnings.xml": "-0.45",
    "positive-earnings.xml": "1.40",
}


@dataclass(frozen=True, slots=True)
class LocalShadowRunRequest:
    """Inputs for one trading-disabled local synthetic shadow run."""

    fixture_directory: Path
    recommendations_path: Path
    journals_path: Path
    trading_enabled: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.fixture_directory, Path):
            raise TypeError("fixture_directory must be a pathlib.Path")
        if not isinstance(self.recommendations_path, Path):
            raise TypeError("recommendations_path must be a pathlib.Path")
        if not isinstance(self.journals_path, Path):
            raise TypeError("journals_path must be a pathlib.Path")
        if not isinstance(self.trading_enabled, bool):
            raise TypeError("trading_enabled must be a bool")
        if self.trading_enabled is not False:
            raise ValueError("local shadow requires trading_enabled=False")


@dataclass(frozen=True, slots=True)
class ShadowCandidateReport:
    """Explainable ranked or excluded shadow candidate derived from one M5 fixture."""

    fixture_name: str
    symbol: str
    candidate_id: str
    recommendation_id: str
    instrument_id: str
    action: str
    reaction_state: str
    abstention_reason: str | None
    included: bool
    rank: int | None
    exclusion_reason: str | None
    quality_warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LocalShadowReport:
    """Canonical research-only report for one local synthetic shadow run."""

    requirement_id: str
    trading_enabled: bool
    surface: str
    fixture_directory: str
    recommendations_path: str
    journals_path: str
    as_of: UtcTimestamp
    ranking_policy_id: str
    ranking_policy_version: str
    candidates: tuple[ShadowCandidateReport, ...]
    recommendation_count: int
    journal_entry_count: int

    def __post_init__(self) -> None:
        if self.requirement_id != "REQ-SHADOW-001":
            raise ValueError("local shadow report must bind REQ-SHADOW-001")
        if self.trading_enabled is not False:
            raise ValueError("local shadow report requires trading_enabled=False")
        if self.surface != "local-controlled-data-shadow":
            raise ValueError("local shadow report surface is local-controlled-data-shadow")


def run_local_shadow(
    request: LocalShadowRunRequest,
    recommendation_store: RecommendationStore,
    journal_store: JournalStore,
) -> LocalShadowReport:
    """Evaluate M5 synthetic fixtures, persist JSONL records, and return a research report."""
    if not isinstance(request, LocalShadowRunRequest):
        raise TypeError("request must be a LocalShadowRunRequest")
    _require_store(recommendation_store, "save", "get")
    _require_store(journal_store, "append", "list_entries")
    as_of = _decision_time()
    ranked = _evaluate_fixtures(request.fixture_directory, as_of)
    persisted_recommendations = 0
    persisted_journals = 0
    reports: list[ShadowCandidateReport] = []
    for ranked_candidate in (*ranked.included, *ranked.excluded):
        recommendation = ranked_candidate.candidate.recommendation
        recommendation_store.save(recommendation)
        persisted_recommendations += 1
        journal_store.append(_journal_entry(recommendation, as_of))
        persisted_journals += 1
        reports.append(_candidate_report(ranked_candidate))
    reports_by_fixture = tuple(sorted(reports, key=lambda item: item.fixture_name))
    return LocalShadowReport(
        requirement_id="REQ-SHADOW-001",
        trading_enabled=False,
        surface="local-controlled-data-shadow",
        fixture_directory=str(request.fixture_directory.resolve(strict=False)),
        recommendations_path=str(request.recommendations_path.resolve(strict=False)),
        journals_path=str(request.journals_path.resolve(strict=False)),
        as_of=as_of,
        ranking_policy_id=_RANKING_POLICY.policy_id.value,
        ranking_policy_version=_RANKING_POLICY.version.value,
        candidates=reports_by_fixture,
        recommendation_count=persisted_recommendations,
        journal_entry_count=persisted_journals,
    )


def _evaluate_fixtures(fixture_directory: Path, as_of: UtcTimestamp) -> RankedCandidateSet:
    fixtures = _load_required_fixtures(fixture_directory)
    service = EarningsRecommendationService(_ACTIONABILITY_POLICY)
    ranker = RankResearchCandidates(_RANKING_POLICY)
    candidates: list[ResearchCandidate] = []
    for filename, document in fixtures:
        candidate = _candidate_from_fixture(filename, document, as_of)
        evaluated = service.evaluate(
            candidate.recommendation,
            candidate.actionability.inputs,
            as_of,
        )
        candidates.append(
            ResearchCandidate(
                candidate.candidate_id,
                evaluated,
                candidate.reaction,
                candidate.actionability,
            )
        )
    return ranker.execute(tuple(candidates), as_of)


def _load_required_fixtures(directory: Path) -> tuple[tuple[str, PublicDocumentEnvelope], ...]:
    if not directory.exists() or not directory.is_dir():
        raise ValueError("fixture_directory must be an existing directory")
    xml_names = tuple(sorted(path.name for path in directory.glob("*.xml")))
    if xml_names != _REQUIRED_FIXTURE_NAMES:
        raise ValueError(
            "local shadow accepts only the Milestone 5 synthetic earnings XML fixtures"
        )
    loaded: list[tuple[str, PublicDocumentEnvelope]] = []
    for filename in xml_names:
        loaded.append((filename, _document(directory / filename)))
    return tuple(loaded)


def _candidate_from_fixture(
    filename: str, document: PublicDocumentEnvelope, as_of: UtcTimestamp
) -> ResearchCandidate:
    stem = filename.removesuffix(".xml")
    span = _evidence_span(document, _FIXTURE_EVIDENCE_TEXT[filename], stem)
    context = _evidence_context(span, as_of)
    reaction = _reaction_assessment(span, _FIXTURE_REACTION_STATES[filename])
    actionability = assess_actionability(
        ActionabilityInputs(
            RecommendationAction.LONG,
            reaction,
            _SYNTHETIC_ATTAINABLE_ENTRY,
            _SYNTHETIC_LIQUIDITY,
            _SYNTHETIC_SPREAD,
            None,
            _SYNTHETIC_SLIPPAGE,
            _SYNTHETIC_CONSUMED_MOVE,
            QualityAssessment(QualityStatus.ACCEPTED),
            (span,),
            context,
        ),
        _ACTIONABILITY_POLICY,
    )
    recommendation = _seed_recommendation(stem, document, span, context, as_of)
    return ResearchCandidate(
        ResearchCandidateId(stem),
        recommendation,
        reaction,
        actionability,
    )


def _seed_recommendation(
    stem: str,
    document: PublicDocumentEnvelope,
    span: EvidenceSpan,
    context: RecommendationEvidenceContext,
    as_of: UtcTimestamp,
) -> Recommendation:
    instrument = InstrumentRef(InstrumentId(f"instrument-{stem}"), AssetClass.EQUITY)
    scale = ScoreScale(name="raw", minimum=Decimal("-1"), maximum=Decimal("1"))
    scores = tuple(
        DimensionScore(
            dimension=dimension,
            value=_SYNTHETIC_SCORE,
            scale=scale,
            methodology_version=VersionRef("score-v1"),
            evidence_spans=(span,),
        )
        for dimension in (
            ScoreDimension.DIRECTION,
            ScoreDimension.TRADEABILITY,
            ScoreDimension.LIQUIDITY,
            ScoreDimension.EVENT_RISK,
            ScoreDimension.CORPORATE_INSIDER,
            ScoreDimension.CONGRESSIONAL,
            ScoreDimension.DATA_QUALITY,
            ScoreDimension.RESEARCH_STRENGTH,
        )
    )
    return Recommendation(
        id=RecommendationId(f"shadow-{stem}"),
        instrument=instrument,
        action=RecommendationAction.LONG,
        horizon=TradingHorizon.SWING,
        decision_horizon=DecisionHorizon.MULTI_SESSION_SWING,
        strategy=StrategyRef(StrategyId("earnings-strategy"), VersionRef("strategy-v1")),
        decision_at=as_of,
        evidence_context=context,
        validity=ValidityWindow(as_of, _time(12)),
        data_snapshot=DataSnapshotRef(
            DataSnapshotId("m5-synthetic-shadow-snapshot"),
            VersionRef("data-v1"),
            _time(4),
        ),
        scorecard=Scorecard(
            instrument=instrument,
            horizon=TradingHorizon.SWING,
            evaluated_at=as_of,
            feature_version=VersionRef("features-v1"),
            scores=scores,
        ),
        cost_assumption_version=VersionRef("cost-v1"),
        rationale=(
            f"Local synthetic Milestone 5 fixture {document.document_id.value} replay; "
            "research-only shadow recommendation."
        ),
        supporting_evidence=(span,),
    )


def _document(path: Path) -> PublicDocumentEnvelope:
    content = path.read_bytes()
    name = path.stem
    policy = PublicSourcePolicy.SYNTHETIC_RETAIN_EXACT_BYTES
    definition = public_source_policy_definition(policy)
    source = SourceReference(definition.source_id, f"https://{definition.allowed_hosts[0]}/{name}")
    artifact = RawArtifact(
        RawArtifactId(f"raw-{name}"),
        ProvenanceId(f"provenance-{name}"),
        source,
        ContentIdentity.from_bytes(content),
        Availability(_time(1), TimestampQuality.KNOWN, _time(2)),
        _time(4),
        QualityAssessment(QualityStatus.ACCEPTED),
        content_type="application/xml",
    )
    return PublicDocumentEnvelope(
        PublicDocumentId(f"document-{name}"),
        definition.source_kind,
        artifact,
        definition.retention,
        definition.retention_terms_version,
        AcquisitionMetadata(
            _time(0),
            source,
            source,
            200,
            "application/xml",
            ContentIdentity.from_bytes(content),
            len(content),
        ),
        policy,
        content,
    )


def _evidence_span(document: PublicDocumentEnvelope, text: str, identifier: str) -> EvidenceSpan:
    if document.raw_bytes is None:
        raise ValueError("synthetic fixture documents must retain exact bytes")
    encoded = text.encode("utf-8")
    if document.raw_bytes.count(encoded) != 1:
        raise ValueError(f"fixture evidence text must occur exactly once: {text}")
    start = document.raw_bytes.index(encoded)
    return EvidenceSpan(
        evidence_reference_for_span(EvidenceId(f"evidence-{identifier}"), document),
        document,
        start,
        start + len(encoded),
        text,
    )


def _evidence_context(span: EvidenceSpan, as_of: UtcTimestamp) -> RecommendationEvidenceContext:
    timeline = KnowledgeTimeline(
        Availability(_time(1), TimestampQuality.KNOWN, _time(2)), _time(3), _time(4)
    )
    return RecommendationEvidenceContext(
        as_of,
        KnowledgeCutoffs(as_of, as_of, as_of, as_of, as_of),
        (
            EvidenceTiming(
                span,
                timeline,
                RevisionMetadata(
                    RevisionKind.ORIGINAL,
                    VersionRef(f"timing-{span.evidence.evidence_id.value}"),
                    None,
                    _time(1),
                ),
            ),
        ),
    )


def _reaction_assessment(span: EvidenceSpan, state: EarningsReactionState) -> ReactionAssessment:
    candidate = ReactionTransition(
        None,
        ReactionSignal.CANDIDATE_OBSERVED,
        EarningsReactionState.CANDIDATE,
        (span,),
    )
    if state is EarningsReactionState.CANDIDATE:
        return ReactionAssessment(state, (span,), (candidate,))
    if state is EarningsReactionState.CONFIRMED:
        confirmation = ReactionTransition(
            EarningsReactionState.CANDIDATE,
            ReactionSignal.CONFIRMATION_OBSERVED,
            EarningsReactionState.CONFIRMED,
            (span,),
        )
        return ReactionAssessment(state, (span,), (candidate, confirmation))
    contradiction = ReactionTransition(
        EarningsReactionState.CANDIDATE,
        ReactionSignal.CONTRADICTION_OBSERVED,
        EarningsReactionState.INVALIDATED,
        (span,),
    )
    return ReactionAssessment(state, (span,), (candidate, contradiction))


def _journal_entry(recommendation: Recommendation, as_of: UtcTimestamp) -> JournalEntry:
    event_kind = (
        JournalEventKind.ABSTENTION
        if recommendation.action in {RecommendationAction.WAIT, RecommendationAction.NO_TRADE}
        else JournalEventKind.RECOMMENDATION
    )
    return JournalEntry(
        id=JournalEntryId(f"journal-{recommendation.id.value}"),
        event_kind=event_kind,
        subject_id=recommendation.id,
        occurred_at=recommendation.decision_at,
        recorded_at=as_of,
    )


def _candidate_report(ranked_candidate: RankedCandidate) -> ShadowCandidateReport:
    candidate = ranked_candidate.candidate
    recommendation = candidate.recommendation
    fixture_name = f"{candidate.candidate_id.value}.xml"
    return ShadowCandidateReport(
        fixture_name=fixture_name,
        symbol=_symbol_from_document(recommendation.supporting_evidence[0].document),
        candidate_id=candidate.candidate_id.value,
        recommendation_id=recommendation.id.value,
        instrument_id=recommendation.instrument.instrument_id.value,
        action=recommendation.action.value,
        reaction_state=candidate.reaction.state.value,
        abstention_reason=(
            None
            if recommendation.abstention_reason is None
            else recommendation.abstention_reason.value
        ),
        included=ranked_candidate.included,
        rank=ranked_candidate.rank,
        exclusion_reason=ranked_candidate.exclusion_reason,
        quality_warnings=recommendation.quality_warnings,
    )


def _symbol_from_document(document: PublicDocumentEnvelope) -> str:
    if document.raw_bytes is None:
        raise ValueError("synthetic fixture documents must retain exact bytes")
    match = _SYMBOL_PATTERN.search(document.raw_bytes)
    if match is None:
        raise ValueError("synthetic fixture must retain an exact symbol attribute")
    return match.group(1).decode("utf-8")


def _decision_time() -> UtcTimestamp:
    return _time(8)


def _time(hour: int) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 8, 8, hour, tzinfo=UTC))


def _require_store(store: object, *operations: str) -> None:
    for operation in operations:
        if not callable(getattr(store, operation, None)):
            raise TypeError(f"store must implement {operation}")
