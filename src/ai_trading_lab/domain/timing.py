"""Point-in-time recommendation context and validity controls."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from ai_trading_lab.domain.data import KnowledgeCutoffs, KnowledgeTimeline, RevisionMetadata
from ai_trading_lab.domain.provenance import EvidenceRef
from ai_trading_lab.domain.public_signals import PublicDocumentEnvelope
from ai_trading_lab.domain.strategies import TradingHorizon
from ai_trading_lab.domain.temporal import UtcTimestamp


class DecisionHorizon(StrEnum):
    """The distinct research decision horizons admitted by Milestone 5."""

    INTRADAY_REACTION = "intraday_reaction"
    MULTI_SESSION_SWING = "multi_session_swing"
    LONGER_HORIZON_RESEARCH = "longer_horizon_research"


@dataclass(frozen=True, slots=True)
class ValidityWindow:
    """A closed-open validity interval; expiry is never inferred from decision time."""

    valid_from: UtcTimestamp
    expires_at: UtcTimestamp

    def __post_init__(self) -> None:
        if not isinstance(self.valid_from, UtcTimestamp):
            raise TypeError("valid_from must be a UtcTimestamp")
        if not isinstance(self.expires_at, UtcTimestamp):
            raise TypeError("expires_at must be a UtcTimestamp")
        if self.expires_at <= self.valid_from:
            raise ValueError("expires_at must be after valid_from")

    def contains(self, instant: UtcTimestamp) -> bool:
        """Return whether *instant* is within the still-valid decision interval."""
        if not isinstance(instant, UtcTimestamp):
            raise TypeError("instant must be a UtcTimestamp")
        return self.valid_from <= instant < self.expires_at


@dataclass(frozen=True, slots=True)
class EvidenceSpan:
    """An exact UTF-8 span in immutable retained source bytes, never a paraphrased citation."""

    evidence: EvidenceRef
    document: PublicDocumentEnvelope
    start_offset: int
    end_offset: int
    exact_text: str

    def __post_init__(self) -> None:
        if not isinstance(self.evidence, EvidenceRef):
            raise TypeError("evidence must be an EvidenceRef")
        if not isinstance(self.document, PublicDocumentEnvelope):
            raise TypeError("document must be a PublicDocumentEnvelope")
        if not isinstance(self.start_offset, int) or isinstance(self.start_offset, bool):
            raise TypeError("start_offset must be an integer")
        if not isinstance(self.end_offset, int) or isinstance(self.end_offset, bool):
            raise TypeError("end_offset must be an integer")
        if not isinstance(self.exact_text, str):
            raise TypeError("exact_text must be a string")
        text = self.exact_text.strip()
        if not text:
            raise ValueError("exact_text must not be blank")
        if self.start_offset < 0 or self.end_offset <= self.start_offset:
            raise ValueError("source span offsets must be non-negative and ordered")
        if self.document.raw_bytes is None:
            raise ValueError("exact source spans require retained immutable raw bytes")
        expected_provenance = self.document.artifact.provenance_id
        expected_source = self.document.artifact.source.source_id.value
        expected_reference = self.document.artifact.source.source_reference
        if (
            self.evidence.provenance.provenance_id != expected_provenance
            or self.evidence.provenance.source != expected_source
            or self.evidence.provenance.source_reference != expected_reference
        ):
            raise ValueError(
                "evidence provenance, source, and reference must exactly match the immutable document"
            )
        expected = text.encode("utf-8")
        if self.end_offset - self.start_offset != len(expected):
            raise ValueError("source span offsets must exactly bound UTF-8 exact_text")
        if self.document.raw_bytes[self.start_offset : self.end_offset] != expected:
            raise ValueError("source span exact_text must match immutable raw bytes")
        object.__setattr__(self, "exact_text", text)

    def is_raw_available_at(self, instant: UtcTimestamp) -> bool:
        """Return whether the document was source-available, locally ingested, and recorded."""
        if not isinstance(instant, UtcTimestamp):
            raise TypeError("instant must be a UtcTimestamp")
        artifact = self.document.artifact
        return (
            artifact.availability.source_available_at <= instant
            and artifact.availability.ingested_at <= instant
            and artifact.recorded_at <= instant
        )


@dataclass(frozen=True, slots=True)
class EvidenceTiming:
    """A five-cutoff history immutably bound to one exact document span."""

    span: EvidenceSpan
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata

    def __post_init__(self) -> None:
        if not isinstance(self.span, EvidenceSpan):
            raise TypeError("span must be an EvidenceSpan")
        if not isinstance(self.knowledge, KnowledgeTimeline):
            raise TypeError("knowledge must be a KnowledgeTimeline")
        if not isinstance(self.revision, RevisionMetadata):
            raise TypeError("revision must be a RevisionMetadata")
        artifact = self.span.document.artifact
        if (
            self.knowledge.availability.source_available_at
            < artifact.availability.source_available_at
            or self.knowledge.availability.ingested_at < artifact.availability.ingested_at
            or self.knowledge.recorded_at < artifact.recorded_at
        ):
            raise ValueError("evidence timing must not predate immutable document availability")
        if self.revision.revision_available_at < self.knowledge.availability.source_available_at:
            raise ValueError("revision availability must not predate source availability")
        if self.revision.revision_available_at > self.knowledge.recorded_at:
            raise ValueError("revision availability must not be after recording")

    @property
    def evidence(self) -> EvidenceRef:
        """Expose the stable lightweight reference without separating it from its span."""
        return self.span.evidence

    def is_visible_at(self, cutoffs: KnowledgeCutoffs) -> bool:
        """Require visibility under every independent knowledge cutoff."""
        if not isinstance(cutoffs, KnowledgeCutoffs):
            raise TypeError("cutoffs must be a KnowledgeCutoffs")
        return cutoffs.includes(self.knowledge, self.revision)


@dataclass(frozen=True, slots=True)
class RecommendationEvidenceContext:
    """Complete, attributable five-cutoff evidence context for one decision as-of time."""

    as_of: UtcTimestamp
    cutoffs: KnowledgeCutoffs
    evidence_timings: tuple[EvidenceTiming, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.as_of, UtcTimestamp):
            raise TypeError("as_of must be a UtcTimestamp")
        if not isinstance(self.cutoffs, KnowledgeCutoffs):
            raise TypeError("cutoffs must be a KnowledgeCutoffs")
        if not isinstance(self.evidence_timings, tuple) or not self.evidence_timings:
            raise ValueError("evidence_timings must be a non-empty tuple")
        if not all(isinstance(item, EvidenceTiming) for item in self.evidence_timings):
            raise TypeError("evidence_timings must contain only EvidenceTiming values")
        evidence_references = tuple(item.evidence for item in self.evidence_timings)
        if len(evidence_references) != len(set(evidence_references)):
            raise ValueError("evidence_timings must not repeat an evidence reference")
        evidence_ids = tuple(item.evidence_id for item in evidence_references)
        if len(evidence_ids) != len(set(evidence_ids)):
            raise ValueError("evidence_timings must not reuse an evidence identity")
        cutoff_values = (
            self.cutoffs.source_availability_cutoff,
            self.cutoffs.local_ingestion_cutoff,
            self.cutoffs.revision_availability_cutoff,
            self.cutoffs.normalized_parsing_cutoff,
            self.cutoffs.recording_cutoff,
        )
        if any(cutoff > self.as_of for cutoff in cutoff_values):
            raise ValueError("all knowledge cutoffs must be no later than as_of")
        if not all(item.is_visible_at(self.cutoffs) for item in self.evidence_timings):
            raise ValueError("evidence after an applicable cutoff is not valid for this context")

    def covers(self, references: tuple[EvidenceRef, ...]) -> bool:
        """Return whether every cited reference has retained timing evidence in this context."""
        if not isinstance(references, tuple):
            raise TypeError("references must be a tuple")
        if not all(isinstance(reference, EvidenceRef) for reference in references):
            raise TypeError("references must contain only EvidenceRef values")
        known = {item.evidence for item in self.evidence_timings}
        return all(reference in known for reference in references)

    def covers_spans(self, spans: tuple[EvidenceSpan, ...]) -> bool:
        """Require every source span to equal the immutable span bound to its timing record."""
        if not isinstance(spans, tuple):
            raise TypeError("spans must be a tuple")
        if not all(isinstance(span, EvidenceSpan) for span in spans):
            raise TypeError("spans must contain only EvidenceSpan values")
        timings = {item.evidence: item for item in self.evidence_timings}
        return all(
            (timing := timings.get(span.evidence)) is not None and timing.span == span
            for span in spans
        )


def horizon_is_compatible(
    decision_horizon: DecisionHorizon, trading_horizon: TradingHorizon
) -> bool:
    """Keep intraday and multi-session decisions from silently sharing one horizon."""
    if not isinstance(decision_horizon, DecisionHorizon):
        raise TypeError("decision_horizon must be a DecisionHorizon")
    if not isinstance(trading_horizon, TradingHorizon):
        raise TypeError("trading_horizon must be a TradingHorizon")
    return (
        decision_horizon is DecisionHorizon.INTRADAY_REACTION
        and trading_horizon is TradingHorizon.DAY_TRADE
    ) or (
        decision_horizon
        in {DecisionHorizon.MULTI_SESSION_SWING, DecisionHorizon.LONGER_HORIZON_RESEARCH}
        and trading_horizon is TradingHorizon.SWING
    )
