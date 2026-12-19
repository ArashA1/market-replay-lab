"""Bounded, directional, revision-safe relationship assertions without graph traversal."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from ai_trading_lab.domain.data import (
    KnowledgeTimeline,
    NormalizedProvenance,
    PointInTimeQuery,
    RevisionConflictKind,
    RevisionKind,
    RevisionMetadata,
)
from ai_trading_lab.domain.identifiers import InstrumentId, IssuerId, RelationshipId, VersionRef
from ai_trading_lab.domain.temporal import EffectiveTimeRange, UtcTimestamp


@dataclass(frozen=True, slots=True)
class IssuerEndpoint:
    """A relationship endpoint naming a stable issuer identity."""

    issuer_id: IssuerId

    def __post_init__(self) -> None:
        if not isinstance(self.issuer_id, IssuerId):
            raise TypeError("issuer_id must be an IssuerId")


@dataclass(frozen=True, slots=True)
class SecurityEndpoint:
    """A relationship endpoint naming a stable security identity."""

    instrument_id: InstrumentId

    def __post_init__(self) -> None:
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")


type RelationshipEndpoint = IssuerEndpoint | SecurityEndpoint


class RelationshipType(StrEnum):
    """The bounded Milestone 2 relationship vocabulary and explicit directionality."""

    ISSUES = "issues"
    ISSUED_BY = "issued_by"


def _require_decimal_confidence(value: Decimal) -> None:
    if not isinstance(value, Decimal):
        raise TypeError("confidence must be a Decimal")
    if not value.is_finite():
        raise ValueError("confidence must be finite")
    if value < Decimal("0") or value > Decimal("1"):
        raise ValueError("confidence must be between 0 and 1 inclusive")


@dataclass(frozen=True, slots=True)
class Relationship:
    """One immutable directional assertion; confidence is evidence strength, not probability.

    Corrections, restatements, and retractions must be selected through a RelationshipCollection;
    reverse direction requires a separate evidence record and is never inferred from this one.
    """

    relationship_id: RelationshipId
    relationship_type: RelationshipType
    source: RelationshipEndpoint
    target: RelationshipEndpoint
    effective_time: EffectiveTimeRange
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata
    provenance: NormalizedProvenance
    confidence: Decimal
    confidence_methodology_version: VersionRef

    def __post_init__(self) -> None:
        if not isinstance(self.relationship_id, RelationshipId):
            raise TypeError("relationship_id must be a RelationshipId")
        if not isinstance(self.relationship_type, RelationshipType):
            raise TypeError("relationship_type must be a RelationshipType")
        if not isinstance(self.source, (IssuerEndpoint, SecurityEndpoint)):
            raise TypeError("source must be an IssuerEndpoint or SecurityEndpoint")
        if not isinstance(self.target, (IssuerEndpoint, SecurityEndpoint)):
            raise TypeError("target must be an IssuerEndpoint or SecurityEndpoint")
        if self.relationship_type is RelationshipType.ISSUES and not (
            isinstance(self.source, IssuerEndpoint) and isinstance(self.target, SecurityEndpoint)
        ):
            raise ValueError("issues requires IssuerEndpoint -> SecurityEndpoint")
        if self.relationship_type is RelationshipType.ISSUED_BY and not (
            isinstance(self.source, SecurityEndpoint) and isinstance(self.target, IssuerEndpoint)
        ):
            raise ValueError("issued_by requires SecurityEndpoint -> IssuerEndpoint")
        if not isinstance(self.effective_time, EffectiveTimeRange):
            raise TypeError("effective_time must be an EffectiveTimeRange")
        if not isinstance(self.knowledge, KnowledgeTimeline):
            raise TypeError("knowledge must be a KnowledgeTimeline")
        if not isinstance(self.revision, RevisionMetadata):
            raise TypeError("revision must be a RevisionMetadata")
        if self.revision.revision_available_at < self.knowledge.availability.source_available_at:
            raise ValueError("revision_available_at must not be before source_available_at")
        if self.revision.revision_available_at > self.knowledge.recorded_at:
            raise ValueError("revision_available_at must not be after recorded_at")
        if not isinstance(self.provenance, NormalizedProvenance):
            raise TypeError("provenance must be a NormalizedProvenance")
        self.provenance.validate_knowledge_timeline(self.knowledge)
        _require_decimal_confidence(self.confidence)
        if not isinstance(self.confidence_methodology_version, VersionRef):
            raise TypeError("confidence_methodology_version must be a VersionRef")

    def is_knowledge_eligible(self, query: PointInTimeQuery) -> bool:
        """Return whether the record's facts were knowable under every independent cutoff."""
        if not isinstance(query, PointInTimeQuery):
            raise TypeError("query must be a PointInTimeQuery")
        return query.knowledge_cutoffs.includes(self.knowledge, self.revision)

    def is_effective_at(self, instant: UtcTimestamp) -> bool:
        """Return whether this assertion applies at the supplied economic-effective instant."""
        return self.effective_time.contains(instant)

    def is_eligible(self, query: PointInTimeQuery) -> bool:
        """Allow standalone eligibility only for originals; revisions require a validated history."""
        return (
            self.revision.kind is RevisionKind.ORIGINAL
            and self.is_knowledge_eligible(query)
            and self.is_effective_at(query.effective_at)
        )


