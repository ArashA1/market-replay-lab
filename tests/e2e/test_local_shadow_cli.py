"""End-to-end local-only synthetic shadow CLI tests."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

from ai_trading_lab.interfaces.local_shadow import canonical_json, report_payload, run_local_fixture

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_ROOT = ROOT / "tests" / "fixtures" / "milestone5"


def test_local_shadow_cli_emits_canonical_trading_disabled_report(
    tmp_path: Path,
) -> None:
    recommendations_path = tmp_path / "recommendations.jsonl"
    journals_path = tmp_path / "journals.jsonl"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "ai_trading_lab.interfaces.local_shadow",
            "--fixture",
            str(FIXTURE_ROOT),
            "--recommendations-out",
            str(recommendations_path),
            "--journals-out",
            str(journals_path),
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

    in_process = run_local_fixture(
        FIXTURE_ROOT,
        tmp_path / "in-process-recommendations.jsonl",
        tmp_path / "in-process-journals.jsonl",
    )
    assert canonical_json(cli_report) + "\n" == completed.stdout
    comparable_cli = _strip_runtime_paths(cli_report)
    comparable_local = _strip_runtime_paths(report_payload(in_process))
    assert canonical_json(comparable_cli) == canonical_json(comparable_local)
    assert cli_report["trading_enabled"] is False
    assert cli_report["requirement_id"] == "REQ-SHADOW-001"
    assert cli_report["surface"] == "local-controlled-data-shadow"

    help_text = subprocess.run(
        [sys.executable, "-m", "ai_trading_lab.interfaces.local_shadow", "--help"],
        check=False,
        capture_output=True,
        cwd=ROOT,
        encoding="utf-8",
        text=True,
    )
    assert help_text.returncode == 0, help_text.stderr
    assert "--trading" not in help_text.stdout

    recommendation_lines = recommendations_path.read_text(encoding="utf-8").splitlines()
    journal_lines = journals_path.read_text(encoding="utf-8").splitlines()
    assert len(recommendation_lines) == 3
    assert len(journal_lines) == 3
    for line in (*recommendation_lines, *journal_lines):
        record = json.loads(line)
        assert record["data"]["trading_enabled"] is False


def _strip_runtime_paths(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        **payload,
        "fixture_directory": "<fixture-directory>",
        "journals_path": "<journals-path>",
        "recommendations_path": "<recommendations-path>",
    }
