"""Attributable earnings facts, reaction assessment, and deterministic actionability gates."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import ROUND_HALF_EVEN, Context, Decimal, InvalidOperation, localcontext
from enum import StrEnum

from ai_trading_lab.domain.data import (
    KnowledgeCutoffs,
    KnowledgeTimeline,
    NormalizedProvenance,
    PointInTimeQuery,
    QualityAssessment,
    QualityStatus,
    RawArtifactReference,
    RevisionKind,
    RevisionMetadata,
)
from ai_trading_lab.domain.identifiers import (
    EarningsFactId,
    EarningsFactLineageId,
    EvidenceId,
    InstrumentId,
    IssuerId,
    ListingId,
)
from ai_trading_lab.domain.instruments import (
    AssetClass,
    IdentityAssignment,
    IdentityResolution,
    IdentityResolutionStatus,
    InstrumentRef,
    IssuerAssignment,
    ListingAssignment,
    SymbolAssignment,
    resolve_instrument_issuer_assignment,
    resolve_listing_assignment,
    resolve_listing_symbol_assignment,
)
from ai_trading_lab.domain.provenance import EvidenceRef, ProvenanceRef
from ai_trading_lab.domain.public_signals import PublicDocumentEnvelope
from ai_trading_lab.domain.recommendations import AbstentionReason, RecommendationAction
from ai_trading_lab.domain.temporal import UtcTimestamp
from ai_trading_lab.domain.timing import EvidenceSpan, RecommendationEvidenceContext


def _require_text(value: str, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field} must not be blank")
    return normalized


def _require_finite_decimal(value: Decimal, field: str) -> None:
    if not isinstance(value, Decimal):
        raise TypeError(f"{field} must be a Decimal")
    if not value.is_finite():
        raise ValueError(f"{field} must be finite")


class EarningsFactKind(StrEnum):
    """The bounded Milestone 5 fact vocabulary; each value needs document evidence."""

    ACTUAL_EPS = "actual_eps"
    CONSENSUS_EPS = "consensus_eps"
    GUIDANCE = "guidance"
    OPERATING_CASH_FLOW = "operating_cash_flow"
    FREE_CASH_FLOW = "free_cash_flow"
    VALUATION = "valuation"
    POSITIONING = "positioning"
    SECTOR_CONTEXT = "sector_context"
    CORPORATE_INSIDER = "corporate_insider"
    CONGRESSIONAL = "congressional"


class MappingStatus(StrEnum):
    """Mapping outcomes preserve no-match and conflicts instead of inventing a ticker mapping."""

    EXACT = "exact"
    MISSING = "missing"
    CONFLICT = "conflict"


@dataclass(frozen=True, slots=True)
class TickerSymbol:
    """A typed, displayable listing symbol; it is never a substitute for stable identity."""

    value: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", _require_text(self.value, "value"))


@dataclass(frozen=True, slots=True)
class EarningsMapping:
    """Attributable issuer/ticker/sector/policy mapping backed by effective-dated resolution."""

    status: MappingStatus
    identity_resolution: IdentityResolution
    instrument: InstrumentRef | None
    issuer_id: IssuerId | None
    sector: str | None
    policy_context: str | None
    evidence: tuple[EvidenceSpan, ...]
    listing_resolution: IdentityResolution | None = None
    symbol_resolution: IdentityResolution | None = None
    listing_id: ListingId | None = None
    symbol: TickerSymbol | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, MappingStatus):
            raise TypeError("status must be a MappingStatus")
        if not isinstance(self.identity_resolution, IdentityResolution):
            raise TypeError("identity_resolution must be an IdentityResolution")
        if self.instrument is not None and not isinstance(self.instrument, InstrumentRef):
            raise TypeError("instrument must be an InstrumentRef or None")
        if self.issuer_id is not None and not isinstance(self.issuer_id, IssuerId):
            raise TypeError("issuer_id must be an IssuerId or None")
        if self.listing_resolution is not None and not isinstance(
            self.listing_resolution, IdentityResolution
        ):
            raise TypeError("listing_resolution must be an IdentityResolution or None")
        if self.symbol_resolution is not None and not isinstance(
            self.symbol_resolution, IdentityResolution
        ):
            raise TypeError("symbol_resolution must be an IdentityResolution or None")
        if self.listing_id is not None and not isinstance(self.listing_id, ListingId):
            raise TypeError("listing_id must be a ListingId or None")
        if self.symbol is not None and not isinstance(self.symbol, TickerSymbol):
            raise TypeError("symbol must be a TickerSymbol or None")
        if self.sector is not None:
            object.__setattr__(self, "sector", _require_text(self.sector, "sector"))
        if self.policy_context is not None:
            object.__setattr__(
                self, "policy_context", _require_text(self.policy_context, "policy_context")
            )
        if not isinstance(self.evidence, tuple) or not self.evidence:
            raise ValueError("mapping evidence must be a non-empty tuple")
        if not all(isinstance(item, EvidenceSpan) for item in self.evidence):
            raise TypeError("mapping evidence must contain only EvidenceSpan values")
        for asserted_semantic, field in (
            (self.sector, "sector"),
            (self.policy_context, "policy_context"),
        ):
            if asserted_semantic is not None and not any(
                item.exact_text == asserted_semantic for item in self.evidence
            ):
                raise ValueError(
                    f"mapping {field} must be exactly bound to immutable document evidence"
                )
        if self.status is MappingStatus.EXACT:
            if self.identity_resolution.status is not IdentityResolutionStatus.EXACT_MATCH:
                raise ValueError("an exact mapping requires an exact identity resolution")
            if self.instrument is None or self.issuer_id is None:
                raise ValueError("an exact mapping requires instrument and issuer identities")
            assignment = self.identity_resolution.assignment
            if not isinstance(assignment, IssuerAssignment):
                raise ValueError("an exact mapping requires an issuer assignment")
            if self.listing_resolution is None or self.symbol_resolution is None:
                raise ValueError("an exact mapping requires listing and symbol resolutions")
            if self.listing_resolution.status is not IdentityResolutionStatus.EXACT_MATCH:
                raise ValueError("an exact mapping requires an exact listing resolution")
            if self.symbol_resolution.status is not IdentityResolutionStatus.EXACT_MATCH:
                raise ValueError("an exact mapping requires an exact symbol resolution")
            listing_assignment = self.listing_resolution.assignment
            symbol_assignment = self.symbol_resolution.assignment
            if not isinstance(listing_assignment, ListingAssignment):
                raise ValueError("an exact mapping requires a listing assignment")
            if not isinstance(symbol_assignment, SymbolAssignment):
                raise ValueError("an exact mapping requires a symbol assignment")
            if self.listing_id is None or self.symbol is None:
                raise ValueError("an exact mapping requires typed listing and symbol output")
            if (
                self.instrument.instrument_id != assignment.instrument_id
                or self.issuer_id != assignment.issuer_id
            ):
                raise ValueError(
                    "exact mapping identities must match effective-dated issuer evidence"
                )
            if listing_assignment.instrument_id != assignment.instrument_id:
                raise ValueError("listing assignment must belong to the resolved issuer instrument")
            if self.listing_id != listing_assignment.listing_id:
                raise ValueError("typed listing output must match the resolved listing assignment")
            if symbol_assignment.listing_id != listing_assignment.listing_id:
                raise ValueError("symbol assignment must belong to the resolved listing")
            if self.symbol.value != symbol_assignment.symbol:
                raise ValueError("typed symbol output must match the resolved symbol assignment")
            if self.instrument.asset_class is not AssetClass.EQUITY:
                raise ValueError("Milestone 5 earnings mappings are limited to EQUITY instruments")
        elif self.status is MappingStatus.MISSING:
            if self.identity_resolution.status is not IdentityResolutionStatus.NO_MATCH:
                raise ValueError("a missing mapping requires a no-match identity resolution")
            if (
                self.instrument is not None
                or self.issuer_id is not None
                or self.listing_id is not None
                or self.symbol is not None
            ):
                raise ValueError("a missing mapping must not attach invented identities")
            if self.listing_resolution is not None or self.symbol_resolution is not None:
                raise ValueError("a missing mapping must not retain a partial identity chain")
        else:
            if self.identity_resolution.status is not IdentityResolutionStatus.CONFLICT:
                raise ValueError("a conflicting mapping requires an explicit identity conflict")
            if (
                self.instrument is not None
                or self.issuer_id is not None
                or self.listing_id is not None
                or self.symbol is not None
            ):
                raise ValueError("a conflicting mapping must not attach an arbitrary identity")
            if self.listing_resolution is not None or self.symbol_resolution is not None:
                raise ValueError("a conflicting mapping must not retain a partial identity chain")

    def is_effective_at(self, effective_at: UtcTimestamp) -> bool:
        """Return whether the entire issuer-to-listing-to-symbol chain applies economically."""
        if not isinstance(effective_at, UtcTimestamp):
            raise TypeError("effective_at must be a UtcTimestamp")
        if self.status is not MappingStatus.EXACT:
            return False
        issuer = self.identity_resolution.assignment
        assert self.listing_resolution is not None
        assert self.symbol_resolution is not None
        listing = self.listing_resolution.assignment
        symbol = self.symbol_resolution.assignment
        assert isinstance(issuer, IssuerAssignment)
        assert isinstance(listing, ListingAssignment)
        assert isinstance(symbol, SymbolAssignment)
        return all(
            assignment.effective_time.contains(effective_at)
            for assignment in (issuer, listing, symbol)
        )

    def is_knowledge_eligible_at(
        self, cutoffs: KnowledgeCutoffs, effective_at: UtcTimestamp
    ) -> bool:
        """Require every resolved assignment to be visible under the fact's complete query."""
        if not isinstance(cutoffs, KnowledgeCutoffs):
            raise TypeError("cutoffs must be a KnowledgeCutoffs")
        if not isinstance(effective_at, UtcTimestamp):
            raise TypeError("effective_at must be a UtcTimestamp")
        if not self.is_effective_at(effective_at):
            return False
        query = PointInTimeQuery(cutoffs, effective_at)
        issuer = self.identity_resolution.assignment
        assert self.listing_resolution is not None
        assert self.symbol_resolution is not None
        listing = self.listing_resolution.assignment
        symbol = self.symbol_resolution.assignment
        assert isinstance(issuer, IssuerAssignment)
        assert isinstance(listing, ListingAssignment)
        assert isinstance(symbol, SymbolAssignment)
        return all(
            assignment.metadata.is_knowledge_eligible(query)
            for assignment in (issuer, listing, symbol)
        )