@dataclass(frozen=True, slots=True)
class RelationshipCollection:
    """All immutable versions of one relationship identity for collection-level validation."""

    relationship_id: RelationshipId
    versions: tuple[Relationship, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.relationship_id, RelationshipId):
            raise TypeError("relationship_id must be a RelationshipId")
        if not isinstance(self.versions, tuple) or not self.versions:
            raise ValueError("versions must be a non-empty tuple")
        if not all(isinstance(version, Relationship) for version in self.versions):
            raise TypeError("versions must contain only Relationship values")
        object.__setattr__(
            self, "versions", tuple(sorted(self.versions, key=_relationship_sort_key))
        )


def _relationship_sort_key(relationship: Relationship) -> tuple[str, str, str]:
    """Return a total immutable-evidence order independent of caller insertion order."""
    return (
        relationship.relationship_id.value,
        relationship.revision.version_id.value,
        repr(relationship),
    )


@dataclass(frozen=True, slots=True)
class RelationshipRevisionConflict:
    """An unsafe relationship revision topology that cannot yield an arbitrary winner."""

    relationship_id: RelationshipId
    kind: RevisionConflictKind
    version_ids: tuple[VersionRef, ...]
    detail: str

    def __post_init__(self) -> None:
        if not isinstance(self.relationship_id, RelationshipId):
            raise TypeError("relationship_id must be a RelationshipId")
        if not isinstance(self.kind, RevisionConflictKind):
            raise TypeError("kind must be a RevisionConflictKind")
        if not isinstance(self.version_ids, tuple) or not self.version_ids:
            raise ValueError("version_ids must be a non-empty tuple")
        if not all(isinstance(version_id, VersionRef) for version_id in self.version_ids):
            raise TypeError("version_ids must contain only VersionRef values")
        if len(set(self.version_ids)) != len(self.version_ids):
            raise ValueError("version_ids must not contain duplicates")
        if (
            not isinstance(self.detail, str)
            or not self.detail
            or self.detail != self.detail.strip()
        ):
            raise ValueError("detail must be non-empty and contain no surrounding whitespace")
        object.__setattr__(
            self,
            "version_ids",
            tuple(sorted(set(self.version_ids), key=lambda version_id: version_id.value)),
        )


@dataclass(frozen=True, slots=True)
class RelationshipRevisionValidation:
    """A valid ordered relationship history or an explicit unresolved topology conflict."""

    history: tuple[Relationship, ...] | None
    unresolved_conflict: RelationshipRevisionConflict | None

    def __post_init__(self) -> None:
        if (self.history is None) == (self.unresolved_conflict is None):
            raise ValueError("provide exactly one of history or unresolved_conflict")
        if self.history is not None:
            if not isinstance(self.history, tuple):
                raise TypeError("history must be a tuple")
            if not self.history or not all(
                isinstance(relationship, Relationship) for relationship in self.history
            ):
                raise TypeError("history must contain at least one Relationship")
        if self.unresolved_conflict is not None and not isinstance(
            self.unresolved_conflict, RelationshipRevisionConflict
        ):
            raise TypeError("unresolved_conflict must be a RelationshipRevisionConflict")


