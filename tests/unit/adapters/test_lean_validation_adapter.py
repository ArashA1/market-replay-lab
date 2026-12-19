"""Tests for the replaceable local LEAN process adapter."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, cast

import pytest

import ai_trading_lab.adapters.research_engines.lean as lean_adapter
from ai_trading_lab.adapters.research_engines.lean import LeanIndependentValidationEngine
from ai_trading_lab.application.independent_validation import (
    independent_validation_case_from_bytes,
)

_FIXTURE_DIRECTORY = Path(__file__).parents[2] / "fixtures" / "milestone7"
_PROJECT = Path(__file__).parents[3] / "validation/lean/LeanValidation.csproj"


def test_adapter_uses_one_bounded_local_release_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commands: list[tuple[str, ...]] = []
    working_directories: list[Path] = []
    evidence = (_FIXTURE_DIRECTORY / "independent-engine-evidence.json").read_bytes()

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        commands.append(cast(tuple[str, ...], args[0]))
        working_directories.append(cast(Path, kwargs["cwd"]))
        stdout = b"10.0.302\n" if commands[-1][1:] == ("--version",) else evidence
        return subprocess.CompletedProcess(commands[-1], 0, stdout, b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(lean_adapter, "which", lambda _: "/pinned/dotnet")
    validation_case = independent_validation_case_from_bytes(
        (_FIXTURE_DIRECTORY / "independent-validation-case.json").read_bytes()
    )
    engine = LeanIndependentValidationEngine()

    result = engine.execute(validation_case)

    assert result.engine == "QuantConnect LEAN"
    assert len(commands) == 2
    assert commands[0] == ("/pinned/dotnet", "--version")
    assert commands[1][:8] == (
        "/pinned/dotnet",
        "run",
        "--project",
        str(_PROJECT.resolve()),
        "--configuration",
        "Release",
        "--no-build",
        "--no-restore",
    )
    assert working_directories == [_PROJECT.parent.resolve()] * 2
    assert "--case" in commands[1]
    assert not {"brokerage", "provider", "account", "secret"} & set(commands[1])


def test_adapter_fails_closed_on_engine_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        del kwargs
        command = cast(tuple[str, ...], args[0])
        if command[1:] == ("--version",):
            return subprocess.CompletedProcess(command, 0, b"10.0.302\n", b"")
        return subprocess.CompletedProcess(command, 2, b"", b"bounded error")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(lean_adapter, "which", lambda _: "/pinned/dotnet")
    validation_case = independent_validation_case_from_bytes(
        (_FIXTURE_DIRECTORY / "independent-validation-case.json").read_bytes()
    )

    with pytest.raises(RuntimeError, match="exit 2: bounded error"):
        LeanIndependentValidationEngine().execute(validation_case)


def test_adapter_rejects_an_unpinned_selected_sdk(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        del kwargs
        command = cast(tuple[str, ...], args[0])
        return subprocess.CompletedProcess(command, 0, b"10.0.303\n", b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(lean_adapter, "which", lambda _: "/pinned/dotnet")
    validation_case = independent_validation_case_from_bytes(
        (_FIXTURE_DIRECTORY / "independent-validation-case.json").read_bytes()
    )
    with pytest.raises(RuntimeError, match=r"requires \.NET SDK 10\.0\.302"):
        LeanIndependentValidationEngine().execute(validation_case)


def test_adapter_rejects_stale_python_runtime_before_execution(tmp_path: Path) -> None:
    project = tmp_path / "validation/lean/LeanValidation.csproj"
    project.parent.mkdir(parents=True)
    project.write_text("<Project />", encoding="utf-8")
    runtime = project.parent / "bin/Release/net10.0/Python.Runtime.dll"
    runtime.parent.mkdir(parents=True)
    runtime.write_bytes(b"prohibited test artifact")

    with pytest.raises(RuntimeError, match=r"prohibited Python\.NET runtime artifact"):
        lean_adapter._reject_python_runtime(project)


def test_adapter_has_no_caller_selected_executable_or_project() -> None:
    with pytest.raises(TypeError):
        cast(Any, LeanIndependentValidationEngine)(Path("dotnet"), _PROJECT)