def resolve_earnings_mapping(
    assignments: tuple[IdentityAssignment, ...],
    instrument_id: InstrumentId,
    cutoffs: KnowledgeCutoffs,
    effective_at: UtcTimestamp,
    evidence: tuple[EvidenceSpan, ...],
    sector: str | None = None,
    policy_context: str | None = None,
) -> EarningsMapping:
    """Resolve a complete issuer-to-listing-to-symbol chain or retain no guessed identifiers."""
    if not isinstance(assignments, tuple):
        raise TypeError("assignments must be a tuple")
    if not isinstance(instrument_id, InstrumentId):
        raise TypeError("instrument_id must be an InstrumentId")
    if not isinstance(cutoffs, KnowledgeCutoffs):
        raise TypeError("cutoffs must be a KnowledgeCutoffs")
    if not isinstance(effective_at, UtcTimestamp):
        raise TypeError("effective_at must be a UtcTimestamp")
    if not isinstance(evidence, tuple) or not evidence:
        raise ValueError("mapping evidence must be a non-empty tuple")
    if not all(isinstance(item, EvidenceSpan) for item in evidence):
        raise TypeError("mapping evidence must contain only EvidenceSpan values")
    query = PointInTimeQuery(cutoffs, effective_at)
    issuer_resolution = resolve_instrument_issuer_assignment(assignments, instrument_id, query)
    listing_resolution = resolve_listing_assignment(assignments, instrument_id, query)
    resolutions = (issuer_resolution, listing_resolution)
    if any(resolution.status is IdentityResolutionStatus.CONFLICT for resolution in resolutions):
        conflict = next(
            resolution
            for resolution in resolutions
            if resolution.status is IdentityResolutionStatus.CONFLICT
        )
        return EarningsMapping(
            MappingStatus.CONFLICT,
            conflict,
            None,
            None,
            sector,
            policy_context,
            evidence,
        )
    if any(
        resolution.status is not IdentityResolutionStatus.EXACT_MATCH for resolution in resolutions
    ):
        return EarningsMapping(
            MappingStatus.MISSING,
            IdentityResolution(IdentityResolutionStatus.NO_MATCH),
            None,
            None,
            sector,
            policy_context,
            evidence,
        )
    issuer = issuer_resolution.assignment
    listing = listing_resolution.assignment
    assert isinstance(issuer, IssuerAssignment)
    assert isinstance(listing, ListingAssignment)
    assert listing.instrument_id == issuer.instrument_id
    symbol_resolution = resolve_listing_symbol_assignment(assignments, listing.listing_id, query)
    if symbol_resolution.status is IdentityResolutionStatus.CONFLICT:
        return EarningsMapping(
            MappingStatus.CONFLICT,
            symbol_resolution,
            None,
            None,
            sector,
            policy_context,
            evidence,
        )
    if symbol_resolution.status is not IdentityResolutionStatus.EXACT_MATCH:
        return EarningsMapping(
            MappingStatus.MISSING,
            IdentityResolution(IdentityResolutionStatus.NO_MATCH),
            None,
            None,
            sector,
            policy_context,
            evidence,
        )
    symbol = symbol_resolution.assignment
    assert isinstance(symbol, SymbolAssignment)
    return EarningsMapping(
        MappingStatus.EXACT,
        issuer_resolution,
        InstrumentRef(instrument_id, AssetClass.EQUITY),
        issuer.issuer_id,
        sector,
        policy_context,
        evidence,
        listing_resolution,
        symbol_resolution,
        listing.listing_id,
        TickerSymbol(symbol.symbol),
    )


