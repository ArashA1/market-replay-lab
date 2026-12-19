"""Golden-process contract for the actual pinned LEAN executable."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from ai_trading_lab.interfaces.lean_validation import main

ROOT = Path(__file__).parents[2]


@pytest.mark.skipif(
    "LEAN_VALIDATION_DOTNET" not in os.environ,
    reason="set LEAN_VALIDATION_DOTNET to exercise the separately pinned .NET SDK",
)
def test_cli_requires_two_matching_actual_lean_executions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dotnet = Path(os.environ["LEAN_VALIDATION_DOTNET"])
    monkeypatch.setenv("PATH", f"{dotnet.parent}{os.pathsep}{os.environ['PATH']}")
    evidence = tmp_path / "evidence.json"
    comparison = tmp_path / "comparison.json"

    result = main(
        [
            "--case",
            str(ROOT / "tests/fixtures/milestone7/independent-validation-case.json"),
            "--evidence-out",
            str(evidence),
            "--comparison-out",
            str(comparison),
            "--require-match",
        ]
    )

    assert result == 0
    assert (
        evidence.read_bytes()
        == (ROOT / "tests/fixtures/milestone7/independent-engine-evidence.json").read_bytes()
    )
    assert b'"status":"MATCH"' in comparison.read_bytes()


@pytest.mark.skipif(
    "LEAN_VALIDATION_DOTNET" not in os.environ,
    reason="set LEAN_VALIDATION_DOTNET to exercise the separately pinned .NET SDK",
)
def test_csharp_boundary_rejects_future_membership_and_bbb_observation(
    tmp_path: Path,
) -> None:
    dotnet = Path(os.environ["LEAN_VALIDATION_DOTNET"])
    selected = subprocess.run(
        (str(dotnet), "--version"),
        check=False,
        capture_output=True,
        cwd=ROOT,
    )
    assert selected.returncode == 0
    assert selected.stdout.strip() == b"10.0.302"
    original = json.loads(
        (ROOT / "tests/fixtures/milestone7/independent-validation-case.json").read_bytes()
    )
    mutations = (
        ("future-membership", "membership metadata outside sessions 0-54"),
        ("future-signal-input", "signal schedules and raw inputs must stay inside sessions 0-54"),
        ("bbb-observation", "critically conflicted bbb observations are prohibited"),
        ("case-digest", "approved digest-bound Slice 1 projection"),
    )
    for name, diagnostic in mutations:
        payload = json.loads(json.dumps(original))
        if name == "future-membership":
            next(item for item in payload["memberships"] if item["instrument_id"] == "eee")[
                "effective_to"
            ] = "2022-03-30"
        elif name == "future-signal-input":
            payload["expected_signals"][0]["candidates"][0]["window"][0]["session_date"] = (
                "2022-03-30"
            )
        elif name == "bbb-observation":
            payload["bars"][0]["instrument_id"] = "bbb"
        else:
            payload["bars"][-1]["volume"] += 1
        case_path = tmp_path / f"{name}.json"
        case_path.write_text(
            json.dumps(payload, separators=(",", ":"), sort_keys=True), encoding="ascii"
        )
        result = subprocess.run(
            (
                str(dotnet),
                "run",
                "--project",
                str(ROOT / "validation/lean/LeanValidation.csproj"),
                "--configuration",
                "Release",
                "--no-build",
                "--no-restore",
                "--",
                "--case",
                str(case_path),
            ),
            check=False,
            capture_output=True,
            cwd=ROOT / "validation/lean",
        )
        assert result.returncode == 2
        assert diagnostic.encode() in result.stderr
