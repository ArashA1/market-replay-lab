"""Tests for append-only JSONL recommendation and journal research stores."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from ai_trading_lab.adapters.storage.jsonl_research import (
    JsonlJournalStore,
    JsonlRecommendationStore,
    journal_record,
    recommendation_record,
)
from ai_trading_lab.application.local_shadow import (
    LocalShadowReport,
    LocalShadowRunRequest,
    run_local_shadow,
)
from ai_trading_lab.application.ports.journals import JournalStore
from ai_trading_lab.application.ports.recommendations import RecommendationStore
from ai_trading_lab.domain.identifiers import JournalEntryId, RecommendationId
from ai_trading_lab.domain.journals import JournalEntry, JournalEventKind
from ai_trading_lab.domain.temporal import UtcTimestamp

FIXTURE_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "milestone5"


def _timestamp(hour: int = 8) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 8, 8, hour, tzinfo=UTC))


def _run_shadow(
    tmp_path: Path,
) -> tuple[LocalShadowReport, JsonlRecommendationStore, JsonlJournalStore]:
    recommendation_store = JsonlRecommendationStore(tmp_path / "recommendations.jsonl")
    journal_store = JsonlJournalStore(tmp_path / "journals.jsonl")
    report = run_local_shadow(
        LocalShadowRunRequest(
            fixture_directory=FIXTURE_ROOT,
            recommendations_path=tmp_path / "recommendations.jsonl",
            journals_path=tmp_path / "journals.jsonl",
            trading_enabled=False,
        ),
        recommendation_store,
        journal_store,
    )
    return report, recommendation_store, journal_store


def test_jsonl_stores_satisfy_application_ports(tmp_path: Path) -> None:
    recommendation_store = JsonlRecommendationStore(tmp_path / "recommendations.jsonl")
    journal_store = JsonlJournalStore(tmp_path / "journals.jsonl")
    assert isinstance(recommendation_store, RecommendationStore)
    assert isinstance(journal_store, JournalStore)


def test_recommendation_store_persists_canonical_audit_and_returns_live_object(
    tmp_path: Path,
) -> None:
    report, recommendation_store, _journal_store = _run_shadow(tmp_path)
    positive = next(
        candidate
        for candidate in report.candidates
        if candidate.fixture_name == "positive-earnings.xml"
    )
    recommendation_id = RecommendationId(positive.recommendation_id)
    loaded = recommendation_store.get(recommendation_id)
    assert loaded is not None
    assert loaded.id == recommendation_id
    assert loaded.action.value == "LONG"

    records = recommendation_store.list_records()
    assert len(records) == 3
    encoded = (tmp_path / "recommendations.jsonl").read_text(encoding="utf-8")
    assert encoded.endswith("\n")
    assert encoded.count("\n") == 3
    positive_record = next(
        record for record in records if record["id"] == positive.recommendation_id
    )
    assert positive_record["kind"] == "recommendation"
    assert positive_record["schema_version"] == 1
    data = positive_record["data"]
    assert isinstance(data, dict)
    assert data["trading_enabled"] is False
    assert data["action"] == "LONG"
    assert recommendation_record(loaded) == positive_record


def test_journal_store_round_trips_from_disk(tmp_path: Path) -> None:
    report, _recommendation_store, journal_store = _run_shadow(tmp_path)
    first_entries = tuple(journal_store.list_entries())
    assert len(first_entries) == 3
    reopened = JsonlJournalStore(tmp_path / "journals.jsonl")
    reloaded = tuple(reopened.list_entries())
    assert reloaded == first_entries
    kinds = {entry.event_kind for entry in reloaded}
    assert kinds == {JournalEventKind.RECOMMENDATION, JournalEventKind.ABSTENTION}
    encoded = (tmp_path / "journals.jsonl").read_text(encoding="utf-8")
    assert encoded.endswith("\n")
    assert '"trading_enabled":false' in encoded.replace(" ", "")
    assert journal_record(reloaded[0])["kind"] == "journal"
    assert report.journal_entry_count == 3


def test_jsonl_store_rejects_duplicate_identities_and_unterminated_tails(tmp_path: Path) -> None:
    report, recommendation_store, journal_store = _run_shadow(tmp_path)
    recommendation_id = RecommendationId(report.candidates[0].recommendation_id)
    existing = recommendation_store.get(recommendation_id)
    assert existing is not None
    with pytest.raises(ValueError, match="already persisted"):
        recommendation_store.save(existing)

    existing_journal = next(iter(journal_store.list_entries()))
    with pytest.raises(ValueError, match="already persisted"):
        journal_store.append(existing_journal)

    broken = tmp_path / "broken.jsonl"
    broken.write_bytes(b'{"schema_version":1,"kind":"journal","id":"x","data":{')
    with pytest.raises(ValueError, match="unterminated"):
        JsonlJournalStore(broken)

    with pytest.raises(ValueError, match="unterminated"):
        JsonlRecommendationStore(broken)


def test_journal_store_rejects_trading_enabled_records(tmp_path: Path) -> None:
    path = tmp_path / "journals.jsonl"
    store = JsonlJournalStore(path)
    store.append(
        JournalEntry(
            id=JournalEntryId("journal-manual"),
            event_kind=JournalEventKind.ABSTENTION,
            subject_id=RecommendationId("shadow-manual"),
            occurred_at=_timestamp(8),
            recorded_at=_timestamp(8),
        )
    )
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace('"trading_enabled":false', '"trading_enabled":true'), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="trading_enabled=False"):
        JsonlJournalStore(path)