FactValue = Decimal | str | None


# Estimate surprises are retained with one fixed Decimal calculation policy. This
# context is deliberately local so callers cannot change a financial result by
# mutating their thread's ambient Decimal context.
_ESTIMATE_SURPRISE_CONTEXT = Context(prec=28, rounding=ROUND_HALF_EVEN)


def _semantic_assertion_text(
    kind: EarningsFactKind,
    metric: str,
    fiscal_period: str,
    value: FactValue,
    unit: str | None,
    missing_reason: str | None,
    uncertainty: tuple[str, ...],
) -> str:
    """Encode every normalized semantic in one exact retained source assertion."""
    return "|".join(
        (
            f"kind={kind.value}",
            f"metric={metric}",
            f"fiscal_period={fiscal_period}",
            f"value={'' if value is None else value}",
            f"unit={'' if unit is None else unit}",
            f"missing_reason={'' if missing_reason is None else missing_reason}",
            f"uncertainty={','.join(uncertainty)}",
        )
    )


def _decimal_is_exactly_bound_to_evidence(
    value: Decimal, evidence: tuple[EvidenceSpan, ...]
) -> bool:
    """Require the normalized Decimal value and its precision to occur verbatim in source text."""
    for span in evidence:
        try:
            source_value = Decimal(span.exact_text)
        except InvalidOperation:
            continue
        if source_value.is_finite() and source_value.as_tuple() == value.as_tuple():
            return True
    return False


def _evidence_artifacts_have_accepted_quality(spans: object) -> bool:
    """Return whether every immutable source span is backed by an accepted artifact."""
    if not isinstance(spans, tuple) or not spans:
        return False
    try:
        return all(
            isinstance(span, EvidenceSpan)
            and span.document.artifact.quality.status is QualityStatus.ACCEPTED
            for span in spans
        )
    except (AttributeError, TypeError):
        return False


def _fact_has_accepted_quality(fact: object) -> bool:
    """Defensively recheck the fact and every immutable evidence artifact it retains."""
    if not isinstance(fact, NormalizedEarningsFact):
        return False
    try:
        return (
            fact.quality.status is QualityStatus.ACCEPTED
            and _evidence_artifacts_have_accepted_quality(fact.evidence)
            and _evidence_artifacts_have_accepted_quality(fact.mapping.evidence)
        )
    except (AttributeError, TypeError):
        return False


def _selection_has_accepted_quality(selection: object) -> bool:
    """Require accepted quality for the complete retained history behind a calculation."""
    if not isinstance(selection, EarningsFactSelection):
        return False
    return all(_fact_has_accepted_quality(fact) for fact in selection.revision_history)


@dataclass(frozen=True, slots=True)
class NormalizedEarningsFact:
    """One immutable normalized fact whose value, mapping, revision, and evidence remain linked."""

    fact_id: EarningsFactId
    lineage_id: EarningsFactLineageId
    kind: EarningsFactKind
    metric: str
    fiscal_period: str
    effective_at: UtcTimestamp
    value: FactValue
    unit: str | None
    missing_reason: str | None
    evidence: tuple[EvidenceSpan, ...]
    assertion_span: EvidenceSpan
    mapping: EarningsMapping
    provenance: NormalizedProvenance
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata
    quality: QualityAssessment
    uncertainty: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.fact_id, EarningsFactId):
            raise TypeError("fact_id must be an EarningsFactId")
        if not isinstance(self.lineage_id, EarningsFactLineageId):
            raise TypeError("lineage_id must be an EarningsFactLineageId")
        if not isinstance(self.kind, EarningsFactKind):
            raise TypeError("kind must be an EarningsFactKind")
        object.__setattr__(self, "metric", _require_text(self.metric, "metric"))
        object.__setattr__(
            self, "fiscal_period", _require_text(self.fiscal_period, "fiscal_period")
        )
        if not isinstance(self.effective_at, UtcTimestamp):
            raise TypeError("effective_at must be a UtcTimestamp")
        if self.value is not None and not isinstance(self.value, (Decimal, str)):
            raise TypeError("value must be a Decimal, string, or None")
        if isinstance(self.value, Decimal):
            _require_finite_decimal(self.value, "value")
        if isinstance(self.value, str):
            object.__setattr__(self, "value", _require_text(self.value, "value"))
        if self.unit is not None:
            object.__setattr__(self, "unit", _require_text(self.unit, "unit"))
        if self.value is None:
            if self.missing_reason is None:
                raise ValueError("a missing value requires a retained missing_reason")
            object.__setattr__(
                self, "missing_reason", _require_text(self.missing_reason, "missing_reason")
            )
        elif self.missing_reason is not None:
            raise ValueError("a populated value must not carry missing_reason")
        if not isinstance(self.evidence, tuple) or not self.evidence:
            raise ValueError("evidence must be a non-empty tuple")
        if not all(isinstance(item, EvidenceSpan) for item in self.evidence):
            raise TypeError("evidence must contain only EvidenceSpan values")
        if not isinstance(self.assertion_span, EvidenceSpan):
            raise TypeError("assertion_span must be an EvidenceSpan")
        if self.assertion_span not in self.evidence:
            raise ValueError("assertion_span must be retained with the fact evidence")
        evidence_ids = tuple(item.evidence.evidence_id for item in self.evidence)
        if len(evidence_ids) != len(set(evidence_ids)):
            raise ValueError("evidence must not repeat an evidence reference")
        if isinstance(self.value, Decimal) and not _decimal_is_exactly_bound_to_evidence(
            self.value, self.evidence
        ):
            raise ValueError(
                "a numeric fact value and Decimal precision must be exactly bound to source text"
            )
        if not isinstance(self.mapping, EarningsMapping):
            raise TypeError("mapping must be an EarningsMapping")
        if any(
            item.document.artifact.quality.status is not QualityStatus.ACCEPTED
            for item in (*self.evidence, *self.mapping.evidence)
        ):
            raise ValueError("fact evidence artifacts must all have accepted quality")
        if self.mapping.status is MappingStatus.EXACT:
            if not self.mapping.is_effective_at(self.effective_at):
                raise ValueError(
                    "exact mapping assignments must be effective at the fact timestamp"
                )
        if not isinstance(self.provenance, NormalizedProvenance):
            raise TypeError("provenance must be a NormalizedProvenance")
        if not isinstance(self.knowledge, KnowledgeTimeline):
            raise TypeError("knowledge must be a KnowledgeTimeline")
        self.provenance.validate_knowledge_timeline(self.knowledge)
        bound_artifacts = {
            RawArtifactReference.from_artifact(item.document.artifact)
            for item in (*self.evidence, *self.mapping.evidence)
        }
        if not bound_artifacts <= set(self.provenance.raw_artifacts):
            raise ValueError("fact provenance must retain every immutable evidence raw artifact")
        if not isinstance(self.revision, RevisionMetadata):
            raise TypeError("revision must be a RevisionMetadata")
        if self.revision.revision_available_at < self.knowledge.availability.source_available_at:
            raise ValueError("revision availability must not predate source availability")
        if self.revision.revision_available_at > self.knowledge.recorded_at:
            raise ValueError("revision availability must not be after recording")
        if not isinstance(self.quality, QualityAssessment):
            raise TypeError("quality must be a QualityAssessment")
        if not isinstance(self.uncertainty, tuple):
            raise TypeError("uncertainty must be a tuple")
        object.__setattr__(
            self,
            "uncertainty",
            tuple(_require_text(item, "uncertainty") for item in self.uncertainty),
        )
        if self.assertion_span.exact_text != _semantic_assertion_text(
            self.kind,
            self.metric,
            self.fiscal_period,
            self.value,
            self.unit,
            self.missing_reason,
            self.uncertainty,
        ):
            raise ValueError(
                "every normalized fact semantic must share one exact immutable assertion span"
            )

    def is_knowledge_eligible(self, cutoffs: KnowledgeCutoffs) -> bool:
        """Return visibility under every independent Milestone 2 knowledge cutoff."""
        if not isinstance(cutoffs, KnowledgeCutoffs):
            raise TypeError("cutoffs must be a KnowledgeCutoffs")
        return cutoffs.includes(self.knowledge, self.revision)