def _relationship_conflict(
    collection: RelationshipCollection, kind: RevisionConflictKind, detail: str
) -> RelationshipRevisionValidation:
    version_ids = tuple(
        dict.fromkeys(version.revision.version_id for version in collection.versions)
    )
    return RelationshipRevisionValidation(
        None, RelationshipRevisionConflict(collection.relationship_id, kind, version_ids, detail)
    )


def audit_relationship_collection(
    collection: RelationshipCollection,
) -> RelationshipRevisionValidation:
    """Validate the complete stored relationship history outside point-in-time selection."""
    if not isinstance(collection, RelationshipCollection):
        raise TypeError("collection must be a RelationshipCollection")
    versions = collection.versions
    if any(version.relationship_id != collection.relationship_id for version in versions):
        return _relationship_conflict(
            collection, RevisionConflictKind.MALFORMED, "identity mismatch"
        )
    relationship_type = versions[0].relationship_type
    if any(version.relationship_type is not relationship_type for version in versions):
        return _relationship_conflict(
            collection, RevisionConflictKind.MALFORMED, "relationship type changes across history"
        )
    version_ids = tuple(version.revision.version_id for version in versions)
    if len(set(version_ids)) != len(version_ids):
        return _relationship_conflict(
            collection, RevisionConflictKind.MALFORMED, "duplicate version identity"
        )
    originals = tuple(
        version for version in versions if version.revision.kind is RevisionKind.ORIGINAL
    )
    if len(originals) != 1:
        return _relationship_conflict(
            collection, RevisionConflictKind.MALFORMED, "history must contain exactly one original"
        )
    by_version = {version.revision.version_id: version for version in versions}
    children: dict[VersionRef, list[Relationship]] = {version_id: [] for version_id in by_version}
    for version in versions:
        predecessor = version.revision.predecessor_version_id
        if predecessor is None:
            continue
        if predecessor not in by_version:
            return _relationship_conflict(
                collection, RevisionConflictKind.MISSING_PREDECESSOR, "predecessor is absent"
            )
        if (
            version.revision.revision_available_at
            < by_version[predecessor].revision.revision_available_at
        ):
            return _relationship_conflict(
                collection, RevisionConflictKind.MALFORMED, "revision availability regresses"
            )
        children[predecessor].append(version)
    if any(len(successors) > 1 for successors in children.values()):
        return _relationship_conflict(
            collection, RevisionConflictKind.BRANCH, "multiple successor versions"
        )
    ordered: list[Relationship] = [originals[0]]
    seen = {originals[0].revision.version_id}
    current = originals[0]
    while children[current.revision.version_id]:
        successor = children[current.revision.version_id][0]
        successor_id = successor.revision.version_id
        if successor_id in seen:
            return _relationship_conflict(
                collection, RevisionConflictKind.CYCLE, "cyclic predecessor chain"
            )
        seen.add(successor_id)
        ordered.append(successor)
        current = successor
    if len(seen) != len(versions):
        return _relationship_conflict(
            collection,
            RevisionConflictKind.CYCLE,
            "version chain does not terminate at the original",
        )
    return RelationshipRevisionValidation(tuple(ordered), None)


@dataclass(frozen=True, slots=True)
class RelationshipRevisionSelection:
    """Selected relationship, explicit topology conflict, or a visible retraction/no-match."""

    relationship: Relationship | None
    unresolved_conflict: RelationshipRevisionConflict | None = None
    retracted: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.retracted, bool):
            raise TypeError("retracted must be a bool")
        if self.relationship is not None and not isinstance(self.relationship, Relationship):
            raise TypeError("relationship must be a Relationship or None")
        if self.unresolved_conflict is not None and not isinstance(
            self.unresolved_conflict, RelationshipRevisionConflict
        ):
            raise TypeError("unresolved_conflict must be a RelationshipRevisionConflict or None")
        outcomes = sum(
            (
                self.relationship is not None,
                self.unresolved_conflict is not None,
                self.retracted,
            )
        )
        if outcomes > 1:
            raise ValueError(
                "a selection must contain at most one relationship, conflict, or retraction"
            )


