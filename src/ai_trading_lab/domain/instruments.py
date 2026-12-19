"""Stable security identity and conflict-safe effective-dated identity histories."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from ai_trading_lab.domain.data import (
    KnowledgeTimeline,
    NormalizedProvenance,
    PointInTimeQuery,
    RevisionKind,
    RevisionMetadata,
)
from ai_trading_lab.domain.identifiers import (
    IdentityAssignmentId,
    InstrumentId,
    IssuerId,
    ListingId,
    VenueId,
    VersionRef,
)
from ai_trading_lab.domain.temporal import EffectiveTimeRange


def _require_text(value: str, *, field: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if not value or value != value.strip():
        raise ValueError(f"{field} must be non-empty and contain no surrounding whitespace")


class AssetClass(StrEnum):
    """Asset classes recognized by the domain vocabulary."""

    EQUITY = "equity"
    ETF = "etf"
    OPTION = "option"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class InstrumentRef:
    """Reference to stable security identity, without attaching a mutable ticker."""

    instrument_id: InstrumentId
    asset_class: AssetClass

    def __post_init__(self) -> None:
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        if not isinstance(self.asset_class, AssetClass):
            raise TypeError("asset_class must be an AssetClass")


@dataclass(frozen=True, slots=True)
class IdentityAssignmentMetadata:
    """Version, provenance, and knowledge facts shared by immutable identity assignments."""

    assignment_id: IdentityAssignmentId
    provenance: NormalizedProvenance
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata

    def __post_init__(self) -> None:
        if not isinstance(self.assignment_id, IdentityAssignmentId):
            raise TypeError("assignment_id must be an IdentityAssignmentId")
        if not isinstance(self.provenance, NormalizedProvenance):
            raise TypeError("provenance must be a NormalizedProvenance")
        if not isinstance(self.knowledge, KnowledgeTimeline):
            raise TypeError("knowledge must be a KnowledgeTimeline")
        self.provenance.validate_knowledge_timeline(self.knowledge)
        if not isinstance(self.revision, RevisionMetadata):
            raise TypeError("revision must be a RevisionMetadata")
        if self.revision.revision_available_at < self.knowledge.availability.source_available_at:
            raise ValueError("revision_available_at must not be before source_available_at")
        if self.revision.revision_available_at > self.knowledge.recorded_at:
            raise ValueError("revision_available_at must not be after recorded_at")

    def is_knowledge_eligible(self, query: PointInTimeQuery) -> bool:
        """Return whether every knowledge-time fact was known under *query*."""
        if not isinstance(query, PointInTimeQuery):
            raise TypeError("query must be a PointInTimeQuery")
        return query.knowledge_cutoffs.includes(self.knowledge, self.revision)


@dataclass(frozen=True, slots=True)
class IssuerAssignment:
    """Versioned, provenance-bearing issuer association for a stable security."""

    instrument_id: InstrumentId
    issuer_id: IssuerId
    effective_time: EffectiveTimeRange
    metadata: IdentityAssignmentMetadata

    def __post_init__(self) -> None:
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        if not isinstance(self.issuer_id, IssuerId):
            raise TypeError("issuer_id must be an IssuerId")
        if not isinstance(self.effective_time, EffectiveTimeRange):
            raise TypeError("effective_time must be an EffectiveTimeRange")
        if not isinstance(self.metadata, IdentityAssignmentMetadata):
            raise TypeError("metadata must be an IdentityAssignmentMetadata")


@dataclass(frozen=True, slots=True)
class ListingAssignment:
    """Versioned, provenance-bearing listing association for a stable security."""

    instrument_id: InstrumentId
    listing_id: ListingId
    effective_time: EffectiveTimeRange
    metadata: IdentityAssignmentMetadata

    def __post_init__(self) -> None:
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        if not isinstance(self.listing_id, ListingId):
            raise TypeError("listing_id must be a ListingId")
        if not isinstance(self.effective_time, EffectiveTimeRange):
            raise TypeError("effective_time must be an EffectiveTimeRange")
        if not isinstance(self.metadata, IdentityAssignmentMetadata):
            raise TypeError("metadata must be an IdentityAssignmentMetadata")


@dataclass(frozen=True, slots=True)
class VenueAssignment:
    """Versioned, provenance-bearing venue association for a listing identity."""

    listing_id: ListingId
    venue_id: VenueId
    effective_time: EffectiveTimeRange
    metadata: IdentityAssignmentMetadata

    def __post_init__(self) -> None:
        if not isinstance(self.listing_id, ListingId):
            raise TypeError("listing_id must be a ListingId")
        if not isinstance(self.venue_id, VenueId):
            raise TypeError("venue_id must be a VenueId")
        if not isinstance(self.effective_time, EffectiveTimeRange):
            raise TypeError("effective_time must be an EffectiveTimeRange")
        if not isinstance(self.metadata, IdentityAssignmentMetadata):
            raise TypeError("metadata must be an IdentityAssignmentMetadata")


@dataclass(frozen=True, slots=True)
class SymbolAssignment:
    """Versioned, provenance-bearing symbol history for a listing, not security identity."""

    listing_id: ListingId
    symbol: str
    effective_time: EffectiveTimeRange
    metadata: IdentityAssignmentMetadata

    def __post_init__(self) -> None:
        if not isinstance(self.listing_id, ListingId):
            raise TypeError("listing_id must be a ListingId")
        _require_text(self.symbol, field="symbol")
        if not isinstance(self.effective_time, EffectiveTimeRange):
            raise TypeError("effective_time must be an EffectiveTimeRange")
        if not isinstance(self.metadata, IdentityAssignmentMetadata):
            raise TypeError("metadata must be an IdentityAssignmentMetadata")


@dataclass(frozen=True, slots=True)
class ExternalIdentifierAssignment:
    """Versioned, provenance-bearing external identifier for a stable security."""

    instrument_id: InstrumentId
    scheme: str
    value: str
    effective_time: EffectiveTimeRange
    metadata: IdentityAssignmentMetadata

    def __post_init__(self) -> None:
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        _require_text(self.scheme, field="scheme")
        _require_text(self.value, field="value")
        if not isinstance(self.effective_time, EffectiveTimeRange):
            raise TypeError("effective_time must be an EffectiveTimeRange")
        if not isinstance(self.metadata, IdentityAssignmentMetadata):
            raise TypeError("metadata must be an IdentityAssignmentMetadata")


type IdentityAssignment = (
    IssuerAssignment
    | ListingAssignment
    | VenueAssignment
    | SymbolAssignment
    | ExternalIdentifierAssignment
)


class IdentityResolutionStatus(StrEnum):
    """Conflict-safe point-in-time identity resolver outcomes."""

    NO_MATCH = "no_match"
    EXACT_MATCH = "exact_match"
    CONFLICT = "conflict"


@dataclass(frozen=True, slots=True)
class IdentityResolutionConflict:
    """A visible ambiguous or malformed identity history that cannot be selected arbitrarily."""

    assignment_ids: tuple[IdentityAssignmentId, ...]
    version_ids: tuple[VersionRef, ...]
    detail: str

    def __post_init__(self) -> None:
        assignment_ids = self.assignment_ids
        version_ids = self.version_ids
        if not isinstance(assignment_ids, tuple) or not assignment_ids:
            raise TypeError("assignment_ids must be a non-empty tuple")
        if not all(isinstance(value, IdentityAssignmentId) for value in assignment_ids):
            raise TypeError("assignment_ids must contain only IdentityAssignmentId values")
        if not isinstance(version_ids, tuple) or not version_ids:
            raise TypeError("version_ids must be a non-empty tuple")
        if not all(isinstance(value, VersionRef) for value in version_ids):
            raise TypeError("version_ids must contain only VersionRef values")
        _require_text(self.detail, field="detail")
        unique_assignment_ids = set(assignment_ids)
        unique_version_ids = set(version_ids)
        object.__setattr__(
            self,
            "assignment_ids",
            tuple(sorted(unique_assignment_ids, key=lambda assignment_id: assignment_id.value)),
        )
        object.__setattr__(
            self,
            "version_ids",
            tuple(sorted(unique_version_ids, key=lambda version_id: version_id.value)),
        )


@dataclass(frozen=True, slots=True)
class IdentityResolution:
    """Zero, exactly one, or an explicit unresolved identity conflict."""

    status: IdentityResolutionStatus
    assignment: IdentityAssignment | None = None
    unresolved_conflict: IdentityResolutionConflict | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, IdentityResolutionStatus):
            raise TypeError("status must be an IdentityResolutionStatus")
        if self.assignment is not None and not isinstance(
            self.assignment,
            (
                IssuerAssignment,
                ListingAssignment,
                VenueAssignment,
                SymbolAssignment,
                ExternalIdentifierAssignment,
            ),
        ):
            raise TypeError("assignment must be an identity assignment or None")
        if self.unresolved_conflict is not None and not isinstance(
            self.unresolved_conflict, IdentityResolutionConflict
        ):
            raise TypeError("unresolved_conflict must be an IdentityResolutionConflict or None")
        if self.status is IdentityResolutionStatus.NO_MATCH and (
            self.assignment is not None or self.unresolved_conflict is not None
        ):
            raise ValueError("a no-match resolution must not contain an assignment or conflict")
        if self.status is IdentityResolutionStatus.EXACT_MATCH and (
            self.assignment is None or self.unresolved_conflict is not None
        ):
            raise ValueError("an exact-match resolution requires exactly one assignment")
        if self.status is IdentityResolutionStatus.CONFLICT and (
            self.assignment is not None or self.unresolved_conflict is None
        ):
            raise ValueError("a conflict resolution requires an explicit unresolved conflict")


@dataclass(frozen=True, slots=True)
class IdentityAssignmentHistoryValidation:
    """A full identity-history audit result, separate from point-in-time resolution."""

    history: tuple[IdentityAssignment, ...] | None
    unresolved_conflict: IdentityResolutionConflict | None

    def __post_init__(self) -> None:
        if (self.history is None) == (self.unresolved_conflict is None):
            raise ValueError("provide exactly one of history or unresolved_conflict")
        if self.history is not None:
            if not isinstance(self.history, tuple):
                raise TypeError("history must be a tuple")
            if not self.history or not all(
                isinstance(
                    assignment,
                    (
                        IssuerAssignment,
                        ListingAssignment,
                        VenueAssignment,
                        SymbolAssignment,
                        ExternalIdentifierAssignment,
                    ),
                )
                for assignment in self.history
            ):
                raise TypeError("history must contain at least one identity assignment")
        if self.unresolved_conflict is not None and not isinstance(
            self.unresolved_conflict, IdentityResolutionConflict
        ):
            raise TypeError("unresolved_conflict must be an IdentityResolutionConflict")


def _identity_conflict(
    assignments: tuple[IdentityAssignment, ...], detail: str
) -> IdentityResolution:
    return IdentityResolution(
        IdentityResolutionStatus.CONFLICT,
        unresolved_conflict=IdentityResolutionConflict(
            tuple(assignment.metadata.assignment_id for assignment in assignments),
            tuple(assignment.metadata.revision.version_id for assignment in assignments),
            detail,
        ),
    )


def _identity_assignment_sort_key(
    assignment: IdentityAssignment,
) -> tuple[str, str, str, str]:
    """Return a total evidence ordering independent of caller insertion order."""
    return (
        assignment.metadata.assignment_id.value,
        assignment.metadata.revision.version_id.value,
        type(assignment).__name__,
        repr(assignment),
    )


def _identity_history_conflict(
    assignments: tuple[IdentityAssignment, ...], detail: str
) -> IdentityAssignmentHistoryValidation:
    resolution = _identity_conflict(assignments, detail)
    assert resolution.unresolved_conflict is not None
    return IdentityAssignmentHistoryValidation(None, resolution.unresolved_conflict)


def audit_identity_assignment_history(
    versions: tuple[IdentityAssignment, ...],
) -> IdentityAssignmentHistoryValidation:
    """Audit complete stored identity history independently of a point-in-time query."""
    if not isinstance(versions, tuple) or not versions:
        raise ValueError("versions must be a non-empty tuple")
    if not all(
        isinstance(
            version,
            (
                IssuerAssignment,
                ListingAssignment,
                VenueAssignment,
                SymbolAssignment,
                ExternalIdentifierAssignment,
            ),
        )
        for version in versions
    ):
        raise TypeError("versions must contain only identity assignments")
    versions = tuple(sorted(versions, key=_identity_assignment_sort_key))
    assignment_family = type(versions[0])
    if any(type(version) is not assignment_family for version in versions):
        return _identity_history_conflict(versions, "heterogeneous assignment family")
    assignment_id = versions[0].metadata.assignment_id
    if any(version.metadata.assignment_id != assignment_id for version in versions):
        return _identity_history_conflict(versions, "assignment identity mismatch")
    version_ids = tuple(version.metadata.revision.version_id for version in versions)
    if len(set(version_ids)) != len(version_ids):
        return _identity_history_conflict(versions, "duplicate version identity")
    originals = tuple(
        version for version in versions if version.metadata.revision.kind is RevisionKind.ORIGINAL
    )
    if len(originals) != 1:
        return _identity_history_conflict(versions, "history must contain exactly one original")
    by_version = {version.metadata.revision.version_id: version for version in versions}
    children: dict[VersionRef, list[IdentityAssignment]] = {
        version_id: [] for version_id in by_version
    }
    for version in versions:
        predecessor = version.metadata.revision.predecessor_version_id
        if predecessor is None:
            continue
        if predecessor not in by_version:
            return _identity_history_conflict(versions, "missing predecessor")
        if (
            version.metadata.revision.revision_available_at
            < by_version[predecessor].metadata.revision.revision_available_at
        ):
            return _identity_history_conflict(versions, "revision availability regresses")
        children[predecessor].append(version)
    if any(len(successors) > 1 for successors in children.values()):
        return _identity_history_conflict(versions, "branched identity history")
    ordered: list[IdentityAssignment] = [originals[0]]
    seen = {originals[0].metadata.revision.version_id}
    current = originals[0]
    while children[current.metadata.revision.version_id]:
        successor = children[current.metadata.revision.version_id][0]
        successor_id = successor.metadata.revision.version_id
        if successor_id in seen:
            return _identity_history_conflict(versions, "cyclic identity history")
        seen.add(successor_id)
        ordered.append(successor)
        current = successor
    if len(seen) != len(versions):
        return _identity_history_conflict(versions, "malformed disconnected identity history")
    return IdentityAssignmentHistoryValidation(tuple(ordered), None)


def _select_assignment_version(
    versions: tuple[IdentityAssignment, ...], query: PointInTimeQuery
) -> IdentityAssignment | IdentityResolution | None:
    """Select from the knowledge-visible subgraph or return an explicit conflict."""
    visible_versions = tuple(
        version for version in versions if version.metadata.is_knowledge_eligible(query)
    )
    if not visible_versions:
        return None
    validation = audit_identity_assignment_history(visible_versions)
    if validation.unresolved_conflict is not None:
        return IdentityResolution(
            IdentityResolutionStatus.CONFLICT,
            unresolved_conflict=validation.unresolved_conflict,
        )
    assert validation.history is not None
    selected: IdentityAssignment | None = None
    for version in validation.history:
        if version.effective_time.contains(query.effective_at):
            selected = version
    if selected is not None and selected.metadata.revision.kind is RevisionKind.RETRACTION:
        return None
    return selected


def _resolve_assignments(
    assignments: tuple[IdentityAssignment, ...],
    query: PointInTimeQuery,
    matches: Callable[[IdentityAssignment], bool],
) -> IdentityResolution:
    if not isinstance(assignments, tuple):
        raise TypeError("assignments must be a tuple")
    if not isinstance(query, PointInTimeQuery):
        raise TypeError("query must be a PointInTimeQuery")
    if not assignments:
        return IdentityResolution(IdentityResolutionStatus.NO_MATCH)
    grouped: dict[IdentityAssignmentId, list[IdentityAssignment]] = {}
    for assignment in assignments:
        if not isinstance(
            assignment,
            (
                IssuerAssignment,
                ListingAssignment,
                VenueAssignment,
                SymbolAssignment,
                ExternalIdentifierAssignment,
            ),
        ):
            raise TypeError("assignments must contain only identity assignments")
        grouped.setdefault(assignment.metadata.assignment_id, []).append(assignment)
    visible: list[IdentityAssignment] = []
    applicable_conflicts: list[IdentityResolutionConflict] = []
    for assignment_id in sorted(grouped, key=lambda value: value.value):
        versions = tuple(sorted(grouped[assignment_id], key=_identity_assignment_sort_key))
        query_visible_versions = tuple(
            version for version in versions if version.metadata.is_knowledge_eligible(query)
        )
        if not any(
            matches(version) and version.effective_time.contains(query.effective_at)
            for version in query_visible_versions
        ):
            continue
        selected = _select_assignment_version(versions, query)
        if isinstance(selected, IdentityResolution):
            assert selected.unresolved_conflict is not None
            applicable_conflicts.append(selected.unresolved_conflict)
            continue
        if selected is not None and matches(selected):
            visible.append(selected)
    visible = sorted(visible, key=_identity_assignment_sort_key)
    if applicable_conflicts or len(visible) > 1:
        details = {conflict.detail for conflict in applicable_conflicts}
        if len(visible) > 1:
            details.add("multiple visible identity assignments")
        return IdentityResolution(
            IdentityResolutionStatus.CONFLICT,
            unresolved_conflict=IdentityResolutionConflict(
                tuple(
                    assignment_id
                    for conflict in applicable_conflicts
                    for assignment_id in conflict.assignment_ids
                )
                + tuple(assignment.metadata.assignment_id for assignment in visible),
                tuple(
                    version_id
                    for conflict in applicable_conflicts
                    for version_id in conflict.version_ids
                )
                + tuple(assignment.metadata.revision.version_id for assignment in visible),
                "; ".join(sorted(details)),
            ),
        )
    if not visible:
        return IdentityResolution(IdentityResolutionStatus.NO_MATCH)
    return IdentityResolution(IdentityResolutionStatus.EXACT_MATCH, assignment=visible[0])


def resolve_symbol_assignment(
    assignments: tuple[IdentityAssignment, ...], symbol: str, query: PointInTimeQuery
) -> IdentityResolution:
    """Resolve a symbol at one economic time without selecting overlapping mappings arbitrarily."""
    _require_text(symbol, field="symbol")
    return _resolve_assignments(
        assignments,
        query,
        lambda assignment: isinstance(assignment, SymbolAssignment) and assignment.symbol == symbol,
    )


def resolve_listing_assignment(
    assignments: tuple[IdentityAssignment, ...],
    instrument_id: InstrumentId,
    query: PointInTimeQuery,
) -> IdentityResolution:
    """Resolve one listing for a stable security, preserving overlap as a conflict."""
    if not isinstance(instrument_id, InstrumentId):
        raise TypeError("instrument_id must be an InstrumentId")
    return _resolve_assignments(
        assignments,
        query,
        lambda assignment: (
            isinstance(assignment, ListingAssignment) and assignment.instrument_id == instrument_id
        ),
    )


def resolve_external_identifier_assignment(
    assignments: tuple[IdentityAssignment, ...],
    scheme: str,
    value: str,
    query: PointInTimeQuery,
) -> IdentityResolution:
    """Resolve an external identifier at one economic time without arbitrary overlap selection."""
    _require_text(scheme, field="scheme")
    _require_text(value, field="value")
    return _resolve_assignments(
        assignments,
        query,
        lambda assignment: (
            isinstance(assignment, ExternalIdentifierAssignment)
            and assignment.scheme == scheme
            and assignment.value == value
        ),
    )


def resolve_listing_symbol_assignment(
    assignments: tuple[IdentityAssignment, ...], listing_id: ListingId, query: PointInTimeQuery
) -> IdentityResolution:
    """Resolve a listing's single current symbol or preserve concurrent mappings as a conflict."""
    if not isinstance(listing_id, ListingId):
        raise TypeError("listing_id must be a ListingId")
    return _resolve_assignments(
        assignments,
        query,
        lambda assignment: (
            isinstance(assignment, SymbolAssignment) and assignment.listing_id == listing_id
        ),
    )


def resolve_instrument_issuer_assignment(
    assignments: tuple[IdentityAssignment, ...],
    instrument_id: InstrumentId,
    query: PointInTimeQuery,
) -> IdentityResolution:
    """Resolve an instrument's single issuer at a point in time without arbitrary overlap."""
    if not isinstance(instrument_id, InstrumentId):
        raise TypeError("instrument_id must be an InstrumentId")
    return _resolve_assignments(
        assignments,
        query,
        lambda assignment: (
            isinstance(assignment, IssuerAssignment) and assignment.instrument_id == instrument_id
        ),
    )


def resolve_listing_venue_assignment(
    assignments: tuple[IdentityAssignment, ...], listing_id: ListingId, query: PointInTimeQuery
) -> IdentityResolution:
    """Resolve a listing's single venue at a point in time without arbitrary overlap."""
    if not isinstance(listing_id, ListingId):
        raise TypeError("listing_id must be a ListingId")
    return _resolve_assignments(
        assignments,
        query,
        lambda assignment: (
            isinstance(assignment, VenueAssignment) and assignment.listing_id == listing_id
        ),
    )