@dataclass(frozen=True, slots=True)
class EarningsFactConflict:
    """A retained invalid fact-history topology, never a silently selected winner."""

    lineage_id: EarningsFactLineageId
    version_ids: tuple[str, ...]
    detail: str
    visible_facts: tuple[NormalizedEarningsFact, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.lineage_id, EarningsFactLineageId):
            raise TypeError("lineage_id must be an EarningsFactLineageId")
        if not isinstance(self.version_ids, tuple) or not self.version_ids:
            raise ValueError("version_ids must be a non-empty tuple")
        if not all(isinstance(value, str) and value.strip() for value in self.version_ids):
            raise TypeError("version_ids must contain non-empty strings")
        object.__setattr__(self, "version_ids", tuple(sorted(set(self.version_ids))))
        object.__setattr__(self, "detail", _require_text(self.detail, "detail"))
        if not isinstance(self.visible_facts, tuple) or not self.visible_facts:
            raise ValueError("visible_facts must be a non-empty tuple")
        if not all(isinstance(item, NormalizedEarningsFact) for item in self.visible_facts):
            raise TypeError("visible_facts must contain only NormalizedEarningsFact values")


@dataclass(frozen=True, slots=True)
class EarningsFactSelection:
    """A canonical terminal revision plus its complete retained revision history."""

    fact: NormalizedEarningsFact | None
    cutoffs: KnowledgeCutoffs
    revision_history: tuple[NormalizedEarningsFact, ...]
    unresolved_conflict: EarningsFactConflict | None = None
    retracted: bool = False

    def __post_init__(self) -> None:
        if self.fact is not None and not isinstance(self.fact, NormalizedEarningsFact):
            raise TypeError("fact must be a NormalizedEarningsFact or None")
        if not isinstance(self.cutoffs, KnowledgeCutoffs):
            raise TypeError("cutoffs must be a KnowledgeCutoffs")
        if not isinstance(self.revision_history, tuple) or not self.revision_history:
            raise ValueError("revision_history must be a non-empty tuple")
        if not all(isinstance(item, NormalizedEarningsFact) for item in self.revision_history):
            raise TypeError("revision_history must contain only NormalizedEarningsFact values")
        lineage = self.revision_history[0].lineage_id
        if any(item.lineage_id != lineage for item in self.revision_history):
            raise ValueError("revision_history must retain one complete fact lineage")
        if self.unresolved_conflict is not None and not isinstance(
            self.unresolved_conflict, EarningsFactConflict
        ):
            raise TypeError("unresolved_conflict must be an EarningsFactConflict or None")
        if not isinstance(self.retracted, bool):
            raise TypeError("retracted must be a bool")
        if sum((self.fact is not None, self.unresolved_conflict is not None, self.retracted)) > 1:
            raise ValueError("a selection must retain only fact, conflict, or retraction")
        expected_fact, expected_conflict, expected_retracted = _canonical_selection_fields(
            self.revision_history, self.cutoffs
        )
        if (self.fact, self.unresolved_conflict, self.retracted) != (
            expected_fact,
            expected_conflict,
            expected_retracted,
        ):
            raise ValueError(
                "selection must retain the canonical terminal result for its complete revision history"
            )

    @property
    def mapping_is_eligible(self) -> bool:
        """Derive mapping eligibility from the retained cutoff and immutable mapping chain."""
        return self.fact is not None and self.fact.mapping.is_knowledge_eligible_at(
            self.cutoffs, self.fact.effective_at
        )

    @property
    def visible_revision_history(self) -> tuple[NormalizedEarningsFact, ...]:
        """Expose every retained history node visible under the same five cutoffs."""
        return tuple(
            fact for fact in self.revision_history if fact.is_knowledge_eligible(self.cutoffs)
        )