def select_relationship_at(
    collection: RelationshipCollection, query: PointInTimeQuery
) -> RelationshipRevisionSelection:
    """Select from the point-in-time-visible relationship topology before effective filtering."""
    if not isinstance(collection, RelationshipCollection):
        raise TypeError("collection must be a RelationshipCollection")
    if not isinstance(query, PointInTimeQuery):
        raise TypeError("query must be a PointInTimeQuery")
    visible = tuple(
        version for version in collection.versions if version.is_knowledge_eligible(query)
    )
    if not visible:
        return RelationshipRevisionSelection(None)
    validation = audit_relationship_collection(
        RelationshipCollection(collection.relationship_id, visible)
    )
    if validation.unresolved_conflict is not None:
        return RelationshipRevisionSelection(None, validation.unresolved_conflict)
    assert validation.history is not None
    selected: Relationship | None = None
    for version in validation.history:
        if version.is_effective_at(query.effective_at):
            selected = version
    if selected is None:
        return RelationshipRevisionSelection(None)
    if selected.revision.kind is RevisionKind.RETRACTION:
        return RelationshipRevisionSelection(None, retracted=True)
    return RelationshipRevisionSelection(selected)


class RelationshipResolutionStatus(StrEnum):
    """Cross-collection zero, one, or explicit-conflict relationship outcome."""

    NO_MATCH = "no_match"
    EXACT_MATCH = "exact_match"
    CONFLICT = "conflict"


@dataclass(frozen=True, slots=True)
class RelationshipResolutionConflict:
    """Canonical applicable evidence that prevents a cross-collection winner."""

    relationship_ids: tuple[RelationshipId, ...]
    version_ids: tuple[VersionRef, ...]
    detail: str

    def __post_init__(self) -> None:
        if not isinstance(self.relationship_ids, tuple) or not self.relationship_ids:
            raise ValueError("relationship_ids must be a non-empty tuple")
        if not all(isinstance(value, RelationshipId) for value in self.relationship_ids):
            raise TypeError("relationship_ids must contain only RelationshipId values")
        if not isinstance(self.version_ids, tuple) or not self.version_ids:
            raise ValueError("version_ids must be a non-empty tuple")
        if not all(isinstance(value, VersionRef) for value in self.version_ids):
            raise TypeError("version_ids must contain only VersionRef values")
        if (
            not isinstance(self.detail, str)
            or not self.detail
            or self.detail != self.detail.strip()
        ):
            raise ValueError("detail must be non-empty and contain no surrounding whitespace")
        object.__setattr__(
            self,
            "relationship_ids",
            tuple(sorted(set(self.relationship_ids), key=lambda value: value.value)),
        )
        object.__setattr__(
            self,
            "version_ids",
            tuple(sorted(set(self.version_ids), key=lambda value: value.value)),
        )


@dataclass(frozen=True, slots=True)
class RelationshipResolution:
    """One visible relationship, no match, or a canonical cross-collection conflict."""

    status: RelationshipResolutionStatus
    relationship: Relationship | None = None
    unresolved_conflict: RelationshipResolutionConflict | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, RelationshipResolutionStatus):
            raise TypeError("status must be a RelationshipResolutionStatus")
        if self.relationship is not None and not isinstance(self.relationship, Relationship):
            raise TypeError("relationship must be a Relationship or None")
        if self.unresolved_conflict is not None and not isinstance(
            self.unresolved_conflict, RelationshipResolutionConflict
        ):
            raise TypeError("unresolved_conflict must be a RelationshipResolutionConflict or None")
        if self.status is RelationshipResolutionStatus.NO_MATCH and (
            self.relationship is not None or self.unresolved_conflict is not None
        ):
            raise ValueError("a no-match resolution must not contain a result")
        if self.status is RelationshipResolutionStatus.EXACT_MATCH and (
            self.relationship is None or self.unresolved_conflict is not None
        ):
            raise ValueError("an exact-match resolution requires one relationship")
        if self.status is RelationshipResolutionStatus.CONFLICT and (
            self.relationship is not None or self.unresolved_conflict is None
        ):
            raise ValueError("a conflict resolution requires explicit conflict evidence")


