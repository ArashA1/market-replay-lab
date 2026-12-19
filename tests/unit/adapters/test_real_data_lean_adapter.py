"""Byte-only real-data LEAN process adapter regressions."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import cast

import pytest

import ai_trading_lab.adapters.research_engines.lean as lean_adapter
from ai_trading_lab.adapters.research_engines.lean import RealDataLeanValidationEngine
from ai_trading_lab.domain.real_data_validation import (
    LiquidityObservation,
    PortfolioPrimitiveEvidence,
    PortfolioRole,
    RealDataLeanCase,
    RealDataLeanEvidence,
    SessionRange,
    freeze_session_19_top_50,
)

_HELPERS_PATH = Path(__file__).parents[1] / "application/test_deferred_real_data_validation.py"
_SPEC = spec_from_file_location("_deferred_test_helpers", _HELPERS_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_HELPERS = module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _HELPERS
_SPEC.loader.exec_module(_HELPERS)
_core_evidence = cast(Callable[..., PortfolioPrimitiveEvidence], _HELPERS._core_evidence)
_lean_evidence = cast(
    Callable[[PortfolioPrimitiveEvidence], PortfolioPrimitiveEvidence],
    _HELPERS._lean_evidence,
)
_observations = cast(Callable[[], tuple[LiquidityObservation, ...]], _HELPERS._observations)


def _case() -> RealDataLeanCase:
    universe = freeze_session_19_top_50(_observations())
    strategy = _core_evidence(SessionRange(405, 499), universe, round_trips=20)
    benchmark = _core_evidence(
        SessionRange(405, 499),
        universe,
        round_trips=1,
        role=PortfolioRole.BENCHMARK,
    )
    digest = sha256(b"real-data-lean-adapter").hexdigest()
    return RealDataLeanCase(
        digest,
        digest,
        digest,
        digest,
        "momentum-0-rvol-1",
        digest,
        universe,
        strategy,
        benchmark,
        digest,
        digest,
    )


def test_byte_adapter_dispatches_fixed_real_data_case_and_decodes_v4(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = _case()
    evidence = RealDataLeanEvidence(
        case.digest,
        case.decisions_digest,
        _lean_evidence(case.core_strategy),
        _lean_evidence(case.core_benchmark),
    ).canonical_bytes()
    commands: list[tuple[str, ...]] = []
    environments: list[dict[str, str]] = []

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        command = cast(tuple[str, ...], args[0])
        commands.append(command)
        environments.append(cast(dict[str, str], kwargs["env"]))
        assert kwargs["stdin"] is subprocess.DEVNULL
        stdout = b"10.0.302\n" if command[1:] == ("--version",) else evidence
        return subprocess.CompletedProcess(command, 0, stdout, b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(lean_adapter, "which", lambda _: "/pinned/dotnet")
    monkeypatch.setenv("MASSIVE_API_KEY", "must-not-cross-process-boundary")

    assert RealDataLeanValidationEngine().execute(case.canonical_bytes()) == evidence
    assert len(commands) == 2
    assert len(environments) == 2
    assert environments[0] == environments[1]
    assert "MASSIVE_API_KEY" not in environments[0]
    assert set(environments[0]) == {
        "DOTNET_CLI_HOME",
        "DOTNET_CLI_TELEMETRY_OPTOUT",
        "DOTNET_NOLOGO",
        "DOTNET_ROOT",
        "DOTNET_SKIP_FIRST_TIME_EXPERIENCE",
        "HOME",
        "PATH",
        "TMPDIR",
    }
    assert environments[0]["HOME"] == environments[0]["DOTNET_CLI_HOME"]
    assert environments[0]["HOME"] == environments[0]["TMPDIR"]
    assert environments[0]["PATH"] == "/pinned"
    assert environments[0]["DOTNET_ROOT"] == "/pinned"
    assert "--case" in commands[1]
    assert "--real-data-case" not in commands[1]
    assert not {"provider", "brokerage", "account", "secret"} & set(commands[1])


def test_process_failure_is_fixed_and_does_not_echo_private_stderr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = _case()

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        del kwargs
        command = cast(tuple[str, ...], args[0])
        if command[1:] == ("--version",):
            return subprocess.CompletedProcess(command, 0, b"10.0.302\n", b"")
        return subprocess.CompletedProcess(command, 2, b"", b"/private/raw secret-token")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(lean_adapter, "which", lambda _: "/pinned/dotnet")

    with pytest.raises(RuntimeError, match="process failed closed") as caught:
        RealDataLeanValidationEngine().execute(case.canonical_bytes())
    assert "/private/raw" not in str(caught.value)


@pytest.mark.skipif(
    "LEAN_VALIDATION_DOTNET" not in os.environ,
    reason="set LEAN_VALIDATION_DOTNET to exercise the actual pinned parser boundary",
)
def test_real_data_adapter_executes_the_actual_case_parser(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dotnet = Path(os.environ["LEAN_VALIDATION_DOTNET"])
    monkeypatch.setenv("PATH", f"{dotnet.parent}{os.pathsep}{os.environ['PATH']}")
    case = _case()
    case_path = tmp_path / "real-data-case.json"
    case_path.write_bytes(case.canonical_bytes())
    direct = subprocess.run(
        (
            str(dotnet),
            "run",
            "--project",
            str(lean_adapter._PINNED_PROJECT),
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
        cwd=lean_adapter._PINNED_PROJECT.parent,
        env=lean_adapter._real_data_process_environment(dotnet, tmp_path),
        stdin=subprocess.DEVNULL,
    )
    assert direct.returncode == 0, direct.stderr.decode("utf-8", errors="replace")

    evidence = RealDataLeanValidationEngine().execute(case.canonical_bytes())

    assert evidence.startswith(b'{"benchmark":')
    assert b'"schema":"m7-real-data-lean-evidence-v4"' in evidence
    assert sha256(case.canonical_bytes()).hexdigest().encode("ascii") in evidence