def _canonical_selection_fields(
    facts: tuple[NormalizedEarningsFact, ...], cutoffs: KnowledgeCutoffs
) -> tuple[NormalizedEarningsFact | None, EarningsFactConflict | None, bool]:
    """Derive the only selectable result from an explicit complete retained lineage."""
    lineage = facts[0].lineage_id
    visible = tuple(fact for fact in facts if fact.is_knowledge_eligible(cutoffs))
    if not visible:
        return None, None, False
    versions = tuple(fact.revision.version_id.value for fact in visible)
    if any(fact.lineage_id != lineage for fact in visible):
        return (
            None,
            EarningsFactConflict(lineage, versions, "lineage identity mismatch", visible),
            False,
        )
    if len(set(versions)) != len(versions):
        return (
            None,
            EarningsFactConflict(lineage, versions, "duplicate version identity", visible),
            False,
        )
    originals = tuple(fact for fact in visible if fact.revision.kind is RevisionKind.ORIGINAL)
    if len(originals) != 1:
        return (
            None,
            EarningsFactConflict(
                lineage, versions, "history must contain exactly one original", visible
            ),
            False,
        )
    by_version = {fact.revision.version_id: fact for fact in visible}
    successors: dict[object, list[NormalizedEarningsFact]] = {version: [] for version in by_version}
    for fact in visible:
        predecessor = fact.revision.predecessor_version_id
        if predecessor is None:
            continue
        if predecessor not in by_version:
            return (
                None,
                EarningsFactConflict(lineage, versions, "missing predecessor", visible),
                False,
            )
        if (
            fact.revision.revision_available_at
            < by_version[predecessor].revision.revision_available_at
        ):
            return (
                None,
                EarningsFactConflict(lineage, versions, "revision availability regresses", visible),
                False,
            )
        successors[predecessor].append(fact)
    if any(len(items) > 1 for items in successors.values()):
        return (
            None,
            EarningsFactConflict(lineage, versions, "branched revision history", visible),
            False,
        )
    current = originals[0]
    seen = {current.revision.version_id}
    while successors[current.revision.version_id]:
        current = successors[current.revision.version_id][0]
        if current.revision.version_id in seen:
            return (
                None,
                EarningsFactConflict(lineage, versions, "cyclic revision history", visible),
                False,
            )
        seen.add(current.revision.version_id)
    if len(seen) != len(visible):
        return (
            None,
            EarningsFactConflict(lineage, versions, "disconnected revision history", visible),
            False,
        )
    if current.revision.kind is RevisionKind.RETRACTION:
        return None, None, True
    return current, None, False


def select_earnings_fact_at(
    facts: tuple[NormalizedEarningsFact, ...], cutoffs: KnowledgeCutoffs
) -> EarningsFactSelection:
    """Select a visible terminal fact only when its complete revision chain is unambiguous."""
    if not isinstance(facts, tuple) or not facts:
        raise ValueError("facts must be a non-empty tuple")
    if not all(isinstance(fact, NormalizedEarningsFact) for fact in facts):
        raise TypeError("facts must contain only NormalizedEarningsFact values")
    if not isinstance(cutoffs, KnowledgeCutoffs):
        raise TypeError("cutoffs must be a KnowledgeCutoffs")
    if any(fact.lineage_id != facts[0].lineage_id for fact in facts):
        raise ValueError("facts must retain one complete fact lineage")
    fact, conflict, retracted = _canonical_selection_fields(facts, cutoffs)
    return EarningsFactSelection(fact, cutoffs, facts, conflict, retracted)


class SurpriseStatus(StrEnum):
    """A surprise is calculated only from visible comparable decimals, otherwise it abstains."""

    CALCULATED = "calculated"
    MISSING = "missing"
    CONFLICT = "conflict"


def _facts_are_comparable_eps(
    actual: NormalizedEarningsFact, estimate: NormalizedEarningsFact
) -> bool:
    """Require exact EPS semantics and identity before a surprise can carry a number."""
    return (
        actual.kind is EarningsFactKind.ACTUAL_EPS
        and estimate.kind is EarningsFactKind.CONSENSUS_EPS
        and actual.metric == estimate.metric
        and actual.fiscal_period == estimate.fiscal_period
        and actual.unit is not None
        and actual.unit == estimate.unit
        and actual.mapping.status is MappingStatus.EXACT
        and estimate.mapping.status is MappingStatus.EXACT
        and actual.mapping.instrument == estimate.mapping.instrument
        and actual.mapping.issuer_id == estimate.mapping.issuer_id
    )


def _absolute_estimate_surprise(actual: Decimal, estimate: Decimal) -> Decimal:
    """Calculate subtraction under the retained, caller-independent Decimal policy."""
    with localcontext(_ESTIMATE_SURPRISE_CONTEXT):
        return actual - estimate


def _relative_estimate_surprise(absolute: Decimal, estimate: Decimal) -> Decimal | None:
    """Calculate the relative surprise under the retained Decimal policy."""
    if estimate == Decimal("0"):
        return None
    with localcontext(_ESTIMATE_SURPRISE_CONTEXT):
        return absolute / estimate.copy_abs()


@dataclass(frozen=True, slots=True)
class EstimateSurprise:
    """Deterministic surprise retaining the two canonical selections that authorize calculation."""

    status: SurpriseStatus
    actual_selection: EarningsFactSelection
    estimate_selection: EarningsFactSelection
    absolute: Decimal | None
    relative: Decimal | None

    def __post_init__(self) -> None:
        if not isinstance(self.status, SurpriseStatus):
            raise TypeError("status must be a SurpriseStatus")
        if not isinstance(self.actual_selection, EarningsFactSelection):
            raise TypeError("actual_selection must be an EarningsFactSelection")
        if not isinstance(self.estimate_selection, EarningsFactSelection):
            raise TypeError("estimate_selection must be an EarningsFactSelection")
        if self.status is SurpriseStatus.CALCULATED:
            actual = self.actual_selection.fact
            estimate = self.estimate_selection.fact
            if actual is None or estimate is None:
                raise ValueError(
                    "a calculated surprise requires canonical actual and estimate facts"
                )
            if self.actual_selection.cutoffs != self.estimate_selection.cutoffs:
                raise ValueError(
                    "a calculated surprise requires matching retained five-cutoff queries"
                )
            if (
                not self.actual_selection.mapping_is_eligible
                or not self.estimate_selection.mapping_is_eligible
            ):
                raise ValueError("a calculated surprise requires cutoff-eligible exact mappings")
            if not _selection_has_accepted_quality(
                self.actual_selection
            ) or not _selection_has_accepted_quality(self.estimate_selection):
                raise ValueError(
                    "a calculated surprise requires accepted fact and immutable evidence quality"
                )
            if not _facts_are_comparable_eps(actual, estimate):
                raise ValueError(
                    "a calculated surprise requires comparable actual and consensus EPS"
                )
            if not isinstance(actual.value, Decimal) or not isinstance(estimate.value, Decimal):
                raise ValueError(
                    "a calculated surprise requires Decimal actual and estimate values"
                )
            if not isinstance(self.absolute, Decimal):
                raise TypeError("a calculated surprise requires Decimal absolute")
            _require_finite_decimal(self.absolute, "absolute")
            if self.absolute != _absolute_estimate_surprise(actual.value, estimate.value):
                raise ValueError(
                    "a calculated surprise absolute value must equal actual minus estimate"
                )
            expected_relative = _relative_estimate_surprise(self.absolute, estimate.value)
            if self.relative != expected_relative:
                raise ValueError(
                    "a calculated surprise relative value must use the exact estimate basis"
                )
            if self.relative is not None:
                _require_finite_decimal(self.relative, "relative")
        elif self.absolute is not None or self.relative is not None:
            raise ValueError("an abstaining surprise must not invent numeric values")

    @property
    def actual(self) -> NormalizedEarningsFact | None:
        """Return the actual fact only through its retained canonical selection."""
        return self.actual_selection.fact

    @property
    def estimate(self) -> NormalizedEarningsFact | None:
        """Return the estimate fact only through its retained canonical selection."""
        return self.estimate_selection.fact