def _maps_security_to_issuer(relationship: Relationship, instrument_id: InstrumentId) -> bool:
    return (
        relationship.relationship_type is RelationshipType.ISSUED_BY
        and isinstance(relationship.source, SecurityEndpoint)
        and relationship.source.instrument_id == instrument_id
    ) or (
        relationship.relationship_type is RelationshipType.ISSUES
        and isinstance(relationship.target, SecurityEndpoint)
        and relationship.target.instrument_id == instrument_id
    )


def _issuer_id_for_security_mapping(relationship: Relationship) -> IssuerId:
    if relationship.relationship_type is RelationshipType.ISSUED_BY:
        assert isinstance(relationship.target, IssuerEndpoint)
        return relationship.target.issuer_id
    assert relationship.relationship_type is RelationshipType.ISSUES
    assert isinstance(relationship.source, IssuerEndpoint)
    return relationship.source.issuer_id


def resolve_security_issuer_relationship(
    collections: tuple[RelationshipCollection, ...],
    instrument_id: InstrumentId,
    query: PointInTimeQuery,
) -> RelationshipResolution:
    """Resolve one issuer mapping across all query-relevant relationship collections.

    Corruption in unrelated relationships is ignored. Every applicable topology failure and every
    simultaneous selected mapping is aggregated canonically rather than returning the first
    insertion-ordered result.
    """
    if not isinstance(collections, tuple) or not all(
        isinstance(collection, RelationshipCollection) for collection in collections
    ):
        raise TypeError("collections must be a tuple of RelationshipCollection values")
    if not isinstance(instrument_id, InstrumentId):
        raise TypeError("instrument_id must be an InstrumentId")
    if not isinstance(query, PointInTimeQuery):
        raise TypeError("query must be a PointInTimeQuery")

    selected: list[Relationship] = []
    topology_conflicts: list[RelationshipRevisionConflict] = []
    for collection in sorted(collections, key=lambda value: value.relationship_id.value):
        visible_versions = tuple(
            version for version in collection.versions if version.is_knowledge_eligible(query)
        )
        relevant = any(
            _maps_security_to_issuer(version, instrument_id)
            and version.is_effective_at(query.effective_at)
            for version in visible_versions
        )
        if not relevant:
            continue
        selection = select_relationship_at(collection, query)
        if selection.unresolved_conflict is not None:
            topology_conflicts.append(selection.unresolved_conflict)
        elif selection.relationship is not None and _maps_security_to_issuer(
            selection.relationship, instrument_id
        ):
            selected.append(selection.relationship)

    selected.sort(key=_relationship_sort_key)
    if topology_conflicts or len(selected) > 1:
        details = {conflict.detail for conflict in topology_conflicts}
        if len(selected) > 1:
            issuer_ids = {
                _issuer_id_for_security_mapping(relationship) for relationship in selected
            }
            details.add(
                "multiple simultaneous security-to-issuer mappings to different issuers"
                if len(issuer_ids) > 1
                else "multiple simultaneous security-to-issuer relationship records"
            )
        return RelationshipResolution(
            RelationshipResolutionStatus.CONFLICT,
            unresolved_conflict=RelationshipResolutionConflict(
                tuple(conflict.relationship_id for conflict in topology_conflicts)
                + tuple(relationship.relationship_id for relationship in selected),
                tuple(
                    version_id
                    for conflict in topology_conflicts
                    for version_id in conflict.version_ids
                )
                + tuple(relationship.revision.version_id for relationship in selected),
                "; ".join(sorted(details)),
            ),
        )
    if not selected:
        return RelationshipResolution(RelationshipResolutionStatus.NO_MATCH)
    return RelationshipResolution(RelationshipResolutionStatus.EXACT_MATCH, selected[0])
