"""Synthetic-only Milestone 5 tests for attributable earnings facts and deterministic gates."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import ROUND_UP, Decimal, localcontext
from pathlib import Path

import pytest

from ai_trading_lab.application.earnings_analysis import (
    DeterministicEarningsNormalizer,
    EarningsRecommendationService,
    NormalizationStatus,
)
from ai_trading_lab.domain.data import (
    Availability,
    ContentIdentity,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    NormalizedProvenance,
    QualityAssessment,
    QualityFinding,
    QualitySeverity,
    QualityStatus,
    RawArtifact,
    RawArtifactReference,
    RevisionKind,
    RevisionMetadata,
    SourceReference,
)
from ai_trading_lab.domain.earnings import (
    ActionabilityInputs,
    ActionabilityPolicy,
    EarningsFactKind,
    EarningsFactSelection,
    EarningsMapping,
    EarningsReactionState,
    EstimateSurprise,
    MappingStatus,
    NormalizedEarningsFact,
    ReactionAssessment,
    ReactionSignal,
    ReactionTransition,
    SurpriseStatus,
    TickerSymbol,
    assess_actionability,
    calculate_estimate_surprise,
    evidence_reference_for_span,
    resolve_earnings_mapping,
    select_earnings_fact_at,
    transition_reaction,
)
from ai_trading_lab.domain.experiments import DataSnapshotRef
from ai_trading_lab.domain.identifiers import (
    DataSnapshotId,
    EarningsFactId,
    EarningsFactLineageId,
    EvidenceId,
    IdentityAssignmentId,
    InstrumentId,
    IssuerId,
    ListingId,
    ProvenanceId,
    PublicDocumentId,
    RawArtifactId,
    RecommendationId,
    StrategyId,
    VersionRef,
)
from ai_trading_lab.domain.instruments import (
    AssetClass,
    IdentityAssignmentMetadata,
    IdentityResolution,
    IdentityResolutionStatus,
    InstrumentRef,
    IssuerAssignment,
    ListingAssignment,
    SymbolAssignment,
)
from ai_trading_lab.domain.provenance import EvidenceRef, ProvenanceRef
from ai_trading_lab.domain.public_signals import (
    AcquisitionMetadata,
    PublicDocumentEnvelope,
    PublicSourcePolicy,
    public_source_policy_definition,
)
from ai_trading_lab.domain.recommendations import (
    AbstentionReason,
    Recommendation,
    RecommendationAction,
)
from ai_trading_lab.domain.scoring import DimensionScore, Scorecard, ScoreDimension, ScoreScale
from ai_trading_lab.domain.strategies import StrategyRef, TradingHorizon
from ai_trading_lab.domain.temporal import EffectiveTimeRange, TimestampQuality, UtcTimestamp
from ai_trading_lab.domain.timing import (
    DecisionHorizon,
    EvidenceSpan,
    EvidenceTiming,
    RecommendationEvidenceContext,
    ValidityWindow,
)

FIXTURES = Path(__file__).parents[2] / "fixtures" / "milestone5"


def _time(hour: int) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 8, 8, hour, tzinfo=UTC))


def _timeline() -> KnowledgeTimeline:
    return KnowledgeTimeline(
        Availability(_time(1), TimestampQuality.KNOWN, _time(2)), _time(3), _time(4)
    )


def _cutoffs(hour: int = 8) -> KnowledgeCutoffs:
    return KnowledgeCutoffs(_time(hour), _time(hour), _time(hour), _time(hour), _time(hour))


def _document(fixture: str) -> PublicDocumentEnvelope:
    content = (FIXTURES / fixture).read_bytes()
    name = fixture.removesuffix(".xml")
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


def _span(document: PublicDocumentEnvelope, text: str, identifier: str) -> EvidenceSpan:
    assert document.raw_bytes is not None
    start = document.raw_bytes.index(text.encode("utf-8"))
    return EvidenceSpan(
        evidence_reference_for_span(EvidenceId(identifier), document),
        document,
        start,
        start + len(text.encode("utf-8")),
        text,
    )


def _assertion_document(identifier: str, assertion: str) -> PublicDocumentEnvelope:
    content = assertion.encode("utf-8")
    policy = PublicSourcePolicy.SYNTHETIC_RETAIN_EXACT_BYTES
    definition = public_source_policy_definition(policy)
    source = SourceReference(
        definition.source_id,
        f"https://{definition.allowed_hosts[0]}/assertion-{identifier}",
    )
    artifact = RawArtifact(
        RawArtifactId(f"raw-assertion-{identifier}"),
        ProvenanceId(f"provenance-assertion-{identifier}"),
        source,
        ContentIdentity.from_bytes(content),
        Availability(_time(1), TimestampQuality.KNOWN, _time(2)),
        _time(4),
        QualityAssessment(QualityStatus.ACCEPTED),
        content_type="application/xml",
    )
    return PublicDocumentEnvelope(
        PublicDocumentId(f"document-assertion-{identifier}"),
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


def _provenance(*documents: PublicDocumentEnvelope) -> NormalizedProvenance:
    if not documents:
        raise ValueError("provenance requires at least one immutable document")
    return NormalizedProvenance(
        documents[0].artifact.provenance_id,
        (
            *(
                RawArtifactReference(
                    document.artifact.artifact_id,
                    document.artifact.content,
                    document.artifact.availability,
                    document.artifact.recorded_at,
                )
                for document in documents
            ),
        ),
        VersionRef("schema-v1"),
        VersionRef("serialization-v1"),
        VersionRef("normalizer-v1"),
    )


def _mapping(
    document: PublicDocumentEnvelope,
    *,
    exact: bool = True,
    identity_suffix: str = "",
    effective_until: int | None = None,
) -> EarningsMapping:
    issuer_span = _span(document, "EQUITY", f"mapping-issuer-{document.document_id.value}")
    mapping_evidence = (
        issuer_span,
        _span(document, "semiconductors", f"mapping-sector-{document.document_id.value}"),
        _span(document, "none", f"mapping-policy-{document.document_id.value}"),
    )
    if not exact:
        return EarningsMapping(
            MappingStatus.MISSING,
            IdentityResolution(IdentityResolutionStatus.NO_MATCH),
            None,
            None,
            "semiconductors",
            None,
            mapping_evidence,
        )
    provenance = _provenance(document)
    effective_time = EffectiveTimeRange(
        _time(0), _time(effective_until) if effective_until is not None else None
    )

    def metadata(family: str) -> IdentityAssignmentMetadata:
        return IdentityAssignmentMetadata(
            IdentityAssignmentId(f"assignment-{family}-{document.document_id.value}"),
            provenance,
            _timeline(),
            RevisionMetadata(
                RevisionKind.ORIGINAL, VersionRef(f"identity-{family}-v1"), None, _time(1)
            ),
        )

    assignment = IssuerAssignment(
        InstrumentId(f"instrument-{document.document_id.value}{identity_suffix}"),
        IssuerId(f"issuer-{document.document_id.value}{identity_suffix}"),
        effective_time,
        metadata("issuer"),
    )
    listing = ListingAssignment(
        assignment.instrument_id,
        ListingId(f"listing-{document.document_id.value}{identity_suffix}"),
        effective_time,
        metadata("listing"),
    )
    assert document.raw_bytes is not None
    marker = b'symbol="'
    symbol_start = document.raw_bytes.index(marker) + len(marker)
    symbol_end = document.raw_bytes.index(b'"', symbol_start)
    symbol_value = document.raw_bytes[symbol_start:symbol_end].decode("utf-8")
    symbol = SymbolAssignment(
        listing.listing_id,
        symbol_value,
        effective_time,
        metadata("symbol"),
    )
    return EarningsMapping(
        MappingStatus.EXACT,
        IdentityResolution(IdentityResolutionStatus.EXACT_MATCH, assignment),
        InstrumentRef(assignment.instrument_id, AssetClass.EQUITY),
        assignment.issuer_id,
        "semiconductors",
        "none",
        (
            *mapping_evidence,
            _span(document, symbol_value, f"mapping-symbol-{document.document_id.value}"),
        ),
        IdentityResolution(IdentityResolutionStatus.EXACT_MATCH, listing),
        IdentityResolution(IdentityResolutionStatus.EXACT_MATCH, symbol),
        listing.listing_id,
        TickerSymbol(symbol_value),
    )


def _fact(
    *,
    document: PublicDocumentEnvelope,
    text: str,
    value: Decimal | str | None,
    kind: EarningsFactKind,
    lineage: str,
    identifier: str,
    exact_mapping: bool = True,
    revision: RevisionMetadata | None = None,
    metric: str | None = None,
    fiscal_period: str = "Q2",
    unit: str | None = "USD",
    effective_at: UtcTimestamp | None = None,
    mapping: EarningsMapping | None = None,
) -> NormalizedEarningsFact:
    fact_metric = metric or "eps"
    fact_unit = unit if isinstance(value, Decimal) else None
    fact_missing_reason = "withheld" if value is None else None
    fact_uncertainty = ("uncertain",)
    assertion_text = "|".join(
        (
            f"kind={kind.value}",
            f"metric={fact_metric}",
            f"fiscal_period={fiscal_period}",
            f"value={'' if value is None else text}",
            f"unit={'' if fact_unit is None else fact_unit}",
            f"missing_reason={'' if fact_missing_reason is None else fact_missing_reason}",
            f"uncertainty={','.join(fact_uncertainty)}",
        )
    )
    assertion_document = _assertion_document(identifier, assertion_text)
    assertion_span = _span(assertion_document, assertion_text, f"assertion-{identifier}")
    return NormalizedEarningsFact(
        EarningsFactId(identifier),
        EarningsFactLineageId(lineage),
        kind,
        fact_metric,
        fiscal_period,
        effective_at or _time(1),
        value,
        fact_unit,
        fact_missing_reason,
        (_span(document, text, f"evidence-{identifier}"), assertion_span),
        assertion_span,
        mapping or _mapping(document, exact=exact_mapping),
        _provenance(document, assertion_document),
        _timeline(),
        revision
        or RevisionMetadata(
            RevisionKind.ORIGINAL, VersionRef(f"version-{identifier}"), None, _time(1)
        ),
        QualityAssessment(QualityStatus.ACCEPTED),
        fact_uncertainty,
    )


def _actionability_inputs(
    *,
    reaction: EarningsReactionState | ReactionAssessment = EarningsReactionState.CONFIRMED,
    action: RecommendationAction = RecommendationAction.LONG,
    borrow_available: bool | None = None,
    attainable_entry: Decimal | None = Decimal("10.25"),
    liquidity: Decimal | None = Decimal("2000000"),
    spread: Decimal | None = Decimal("0.01"),
    expected_slippage: Decimal | None = Decimal("0.02"),
    consumed_move: Decimal | None = Decimal("0.05"),
    quality: QualityAssessment | None = None,
    evidence_context: RecommendationEvidenceContext | None = None,
    critical_evidence_missing: bool = False,
    stale_evidence: bool = False,
    conflicting_evidence: bool = False,
) -> ActionabilityInputs:
    document = _document("positive-earnings.xml")
    span = _span(document, "1.40", "actionability-evidence")
    context = evidence_context or _context_for_spans(span)
    reaction_assessment = (
        reaction
        if isinstance(reaction, ReactionAssessment)
        else _reaction_assessment(span, reaction)
    )
    return ActionabilityInputs(
        action,
        reaction_assessment,
        attainable_entry,
        liquidity,
        spread,
        borrow_available,
        expected_slippage,
        consumed_move,
        quality or QualityAssessment(QualityStatus.ACCEPTED),
        (span,),
        context,
        critical_evidence_missing,
        stale_evidence,
        conflicting_evidence,
    )


def _reaction_assessment(span: EvidenceSpan, state: EarningsReactionState) -> ReactionAssessment:
    candidate = ReactionTransition(
        None,
        ReactionSignal.CANDIDATE_OBSERVED,
        EarningsReactionState.CANDIDATE,
        (span,),
    )
    if state is EarningsReactionState.CANDIDATE:
        transitions: tuple[ReactionTransition, ...] = (candidate,)
        uncertainty: tuple[str, ...] = ()
    elif state is EarningsReactionState.CONFIRMED:
        transitions = (
            candidate,
            ReactionTransition(
                EarningsReactionState.CANDIDATE,
                ReactionSignal.CONFIRMATION_OBSERVED,
                EarningsReactionState.CONFIRMED,
                (span,),
            ),
        )
        uncertainty = ()
    elif state is EarningsReactionState.INVALIDATED:
        transitions = (
            candidate,
            ReactionTransition(
                EarningsReactionState.CANDIDATE,
                ReactionSignal.CONTRADICTION_OBSERVED,
                EarningsReactionState.INVALIDATED,
                (span,),
            ),
        )
        uncertainty = ()
    else:
        transitions = (
            ReactionTransition(
                None,
                ReactionSignal.CRITICAL_EVIDENCE_MISSING,
                EarningsReactionState.UNRESOLVED,
                (span,),
            ),
        )
        uncertainty = ("critical evidence missing",)
    return ReactionAssessment(state, (span,), transitions, uncertainty)


def _policy() -> ActionabilityPolicy:
    return ActionabilityPolicy(
        Decimal("1000000"), Decimal("0.03"), Decimal("0.03"), Decimal("0.10")
    )


def _context_for_spans(*spans: EvidenceSpan) -> RecommendationEvidenceContext:
    return RecommendationEvidenceContext(
        _time(8),
        _cutoffs(),
        tuple(
            EvidenceTiming(
                span,
                _timeline(),
                RevisionMetadata(
                    RevisionKind.ORIGINAL,
                    VersionRef(f"timing-{span.evidence.evidence_id.value}"),
                    None,
                    _time(1),
                ),
            )
            for span in spans
        ),
    )


def _recommendation(
    fact: NormalizedEarningsFact,
    *,
    evidence_context: RecommendationEvidenceContext | None = None,
    additional_supporting_evidence: tuple[EvidenceSpan, ...] = (),
) -> Recommendation:
    assert fact.mapping.instrument is not None
    evidence = fact.evidence[0]
    context = evidence_context or _context_for_spans(evidence)
    score_scale = ScoreScale(name="raw", minimum=Decimal("-1"), maximum=Decimal("1"))
    scores = tuple(
        DimensionScore(
            dimension=dimension,
            value=Decimal("0.20"),
            scale=score_scale,
            methodology_version=VersionRef("score-v1"),
            evidence_spans=(evidence,),
        )
        for dimension in (
            ScoreDimension.DIRECTION,
            ScoreDimension.TRADEABILITY,
            ScoreDimension.LIQUIDITY,
            ScoreDimension.EVENT_RISK,
            ScoreDimension.CORPORATE_INSIDER,
            ScoreDimension.CONGRESSIONAL,
            ScoreDimension.DATA_QUALITY,
        )
    )
    return Recommendation(
        id=RecommendationId("earnings-recommendation"),
        instrument=fact.mapping.instrument,
        action=RecommendationAction.LONG,
        horizon=TradingHorizon.SWING,
        decision_horizon=DecisionHorizon.MULTI_SESSION_SWING,
        strategy=StrategyRef(StrategyId("earnings-strategy"), VersionRef("strategy-v1")),
        decision_at=_time(8),
        evidence_context=context,
        validity=ValidityWindow(_time(8), _time(12)),
        data_snapshot=DataSnapshotRef(
            DataSnapshotId("snapshot-v1"), VersionRef("data-v1"), _time(8)
        ),
        scorecard=Scorecard(
            instrument=fact.mapping.instrument,
            horizon=TradingHorizon.SWING,
            evaluated_at=_time(8),
            feature_version=VersionRef("features-v1"),
            scores=scores,
        ),
        cost_assumption_version=VersionRef("cost-v1"),
        rationale="Synthetic test recommendation.",
        supporting_evidence=(
            evidence,
            *additional_supporting_evidence,
        ),
    )


def test_synthetic_replay_fixtures_are_fictitious_equities_and_facts_keep_exact_spans() -> None:
    assert all("AAOI" not in path.read_text() for path in FIXTURES.glob("*.xml"))
    document = _document("positive-earnings.xml")
    fact = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="actual-eps",
        identifier="actual-eps-v1",
    )

    assert fact.evidence[0].exact_text == "1.40"
    assert fact.evidence[0].document.raw_bytes is not None
    assert fact.mapping.status is MappingStatus.EXACT
    assert fact.mapping.instrument is not None
    assert fact.is_knowledge_eligible(_cutoffs())


def test_fact_constructor_and_normalizer_reject_quarantined_artifact_evidence() -> None:
    document = _document("positive-earnings.xml")
    fact = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="quarantined-artifact",
        identifier="quarantined-artifact-v1",
    )
    quarantined_document = replace(
        document,
        artifact=replace(
            document.artifact,
            quality=QualityAssessment(
                QualityStatus.QUARANTINED,
                (QualityFinding("synthetic-quarantine", QualitySeverity.ERROR, "Synthetic."),),
            ),
        ),
    )
    quarantined_span = replace(fact.evidence[0], document=quarantined_document)

    with pytest.raises(ValueError, match="fact evidence artifacts must all have accepted quality"):
        replace(fact, evidence=(quarantined_span, fact.assertion_span))

    object.__setattr__(fact, "evidence", (quarantined_span, fact.assertion_span))
    result = DeterministicEarningsNormalizer().normalize((fact,), _cutoffs())

    assert result.status is NormalizationStatus.REJECTED
    assert result.reason_codes == (
        "quarantined-artifact-v1:evidence_artifact_quality_not_accepted",
    )


def test_evidence_and_numeric_values_are_bound_exactly_to_the_immutable_document() -> None:
    document = _document("positive-earnings.xml")
    span = _span(document, "1.40", "bound-evidence")
    forged_reference = EvidenceRef(
        EvidenceId("forged-evidence"),
        ProvenanceRef(
            ProvenanceId("forged-provenance"),
            "synthetic-exact-bytes",
            "https://exact-bytes.synthetic.test/forged",
        ),
    )

    with pytest.raises(ValueError, match="provenance, source, and reference"):
        EvidenceSpan(
            forged_reference,
            document,
            span.start_offset,
            span.end_offset,
            span.exact_text,
        )
    with pytest.raises(ValueError, match="Decimal precision"):
        _fact(
            document=document,
            text="1.40",
            value=Decimal("1.4"),
            kind=EarningsFactKind.ACTUAL_EPS,
            lineage="forged-precision",
            identifier="forged-precision-v1",
        )
    with pytest.raises(ValueError, match="Decimal precision"):
        _fact(
            document=document,
            text="1.40",
            value=Decimal("1.50"),
            kind=EarningsFactKind.ACTUAL_EPS,
            lineage="forged-value",
            identifier="forged-value-v1",
        )


def test_fact_semantics_require_one_exact_structured_source_assertion() -> None:
    document = _document("positive-earnings.xml")
    fact = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="textual-binding",
        identifier="textual-binding-v1",
    )

    for changes in (
        {"value": "invented guidance", "unit": None},
        {"metric": "invented_metric"},
        {"fiscal_period": "FY2099Q1"},
        {"unit": "EUR"},
        {"uncertainty": ("invented uncertainty",)},
    ):
        with pytest.raises(ValueError, match="normalized fact semantic"):
            replace(fact, **changes)

    with pytest.raises(ValueError, match="normalized fact semantic"):
        replace(fact, kind=EarningsFactKind.GUIDANCE)
    with pytest.raises(ValueError, match="mapping sector"):
        replace(fact.mapping, sector="invented-sector")
    with pytest.raises(ValueError, match="mapping policy_context"):
        replace(fact.mapping, policy_context="invented-policy")


@pytest.mark.parametrize("kind", tuple(EarningsFactKind))
def test_every_milestone_five_fact_category_requires_attributable_synthetic_evidence(
    kind: EarningsFactKind,
) -> None:
    document = _document("mixed-earnings.xml")
    value: Decimal | str = (
        Decimal("0.80")
        if kind
        in {
            EarningsFactKind.ACTUAL_EPS,
            EarningsFactKind.CONSENSUS_EPS,
            EarningsFactKind.OPERATING_CASH_FLOW,
            EarningsFactKind.FREE_CASH_FLOW,
            EarningsFactKind.VALUATION,
            EarningsFactKind.POSITIONING,
            EarningsFactKind.CORPORATE_INSIDER,
            EarningsFactKind.CONGRESSIONAL,
        }
        else "maintained"
    )
    fact = _fact(
        document=document,
        text="0.80" if isinstance(value, Decimal) else "maintained",
        value=value,
        kind=kind,
        lineage=f"{kind.value}-lineage",
        identifier=f"{kind.value}-v1",
    )
    assert fact.evidence[0].document.artifact.content == document.artifact.content


def test_estimate_surprise_and_conflicted_revision_selection_are_explicit() -> None:
    document = _document("positive-earnings.xml")
    actual = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="actual",
        identifier="actual-v1",
    )
    estimate = _fact(
        document=document,
        text="1.10",
        value=Decimal("1.10"),
        kind=EarningsFactKind.CONSENSUS_EPS,
        lineage="estimate",
        identifier="estimate-v1",
    )
    surprise = calculate_estimate_surprise(
        select_earnings_fact_at((actual,), _cutoffs()),
        select_earnings_fact_at((estimate,), _cutoffs()),
    )

    assert surprise.status is SurpriseStatus.CALCULATED
    assert surprise.absolute == Decimal("0.30")
    assert surprise.relative == Decimal("0.30") / Decimal("1.10")

    correction = replace(
        actual,
        fact_id=EarningsFactId("actual-v2"),
        revision=RevisionMetadata(
            RevisionKind.CORRECTION,
            VersionRef("version-actual-v2"),
            actual.revision.version_id,
            _time(2),
        ),
    )
    with pytest.raises(ValueError, match="canonical terminal result"):
        EarningsFactSelection(actual, _cutoffs(), (actual, correction))
    corrected_selection = select_earnings_fact_at((actual, correction), _cutoffs())
    assert corrected_selection.fact == correction
    direct_corrected = EstimateSurprise(
        SurpriseStatus.CALCULATED,
        corrected_selection,
        select_earnings_fact_at((estimate,), _cutoffs()),
        Decimal("0.30"),
        Decimal("0.30") / Decimal("1.10"),
    )
    assert direct_corrected.actual == correction

    duplicate = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="actual",
        identifier="actual-v2",
        revision=RevisionMetadata(
            RevisionKind.ORIGINAL, VersionRef("version-actual-v1"), None, _time(1)
        ),
    )
    conflict = select_earnings_fact_at((actual, duplicate), _cutoffs())
    assert conflict.fact is None
    assert conflict.unresolved_conflict is not None
    assert (
        calculate_estimate_surprise(
            conflict, select_earnings_fact_at((estimate,), _cutoffs())
        ).status
        is SurpriseStatus.CONFLICT
    )


def test_estimate_surprise_relative_is_independent_of_the_ambient_decimal_context() -> None:
    document = _document("positive-earnings.xml")
    actual = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="ambient-context-actual",
        identifier="ambient-context-actual-v1",
    )
    estimate = _fact(
        document=document,
        text="1.10",
        value=Decimal("1.10"),
        kind=EarningsFactKind.CONSENSUS_EPS,
        lineage="ambient-context-estimate",
        identifier="ambient-context-estimate-v1",
    )
    actual_selection = select_earnings_fact_at((actual,), _cutoffs())
    estimate_selection = select_earnings_fact_at((estimate,), _cutoffs())

    with localcontext() as low_precision:
        low_precision.prec = 4
        low_precision.rounding = ROUND_UP
        low_precision_result = calculate_estimate_surprise(actual_selection, estimate_selection)
    with localcontext() as high_precision:
        high_precision.prec = 50
        high_precision_result = calculate_estimate_surprise(actual_selection, estimate_selection)

    assert low_precision_result.relative == high_precision_result.relative
    assert low_precision_result.relative == Decimal("0.2727272727272727272727272727")


def test_estimate_surprise_absolute_and_validation_ignore_low_ambient_precision() -> None:
    actual_value = Decimal("12345678901234567890123456")
    estimate_value = Decimal("10000000000000000000000000")
    expected_absolute = Decimal("2345678901234567890123456")
    expected_relative = Decimal("0.2345678901234567890123456")
    document = _document("positive-earnings.xml")
    assert document.raw_bytes is not None
    content = (
        f'<r issuer="EQUITY" symbol="EQA"> semiconductors none {actual_value} {estimate_value}</r>'
    ).encode()
    content_identity = ContentIdentity.from_bytes(content)
    document = replace(
        document,
        artifact=replace(document.artifact, content=content_identity),
        acquisition=replace(
            document.acquisition,
            content=content_identity,
            byte_length=len(content),
        ),
        raw_bytes=content,
    )
    actual_selection = select_earnings_fact_at(
        (
            _fact(
                document=document,
                text=str(actual_value),
                value=actual_value,
                kind=EarningsFactKind.ACTUAL_EPS,
                lineage="large-actual",
                identifier="large-actual-v1",
            ),
        ),
        _cutoffs(),
    )
    estimate_selection = select_earnings_fact_at(
        (
            _fact(
                document=document,
                text=str(estimate_value),
                value=estimate_value,
                kind=EarningsFactKind.CONSENSUS_EPS,
                lineage="large-estimate",
                identifier="large-estimate-v1",
            ),
        ),
        _cutoffs(),
    )

    with localcontext() as low_precision:
        low_precision.prec = 4
        low_precision.rounding = ROUND_UP
        low_precision_result = calculate_estimate_surprise(actual_selection, estimate_selection)
        direct_validation = EstimateSurprise(
            SurpriseStatus.CALCULATED,
            actual_selection,
            estimate_selection,
            expected_absolute,
            expected_relative,
        )

    assert low_precision_result.absolute == expected_absolute
    assert low_precision_result.relative == expected_relative
    assert direct_validation.absolute == expected_absolute
    assert direct_validation.relative == expected_relative


def test_estimate_surprise_abstains_when_eps_facts_are_not_exactly_comparable() -> None:
    document = _document("positive-earnings.xml")
    actual = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="actual-comparable",
        identifier="actual-comparable-v1",
    )
    estimate = _fact(
        document=document,
        text="1.10",
        value=Decimal("1.10"),
        kind=EarningsFactKind.CONSENSUS_EPS,
        lineage="estimate-comparable",
        identifier="estimate-comparable-v1",
    )
    mismatched_mapping = _fact(
        document=document,
        text="1.10",
        value=Decimal("1.10"),
        kind=EarningsFactKind.CONSENSUS_EPS,
        lineage="estimate-other-mapping",
        identifier="estimate-other-mapping-v1",
        mapping=_mapping(document, identity_suffix="-other"),
    )
    missing_mapping = _fact(
        document=document,
        text="1.10",
        value=Decimal("1.10"),
        kind=EarningsFactKind.CONSENSUS_EPS,
        lineage="estimate-missing-mapping",
        identifier="estimate-missing-mapping-v1",
        exact_mapping=False,
    )
    guidance = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.GUIDANCE,
        lineage="guidance-not-actual-eps",
        identifier="guidance-not-actual-eps-v1",
    )
    incomparable_pairs = (
        (guidance, estimate),
        (
            actual,
            _fact(
                document=document,
                text="1.10",
                value=Decimal("1.10"),
                kind=EarningsFactKind.ACTUAL_EPS,
                lineage="actual-not-consensus-eps",
                identifier="actual-not-consensus-eps-v1",
            ),
        ),
        (
            actual,
            _fact(
                document=document,
                text="1.10",
                value=Decimal("1.10"),
                kind=EarningsFactKind.CONSENSUS_EPS,
                lineage="estimate-basic-eps",
                identifier="estimate-basic-eps-v1",
                metric="basic",
            ),
        ),
        (
            actual,
            _fact(
                document=document,
                text="1.10",
                value=Decimal("1.10"),
                kind=EarningsFactKind.CONSENSUS_EPS,
                lineage="estimate-next-period",
                identifier="estimate-next-period-v1",
                fiscal_period="Q3",
            ),
        ),
        (
            actual,
            _fact(
                document=document,
                text="1.10",
                value=Decimal("1.10"),
                kind=EarningsFactKind.CONSENSUS_EPS,
                lineage="estimate-without-unit",
                identifier="estimate-without-unit-v1",
                unit=None,
            ),
        ),
        (actual, mismatched_mapping),
        (actual, missing_mapping),
    )

    for incomparable_actual, incomparable_estimate in incomparable_pairs:
        surprise = calculate_estimate_surprise(
            select_earnings_fact_at((incomparable_actual,), _cutoffs()),
            select_earnings_fact_at((incomparable_estimate,), _cutoffs()),
        )
        assert surprise.status is SurpriseStatus.MISSING
        assert surprise.absolute is None
        assert surprise.relative is None


@pytest.mark.parametrize("quality_target", ("fact", "evidence_artifact", "mapping_artifact"))
def test_estimate_surprise_abstains_when_quality_bypasses_fact_normalization(
    quality_target: str,
) -> None:
    document = _document("positive-earnings.xml")
    actual = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage=f"quality-bypass-actual-{quality_target}",
        identifier=f"quality-bypass-actual-{quality_target}-v1",
    )
    estimate = _fact(
        document=document,
        text="1.10",
        value=Decimal("1.10"),
        kind=EarningsFactKind.CONSENSUS_EPS,
        lineage=f"quality-bypass-estimate-{quality_target}",
        identifier=f"quality-bypass-estimate-{quality_target}-v1",
    )
    if quality_target == "fact":
        actual = replace(
            actual,
            quality=QualityAssessment(
                QualityStatus.QUARANTINED,
                (QualityFinding("fact-quarantine", QualitySeverity.ERROR, "Synthetic."),),
            ),
        )
    else:
        source_span = (
            actual.evidence[0]
            if quality_target == "evidence_artifact"
            else actual.mapping.evidence[0]
        )
        quarantined_span = replace(
            source_span,
            document=replace(
                source_span.document,
                artifact=replace(
                    source_span.document.artifact,
                    quality=QualityAssessment(
                        QualityStatus.QUARANTINED,
                        (
                            QualityFinding(
                                "evidence-quarantine", QualitySeverity.ERROR, "Synthetic."
                            ),
                        ),
                    ),
                ),
            ),
        )
        if quality_target == "evidence_artifact":
            object.__setattr__(actual, "evidence", (quarantined_span, *actual.evidence[1:]))
        else:
            object.__setattr__(
                actual,
                "mapping",
                replace(
                    actual.mapping,
                    evidence=(quarantined_span, *actual.mapping.evidence[1:]),
                ),
            )

    actual_selection = select_earnings_fact_at((actual,), _cutoffs())
    estimate_selection = select_earnings_fact_at((estimate,), _cutoffs())
    surprise = calculate_estimate_surprise(actual_selection, estimate_selection)

    assert surprise.status is SurpriseStatus.MISSING
    assert surprise.absolute is None
    assert surprise.relative is None
    with pytest.raises(ValueError, match="accepted fact and immutable evidence quality"):
        EstimateSurprise(
            SurpriseStatus.CALCULATED,
            actual_selection,
            estimate_selection,
            Decimal("0.30"),
            Decimal("0.2727272727272727272727272727"),
        )


def test_estimate_surprise_requires_selections_to_derive_mapping_eligibility_from_cutoffs() -> None:
    document = _document("positive-earnings.xml")
    estimate = _fact(
        document=document,
        text="1.10",
        value=Decimal("1.10"),
        kind=EarningsFactKind.CONSENSUS_EPS,
        lineage="estimate-ineligible-mapping",
        identifier="estimate-ineligible-mapping-v1",
    )

    guidance = _fact(
        document=document,
        text="raised",
        value="raised",
        kind=EarningsFactKind.GUIDANCE,
        lineage="direct-guidance",
        identifier="direct-guidance-v1",
    )
    with pytest.raises(ValueError, match="comparable actual and consensus EPS"):
        EstimateSurprise(
            SurpriseStatus.CALCULATED,
            select_earnings_fact_at((guidance,), _cutoffs()),
            select_earnings_fact_at((estimate,), _cutoffs()),
            Decimal("0.30"),
            Decimal("0.30") / Decimal("1.10"),
        )


def test_exact_earnings_mapping_requires_effective_issuer_assignment() -> None:
    document = _document("positive-earnings.xml")
    mapping = _mapping(document)
    assignment = mapping.identity_resolution.assignment
    assert isinstance(assignment, IssuerAssignment)
    listing_assignment = ListingAssignment(
        assignment.instrument_id,
        ListingId("listing-synthetic"),
        assignment.effective_time,
        assignment.metadata,
    )

    with pytest.raises(ValueError, match="issuer assignment"):
        replace(
            mapping,
            identity_resolution=IdentityResolution(
                IdentityResolutionStatus.EXACT_MATCH, listing_assignment
            ),
        )

    with pytest.raises(ValueError, match="effective at the fact timestamp"):
        _fact(
            document=document,
            text="1.40",
            value=Decimal("1.40"),
            kind=EarningsFactKind.ACTUAL_EPS,
            lineage="expired-map",
            identifier="expired-map-v1",
            mapping=_mapping(document, effective_until=1),
            effective_at=_time(1),
        )


def test_mapping_resolution_preserves_a_typed_issuer_listing_symbol_chain_without_guesses() -> None:
    document = _document("positive-earnings.xml")
    mapping = _mapping(document)
    issuer = mapping.identity_resolution.assignment
    assert isinstance(issuer, IssuerAssignment)
    assert mapping.listing_resolution is not None
    assert mapping.symbol_resolution is not None
    listing = mapping.listing_resolution.assignment
    symbol = mapping.symbol_resolution.assignment
    assert isinstance(listing, ListingAssignment)
    assert isinstance(symbol, SymbolAssignment)

    resolved = resolve_earnings_mapping(
        (issuer, listing, symbol),
        issuer.instrument_id,
        _cutoffs(),
        _time(1),
        mapping.evidence,
        "semiconductors",
        "none",
    )

    assert resolved.status is MappingStatus.EXACT
    assert resolved.instrument == InstrumentRef(issuer.instrument_id, AssetClass.EQUITY)
    assert resolved.issuer_id == issuer.issuer_id
    assert resolved.listing_id == listing.listing_id
    assert resolved.symbol == TickerSymbol("EQA")

    missing = resolve_earnings_mapping(
        (issuer, listing, symbol),
        InstrumentId("guessed-instrument"),
        _cutoffs(),
        _time(1),
        mapping.evidence,
    )
    assert missing.status is MappingStatus.MISSING
    assert missing.instrument is None
    assert missing.issuer_id is None
    assert missing.listing_id is None
    assert missing.symbol is None

    with pytest.raises(ValueError, match="typed listing output"):
        replace(mapping, listing_id=ListingId("guessed-listing"))


def test_selection_and_normalization_reject_any_mapping_assignment_after_fact_cutoffs() -> None:
    document = _document("positive-earnings.xml")
    mapping = _mapping(document)
    assert mapping.symbol_resolution is not None
    symbol = mapping.symbol_resolution.assignment
    assert isinstance(symbol, SymbolAssignment)
    late_metadata = replace(
        symbol.metadata,
        knowledge=KnowledgeTimeline(
            Availability(_time(9), TimestampQuality.KNOWN, _time(9)), _time(9), _time(9)
        ),
        revision=RevisionMetadata(
            RevisionKind.ORIGINAL, VersionRef("identity-symbol-late-v1"), None, _time(9)
        ),
    )
    late_symbol = replace(symbol, metadata=late_metadata)
    late_mapping = replace(
        mapping,
        symbol_resolution=IdentityResolution(IdentityResolutionStatus.EXACT_MATCH, late_symbol),
        symbol=TickerSymbol(late_symbol.symbol),
    )
    fact = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="late-symbol",
        identifier="late-symbol-v1",
        mapping=late_mapping,
    )

    selected = select_earnings_fact_at((fact,), _cutoffs())
    assert selected.fact == fact
    assert selected.mapping_is_eligible is False
    estimate = _fact(
        document=document,
        text="1.10",
        value=Decimal("1.10"),
        kind=EarningsFactKind.CONSENSUS_EPS,
        lineage="late-symbol-estimate",
        identifier="late-symbol-estimate-v1",
    )
    direct_selection = EarningsFactSelection(fact, _cutoffs(), (fact,))
    surprise = calculate_estimate_surprise(
        direct_selection, select_earnings_fact_at((estimate,), _cutoffs())
    )
    assert surprise.status is SurpriseStatus.MISSING
    normalized = DeterministicEarningsNormalizer().normalize((fact,), _cutoffs())
    assert normalized.status is NormalizationStatus.REJECTED
    assert "late-symbol:mapping_after_cutoff_or_not_effective" in normalized.reason_codes


def test_reaction_state_transitions_cover_candidate_confirmed_invalidated_and_unresolved() -> None:
    candidate = transition_reaction(None, ReactionSignal.CANDIDATE_OBSERVED)
    assert candidate is EarningsReactionState.CANDIDATE
    assert (
        transition_reaction(candidate, ReactionSignal.CONFIRMATION_OBSERVED)
        is EarningsReactionState.CONFIRMED
    )
    assert (
        transition_reaction(candidate, ReactionSignal.CRITICAL_EVIDENCE_MISSING)
        is EarningsReactionState.UNRESOLVED
    )
    assert (
        transition_reaction(EarningsReactionState.CONFIRMED, ReactionSignal.CONTRADICTION_OBSERVED)
        is EarningsReactionState.INVALIDATED
    )
    with pytest.raises(ValueError, match="cannot be revived"):
        transition_reaction(EarningsReactionState.INVALIDATED, ReactionSignal.CANDIDATE_OBSERVED)

    document = _document("positive-earnings.xml")
    span = _span(document, "1.40", "reaction-proof")
    with pytest.raises(ValueError, match="candidate-to-confirmation"):
        ReactionAssessment(
            EarningsReactionState.CONFIRMED,
            (span,),
            (
                ReactionTransition(
                    None,
                    ReactionSignal.CRITICAL_EVIDENCE_MISSING,
                    EarningsReactionState.UNRESOLVED,
                    (span,),
                ),
                ReactionTransition(
                    EarningsReactionState.UNRESOLVED,
                    ReactionSignal.CONFIRMATION_OBSERVED,
                    EarningsReactionState.CONFIRMED,
                    (span,),
                ),
            ),
        )


@pytest.mark.parametrize(
    ("current", "signal", "expected"),
    (
        (None, ReactionSignal.CANDIDATE_OBSERVED, EarningsReactionState.CANDIDATE),
        (None, ReactionSignal.CRITICAL_EVIDENCE_MISSING, EarningsReactionState.UNRESOLVED),
        (
            EarningsReactionState.CANDIDATE,
            ReactionSignal.CANDIDATE_OBSERVED,
            EarningsReactionState.CANDIDATE,
        ),
        (
            EarningsReactionState.CANDIDATE,
            ReactionSignal.CONFIRMATION_OBSERVED,
            EarningsReactionState.CONFIRMED,
        ),
        (
            EarningsReactionState.CANDIDATE,
            ReactionSignal.CONTRADICTION_OBSERVED,
            EarningsReactionState.INVALIDATED,
        ),
        (
            EarningsReactionState.CANDIDATE,
            ReactionSignal.CRITICAL_EVIDENCE_MISSING,
            EarningsReactionState.UNRESOLVED,
        ),
        (
            EarningsReactionState.CONFIRMED,
            ReactionSignal.CANDIDATE_OBSERVED,
            EarningsReactionState.CANDIDATE,
        ),
        (
            EarningsReactionState.CONFIRMED,
            ReactionSignal.CONFIRMATION_OBSERVED,
            EarningsReactionState.CONFIRMED,
        ),
        (
            EarningsReactionState.CONFIRMED,
            ReactionSignal.CONTRADICTION_OBSERVED,
            EarningsReactionState.INVALIDATED,
        ),
        (
            EarningsReactionState.CONFIRMED,
            ReactionSignal.CRITICAL_EVIDENCE_MISSING,
            EarningsReactionState.UNRESOLVED,
        ),
        (
            EarningsReactionState.UNRESOLVED,
            ReactionSignal.CANDIDATE_OBSERVED,
            EarningsReactionState.CANDIDATE,
        ),
        (
            EarningsReactionState.UNRESOLVED,
            ReactionSignal.CONFIRMATION_OBSERVED,
            EarningsReactionState.CONFIRMED,
        ),
        (
            EarningsReactionState.UNRESOLVED,
            ReactionSignal.CONTRADICTION_OBSERVED,
            EarningsReactionState.INVALIDATED,
        ),
        (
            EarningsReactionState.UNRESOLVED,
            ReactionSignal.CRITICAL_EVIDENCE_MISSING,
            EarningsReactionState.UNRESOLVED,
        ),
        (
            EarningsReactionState.INVALIDATED,
            ReactionSignal.CONTRADICTION_OBSERVED,
            EarningsReactionState.INVALIDATED,
        ),
    ),
)
def test_reaction_transition_table_is_exhaustive_for_permitted_transitions(
    current: EarningsReactionState | None,
    signal: ReactionSignal,
    expected: EarningsReactionState,
) -> None:
    assert transition_reaction(current, signal) is expected


@pytest.mark.parametrize(
    ("current", "signal"),
    (
        (None, ReactionSignal.CONFIRMATION_OBSERVED),
        (None, ReactionSignal.CONTRADICTION_OBSERVED),
        (EarningsReactionState.INVALIDATED, ReactionSignal.CANDIDATE_OBSERVED),
        (EarningsReactionState.INVALIDATED, ReactionSignal.CONFIRMATION_OBSERVED),
        (EarningsReactionState.INVALIDATED, ReactionSignal.CRITICAL_EVIDENCE_MISSING),
    ),
)
def test_reaction_transition_table_rejects_every_disallowed_transition(
    current: EarningsReactionState | None, signal: ReactionSignal
) -> None:
    with pytest.raises(ValueError):
        transition_reaction(current, signal)


def test_actionability_fails_closed_for_unresolved_missing_borrow_and_consumed_move() -> None:
    assert (
        assess_actionability(
            _actionability_inputs(reaction=EarningsReactionState.CANDIDATE), _policy()
        ).action
        is RecommendationAction.WAIT
    )
    assert (
        assess_actionability(_actionability_inputs(liquidity=None), _policy()).abstention_reason
        is AbstentionReason.MISSING_CRITICAL_DATA
    )
    assert (
        assess_actionability(
            _actionability_inputs(
                action=RecommendationAction.SHORT_CANDIDATE, borrow_available=False
            ),
            _policy(),
        ).action
        is RecommendationAction.NO_TRADE
    )
    consumed = assess_actionability(_actionability_inputs(consumed_move=Decimal("0.11")), _policy())
    assert consumed.action is RecommendationAction.NO_TRADE
    assert "move_consumed" in consumed.reason_codes


def test_actionability_rejects_quarantined_immutable_evidence_artifacts() -> None:
    document = _document("positive-earnings.xml")
    span = _span(document, "1.40", "quarantined-actionability-evidence")
    quarantined_document = replace(
        document,
        artifact=replace(
            document.artifact,
            quality=QualityAssessment(
                QualityStatus.QUARANTINED,
                (QualityFinding("synthetic-quarantine", QualitySeverity.ERROR, "Synthetic."),),
            ),
        ),
    )
    quarantined_span = replace(span, document=quarantined_document)
    context = _context_for_spans(quarantined_span)

    with pytest.raises(ValueError, match="artifacts must all have accepted quality"):
        ActionabilityInputs(
            RecommendationAction.LONG,
            _reaction_assessment(quarantined_span, EarningsReactionState.CONFIRMED),
            Decimal("10.25"),
            Decimal("2000000"),
            Decimal("0.01"),
            None,
            Decimal("0.02"),
            Decimal("0.05"),
            QualityAssessment(QualityStatus.ACCEPTED),
            (quarantined_span,),
            context,
        )


def test_actionability_exhaustively_abstains_for_every_reaction_and_feasibility_gate() -> None:
    uncertain_quality = QualityAssessment(
        QualityStatus.UNCERTAIN,
        (QualityFinding("synthetic-uncertain", QualitySeverity.WARNING, "Synthetic uncertainty."),),
    )
    cases = (
        (
            {"reaction": EarningsReactionState.CANDIDATE},
            RecommendationAction.WAIT,
            "reaction_unresolved",
        ),
        (
            {"reaction": EarningsReactionState.UNRESOLVED},
            RecommendationAction.WAIT,
            "reaction_unresolved",
        ),
        (
            {"reaction": EarningsReactionState.INVALIDATED},
            RecommendationAction.NO_TRADE,
            "reaction_invalidated",
        ),
        (
            {"critical_evidence_missing": True},
            RecommendationAction.WAIT,
            "missing_critical_actionability_evidence",
        ),
        (
            {"attainable_entry": None},
            RecommendationAction.WAIT,
            "missing_critical_actionability_evidence",
        ),
        ({"liquidity": None}, RecommendationAction.WAIT, "missing_critical_actionability_evidence"),
        ({"spread": None}, RecommendationAction.WAIT, "missing_critical_actionability_evidence"),
        (
            {"expected_slippage": None},
            RecommendationAction.WAIT,
            "missing_critical_actionability_evidence",
        ),
        (
            {"consumed_move": None},
            RecommendationAction.WAIT,
            "missing_critical_actionability_evidence",
        ),
        (
            {"action": RecommendationAction.SHORT_CANDIDATE, "borrow_available": None},
            RecommendationAction.WAIT,
            "missing_critical_actionability_evidence",
        ),
        ({"stale_evidence": True}, RecommendationAction.WAIT, "stale_evidence"),
        ({"conflicting_evidence": True}, RecommendationAction.WAIT, "conflicting_evidence"),
        ({"quality": uncertain_quality}, RecommendationAction.WAIT, "insufficient_data_quality"),
        ({"attainable_entry": Decimal("0")}, RecommendationAction.NO_TRADE, "unattainable_entry"),
        ({"liquidity": Decimal("0")}, RecommendationAction.NO_TRADE, "zero_liquidity"),
        ({"liquidity": Decimal("999999")}, RecommendationAction.NO_TRADE, "insufficient_liquidity"),
        ({"spread": Decimal("0.031")}, RecommendationAction.NO_TRADE, "excessive_spread"),
        (
            {"expected_slippage": Decimal("0.031")},
            RecommendationAction.NO_TRADE,
            "excessive_slippage",
        ),
        ({"consumed_move": Decimal("0.101")}, RecommendationAction.NO_TRADE, "move_consumed"),
        (
            {"action": RecommendationAction.SHORT_CANDIDATE, "borrow_available": False},
            RecommendationAction.NO_TRADE,
            "borrow_unavailable",
        ),
    )
    for kwargs, expected_action, expected_code in cases:
        assessment = assess_actionability(_actionability_inputs(**kwargs), _policy())
        assert assessment.action is expected_action
        assert expected_code in assessment.reason_codes

    assert (
        assess_actionability(_actionability_inputs(), _policy()).action is RecommendationAction.LONG
    )
    assert (
        assess_actionability(
            _actionability_inputs(
                action=RecommendationAction.SHORT_CANDIDATE, borrow_available=True
            ),
            _policy(),
        ).action
        is RecommendationAction.SHORT_CANDIDATE
    )


def test_normalizer_rejects_missing_mapping_or_evidence_after_cutoff() -> None:
    document = _document("negative-earnings.xml")
    unmapped = _fact(
        document=document,
        text="-0.45",
        value=Decimal("-0.45"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="negative",
        identifier="negative-v1",
        exact_mapping=False,
    )
    result = DeterministicEarningsNormalizer().normalize((unmapped,), _cutoffs())
    assert result.status is NormalizationStatus.REJECTED
    assert "negative-v1:mapping_missing" in result.reason_codes
    assert "negative:mapping_after_cutoff_or_not_effective" in result.reason_codes
    late = DeterministicEarningsNormalizer().normalize((unmapped,), _cutoffs(0))
    assert "negative-v1:after_cutoff" in late.reason_codes


def test_normalizer_selects_terminal_facts_and_rejects_conflicts_and_retractions() -> None:
    document = _document("positive-earnings.xml")
    original = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="selected",
        identifier="selected-v1",
    )
    correction = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="selected",
        identifier="selected-v2",
        revision=RevisionMetadata(
            RevisionKind.CORRECTION,
            VersionRef("version-selected-v2"),
            VersionRef("version-selected-v1"),
            _time(2),
        ),
    )
    selected = DeterministicEarningsNormalizer().normalize((original, correction), _cutoffs())
    assert selected.status is NormalizationStatus.ACCEPTED
    assert selected.facts == (correction,)

    conflicted = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="conflicted",
        identifier="conflicted-v1",
    )
    duplicate_version = replace(conflicted, fact_id=EarningsFactId("conflicted-v2"))
    conflict = DeterministicEarningsNormalizer().normalize(
        (conflicted, duplicate_version), _cutoffs()
    )
    assert conflict.status is NormalizationStatus.REJECTED
    assert conflict.reason_codes == ("conflicted:revision_conflict",)

    retraction_original = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="retracted",
        identifier="retracted-v1",
    )
    retraction = _fact(
        document=document,
        text="1.40",
        value=None,
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="retracted",
        identifier="retracted-v2",
        revision=RevisionMetadata(
            RevisionKind.RETRACTION,
            VersionRef("version-retracted-v2"),
            VersionRef("version-retracted-v1"),
            _time(2),
        ),
    )
    retracted = DeterministicEarningsNormalizer().normalize(
        (retraction_original, retraction), _cutoffs()
    )
    assert retracted.status is NormalizationStatus.REJECTED
    assert retracted.reason_codes == ("retracted:retracted",)


def test_recommendation_service_turns_failed_actionability_or_expiry_into_explainable_abstention() -> (
    None
):
    document = _document("positive-earnings.xml")
    fact = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="service-actual",
        identifier="service-actual-v1",
    )
    service = EarningsRecommendationService(_policy())
    seed_inputs = _actionability_inputs()
    context = _context_for_spans(fact.evidence[0], seed_inputs.evidence[0])
    wait_inputs = _actionability_inputs(liquidity=None, evidence_context=context)
    expired_inputs = _actionability_inputs(evidence_context=context)
    recommendation = _recommendation(
        fact,
        evidence_context=context,
        additional_supporting_evidence=(wait_inputs.evidence[0],),
    )
    wait = service.evaluate(recommendation, wait_inputs, _time(8))
    expired = service.evaluate(recommendation, expired_inputs, _time(12))

    assert wait.action is RecommendationAction.WAIT
    assert wait.abstention_reason is AbstentionReason.MISSING_CRITICAL_DATA
    assert expired.action is RecommendationAction.NO_TRADE
    assert expired.abstention_reason is AbstentionReason.EXPIRED


def test_recommendation_service_turns_partial_scorecard_into_explicit_wait() -> None:
    document = _document("positive-earnings.xml")
    fact = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="partial-scorecard-service",
        identifier="partial-scorecard-service-v1",
    )
    seed_inputs = _actionability_inputs()
    context = _context_for_spans(fact.evidence[0], seed_inputs.evidence[0])
    actionability_inputs = _actionability_inputs(evidence_context=context)
    complete_recommendation = _recommendation(
        fact,
        evidence_context=context,
        additional_supporting_evidence=(actionability_inputs.evidence[0],),
    )
    partial_recommendation = replace(
        complete_recommendation,
        action=RecommendationAction.WAIT,
        abstention_reason=AbstentionReason.OTHER,
        scorecard=replace(
            complete_recommendation.scorecard,
            scores=(complete_recommendation.scorecard.scores[0],),
        ),
    )

    evaluated = EarningsRecommendationService(_policy()).evaluate(
        partial_recommendation, actionability_inputs, _time(8)
    )

    assert evaluated.action is RecommendationAction.WAIT
    assert evaluated.abstention_reason is AbstentionReason.MISSING_CRITICAL_DATA
    assert evaluated.missing_information[-1] == (
        "required_score_dimensions_missing:tradeability,liquidity,event_risk,"
        "corporate_insider,congressional,data_quality"
    )


def test_recommendation_service_rejects_or_abstains_on_quarantined_artifacts() -> None:
    document = _document("positive-earnings.xml")
    fact = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="quarantined-service",
        identifier="quarantined-service-v1",
    )
    actionability_inputs = _actionability_inputs()
    context = _context_for_spans(fact.evidence[0], actionability_inputs.evidence[0])
    recommendation = _recommendation(
        fact,
        evidence_context=context,
        additional_supporting_evidence=(actionability_inputs.evidence[0],),
    )
    quarantined_document = replace(
        actionability_inputs.evidence[0].document,
        artifact=replace(
            actionability_inputs.evidence[0].document.artifact,
            quality=QualityAssessment(
                QualityStatus.QUARANTINED,
                (QualityFinding("synthetic-quarantine", QualitySeverity.ERROR, "Synthetic."),),
            ),
        ),
    )
    quarantined_span = replace(actionability_inputs.evidence[0], document=quarantined_document)
    object.__setattr__(actionability_inputs, "evidence", (quarantined_span,))

    evaluated = EarningsRecommendationService(_policy()).evaluate(
        recommendation, actionability_inputs, _time(8)
    )

    assert evaluated.action is RecommendationAction.WAIT
    assert evaluated.abstention_reason is AbstentionReason.LOW_DATA_QUALITY
    assert "actionability_evidence_artifact_quality_not_accepted" in evaluated.quality_warnings

    object.__setattr__(recommendation, "supporting_evidence", (quarantined_span,))
    with pytest.raises(
        ValueError,
        match="recommendation service requires cited evidence artifacts with accepted quality",
    ):
        EarningsRecommendationService(_policy()).evaluate(
            recommendation, actionability_inputs, _time(8)
        )


def test_actionability_evidence_must_share_and_be_cited_by_the_recommendation_context() -> None:
    document = _document("positive-earnings.xml")
    fact = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="actionability-context",
        identifier="actionability-context-v1",
    )
    service = EarningsRecommendationService(_policy())
    mismatched = service.evaluate(_recommendation(fact), _actionability_inputs(), _time(8))
    assert mismatched.action is RecommendationAction.WAIT
    assert mismatched.abstention_reason is AbstentionReason.INSUFFICIENT_EVIDENCE
    assert "actionability_evidence_context_mismatch" in mismatched.quality_warnings

    seed_inputs = _actionability_inputs()
    shared_context = _context_for_spans(fact.evidence[0], seed_inputs.evidence[0])
    shared_inputs = _actionability_inputs(evidence_context=shared_context)
    uncited = service.evaluate(
        _recommendation(fact, evidence_context=shared_context), shared_inputs, _time(8)
    )
    assert uncited.action is RecommendationAction.WAIT
    assert uncited.abstention_reason is AbstentionReason.INSUFFICIENT_EVIDENCE
    assert "actionability_evidence_not_cited_by_recommendation" in uncited.quality_warnings

    late_span = _span(document, "1.40", "late-actionability-evidence")
    late_timeline = KnowledgeTimeline(
        Availability(_time(9), TimestampQuality.KNOWN, _time(9)), _time(9), _time(9)
    )
    late_revision = RevisionMetadata(
        RevisionKind.ORIGINAL, VersionRef("late-actionability-v1"), None, _time(9)
    )
    with pytest.raises(ValueError, match="after an applicable cutoff"):
        RecommendationEvidenceContext(
            _time(8),
            _cutoffs(),
            (EvidenceTiming(late_span, late_timeline, late_revision),),
        )


def test_recommendation_service_rejects_uncited_confirmed_reaction_proof_before_direction() -> None:
    document = _document("positive-earnings.xml")
    fact = _fact(
        document=document,
        text="1.40",
        value=Decimal("1.40"),
        kind=EarningsFactKind.ACTUAL_EPS,
        lineage="uncited-confirmed-reaction",
        identifier="uncited-confirmed-reaction-v1",
    )
    seed_inputs = _actionability_inputs()
    reaction_proof = _span(document, "1.40", "uncited-confirmed-reaction-proof")
    shared_context = _context_for_spans(fact.evidence[0], seed_inputs.evidence[0], reaction_proof)
    inputs = _actionability_inputs(
        reaction=_reaction_assessment(reaction_proof, EarningsReactionState.CONFIRMED),
        evidence_context=shared_context,
    )
    recommendation = _recommendation(
        fact,
        evidence_context=shared_context,
        additional_supporting_evidence=(inputs.evidence[0],),
    )

    evaluated = EarningsRecommendationService(_policy()).evaluate(recommendation, inputs, _time(8))

    assert evaluated.action is RecommendationAction.WAIT
    assert evaluated.abstention_reason is AbstentionReason.INSUFFICIENT_EVIDENCE
    assert "reaction_evidence_not_cited_by_recommendation" in evaluated.quality_warnings


def test_actionability_inputs_reject_confirmed_reaction_proof_outside_its_context() -> None:
    document = _document("positive-earnings.xml")
    foreign_reaction_proof = _span(document, "1.40", "foreign-reaction-proof")

    with pytest.raises(ValueError, match="reaction proof span"):
        _actionability_inputs(
            reaction=_reaction_assessment(foreign_reaction_proof, EarningsReactionState.CONFIRMED)
        )