def calculate_estimate_surprise(
    actual: EarningsFactSelection, estimate: EarningsFactSelection
) -> EstimateSurprise:
    """Compute a deterministic Decimal surprise or retain the reason computation must abstain."""
    if not isinstance(actual, EarningsFactSelection) or not isinstance(
        estimate, EarningsFactSelection
    ):
        raise TypeError("actual and estimate must be EarningsFactSelection values")
    if actual.unresolved_conflict is not None or estimate.unresolved_conflict is not None:
        return EstimateSurprise(SurpriseStatus.CONFLICT, actual, estimate, None, None)
    if actual.cutoffs != estimate.cutoffs:
        return EstimateSurprise(SurpriseStatus.MISSING, actual, estimate, None, None)
    if not actual.mapping_is_eligible or not estimate.mapping_is_eligible:
        return EstimateSurprise(SurpriseStatus.MISSING, actual, estimate, None, None)
    if not _selection_has_accepted_quality(actual) or not _selection_has_accepted_quality(estimate):
        return EstimateSurprise(SurpriseStatus.MISSING, actual, estimate, None, None)
    if (
        actual.fact is None
        or estimate.fact is None
        or not isinstance(actual.fact.value, Decimal)
        or not isinstance(estimate.fact.value, Decimal)
    ):
        return EstimateSurprise(SurpriseStatus.MISSING, actual, estimate, None, None)
    if not _facts_are_comparable_eps(actual.fact, estimate.fact):
        return EstimateSurprise(SurpriseStatus.MISSING, actual, estimate, None, None)
    absolute = _absolute_estimate_surprise(actual.fact.value, estimate.fact.value)
    relative = _relative_estimate_surprise(absolute, estimate.fact.value)
    return EstimateSurprise(SurpriseStatus.CALCULATED, actual, estimate, absolute, relative)


class EarningsReactionState(StrEnum):
    """Deterministic reaction states that make incomplete evidence explicitly non-actionable."""

    CANDIDATE = "candidate"
    CONFIRMED = "confirmed"
    INVALIDATED = "invalidated"
    UNRESOLVED = "unresolved"


class ReactionSignal(StrEnum):
    """Only deterministic evidence outcomes may move an earnings reaction state."""

    CANDIDATE_OBSERVED = "candidate_observed"
    CONFIRMATION_OBSERVED = "confirmation_observed"
    CONTRADICTION_OBSERVED = "contradiction_observed"
    CRITICAL_EVIDENCE_MISSING = "critical_evidence_missing"


@dataclass(frozen=True, slots=True)
class ReactionTransition:
    """One exact-evidence transition in the deterministic reaction state machine."""

    previous_state: EarningsReactionState | None
    signal: ReactionSignal
    resulting_state: EarningsReactionState
    evidence: tuple[EvidenceSpan, ...]

    def __post_init__(self) -> None:
        if self.previous_state is not None and not isinstance(
            self.previous_state, EarningsReactionState
        ):
            raise TypeError("previous_state must be an EarningsReactionState or None")
        if not isinstance(self.signal, ReactionSignal):
            raise TypeError("signal must be a ReactionSignal")
        if not isinstance(self.resulting_state, EarningsReactionState):
            raise TypeError("resulting_state must be an EarningsReactionState")
        if not isinstance(self.evidence, tuple) or not self.evidence:
            raise ValueError("reaction transition evidence must be a non-empty tuple")
        if not all(isinstance(item, EvidenceSpan) for item in self.evidence):
            raise TypeError("reaction transition evidence must contain only EvidenceSpan values")
        if len(self.evidence) != len(set(self.evidence)):
            raise ValueError("reaction transition evidence must not repeat an exact source span")
        if transition_reaction(self.previous_state, self.signal) is not self.resulting_state:
            raise ValueError("reaction transition must match deterministic state evaluation")


@dataclass(frozen=True, slots=True)
class ReactionAssessment:
    """A reaction state plus complete deterministic transition proof and exact evidence."""

    state: EarningsReactionState
    evidence: tuple[EvidenceSpan, ...]
    transitions: tuple[ReactionTransition, ...]
    uncertainty: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.state, EarningsReactionState):
            raise TypeError("state must be an EarningsReactionState")
        if not isinstance(self.evidence, tuple) or not self.evidence:
            raise ValueError("reaction evidence must be a non-empty tuple")
        if not all(isinstance(item, EvidenceSpan) for item in self.evidence):
            raise TypeError("reaction evidence must contain only EvidenceSpan values")
        if len(self.evidence) != len(set(self.evidence)):
            raise ValueError("reaction evidence must not repeat an exact immutable source span")
        if not isinstance(self.transitions, tuple) or not self.transitions:
            raise ValueError("reaction transitions must be a non-empty tuple")
        if not all(isinstance(item, ReactionTransition) for item in self.transitions):
            raise TypeError("reaction transitions must contain only ReactionTransition values")
        if self.transitions[0].previous_state is not None:
            raise ValueError("reaction transition history must begin without a prior state")
        for previous, current in zip(self.transitions[:-1], self.transitions[1:], strict=True):
            if current.previous_state is not previous.resulting_state:
                raise ValueError("reaction transition history must be deterministic and contiguous")
        if self.state is not self.transitions[-1].resulting_state:
            raise ValueError("reaction state must equal the terminal proven transition state")
        transition_evidence = {
            span for transition in self.transitions for span in transition.evidence
        }
        if set(self.evidence) != transition_evidence:
            raise ValueError("reaction evidence must retain exactly the transition proof spans")
        if not isinstance(self.uncertainty, tuple):
            raise TypeError("uncertainty must be a tuple")
        object.__setattr__(
            self,
            "uncertainty",
            tuple(_require_text(item, "uncertainty") for item in self.uncertainty),
        )
        if self.state is EarningsReactionState.UNRESOLVED and not self.uncertainty:
            raise ValueError("an unresolved reaction requires explicit uncertainty")
        if self.state is EarningsReactionState.CONFIRMED and not any(
            transition.previous_state is EarningsReactionState.CANDIDATE
            and transition.signal is ReactionSignal.CONFIRMATION_OBSERVED
            and transition.resulting_state is EarningsReactionState.CONFIRMED
            for transition in self.transitions
        ):
            raise ValueError(
                "a confirmed reaction requires retained candidate-to-confirmation transition proof"
            )


