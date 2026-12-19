"""Canonical, typed serialization for immutable Milestone 3 historical snapshots.

The codec intentionally uses only the standard library.  It is an adapter-bound serialization
format, not a provider payload or a replacement for the domain's immutable types.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from ai_trading_lab.domain.data import (
    Availability,
    ConflictStatus,
    ContentHash,
    ContentHashAlgorithm,
    ContentIdentity,
    KnowledgeTimeline,
    NormalizedProvenance,
    ObservationConflict,
    ObservationConflictEvidence,
    QualityAssessment,
    QualityFinding,
    QualitySeverity,
    QualityStatus,
    RawArtifactReference,
    RevisionKind,
    RevisionMetadata,
)
from ai_trading_lab.domain.historical import (
    ConflictCriticality,
    CorporateAction,
    CorporateActionKind,
    CriticalInstrumentConflict,
    DailyBar,
    HistoricalDatasetManifest,
    HistoricalSnapshot,
    PriceBasis,
    TradingSession,
    UniverseMembership,
)
from ai_trading_lab.domain.identifiers import (
    ConflictId,
    IdentityAssignmentId,
    InstrumentId,
    ListingId,
    NormalizedObservationId,
    ObservationLineageId,
    ProvenanceId,
    RawArtifactId,
    UniverseMembershipLineageId,
    VersionRef,
)
from ai_trading_lab.domain.instruments import (
    AssetClass,
    IdentityAssignmentMetadata,
    InstrumentRef,
    ListingAssignment,
    SymbolAssignment,
)
from ai_trading_lab.domain.temporal import EffectiveTimeRange, TimestampQuality, UtcTimestamp

_CODEC_VERSION = "m3-historical-snapshot-json-v4"


def canonical_snapshot_bytes(snapshot: HistoricalSnapshot) -> bytes:
    """Return deterministic complete snapshot bytes whose identity binds every research input."""
    if not isinstance(snapshot, HistoricalSnapshot):
        raise TypeError("snapshot must be a HistoricalSnapshot")
    payload = {
        "codec_version": _CODEC_VERSION,
        "manifest": _manifest_payload(snapshot.manifest),
        "sessions": [
            _session_payload(value)
            for value in sorted(snapshot.sessions, key=lambda item: item.session_date)
        ],
        "bars": [
            _bar_payload(value)
            for value in sorted(
                snapshot.bars,
                key=lambda item: (
                    item.instrument.instrument_id.value,
                    item.session_date,
                    item.data_version.value,
                    item.revision.version_id.value,
                ),
            )
        ],
        "actions": [
            _action_payload(value)
            for value in sorted(
                snapshot.actions,
                key=lambda item: (item.action_id, item.revision.version_id.value),
            )
        ],
        "memberships": [
            _membership_payload(value)
            for value in sorted(
                snapshot.memberships,
                key=lambda item: (
                    item.instrument.instrument_id.value,
                    item.universe_id,
                    item.lineage_id.value,
                    item.revision.version_id.value,
                ),
            )
        ],
        "identity_assignments": [
            _assignment_payload(value)
            for value in sorted(
                snapshot.identity_assignments,
                key=_assignment_sort_key,
            )
        ],
        "observation_conflicts": [
            _conflict_payload(value)
            for value in sorted(
                snapshot.observation_conflicts,
                key=lambda item: (item.conflict_id.value, item.revision.version_id.value),
            )
        ],
        "critical_conflicts": [
            _critical_conflict_payload(value)
            for value in sorted(
                snapshot.critical_conflicts,
                key=lambda item: (item.instrument_id.value, item.conflict_id.value),
            )
        ],
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )


def snapshot_from_canonical_bytes(content: bytes) -> HistoricalSnapshot:
    """Decode and fully reconstruct a typed immutable snapshot, rejecting malformed records."""
    if not isinstance(content, bytes):
        raise TypeError("content must be bytes")
    try:
        payload = json.loads(content.decode("ascii"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("snapshot artifact does not contain canonical JSON") from error
    if not isinstance(payload, dict) or payload.get("codec_version") != _CODEC_VERSION:
        raise ValueError("snapshot artifact has an unsupported codec version")
    try:
        manifest = _manifest_from_payload(_object(payload, "manifest"))
        sessions = tuple(_session_from_payload(value) for value in _list(payload, "sessions"))
        sessions_by_date = {value.session_date: value for value in sessions}
        if len(sessions_by_date) != len(sessions):
            raise ValueError("snapshot artifact repeats a session date")
        bars = tuple(_bar_from_payload(value, sessions_by_date) for value in _list(payload, "bars"))
        actions = tuple(_action_from_payload(value) for value in _list(payload, "actions"))
        memberships = tuple(
            _membership_from_payload(value) for value in _list(payload, "memberships")
        )
        assignments = tuple(
            _assignment_from_payload(value) for value in _list(payload, "identity_assignments")
        )
        conflicts = tuple(
            _conflict_from_payload(value) for value in _list(payload, "observation_conflicts")
        )
        critical = tuple(
            _critical_conflict_from_payload(value) for value in _list(payload, "critical_conflicts")
        )
        snapshot = HistoricalSnapshot(
            manifest, sessions, bars, actions, memberships, assignments, conflicts, critical
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("snapshot artifact fails typed historical reconstruction") from error
    if canonical_snapshot_bytes(snapshot) != content:
        raise ValueError("snapshot artifact is not canonical")
    return snapshot


def _critical_conflict_payload(value: CriticalInstrumentConflict) -> dict[str, str]:
    payload = {
        "instrument_id": value.instrument_id.value,
        "conflict_id": value.conflict_id.value,
    }
    if value.criticality is ConflictCriticality.NONCRITICAL:
        payload["criticality"] = value.criticality.value
    return payload


def _critical_conflict_from_payload(value: dict[str, Any]) -> CriticalInstrumentConflict:
    criticality = (
        ConflictCriticality(_text(value, "criticality"))
        if "criticality" in value
        else ConflictCriticality.CRITICAL
    )
    return CriticalInstrumentConflict(
        InstrumentId(_text(value, "instrument_id")),
        ConflictId(_text(value, "conflict_id")),
        criticality,
    )


def _timestamp_payload(value: UtcTimestamp) -> str:
    return value.value.isoformat()


def _timestamp(value: str) -> UtcTimestamp:
    return UtcTimestamp(datetime.fromisoformat(value))


def _evidence_payload(
    provenance: NormalizedProvenance, knowledge: KnowledgeTimeline, revision: RevisionMetadata
) -> dict[str, object]:
    return {
        "provenance": _provenance_payload(provenance),
        "knowledge": _knowledge_payload(knowledge),
        "revision": _revision_payload(revision),
    }


def _evidence(
    value: dict[str, Any],
) -> tuple[NormalizedProvenance, KnowledgeTimeline, RevisionMetadata]:
    return (
        _provenance_from_payload(_object(value, "provenance")),
        _knowledge_from_payload(_object(value, "knowledge")),
        _revision_from_payload(_object(value, "revision")),
    )


def _content_payload(value: ContentIdentity) -> dict[str, object]:
    return {
        "algorithm": value.content_hash.algorithm.value,
        "digest": value.content_hash.digest,
        "byte_length": value.byte_length,
    }


def _content_from_payload(value: dict[str, Any]) -> ContentIdentity:
    return ContentIdentity(
        ContentHash(ContentHashAlgorithm(_text(value, "algorithm")), _text(value, "digest")),
        _integer(value, "byte_length"),
    )


def _availability_payload(value: Availability) -> dict[str, object]:
    return {
        "source_available_at": _timestamp_payload(value.source_available_at),
        "source_availability_quality": value.source_availability_quality.value,
        "ingested_at": _timestamp_payload(value.ingested_at),
    }


def _availability_from_payload(value: dict[str, Any]) -> Availability:
    return Availability(
        _timestamp(_text(value, "source_available_at")),
        TimestampQuality(_text(value, "source_availability_quality")),
        _timestamp(_text(value, "ingested_at")),
    )


def _knowledge_payload(value: KnowledgeTimeline) -> dict[str, object]:
    return {
        "availability": _availability_payload(value.availability),
        "parsed_at": _timestamp_payload(value.parsed_at),
        "recorded_at": _timestamp_payload(value.recorded_at),
    }


def _knowledge_from_payload(value: dict[str, Any]) -> KnowledgeTimeline:
    return KnowledgeTimeline(
        _availability_from_payload(_object(value, "availability")),
        _timestamp(_text(value, "parsed_at")),
        _timestamp(_text(value, "recorded_at")),
    )


def _revision_payload(value: RevisionMetadata) -> dict[str, object]:
    return {
        "kind": value.kind.value,
        "version_id": value.version_id.value,
        "predecessor_version_id": value.predecessor_version_id.value
        if value.predecessor_version_id
        else None,
        "revision_available_at": _timestamp_payload(value.revision_available_at),
    }


def _revision_from_payload(value: dict[str, Any]) -> RevisionMetadata:
    predecessor = value.get("predecessor_version_id")
    if predecessor is not None and not isinstance(predecessor, str):
        raise TypeError("predecessor_version_id must be a string or null")
    return RevisionMetadata(
        RevisionKind(_text(value, "kind")),
        VersionRef(_text(value, "version_id")),
        VersionRef(predecessor) if predecessor else None,
        _timestamp(_text(value, "revision_available_at")),
    )


def _quality_payload(value: QualityAssessment) -> dict[str, object]:
    return {
        "status": value.status.value,
        "findings": [
            {"code": finding.code, "severity": finding.severity.value, "detail": finding.detail}
            for finding in value.findings
        ],
    }


def _quality_from_payload(value: dict[str, Any]) -> QualityAssessment:
    return QualityAssessment(
        QualityStatus(_text(value, "status")),
        tuple(
            QualityFinding(
                _text(finding, "code"),
                QualitySeverity(_text(finding, "severity")),
                _text(finding, "detail"),
            )
            for finding in _list(value, "findings")
        ),
    )


def _provenance_payload(value: NormalizedProvenance) -> dict[str, object]:
    return {
        "provenance_id": value.provenance_id.value,
        "schema_version": value.schema_version.value,
        "serialization_version": value.serialization_version.value,
        "normalizer_version": value.normalizer_version.value,
        "raw_artifacts": [
            {
                "artifact_id": item.artifact_id.value,
                "content": _content_payload(item.content),
                "availability": _availability_payload(item.availability),
                "recorded_at": _timestamp_payload(item.recorded_at),
            }
            for item in value.raw_artifacts
        ],
    }


def _provenance_from_payload(value: dict[str, Any]) -> NormalizedProvenance:
    return NormalizedProvenance(
        ProvenanceId(_text(value, "provenance_id")),
        tuple(
            RawArtifactReference(
                RawArtifactId(_text(item, "artifact_id")),
                _content_from_payload(_object(item, "content")),
                _availability_from_payload(_object(item, "availability")),
                _timestamp(_text(item, "recorded_at")),
            )
            for item in _list(value, "raw_artifacts")
        ),
        VersionRef(_text(value, "schema_version")),
        VersionRef(_text(value, "serialization_version")),
        VersionRef(_text(value, "normalizer_version")),
    )


def _instrument_payload(value: InstrumentRef) -> dict[str, str]:
    return {"instrument_id": value.instrument_id.value, "asset_class": value.asset_class.value}


def _instrument_from_payload(value: dict[str, Any]) -> InstrumentRef:
    return InstrumentRef(
        InstrumentId(_text(value, "instrument_id")), AssetClass(_text(value, "asset_class"))
    )


def _manifest_payload(value: HistoricalDatasetManifest) -> dict[str, object]:
    return {
        "manifest_id": value.manifest_id,
        "data_version": value.data_version.value,
        "calendar_version": value.calendar_version.value,
        "source_artifacts": [_content_payload(item) for item in value.source_artifacts],
        "bar_count": value.bar_count,
        "session_count": value.session_count,
        "created_at": _timestamp_payload(value.created_at),
    }


def _manifest_from_payload(value: dict[str, Any]) -> HistoricalDatasetManifest:
    return HistoricalDatasetManifest(
        _text(value, "manifest_id"),
        VersionRef(_text(value, "data_version")),
        VersionRef(_text(value, "calendar_version")),
        tuple(_content_from_payload(item) for item in _list(value, "source_artifacts")),
        _integer(value, "bar_count"),
        _integer(value, "session_count"),
        _timestamp(_text(value, "created_at")),
    )


def _session_payload(value: TradingSession) -> dict[str, object]:
    payload: dict[str, object] = {
        "calendar_id": value.calendar_id,
        "session_date": value.session_date.isoformat(),
        "opens_at": _timestamp_payload(value.opens_at),
        "closes_at": _timestamp_payload(value.closes_at),
        "calendar_version": value.calendar_version.value,
    }
    payload.update(_evidence_payload(value.provenance, value.knowledge, value.revision))
    return payload


def _session_from_payload(value: dict[str, Any]) -> TradingSession:
    provenance, knowledge, revision = _evidence(value)
    return TradingSession(
        _text(value, "calendar_id"),
        date.fromisoformat(_text(value, "session_date")),
        _timestamp(_text(value, "opens_at")),
        _timestamp(_text(value, "closes_at")),
        VersionRef(_text(value, "calendar_version")),
        provenance,
        knowledge,
        revision,
    )


def _bar_payload(value: DailyBar) -> dict[str, object]:
    payload = {
        "instrument": _instrument_payload(value.instrument),
        "session_date": value.session_date.isoformat(),
        "session": _session_payload(value.session),
        "open": str(value.open),
        "high": str(value.high),
        "low": str(value.low),
        "close": str(value.close),
        "volume": value.volume,
        "data_version": value.data_version.value,
        "quality": _quality_payload(value.quality),
        "price_basis": value.price_basis.value,
    }
    payload.update(_evidence_payload(value.provenance, value.knowledge, value.revision))
    return payload


def _bar_from_payload(value: dict[str, Any], sessions: dict[date, TradingSession]) -> DailyBar:
    provenance, knowledge, revision = _evidence(value)
    session_date = date.fromisoformat(_text(value, "session_date"))
    if session_date not in sessions:
        raise ValueError("bar references a missing session")
    embedded_session = _session_from_payload(_object(value, "session"))
    if embedded_session.session_date != session_date or embedded_session != sessions[session_date]:
        raise ValueError("bar embedded session differs from the canonical snapshot session")
    return DailyBar(
        _instrument_from_payload(_object(value, "instrument")),
        embedded_session,
        Decimal(_text(value, "open")),
        Decimal(_text(value, "high")),
        Decimal(_text(value, "low")),
        Decimal(_text(value, "close")),
        _integer(value, "volume"),
        VersionRef(_text(value, "data_version")),
        provenance,
        knowledge,
        revision,
        _quality_from_payload(_object(value, "quality")),
        PriceBasis(_text(value, "price_basis")),
    )


def _action_payload(value: CorporateAction) -> dict[str, object]:
    payload: dict[str, object] = {
        "action_id": value.action_id,
        "instrument": _instrument_payload(value.instrument),
        "effective_session": value.effective_session.isoformat(),
        "kind": value.kind.value,
        "split_ratio": str(value.split_ratio) if value.split_ratio is not None else None,
        "cash_amount": str(value.cash_amount) if value.cash_amount is not None else None,
        "data_version": value.data_version.value,
        "quality": _quality_payload(value.quality),
    }
    payload.update(_evidence_payload(value.provenance, value.knowledge, value.revision))
    return payload


def _action_from_payload(value: dict[str, Any]) -> CorporateAction:
    provenance, knowledge, revision = _evidence(value)
    split = value.get("split_ratio")
    cash = value.get("cash_amount")
    return CorporateAction(
        _text(value, "action_id"),
        _instrument_from_payload(_object(value, "instrument")),
        date.fromisoformat(_text(value, "effective_session")),
        CorporateActionKind(_text(value, "kind")),
        Decimal(split) if isinstance(split, str) else None,
        Decimal(cash) if isinstance(cash, str) else None,
        VersionRef(_text(value, "data_version")),
        provenance,
        knowledge,
        revision,
        _quality_from_payload(_object(value, "quality")),
    )


def _membership_payload(value: UniverseMembership) -> dict[str, object]:
    payload: dict[str, object] = {
        "lineage_id": value.lineage_id.value,
        "universe_id": value.universe_id,
        "instrument": _instrument_payload(value.instrument),
        "effective_from": value.effective_from.isoformat(),
        "effective_until": value.effective_until.isoformat() if value.effective_until else None,
        "data_version": value.data_version.value,
    }
    payload.update(_evidence_payload(value.provenance, value.knowledge, value.revision))
    return payload


def _membership_from_payload(value: dict[str, Any]) -> UniverseMembership:
    provenance, knowledge, revision = _evidence(value)
    effective_until = value.get("effective_until")
    return UniverseMembership(
        UniverseMembershipLineageId(_text(value, "lineage_id")),
        _text(value, "universe_id"),
        _instrument_from_payload(_object(value, "instrument")),
        date.fromisoformat(_text(value, "effective_from")),
        date.fromisoformat(effective_until) if isinstance(effective_until, str) else None,
        VersionRef(_text(value, "data_version")),
        provenance,
        knowledge,
        revision,
    )


def _metadata_payload(value: IdentityAssignmentMetadata) -> dict[str, object]:
    payload: dict[str, object] = {"assignment_id": value.assignment_id.value}
    payload.update(_evidence_payload(value.provenance, value.knowledge, value.revision))
    return payload


def _metadata_from_payload(value: dict[str, Any]) -> IdentityAssignmentMetadata:
    provenance, knowledge, revision = _evidence(value)
    return IdentityAssignmentMetadata(
        IdentityAssignmentId(_text(value, "assignment_id")), provenance, knowledge, revision
    )


def _range_payload(value: EffectiveTimeRange) -> dict[str, str | None]:
    return {
        "from": _timestamp_payload(value.effective_from),
        "until": _timestamp_payload(value.effective_until) if value.effective_until else None,
    }


def _range_from_payload(value: dict[str, Any]) -> EffectiveTimeRange:
    until = value.get("until")
    return EffectiveTimeRange(
        _timestamp(_text(value, "from")), _timestamp(until) if isinstance(until, str) else None
    )


def _assignment_payload(value: ListingAssignment | SymbolAssignment) -> dict[str, object]:
    if isinstance(value, ListingAssignment):
        return {
            "type": "listing",
            "instrument_id": value.instrument_id.value,
            "listing_id": value.listing_id.value,
            "effective_time": _range_payload(value.effective_time),
            "metadata": _metadata_payload(value.metadata),
        }
    return {
        "type": "symbol",
        "listing_id": value.listing_id.value,
        "symbol": value.symbol,
        "effective_time": _range_payload(value.effective_time),
        "metadata": _metadata_payload(value.metadata),
    }


def _assignment_sort_key(value: ListingAssignment | SymbolAssignment) -> tuple[str, str, str]:
    """Retain metadata ordering while resolving ties with the complete discriminated payload."""
    payload = json.dumps(
        _assignment_payload(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return (
        value.metadata.assignment_id.value,
        value.metadata.revision.version_id.value,
        payload,
    )


def _assignment_from_payload(value: dict[str, Any]) -> ListingAssignment | SymbolAssignment:
    metadata = _metadata_from_payload(_object(value, "metadata"))
    effective_time = _range_from_payload(_object(value, "effective_time"))
    if _text(value, "type") == "listing":
        return ListingAssignment(
            InstrumentId(_text(value, "instrument_id")),
            ListingId(_text(value, "listing_id")),
            effective_time,
            metadata,
        )
    if _text(value, "type") == "symbol":
        return SymbolAssignment(
            ListingId(_text(value, "listing_id")), _text(value, "symbol"), effective_time, metadata
        )
    raise ValueError("unsupported identity assignment type")


def _conflict_payload(value: ObservationConflict) -> dict[str, object]:
    payload: dict[str, object] = {
        "conflict_id": value.conflict_id.value,
        "affected_instrument_ids": [
            instrument_id.value for instrument_id in value.affected_instrument_ids
        ],
        "status": value.status.value,
        "detail": value.detail,
        "resolution_note": value.resolution_note,
        "evidence": [
            {
                "observation_id": item.observation_id.value,
                "lineage_id": item.lineage_id.value,
                "version_id": item.version_id.value,
                "knowledge": _knowledge_payload(item.knowledge),
                "revision": _revision_payload(item.revision),
            }
            for item in value.evidence
        ],
    }
    payload.update(
        {
            "knowledge": _knowledge_payload(value.knowledge),
            "revision": _revision_payload(value.revision),
        }
    )
    return payload


def _conflict_from_payload(value: dict[str, Any]) -> ObservationConflict:
    evidence = tuple(
        ObservationConflictEvidence(
            NormalizedObservationId(_text(item, "observation_id")),
            ObservationLineageId(_text(item, "lineage_id")),
            VersionRef(_text(item, "version_id")),
            _knowledge_from_payload(_object(item, "knowledge")),
            _revision_from_payload(_object(item, "revision")),
        )
        for item in _list(value, "evidence")
    )
    resolution_note = value.get("resolution_note")
    return ObservationConflict(
        ConflictId(_text(value, "conflict_id")),
        evidence,
        ConflictStatus(_text(value, "status")),
        _text(value, "detail"),
        _knowledge_from_payload(_object(value, "knowledge")),
        _revision_from_payload(_object(value, "revision")),
        tuple(
            InstrumentId(instrument_id)
            for instrument_id in _text_list(value, "affected_instrument_ids")
        ),
        resolution_note if isinstance(resolution_note, str) else None,
    )


def _object(value: dict[str, Any], key: str) -> dict[str, Any]:
    result = value[key]
    if not isinstance(result, dict):
        raise TypeError(f"{key} must be an object")
    return result


def _list(value: dict[str, Any], key: str) -> list[dict[str, Any]]:
    result = value[key]
    if not isinstance(result, list) or not all(isinstance(item, dict) for item in result):
        raise TypeError(f"{key} must be a list of objects")
    return result


def _text_list(value: dict[str, Any], key: str) -> list[str]:
    result = value[key]
    if not isinstance(result, list) or not all(isinstance(item, str) for item in result):
        raise TypeError(f"{key} must be a list of strings")
    return result


def _text(value: dict[str, Any], key: str) -> str:
    result = value[key]
    if not isinstance(result, str):
        raise TypeError(f"{key} must be a string")
    return result


def _integer(value: dict[str, Any], key: str) -> int:
    """Reject JSON booleans, numeric strings, and floats at authoritative integer boundaries."""
    result = value[key]
    if not isinstance(result, int) or isinstance(result, bool):
        raise TypeError(f"{key} must be an integer")
    return result
