"""Canonical immutable point-in-time snapshot manifests."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from ai_trading_lab.domain.data import (
    ConflictStatus,
    ContentHash,
    KnowledgeTimeline,
    NormalizedObservation,
    ObservationConflict,
    ObservationConflictEvidence,
    PointInTimeQuery,
    RevisionCollection,
    RevisionConflict,
    RevisionKind,
    RevisionMetadata,
    normalized_observation_canonical_key,
    select_revision_at,
)
from ai_trading_lab.domain.identifiers import (
    ConflictId,
    DataSnapshotId,
    NormalizedObservationId,
    ObservationLineageId,
    ProvenanceId,
    VersionRef,
)
from ai_trading_lab.domain.temporal import EffectiveTimeRange, UtcTimestamp


@dataclass(frozen=True, slots=True)
class SnapshotMember:
    """Exact normalized-version reference plus immutable evidence needed to verify eligibility."""

    lineage_id: ObservationLineageId
    observation_id: NormalizedObservationId
    version_id: VersionRef
    provenance_id: ProvenanceId
    knowledge: KnowledgeTimeline
    effective_time: EffectiveTimeRange
    revision: RevisionMetadata

    def __post_init__(self) -> None:
        if not isinstance(self.lineage_id, ObservationLineageId):
            raise TypeError("lineage_id must be an ObservationLineageId")
        if not isinstance(self.observation_id, NormalizedObservationId):
            raise TypeError("observation_id must be a NormalizedObservationId")
        if not isinstance(self.version_id, VersionRef):
            raise TypeError("version_id must be a VersionRef")
        if not isinstance(self.provenance_id, ProvenanceId):
            raise TypeError("provenance_id must be a ProvenanceId")
        if not isinstance(self.knowledge, KnowledgeTimeline):
            raise TypeError("knowledge must be a KnowledgeTimeline")
        if not isinstance(self.effective_time, EffectiveTimeRange):
            raise TypeError("effective_time must be an EffectiveTimeRange")
        if not isinstance(self.revision, RevisionMetadata):
            raise TypeError("revision must be a RevisionMetadata")
        if self.version_id != self.revision.version_id:
            raise ValueError("version_id must match revision.version_id")
        if self.revision.revision_available_at < self.knowledge.availability.source_available_at:
            raise ValueError("revision_available_at must not be before source_available_at")
        if self.revision.revision_available_at > self.knowledge.recorded_at:
            raise ValueError("revision_available_at must not be after recorded_at")

    @classmethod
    def from_observation(cls, observation: NormalizedObservation) -> SnapshotMember:
        """Create a self-validating exact member reference from a selected observation version."""
        if not isinstance(observation, NormalizedObservation):
            raise TypeError("observation must be a NormalizedObservation")
        return cls(
            lineage_id=observation.lineage_id,
            observation_id=observation.observation_id,
            version_id=observation.revision.version_id,
            provenance_id=observation.provenance.provenance_id,
            knowledge=observation.knowledge,
            effective_time=observation.effective_time,
            revision=observation.revision,
        )

    def is_query_visible(self, query: PointInTimeQuery) -> bool:
        """Verify all knowledge cutoffs before separately applying economic effective time."""
        if not isinstance(query, PointInTimeQuery):
            raise TypeError("query must be a PointInTimeQuery")
        return query.knowledge_cutoffs.includes(
            self.knowledge, self.revision
        ) and self.effective_time.contains(query.effective_at)

    def is_eligible(self, query: PointInTimeQuery) -> bool:
        """Allow standalone eligibility only for an original member reference."""
        return self.revision.kind is RevisionKind.ORIGINAL and self.is_query_visible(query)


def _member_sort_key(member: SnapshotMember) -> tuple[str, str, str, str]:
    return (
        member.lineage_id.value,
        member.version_id.value,
        member.observation_id.value,
        member.provenance_id.value,
    )


def _revision_conflict_sort_key(
    conflict: RevisionConflict,
) -> tuple[str, str, tuple[str, ...], str, tuple[str, ...]]:
    return (
        conflict.lineage_id.value,
        conflict.kind.value,
        tuple(version_id.value for version_id in conflict.version_ids),
        conflict.detail,
        tuple(
            normalized_observation_canonical_key(version) for version in conflict.visible_versions
        ),
    )


def _observation_conflict_sort_key(conflict: ObservationConflict) -> tuple[str, str]:
    return conflict.conflict_id.value, conflict.revision.version_id.value


def _timestamp_value(value: UtcTimestamp) -> str:
    return value.value.isoformat()


def _knowledge_payload(
    knowledge: KnowledgeTimeline, revision: RevisionMetadata
) -> dict[str, object]:
    return {
        "local_ingested_at": _timestamp_value(knowledge.availability.ingested_at),
        "normalized_parsed_at": _timestamp_value(knowledge.parsed_at),
        "recorded_at": _timestamp_value(knowledge.recorded_at),
        "revision_available_at": _timestamp_value(revision.revision_available_at),
        "source_available_at": _timestamp_value(knowledge.availability.source_available_at),
        "source_availability_quality": knowledge.availability.source_availability_quality.value,
    }


def _revision_payload(revision: RevisionMetadata) -> dict[str, str | None]:
    return {
        "kind": revision.kind.value,
        "predecessor_version_id": (
            revision.predecessor_version_id.value
            if revision.predecessor_version_id is not None
            else None
        ),
        "version_id": revision.version_id.value,
    }


def _member_payload(member: SnapshotMember) -> dict[str, object]:
    return {
        "effective_time": {
            "from": _timestamp_value(member.effective_time.effective_from),
            "until": (
                _timestamp_value(member.effective_time.effective_until)
                if member.effective_time.effective_until is not None
                else None
            ),
        },
        "knowledge": _knowledge_payload(member.knowledge, member.revision),
        "lineage_id": member.lineage_id.value,
        "observation_id": member.observation_id.value,
        "provenance_id": member.provenance_id.value,
        "revision": _revision_payload(member.revision),
        "version_id": member.version_id.value,
    }


def _conflict_evidence_payload(evidence: ObservationConflictEvidence) -> dict[str, object]:
    return {
        "knowledge": _knowledge_payload(evidence.knowledge, evidence.revision),
        "lineage_id": evidence.lineage_id.value,
        "observation_id": evidence.observation_id.value,
        "revision": _revision_payload(evidence.revision),
        "version_id": evidence.version_id.value,
    }


def _manifest_payload(
    snapshot_id: DataSnapshotId,
    data_version: VersionRef,
    query: PointInTimeQuery,
    members: tuple[SnapshotMember, ...],
    revision_conflicts: tuple[RevisionConflict, ...],
    observation_conflicts: tuple[ObservationConflict, ...],
    manifest_version: VersionRef,
) -> bytes:
    cutoffs = query.knowledge_cutoffs
    payload = {
        "data_version": data_version.value,
        "manifest_version": manifest_version.value,
        "members": [_member_payload(member) for member in members],
        "observation_conflicts": [
            {
                "conflict_id": conflict.conflict_id.value,
                "detail": conflict.detail,
                "evidence": [
                    _conflict_evidence_payload(evidence) for evidence in conflict.evidence
                ],
                "knowledge": _knowledge_payload(conflict.knowledge, conflict.revision),
                "revision": _revision_payload(conflict.revision),
                "status": conflict.status.value,
            }
            for conflict in observation_conflicts
        ],
        "query": {
            "effective_at": _timestamp_value(query.effective_at),
            "local_ingestion_cutoff": _timestamp_value(cutoffs.local_ingestion_cutoff),
            "normalized_parsing_cutoff": _timestamp_value(cutoffs.normalized_parsing_cutoff),
            "recording_cutoff": _timestamp_value(cutoffs.recording_cutoff),
            "revision_availability_cutoff": _timestamp_value(cutoffs.revision_availability_cutoff),
            "source_availability_cutoff": _timestamp_value(cutoffs.source_availability_cutoff),
        },
        "revision_conflicts": [
            {
                "detail": conflict.detail,
                "kind": conflict.kind.value,
                "lineage_id": conflict.lineage_id.value,
                "version_ids": [version_id.value for version_id in conflict.version_ids],
                "visible_versions": [
                    {
                        "member": _member_payload(SnapshotMember.from_observation(version)),
                        "observation_evidence": normalized_observation_canonical_key(version),
                    }
                    for version in conflict.visible_versions
                ],
            }
            for conflict in revision_conflicts
        ],
        "snapshot_id": snapshot_id.value,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )


def audit_observation_conflict_history(
    conflict_id: ConflictId,
    versions: tuple[ObservationConflict, ...],
) -> tuple[ObservationConflict, ...]:
    """Audit a complete stored conflict-status history independently of a query cutoff."""
    if not isinstance(conflict_id, ConflictId):
        raise TypeError("conflict_id must be a ConflictId")
    if not isinstance(versions, tuple) or not versions:
        raise ValueError("versions must be a non-empty tuple")
    if not all(isinstance(version, ObservationConflict) for version in versions):
        raise TypeError("versions must contain only ObservationConflict values")
    if any(version.conflict_id != conflict_id for version in versions):
        raise ValueError("observation conflict identity mismatch")
    version_ids = tuple(version.revision.version_id for version in versions)
    if len(set(version_ids)) != len(version_ids):
        raise ValueError("observation conflict history has duplicate version identity")
    originals = tuple(
        version for version in versions if version.revision.kind is RevisionKind.ORIGINAL
    )
    if len(originals) != 1:
        raise ValueError("visible observation conflict history must contain exactly one original")
    original = originals[0]
    if original.status is not ConflictStatus.UNRESOLVED:
        raise ValueError("an observation conflict history must begin unresolved")
    if any(version.evidence != original.evidence for version in versions):
        raise ValueError("observation conflict evidence must remain immutable across statuses")
    if any(version.detail != original.detail for version in versions):
        raise ValueError("observation conflict detail must remain immutable across statuses")
    if any(version.revision.kind is RevisionKind.RETRACTION for version in versions):
        raise ValueError("observation conflict statuses cannot use retraction revisions")
    if any(
        evidence.knowledge.availability.source_available_at
        > version.knowledge.availability.source_available_at
        or evidence.knowledge.availability.ingested_at > version.knowledge.availability.ingested_at
        or evidence.revision.revision_available_at > version.revision.revision_available_at
        or evidence.knowledge.parsed_at > version.knowledge.parsed_at
        or evidence.knowledge.recorded_at > version.knowledge.recorded_at
        for version in versions
        for evidence in version.evidence
    ):
        raise ValueError("observation conflict evidence cannot become known after its status")
    by_version = {version.revision.version_id: version for version in versions}
    children: dict[VersionRef, list[ObservationConflict]] = {
        version_id: [] for version_id in by_version
    }
    for version in versions:
        predecessor = version.revision.predecessor_version_id
        if predecessor is None:
            continue
        if predecessor not in by_version:
            raise ValueError("visible observation conflict history has a missing predecessor")
        if (
            version.revision.revision_available_at
            < by_version[predecessor].revision.revision_available_at
        ):
            raise ValueError("visible observation conflict revision availability regresses")
        children[predecessor].append(version)
    if any(len(successors) > 1 for successors in children.values()):
        raise ValueError("visible observation conflict history branches")
    ordered = [original]
    seen = {original.revision.version_id}
    current = original
    while children[current.revision.version_id]:
        successor = children[current.revision.version_id][0]
        if successor.revision.version_id in seen:
            raise ValueError("visible observation conflict history cycles")
        seen.add(successor.revision.version_id)
        ordered.append(successor)
        current = successor
    if len(seen) != len(versions):
        raise ValueError("visible observation conflict history is malformed")
    resolved_indexes = tuple(
        index for index, version in enumerate(ordered) if version.status is ConflictStatus.RESOLVED
    )
    if resolved_indexes and resolved_indexes != (len(ordered) - 1,):
        raise ValueError("a resolved observation conflict status must terminate its history")
    return tuple(ordered)


def _ordered_visible_conflict_history(
    conflict_id: ConflictId,
    versions: tuple[ObservationConflict, ...],
    query: PointInTimeQuery,
) -> tuple[ObservationConflict, ...] | None:
    """Return the visible conflict-status chain without allowing future topology to interfere."""
    visible = tuple(version for version in versions if version.is_status_knowledge_eligible(query))
    if not visible:
        return None
    history = audit_observation_conflict_history(conflict_id, visible)
    if any(not version.is_knowledge_eligible(query) for version in history):
        raise ValueError("observation conflict evidence is not historically eligible")
    return history


def select_observation_conflicts_at(
    conflicts: tuple[ObservationConflict, ...], query: PointInTimeQuery
) -> tuple[ObservationConflict, ...]:
    """Return only unresolved conflict statuses known under all five historical cutoffs."""
    if not isinstance(conflicts, tuple) or not all(
        isinstance(conflict, ObservationConflict) for conflict in conflicts
    ):
        raise TypeError("conflicts must be a tuple of ObservationConflict values")
    if not isinstance(query, PointInTimeQuery):
        raise TypeError("query must be a PointInTimeQuery")
    grouped: dict[ConflictId, list[ObservationConflict]] = {}
    for conflict in conflicts:
        grouped.setdefault(conflict.conflict_id, []).append(conflict)
    selected: list[ObservationConflict] = []
    for conflict_id in sorted(grouped, key=lambda value: value.value):
        history = _ordered_visible_conflict_history(conflict_id, tuple(grouped[conflict_id]), query)
        if history is not None and history[-1].status is ConflictStatus.UNRESOLVED:
            selected.append(history[-1])
    return tuple(selected)


@dataclass(frozen=True, slots=True)
class ImmutableDataSnapshot:
    """Canonical point-in-time result re-derived from complete supplied immutable histories.

    ``created_at`` is audit metadata, deliberately excluded from manifest identity and equality.
    Membership and conflicts are ``init=False`` derived fields: direct construction and
    deserialization therefore use the same selectors as :func:`build_immutable_snapshot` and
    cannot inject standalone corrections, stale members, or fabricated conflict statuses.
    """

    snapshot_id: DataSnapshotId
    data_version: VersionRef
    query: PointInTimeQuery
    revision_collections: tuple[RevisionCollection, ...] = field(compare=False, repr=False)
    observation_conflict_versions: tuple[ObservationConflict, ...] = field(
        compare=False, repr=False
    )
    manifest_version: VersionRef
    created_at: UtcTimestamp = field(compare=False)
    manifest_digest: ContentHash | None = None
    members: tuple[SnapshotMember, ...] = field(init=False)
    revision_conflicts: tuple[RevisionConflict, ...] = field(init=False)
    observation_conflicts: tuple[ObservationConflict, ...] = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.snapshot_id, DataSnapshotId):
            raise TypeError("snapshot_id must be a DataSnapshotId")
        if not isinstance(self.data_version, VersionRef):
            raise TypeError("data_version must be a VersionRef")
        if not isinstance(self.query, PointInTimeQuery):
            raise TypeError("query must be a PointInTimeQuery")
        if not isinstance(self.revision_collections, tuple) or not all(
            isinstance(collection, RevisionCollection) for collection in self.revision_collections
        ):
            raise TypeError("revision_collections must be a tuple of RevisionCollection values")
        if not isinstance(self.observation_conflict_versions, tuple) or not all(
            isinstance(conflict, ObservationConflict)
            for conflict in self.observation_conflict_versions
        ):
            raise TypeError(
                "observation_conflict_versions must be a tuple of ObservationConflict values"
            )
        if not isinstance(self.manifest_version, VersionRef):
            raise TypeError("manifest_version must be a VersionRef")
        if not isinstance(self.created_at, UtcTimestamp):
            raise TypeError("created_at must be a UtcTimestamp")
        cutoffs = self.query.knowledge_cutoffs
        if any(
            self.created_at < cutoff
            for cutoff in (
                cutoffs.source_availability_cutoff,
                cutoffs.local_ingestion_cutoff,
                cutoffs.revision_availability_cutoff,
                cutoffs.normalized_parsing_cutoff,
                cutoffs.recording_cutoff,
            )
        ):
            raise ValueError("created_at must not be before a knowledge cutoff")

        revision_collections = tuple(
            sorted(
                self.revision_collections,
                key=lambda collection: (
                    collection.lineage_id.value,
                    tuple(
                        normalized_observation_canonical_key(version)
                        for version in collection.versions
                    ),
                ),
            )
        )
        if len({collection.lineage_id for collection in revision_collections}) != len(
            revision_collections
        ):
            raise ValueError("revision_collections must not repeat a lineage")

        conflict_versions = tuple(
            sorted(self.observation_conflict_versions, key=_observation_conflict_sort_key)
        )
        known_evidence = {
            ObservationConflictEvidence.from_observation(version)
            for collection in revision_collections
            for version in collection.versions
        }
        grouped_conflicts: dict[ConflictId, list[ObservationConflict]] = {}
        for conflict in conflict_versions:
            grouped_conflicts.setdefault(conflict.conflict_id, []).append(conflict)
        selected_conflicts: list[ObservationConflict] = []
        for conflict_id in sorted(grouped_conflicts, key=lambda value: value.value):
            history = _ordered_visible_conflict_history(
                conflict_id, tuple(grouped_conflicts[conflict_id]), self.query
            )
            if history is None:
                continue
            if any(
                evidence not in known_evidence
                for version in history
                for evidence in version.evidence
            ):
                raise ValueError(
                    "observation conflict evidence must reference an exact supplied observation version"
                )
            if history[-1].status is ConflictStatus.UNRESOLVED:
                selected_conflicts.append(history[-1])
        observation_conflicts = tuple(
            sorted(selected_conflicts, key=_observation_conflict_sort_key)
        )

        conflicted_observation_versions = {
            (evidence.lineage_id, evidence.observation_id, evidence.version_id)
            for conflict in observation_conflicts
            for evidence in conflict.evidence
        }
        members_list: list[SnapshotMember] = []
        revision_conflict_list: list[RevisionConflict] = []
        for collection in revision_collections:
            selection = select_revision_at(collection, self.query)
            if selection.unresolved_conflict is not None:
                revision_conflict_list.append(selection.unresolved_conflict)
            elif selection.observation is not None and (
                (
                    selection.observation.lineage_id,
                    selection.observation.observation_id,
                    selection.observation.revision.version_id,
                )
                not in conflicted_observation_versions
            ):
                members_list.append(SnapshotMember.from_observation(selection.observation))
        members = tuple(sorted(members_list, key=_member_sort_key))
        revision_conflicts = tuple(sorted(revision_conflict_list, key=_revision_conflict_sort_key))

        object.__setattr__(self, "revision_collections", revision_collections)
        object.__setattr__(self, "observation_conflict_versions", conflict_versions)
        object.__setattr__(self, "members", members)
        object.__setattr__(self, "revision_conflicts", revision_conflicts)
        object.__setattr__(self, "observation_conflicts", observation_conflicts)
        expected_digest = ContentHash.from_bytes(
            _manifest_payload(
                self.snapshot_id,
                self.data_version,
                self.query,
                members,
                revision_conflicts,
                observation_conflicts,
                self.manifest_version,
            )
        )
        if self.manifest_digest is not None and not isinstance(self.manifest_digest, ContentHash):
            raise TypeError("manifest_digest must be a ContentHash or None")
        if self.manifest_digest is not None and self.manifest_digest != expected_digest:
            raise ValueError("manifest_digest does not match the canonical snapshot manifest")
        object.__setattr__(self, "manifest_digest", expected_digest)


def build_immutable_snapshot(
    snapshot_id: DataSnapshotId,
    data_version: VersionRef,
    query: PointInTimeQuery,
    revision_collections: tuple[RevisionCollection, ...],
    created_at: UtcTimestamp,
    *,
    manifest_version: VersionRef,
    observation_conflict_versions: tuple[ObservationConflict, ...],
) -> ImmutableDataSnapshot:
    """Build from observation histories and explicitly supplied complete conflict histories."""
    if not isinstance(revision_collections, tuple) or not all(
        isinstance(collection, RevisionCollection) for collection in revision_collections
    ):
        raise TypeError("revision_collections must be a tuple of RevisionCollection values")
    return ImmutableDataSnapshot(
        snapshot_id=snapshot_id,
        data_version=data_version,
        query=query,
        revision_collections=revision_collections,
        observation_conflict_versions=observation_conflict_versions,
        manifest_version=manifest_version,
        created_at=created_at,
    )