def transition_reaction(
    current: EarningsReactionState | None, signal: ReactionSignal
) -> EarningsReactionState:
    """Return the one permitted deterministic next state; invalidation is terminal for a candidate."""
    if current is not None and not isinstance(current, EarningsReactionState):
        raise TypeError("current must be an EarningsReactionState or None")
    if not isinstance(signal, ReactionSignal):
        raise TypeError("signal must be a ReactionSignal")
    if current is None:
        if signal is ReactionSignal.CANDIDATE_OBSERVED:
            return EarningsReactionState.CANDIDATE
        if signal is ReactionSignal.CRITICAL_EVIDENCE_MISSING:
            return EarningsReactionState.UNRESOLVED
        raise ValueError("a reaction must begin with candidate evidence or an explicit abstention")
    if current is EarningsReactionState.INVALIDATED:
        if signal is ReactionSignal.CONTRADICTION_OBSERVED:
            return current
        raise ValueError(
            "an invalidated reaction cannot be revived without a new candidate identity"
        )
    if signal is ReactionSignal.CONTRADICTION_OBSERVED:
        return EarningsReactionState.INVALIDATED
    if signal is ReactionSignal.CRITICAL_EVIDENCE_MISSING:
        return EarningsReactionState.UNRESOLVED
    if signal is ReactionSignal.CONFIRMATION_OBSERVED:
        return EarningsReactionState.CONFIRMED
    return EarningsReactionState.CANDIDATE


@dataclass(frozen=True, slots=True)
class ActionabilityPolicy:
    """Versioned deterministic gates; thresholds describe feasibility rather than profit odds."""

    minimum_liquidity: Decimal
    maximum_spread: Decimal
    maximum_slippage: Decimal
    maximum_consumed_move: Decimal

    def __post_init__(self) -> None:
        for value, field in (
            (self.minimum_liquidity, "minimum_liquidity"),
            (self.maximum_spread, "maximum_spread"),
            (self.maximum_slippage, "maximum_slippage"),
            (self.maximum_consumed_move, "maximum_consumed_move"),
        ):
            _require_finite_decimal(value, field)
            if value < Decimal("0"):
                raise ValueError(f"{field} must not be negative")
        if self.minimum_liquidity <= Decimal("0"):
            raise ValueError("minimum_liquidity must be greater than zero")


@dataclass(frozen=True, slots=True)
class ActionabilityInputs:
    """Observed feasibility evidence for one research candidate; no quote or broker operation occurs."""

    proposed_action: RecommendationAction
    reaction: ReactionAssessment
    attainable_entry: Decimal | None
    liquidity: Decimal | None
    spread: Decimal | None
    borrow_available: bool | None
    expected_slippage: Decimal | None
    consumed_move: Decimal | None
    quality: QualityAssessment
    evidence: tuple[EvidenceSpan, ...]
    evidence_context: RecommendationEvidenceContext
    critical_evidence_missing: bool = False
    stale_evidence: bool = False
    conflicting_evidence: bool = False

    def __post_init__(self) -> None:
        if self.proposed_action not in {
            RecommendationAction.LONG,
            RecommendationAction.SHORT_CANDIDATE,
        }:
            raise ValueError("proposed_action must be LONG or SHORT_CANDIDATE")
        if not isinstance(self.reaction, ReactionAssessment):
            raise TypeError("reaction must be a ReactionAssessment")
        for value, field in (
            (self.attainable_entry, "attainable_entry"),
            (self.liquidity, "liquidity"),
            (self.spread, "spread"),
            (self.expected_slippage, "expected_slippage"),
            (self.consumed_move, "consumed_move"),
        ):
            if value is not None:
                _require_finite_decimal(value, field)
                if value < Decimal("0"):
                    raise ValueError(f"{field} must not be negative")
        if self.borrow_available is not None and not isinstance(self.borrow_available, bool):
            raise TypeError("borrow_available must be a bool or None")
        if not isinstance(self.quality, QualityAssessment):
            raise TypeError("quality must be a QualityAssessment")
        if not isinstance(self.evidence, tuple) or not self.evidence:
            raise ValueError("actionability evidence must be a non-empty tuple")
        if not all(isinstance(item, EvidenceSpan) for item in self.evidence):
            raise TypeError("actionability evidence must contain only EvidenceSpan values")
        if any(
            item.document.artifact.quality.status is not QualityStatus.ACCEPTED
            for item in self.evidence
        ):
            raise ValueError("actionability evidence artifacts must all have accepted quality")
        if any(
            item.document.artifact.quality.status is not QualityStatus.ACCEPTED
            for item in self.reaction.evidence
        ):
            raise ValueError("reaction evidence artifacts must all have accepted quality")
        if not isinstance(self.evidence_context, RecommendationEvidenceContext):
            raise TypeError("evidence_context must be a RecommendationEvidenceContext")
        evidence_references = tuple(item.evidence for item in self.evidence)
        if not self.evidence_context.covers(evidence_references):
            raise ValueError(
                "actionability evidence requires the complete recommendation five-cutoff context"
            )
        if not self.evidence_context.covers_spans(self.evidence):
            raise ValueError(
                "actionability timing must bind every exact immutable document evidence span"
            )
        if not self.evidence_context.covers_spans(self.reaction.evidence):
            raise ValueError(
                "actionability timing must bind every exact immutable reaction proof span"
            )
        for flag, field in (
            (self.critical_evidence_missing, "critical_evidence_missing"),
            (self.stale_evidence, "stale_evidence"),
            (self.conflicting_evidence, "conflicting_evidence"),
        ):
            if not isinstance(flag, bool):
                raise TypeError(f"{field} must be a bool")


