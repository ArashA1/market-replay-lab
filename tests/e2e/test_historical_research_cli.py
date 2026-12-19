"""End-to-end local-only canonical JSON fixture command tests."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

from ai_trading_lab.interfaces.historical_research import canonical_json, run_local_fixture

ROOT = Path(__file__).parents[2]
FIXTURE_ROOT = ROOT / "tests" / "fixtures" / "milestone3"
GOLDEN = FIXTURE_ROOT / "golden-report.json"
PARQUET_SCHEMA_VERSION = "m3-historical-snapshot-parquet-v3"


def _read_reviewed_golden_report() -> dict[str, Any]:
    golden_text = GOLDEN.read_text(encoding="utf-8")
    parsed = json.loads(golden_text)
    assert isinstance(parsed, dict)
    golden_report = cast(dict[str, Any], parsed)
    assert canonical_json(golden_report) + "\n" == golden_text
    return golden_report


def _normalize_runtime_parquet_identity(report: dict[str, Any]) -> dict[str, Any]:
    """Retain portable report content while validating the physical artifact identity.

    DuckDB may encode valid Parquet bytes differently across OS-specific builds. The
    artifact digest must remain a real byte identity at runtime, but only this one
    physical-encoding field is excluded from the portable reviewed-report comparison.
    """
    generated_artifact = report["generated_artifact"]
    assert isinstance(generated_artifact, dict)
    parquet_sha256 = generated_artifact["parquet_sha256"]
    assert isinstance(parquet_sha256, str)
    assert re.fullmatch(r"[0-9a-f]{64}", parquet_sha256)
    assert generated_artifact["row_count"] == 1
    assert generated_artifact["schema_version"] == PARQUET_SCHEMA_VERSION

    return {
        **report,
        "generated_artifact": {
            **generated_artifact,
            "parquet_sha256": "<runtime-generated-parquet-sha256>",
        },
    }


def test_local_fixture_report_matches_portable_reviewed_golden_output() -> None:
    report = run_local_fixture(FIXTURE_ROOT)
    golden_report = _read_reviewed_golden_report()

    assert canonical_json(_normalize_runtime_parquet_identity(report)) + "\n" == (
        canonical_json(_normalize_runtime_parquet_identity(golden_report)) + "\n"
    )


def test_cli_emits_canonical_json_and_matches_local_fixture_on_same_platform() -> None:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "ai_trading_lab.interfaces.historical_research",
            "--fixture",
            str(FIXTURE_ROOT),
        ],
        check=False,
        capture_output=True,
        cwd=ROOT,
        encoding="utf-8",
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    parsed = json.loads(completed.stdout)
    assert isinstance(parsed, dict)
    cli_report = cast(dict[str, Any], parsed)

    assert canonical_json(cli_report) + "\n" == completed.stdout
    assert canonical_json(cli_report) == canonical_json(run_local_fixture(FIXTURE_ROOT))
    assert canonical_json(_normalize_runtime_parquet_identity(cli_report)) + "\n" == (
        canonical_json(_normalize_runtime_parquet_identity(_read_reviewed_golden_report())) + "\n"
    )
