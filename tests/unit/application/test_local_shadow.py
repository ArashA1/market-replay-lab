"""Unit tests for the trading-disabled local synthetic shadow application service."""

from __future__ import annotations

from pathlib import Path

import pytest

from ai_trading_lab.adapters.storage.jsonl_research import (
    JsonlJournalStore,
    JsonlRecommendationStore,
)
from ai_trading_lab.application.local_shadow import (
    LocalShadowReport,
    LocalShadowRunRequest,
    run_local_shadow,
)
from ai_trading_lab.domain.identifiers import RecommendationId
from ai_trading_lab.domain.recommendations import AbstentionReason, RecommendationAction

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_ROOT = ROOT / "fixtures" / "milestone5"


def _run_shadow(
    tmp_path: Path, fixture_directory: Path = FIXTURE_ROOT
) -> tuple[LocalShadowReport, JsonlRecommendationStore, JsonlJournalStore]:
    recommendation_store = JsonlRecommendationStore(tmp_path / "recommendations.jsonl")
    journal_store = JsonlJournalStore(tmp_path / "journals.jsonl")
    report = run_local_shadow(
        LocalShadowRunRequest(
            fixture_directory=fixture_directory,
            recommendations_path=tmp_path / "recommendations.jsonl",
            journals_path=tmp_path / "journals.jsonl",
            trading_enabled=False,
        ),
        recommendation_store,
        journal_store,
    )
    return report, recommendation_store, journal_store


def test_local_shadow_composes_ranking_and_abstention_on_m5_fixtures(tmp_path: Path) -> None:
    report, recommendation_store, journal_store = _run_shadow(tmp_path)

    assert report.requirement_id == "REQ-SHADOW-001"
    assert report.trading_enabled is False
    assert report.surface == "local-controlled-data-shadow"
    assert report.recommendation_count == 3
    assert report.journal_entry_count == 3
    assert tuple(candidate.fixture_name for candidate in report.candidates) == (
        "mixed-earnings.xml",
        "negative-earnings.xml",
        "positive-earnings.xml",
    )

    by_name = {candidate.fixture_name: candidate for candidate in report.candidates}
    mixed = by_name["mixed-earnings.xml"]
    negative = by_name["negative-earnings.xml"]
    positive = by_name["positive-earnings.xml"]

    assert mixed.symbol == "EQB"
    assert mixed.action == RecommendationAction.WAIT.value
    assert mixed.abstention_reason == AbstentionReason.UNRESOLVED_REACTION.value
    assert mixed.included is False
    assert mixed.rank is None
    assert mixed.exclusion_reason == "recommendation_abstains"
    assert mixed.reaction_state == "candidate"

    assert negative.symbol == "EQG"
    assert negative.action == RecommendationAction.NO_TRADE.value
    assert negative.abstention_reason == AbstentionReason.OTHER.value
    assert negative.included is False
    assert negative.exclusion_reason == "recommendation_abstains"
    assert negative.reaction_state == "invalidated"

    assert positive.symbol == "EQA"
    assert positive.action == RecommendationAction.LONG.value
    assert positive.abstention_reason is None
    assert positive.included is True
    assert positive.rank == 1
    assert positive.exclusion_reason is None
    assert positive.reaction_state == "confirmed"

    loaded = recommendation_store.get(RecommendationId(positive.recommendation_id))
    assert loaded is not None
    assert loaded.action is RecommendationAction.LONG
    entries = tuple(journal_store.list_entries())
    assert {entry.event_kind.value for entry in entries} == {"recommendation", "abstention"}


def test_local_shadow_rejects_trading_enabled_and_non_m5_fixtures(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="trading_enabled=False"):
        LocalShadowRunRequest(
            fixture_directory=FIXTURE_ROOT,
            recommendations_path=tmp_path / "recommendations.jsonl",
            journals_path=tmp_path / "journals.jsonl",
            trading_enabled=True,
        )

    extra = tmp_path / "fixtures"
    extra.mkdir()
    for name in ("mixed-earnings.xml", "negative-earnings.xml", "positive-earnings.xml"):
        (extra / name).write_bytes((FIXTURE_ROOT / name).read_bytes())
    (extra / "other-earnings.xml").write_bytes(b"<r/>")
    with pytest.raises(ValueError, match="Milestone 5 synthetic earnings"):
        _run_shadow(tmp_path / "out", extra)

    missing = tmp_path / "missing"
    missing.mkdir()
    (missing / "positive-earnings.xml").write_bytes(
        (FIXTURE_ROOT / "positive-earnings.xml").read_bytes()
    )
    with pytest.raises(ValueError, match="Milestone 5 synthetic earnings"):
        _run_shadow(tmp_path / "out-missing", missing)
