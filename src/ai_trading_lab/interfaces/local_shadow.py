"""Replay local synthetic earnings events and write a report and JSONL journals."""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from ai_trading_lab.adapters.storage.jsonl_research import (
    JsonlJournalStore,
    JsonlRecommendationStore,
)
from ai_trading_lab.application.local_shadow import (
    LocalShadowReport,
    LocalShadowRunRequest,
    ShadowCandidateReport,
    run_local_shadow,
)
from ai_trading_lab.domain.temporal import UtcTimestamp


def main(arguments: list[str] | None = None) -> int:
    """Run the offline replay and print its JSON report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixture",
        type=Path,
        required=True,
        help="Directory containing the synthetic earnings XML fixtures.",
    )
    parser.add_argument(
        "--recommendations-out",
        type=Path,
        required=True,
        help="Local JSONL path for persisted research recommendations.",
    )
    parser.add_argument(
        "--journals-out",
        type=Path,
        required=True,
        help="Local JSONL path for persisted research journal entries.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Optional local path for the same canonical JSON report; stdout is always emitted.",
    )
    parsed = parser.parse_args(arguments)
    report = run_local_fixture(
        parsed.fixture,
        parsed.recommendations_out,
        parsed.journals_out,
    )
    canonical = canonical_json(report_payload(report))
    if parsed.output is not None:
        parsed.output.write_text(canonical + "\n", encoding="utf-8")
    print(canonical)
    return 0


def run_local_fixture(
    fixture_directory: Path,
    recommendations_path: Path,
    journals_path: Path,
) -> LocalShadowReport:
    """Wire JSONL stores to the trading-disabled local shadow application service."""
    request = LocalShadowRunRequest(
        fixture_directory=fixture_directory,
        recommendations_path=recommendations_path,
        journals_path=journals_path,
        trading_enabled=False,
    )
    recommendation_store = JsonlRecommendationStore(recommendations_path)
    journal_store = JsonlJournalStore(journals_path)
    return run_local_shadow(request, recommendation_store, journal_store)


def report_payload(report: LocalShadowReport) -> dict[str, Any]:
    """Return a JSON-serializable canonical projection of *report*."""
    if not isinstance(report, LocalShadowReport):
        raise TypeError("report must be a LocalShadowReport")
    return {
        "as_of": report.as_of,
        "candidates": [_candidate_payload(candidate) for candidate in report.candidates],
        "fixture_directory": report.fixture_directory,
        "journal_entry_count": report.journal_entry_count,
        "journals_path": report.journals_path,
        "ranking_policy_id": report.ranking_policy_id,
        "ranking_policy_version": report.ranking_policy_version,
        "recommendation_count": report.recommendation_count,
        "recommendations_path": report.recommendations_path,
        "requirement_id": report.requirement_id,
        "surface": report.surface,
        "trading_enabled": report.trading_enabled,
    }


def canonical_json(payload: dict[str, Any]) -> str:
    """Serialize nested standard-library values deterministically for reviewed fixture output."""
    if not isinstance(payload, dict):
        raise TypeError("payload must be a dictionary")
    return json.dumps(
        payload,
        default=_json_default,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )


def _candidate_payload(candidate: ShadowCandidateReport) -> dict[str, Any]:
    return {
        "abstention_reason": candidate.abstention_reason,
        "action": candidate.action,
        "candidate_id": candidate.candidate_id,
        "exclusion_reason": candidate.exclusion_reason,
        "fixture_name": candidate.fixture_name,
        "included": candidate.included,
        "instrument_id": candidate.instrument_id,
        "quality_warnings": list(candidate.quality_warnings),
        "rank": candidate.rank,
        "reaction_state": candidate.reaction_state,
        "recommendation_id": candidate.recommendation_id,
        "symbol": candidate.symbol,
    }


def _json_default(value: object) -> object:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UtcTimestamp):
        return value.value.isoformat()
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"unsupported canonical JSON value: {type(value).__name__}")


if __name__ == "__main__":
    raise SystemExit(main())