def _evaluate_actionability(
    inputs: ActionabilityInputs, policy: ActionabilityPolicy
) -> tuple[RecommendationAction, AbstentionReason | None, tuple[str, ...]]:
    """Return the sole deterministic actionability verdict for immutable inputs and policy."""
    if inputs.reaction.state is EarningsReactionState.INVALIDATED:
        return (
            RecommendationAction.NO_TRADE,
            AbstentionReason.OTHER,
            ("reaction_invalidated",),
        )
    if inputs.reaction.state is not EarningsReactionState.CONFIRMED:
        return (
            RecommendationAction.WAIT,
            AbstentionReason.UNRESOLVED_REACTION,
            ("reaction_unresolved",),
        )
    missing = (
        inputs.critical_evidence_missing
        or any(
            value is None
            for value in (
                inputs.attainable_entry,
                inputs.liquidity,
                inputs.spread,
                inputs.expected_slippage,
                inputs.consumed_move,
            )
        )
        or (
            inputs.proposed_action is RecommendationAction.SHORT_CANDIDATE
            and inputs.borrow_available is None
        )
    )
    if missing:
        return (
            RecommendationAction.WAIT,
            AbstentionReason.MISSING_CRITICAL_DATA,
            ("missing_critical_actionability_evidence",),
        )
    if inputs.stale_evidence:
        return (
            RecommendationAction.WAIT,
            AbstentionReason.STALE_DATA,
            ("stale_evidence",),
        )
    if inputs.conflicting_evidence:
        return (
            RecommendationAction.WAIT,
            AbstentionReason.CONFLICTING_EVIDENCE,
            ("conflicting_evidence",),
        )
    if inputs.quality.status is not QualityStatus.ACCEPTED:
        return (
            RecommendationAction.WAIT,
            AbstentionReason.LOW_DATA_QUALITY,
            ("insufficient_data_quality",),
        )
    assert inputs.attainable_entry is not None
    assert inputs.liquidity is not None
    assert inputs.spread is not None
    assert inputs.expected_slippage is not None
    assert inputs.consumed_move is not None
    failures: list[str] = []
    if inputs.attainable_entry <= Decimal("0"):
        failures.append("unattainable_entry")
    if inputs.liquidity <= Decimal("0"):
        failures.append("zero_liquidity")
    elif inputs.liquidity < policy.minimum_liquidity:
        failures.append("insufficient_liquidity")
    if inputs.spread > policy.maximum_spread:
        failures.append("excessive_spread")
    if inputs.expected_slippage > policy.maximum_slippage:
        failures.append("excessive_slippage")
    if inputs.consumed_move > policy.maximum_consumed_move:
        failures.append("move_consumed")
    if (
        inputs.proposed_action is RecommendationAction.SHORT_CANDIDATE
        and not inputs.borrow_available
    ):
        failures.append("borrow_unavailable")
    if failures:
        return (
            RecommendationAction.NO_TRADE,
            AbstentionReason.INACTIONABLE_MARKET,
            tuple(failures),
        )
    return (inputs.proposed_action, None, ("actionability_confirmed",))


@dataclass(frozen=True, slots=True)
class ActionabilityAssessment:
    """An outcome that retains and verifies its deterministic inputs and policy proof."""

    action: RecommendationAction
    abstention_reason: AbstentionReason | None
    reason_codes: tuple[str, ...]
    inputs: ActionabilityInputs
    policy: ActionabilityPolicy

    def __post_init__(self) -> None:
        if not isinstance(self.action, RecommendationAction):
            raise TypeError("action must be a RecommendationAction")
        if not isinstance(self.abstention_reason, (AbstentionReason, type(None))):
            raise TypeError("abstention_reason must be an AbstentionReason or None")
        if not isinstance(self.reason_codes, tuple) or not self.reason_codes:
            raise ValueError("reason_codes must be a non-empty tuple")
        normalized_reasons = tuple(
            _require_text(code, "reason_codes") for code in self.reason_codes
        )
        object.__setattr__(self, "reason_codes", normalized_reasons)
        if not isinstance(self.inputs, ActionabilityInputs):
            raise TypeError("inputs must be an ActionabilityInputs")
        if not isinstance(self.policy, ActionabilityPolicy):
            raise TypeError("policy must be an ActionabilityPolicy")
        expected = _evaluate_actionability(self.inputs, self.policy)
        if (self.action, self.abstention_reason, self.reason_codes) != expected:
            raise ValueError(
                "actionability assessment outcome and reasons must match deterministic evaluation"
            )

    @property
    def evidence(self) -> tuple[EvidenceSpan, ...]:
        """Expose the immutable evidence retained in the deterministic inputs."""
        return self.inputs.evidence

    @property
    def evidence_context(self) -> RecommendationEvidenceContext:
        """Expose the exact timing context retained in the deterministic inputs."""
        return self.inputs.evidence_context


def assess_actionability(
    inputs: ActionabilityInputs, policy: ActionabilityPolicy
) -> ActionabilityAssessment:
    """Apply fail-closed, deterministic feasibility gates without estimating profitability."""
    if not isinstance(inputs, ActionabilityInputs):
        raise TypeError("inputs must be an ActionabilityInputs")
    if not isinstance(policy, ActionabilityPolicy):
        raise TypeError("policy must be an ActionabilityPolicy")
    try:
        replace(inputs.reaction)
        replace(inputs)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("actionability inputs must retain a valid reaction proof") from exc
    action, abstention_reason, reason_codes = _evaluate_actionability(inputs, policy)
    return ActionabilityAssessment(action, abstention_reason, reason_codes, inputs, policy)


def evidence_reference_for_span(
    evidence_id: EvidenceId, span_document: PublicDocumentEnvelope
) -> EvidenceRef:
    """Build the lightweight score/recommendation reference for one immutable document span."""
    if not isinstance(evidence_id, EvidenceId):
        raise TypeError("evidence_id must be an EvidenceId")
    if not isinstance(span_document, PublicDocumentEnvelope):
        raise TypeError("span_document must be a PublicDocumentEnvelope")
    return EvidenceRef(
        evidence_id,
        ProvenanceRef(
            span_document.artifact.provenance_id,
            span_document.artifact.source.source_id.value,
            span_document.artifact.source.source_reference,
        ),
    )
