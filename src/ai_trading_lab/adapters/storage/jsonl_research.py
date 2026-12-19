"""Append-only local JSONL persistence for research recommendations and journals.

Records follow the existing canonical JSONL convention: one UTF-8 object per newline-terminated
line with ``schema_version``, ``kind``, ``id``, and ``data``.  Recommendation files store an
explainable audit projection plus an in-process domain object.  Journal files round-trip the
immutable ``JournalEntry`` contract.  Neither adapter performs network I/O.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from ai_trading_lab.domain.identifiers import (
    ExperimentId,
    JournalEntryId,
    RecommendationId,
    TradeProposalId,
)
from ai_trading_lab.domain.journals import JournalEntry, JournalEventKind, JournalSubjectId
from ai_trading_lab.domain.recommendations import Recommendation
from ai_trading_lab.domain.temporal import UtcTimestamp

_SCHEMA_VERSION = 1
_RECOMMENDATION_KIND = "recommendation"
_JOURNAL_KIND = "journal"
_TRADING_ENABLED = False


def canonical_jsonl_bytes(payload: Mapping[str, object]) -> bytes:
    """Serialize one JSONL record as canonical ASCII JSON without a trailing newline."""
    if not isinstance(payload, Mapping):
        raise TypeError("payload must be a mapping")
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")


def recommendation_record(recommendation: Recommendation) -> dict[str, object]:
    """Return the durable audit projection for one research recommendation."""
    if not isinstance(recommendation, Recommendation):
        raise TypeError("recommendation must be a Recommendation")
    return {
        "schema_version": _SCHEMA_VERSION,
        "kind": _RECOMMENDATION_KIND,
        "id": recommendation.id.value,
        "data": {
            "abstention_reason": (
                None
                if recommendation.abstention_reason is None
                else recommendation.abstention_reason.value
            ),
            "action": recommendation.action.value,
            "cost_assumption_version": recommendation.cost_assumption_version.value,
            "data_snapshot_id": recommendation.data_snapshot.snapshot_id.value,
            "decision_at": _timestamp_payload(recommendation.decision_at),
            "decision_horizon": recommendation.decision_horizon.value,
            "horizon": recommendation.horizon.value,
            "instrument_id": recommendation.instrument.instrument_id.value,
            "missing_information": list(recommendation.missing_information),
            "quality_warnings": list(recommendation.quality_warnings),
            "rationale": recommendation.rationale,
            "score_components": [
                {
                    "dimension": score.dimension.value,
                    "methodology_version": score.methodology_version.value,
                    "value": str(score.value),
                }
                for score in recommendation.scorecard.scores
            ],
            "strategy_id": recommendation.strategy.strategy_id.value,
            "strategy_version": recommendation.strategy.version.value,
            "trading_enabled": _TRADING_ENABLED,
            "valid_from": _timestamp_payload(recommendation.validity.valid_from),
            "valid_until": _timestamp_payload(recommendation.validity.expires_at),
        },
    }


def journal_record(entry: JournalEntry) -> dict[str, object]:
    """Return the durable JSONL projection for one journal entry."""
    if not isinstance(entry, JournalEntry):
        raise TypeError("entry must be a JournalEntry")
    return {
        "schema_version": _SCHEMA_VERSION,
        "kind": _JOURNAL_KIND,
        "id": entry.id.value,
        "data": {
            "event_kind": entry.event_kind.value,
            "occurred_at": _timestamp_payload(entry.occurred_at),
            "recorded_at": _timestamp_payload(entry.recorded_at),
            "subject_id": entry.subject_id.value,
            "trading_enabled": _TRADING_ENABLED,
        },
    }


class JsonlRecommendationStore:
    """Persist recommendation audit lines and retrieve in-process recommendation objects."""

    def __init__(self, path: Path) -> None:
        self._path = _require_log_path(path)
        self._lock_path = self._path.with_name(f"{self._path.name}.append.lock")
        self._objects: dict[RecommendationId, Recommendation] = {}
        self._records: dict[str, dict[str, object]] = {}
        with _append_lock(self._lock_path, self._path.parent):
            self._reload_existing()

    def save(self, recommendation: Recommendation) -> None:
        """Append one recommendation audit line; duplicate identities fail closed."""
        if not isinstance(recommendation, Recommendation):
            raise TypeError("recommendation must be a Recommendation")
        record = recommendation_record(recommendation)
        with _append_lock(self._lock_path, self._path.parent):
            self._reload_existing()
            identity = recommendation.id.value
            if identity in self._records:
                raise ValueError(f"recommendation identity already persisted: {identity}")
            _append_record(self._path, record)
            self._records[identity] = record
            self._objects[recommendation.id] = recommendation

    def get(self, recommendation_id: RecommendationId) -> Recommendation | None:
        """Return the in-process recommendation, or ``None`` when it is absent."""
        if not isinstance(recommendation_id, RecommendationId):
            raise TypeError("recommendation_id must be a RecommendationId")
        return self._objects.get(recommendation_id)

    def list_records(self) -> tuple[dict[str, object], ...]:
        """Return persisted recommendation audit projections in file order."""
        with _append_lock(self._lock_path, self._path.parent):
            self._reload_existing()
            return tuple(self._records[key] for key in self._records)

    def _reload_existing(self) -> None:
        records: dict[str, dict[str, object]] = {}
        for payload in _read_jsonl_objects(self._path):
            record = _require_record(payload, _RECOMMENDATION_KIND)
            identity = str(record["id"])
            if identity in records:
                raise ValueError(f"recommendation log repeats identity: {identity}")
            data = record["data"]
            if not isinstance(data, dict) or data.get("trading_enabled") is not _TRADING_ENABLED:
                raise ValueError("recommendation records must retain trading_enabled=False")
            records[identity] = record
        self._records = records
        live_ids = {item.value for item in self._objects}
        self._objects = {
            recommendation_id: recommendation
            for recommendation_id, recommendation in self._objects.items()
            if recommendation_id.value in records
        }
        missing_live = live_ids - set(self._records)
        if missing_live:
            raise ValueError("in-process recommendations are missing from the durable log")


class JsonlJournalStore:
    """Append-only JSONL journal that round-trips immutable journal entries."""

    def __init__(self, path: Path) -> None:
        self._path = _require_log_path(path)
        self._lock_path = self._path.with_name(f"{self._path.name}.append.lock")
        self._entries: list[JournalEntry] = []
        with _append_lock(self._lock_path, self._path.parent):
            self._reload_existing()

    def append(self, entry: JournalEntry) -> None:
        """Append *entry*; duplicate identities fail closed."""
        if not isinstance(entry, JournalEntry):
            raise TypeError("entry must be a JournalEntry")
        record = journal_record(entry)
        with _append_lock(self._lock_path, self._path.parent):
            self._reload_existing()
            identity = entry.id.value
            if any(existing.id.value == identity for existing in self._entries):
                raise ValueError(f"journal identity already persisted: {identity}")
            _append_record(self._path, record)
            self._entries.append(entry)

    def list_entries(self) -> Sequence[JournalEntry]:
        """Return journal entries in persistence order."""
        with _append_lock(self._lock_path, self._path.parent):
            self._reload_existing()
            return tuple(self._entries)

    def _reload_existing(self) -> None:
        entries: list[JournalEntry] = []
        seen: set[str] = set()
        for payload in _read_jsonl_objects(self._path):
            record = _require_record(payload, _JOURNAL_KIND)
            identity = str(record["id"])
            if identity in seen:
                raise ValueError(f"journal log repeats identity: {identity}")
            seen.add(identity)
            entries.append(_journal_entry_from_record(record))
        self._entries = entries


def _require_log_path(path: Path) -> Path:
    if not isinstance(path, Path):
        raise TypeError("path must be a pathlib.Path")
    return path.resolve(strict=False)


def _timestamp_payload(value: UtcTimestamp) -> str:
    return value.value.isoformat()


def _timestamp(value: object) -> UtcTimestamp:
    if not isinstance(value, str) or not value.strip():
        raise TypeError("timestamp must be an ISO-8601 string")
    return UtcTimestamp(datetime.fromisoformat(value))


def _require_record(payload: object, expected_kind: str) -> dict[str, object]:
    if not isinstance(payload, dict):
        raise TypeError("JSONL record must be an object")
    required = {"schema_version", "kind", "id", "data"}
    if set(payload) != required:
        raise ValueError("JSONL record must contain exactly schema_version, kind, id, and data")
    if payload["schema_version"] != _SCHEMA_VERSION:
        raise ValueError("JSONL record has an unsupported schema version")
    if payload["kind"] != expected_kind:
        raise ValueError(f"JSONL record kind must be {expected_kind}")
    identity = payload["id"]
    data = payload["data"]
    if not isinstance(identity, str) or not identity.strip() or identity != identity.strip():
        raise ValueError("JSONL record id must be non-empty text")
    if not isinstance(data, dict):
        raise TypeError("JSONL record data must be an object")
    return payload


def _journal_entry_from_record(record: dict[str, object]) -> JournalEntry:
    data = record["data"]
    if not isinstance(data, dict):
        raise TypeError("journal data must be an object")
    if data.get("trading_enabled") is not _TRADING_ENABLED:
        raise ValueError("journal records must retain trading_enabled=False")
    event_kind = JournalEventKind(_require_text(data.get("event_kind"), "event_kind"))
    return JournalEntry(
        id=JournalEntryId(_require_text(record.get("id"), "id")),
        event_kind=event_kind,
        subject_id=_subject_id(event_kind, _require_text(data.get("subject_id"), "subject_id")),
        occurred_at=_timestamp(data.get("occurred_at")),
        recorded_at=_timestamp(data.get("recorded_at")),
    )


def _subject_id(event_kind: JournalEventKind, value: str) -> JournalSubjectId:
    if event_kind is JournalEventKind.EXPERIMENT:
        return ExperimentId(value)
    if event_kind in {JournalEventKind.RECOMMENDATION, JournalEventKind.ABSTENTION}:
        return RecommendationId(value)
    return TradeProposalId(value)


def _require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field} must be non-empty text")
    return value


def _reject_unterminated_nonempty_tail(path: Path) -> None:
    if not path.exists():
        return
    if not path.is_file():
        raise ValueError("JSONL path must be a regular file")
    contents = path.read_bytes()
    if contents and not contents.endswith(b"\n"):
        raise ValueError("JSONL log has an unterminated nonempty tail")


def _read_jsonl_objects(path: Path) -> tuple[dict[str, Any], ...]:
    _reject_unterminated_nonempty_tail(path)
    if not path.exists():
        return ()
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line:
            raise ValueError("JSONL log must not contain a blank line")
        payload = json.loads(line)
        if not isinstance(payload, dict):
            raise TypeError("JSONL record must be an object")
        records.append(payload)
    return tuple(records)


def _append_record(path: Path, record: Mapping[str, object]) -> None:
    _reject_unterminated_nonempty_tail(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = canonical_jsonl_bytes(record) + b"\n"
    with path.open("ab") as handle:
        handle.write(encoded)
        handle.flush()
        os.fsync(handle.fileno())


@contextmanager
def _append_lock(lock_path: Path, directory: Path) -> Iterator[None]:
    directory.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as error:
        raise RuntimeError(
            "JSONL store is already locked by another process or an unresolved prior writer"
        ) from error
    except OSError as error:
        raise RuntimeError(
            "JSONL append requires portable exclusive local-filesystem lock support"
        ) from error
    try:
        yield
    finally:
        try:
            os.close(descriptor)
        finally:
            try:
                lock_path.unlink()
            except FileNotFoundError as error:
                raise RuntimeError("JSONL append lock disappeared before release") from error
