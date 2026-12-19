"""Run the local Milestone 3 historical research fixture without contacting a provider."""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from ai_trading_lab.adapters.storage.duckdb_historical import ImmutableParquetArtifactCatalog
from ai_trading_lab.application.historical_fixtures import (
    FixtureHistoricalSource,
    build_synthetic_fixture_set,
    load_legal_static_sample,
)
from ai_trading_lab.application.historical_research import (
    run_five_session_baseline_backtest,
    scan_momentum_relative_volume,
)
from ai_trading_lab.domain.data import PointInTimeQuery
from ai_trading_lab.domain.temporal import UtcTimestamp


def main(arguments: list[str] | None = None) -> int:
    """Emit a canonical, local-only research report for the retained M3 fixture directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixture",
        type=Path,
        required=True,
        help="Fixture directory containing the locally retained raw/AAPL.csv and raw/SPY.csv files.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Optional local path for the same canonical JSON report; stdout is always emitted.",
    )
    parsed = parser.parse_args(arguments)
    report = run_local_fixture(parsed.fixture)
    canonical = canonical_json(report)
    if parsed.output is not None:
        parsed.output.write_text(canonical + "\n", encoding="utf-8")
    print(canonical)
    return 0


def run_local_fixture(fixture_directory: Path) -> dict[str, Any]:
    """Load local legal originals, run the synthetic regression fixture, and return audit data."""
    if not isinstance(fixture_directory, Path):
        raise TypeError("fixture_directory must be a pathlib.Path")
    synthetic = build_synthetic_fixture_set()
    source = FixtureHistoricalSource(synthetic.snapshot)
    snapshot = source.historical_snapshot()
    legal_sample = load_legal_static_sample(fixture_directory / "raw")
    query = PointInTimeQuery(synthetic.query, synthetic.sessions[-1].closes_at)
    scan = scan_momentum_relative_volume(
        snapshot=snapshot, query=query, as_of_session=synthetic.sessions[-1].session_date
    )
    backtest = run_five_session_baseline_backtest(snapshot=snapshot, query=query)
    with TemporaryDirectory() as temporary_directory:
        temporary_root = Path(temporary_directory)
        catalog = ImmutableParquetArtifactCatalog(
            temporary_root / "catalog.duckdb", temporary_root / "artifacts"
        )
        try:
            artifact = catalog.write_snapshot(snapshot)
            catalog.read_snapshot(artifact)
        finally:
            catalog.close()
    return {
        "backtest": {
            "aggregate_status": backtest.result.aggregate_status.value,
            "benchmark_gross_return": backtest.result.benchmark_gross_return,
            "benchmark_net_return": backtest.result.benchmark_return,
            "benchmark_entry_count": backtest.result.benchmark_entry_count,
            "benchmark_trade_count": backtest.result.benchmark_trade_count,
            "benchmark_turnover": backtest.result.benchmark_turnover,
            "benchmark_unexited_entry_cost": backtest.result.benchmark_unexited_entry_cost,
            "benchmark_unexited_entry_notional": backtest.result.benchmark_unexited_entry_notional,
            "benchmark_unexited_position_count": backtest.result.benchmark_unexited_position_count,
            "cost_model_version": backtest.result.cost_model_version.value,
            "configuration": backtest.result.configuration,
            "experimental_label": backtest.result.experimental_label,
            "exclusions": backtest.result.exclusions,
            "fill_audit": [
                {
                    "at": fill.at,
                    "cash_dividend": fill.cash_dividend,
                    "instrument_id": fill.instrument_id.value,
                    "price": fill.price,
                    "reason": fill.reason,
                    "session_date": fill.session_date,
                    "side": fill.side,
                    "status": fill.status,
                }
                for fill in backtest.fills
            ],
            "fill_count": backtest.result.fill_count,
            "gross_return": backtest.result.gross_return,
            "hit_rate": backtest.result.hit_rate,
            "max_drawdown": backtest.result.max_drawdown,
            "quality_warnings": backtest.result.quality_warnings,
            "scanner_version": backtest.result.scanner_version.value,
            "skipped_fill_count": backtest.result.skipped_fill_count,
            "snapshot_digest": backtest.result.snapshot_digest,
            "strategy_net_return": backtest.result.strategy_return,
            "strategy_entry_count": backtest.result.strategy_entry_count,
            "trade_count": backtest.result.trade_count,
            "turnover": backtest.result.turnover,
            "strategy_unexited_entry_cost": backtest.result.strategy_unexited_entry_cost,
            "strategy_unexited_entry_notional": backtest.result.strategy_unexited_entry_notional,
            "strategy_unexited_position_count": backtest.result.strategy_unexited_position_count,
            "warnings": backtest.result.warnings,
        },
        "generated_artifact": {
            "parquet_sha256": artifact.content.content_hash.digest,
            "row_count": artifact.row_count,
            "schema_version": artifact.schema_version.value,
        },
        "legal_static_sample": {
            "bar_count": len(legal_sample.bars),
            "manifest_digest": legal_sample.manifest.digest,
            "raw_sha256": [
                artifact.content.content_hash.digest for artifact in legal_sample.raw_artifacts
            ],
            "session_count": len(legal_sample.sessions),
            "research_eligible": False,
            "price_basis": "adjustment_status_unverified",
        },
        "scanner": {
            "as_of_session": scan.as_of_session,
            "candidates": [
                {
                    "instrument_id": candidate.instrument.instrument_id.value,
                    "eligibility": candidate.eligibility,
                    "momentum": candidate.momentum,
                    "quality_status": candidate.quality_status.value,
                    "rank": candidate.rank,
                    "relative_volume": candidate.relative_volume,
                    "scanner_version": candidate.scanner_version.value,
                    "symbol": candidate.symbol,
                    "trailing_median_dollar_volume": candidate.trailing_median_dollar_volume,
                }
                for candidate in scan.candidates
            ],
            "exclusions": [
                {
                    "instrument_id": exclusion.instrument_id.value,
                    "quality_status": (
                        exclusion.quality_status.value
                        if exclusion.quality_status is not None
                        else None
                    ),
                    "reason": exclusion.reason,
                }
                for exclusion in scan.exclusions
            ],
            "scanner_version": scan.scanner_version.value,
            "configuration": scan.configuration,
            "effective_at": scan.effective_at,
            "quality_warnings": scan.quality_warnings,
            "snapshot_digest": scan.snapshot_digest,
        },
        "synthetic_fixture": {
            "bar_count": len(synthetic.bars),
            "manifest_digest": synthetic.manifest.digest,
            "session_count": len(synthetic.sessions),
            "synthetic": True,
        },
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
