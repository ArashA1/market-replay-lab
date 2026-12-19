"""Outward adapter for the bounded local QuantConnect LEAN validation executable."""

from __future__ import annotations

import subprocess
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory

from ai_trading_lab.application.independent_validation import (
    independent_engine_evidence_from_bytes,
    independent_validation_case_bytes,
)
from ai_trading_lab.domain.independent_validation import (
    IndependentEngineEvidence,
    IndependentValidationCase,
)
from ai_trading_lab.domain.real_data_validation import (
    real_data_lean_case_from_bytes,
    real_data_lean_evidence_from_bytes,
)

_REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
_PINNED_PROJECT = (_REPOSITORY_ROOT / "validation/lean/LeanValidation.csproj").resolve()


def _real_data_process_environment(dotnet: Path, directory: Path) -> dict[str, str]:
    """Build the closed child environment for the M7 real-data executable."""
    isolated = str(directory.resolve())
    dotnet_root = str(dotnet.parent.resolve())
    return {
        "DOTNET_CLI_HOME": isolated,
        "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
        "DOTNET_NOLOGO": "1",
        "DOTNET_ROOT": dotnet_root,
        "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1",
        "HOME": isolated,
        "PATH": dotnet_root,
        "TMPDIR": isolated,
    }


def _reject_python_runtime(project: Path) -> None:
    output_root = project.parent / "bin"
    artifacts = tuple(
        path
        for path in output_root.rglob("*")
        if path.is_file() and path.name.lower() == "python.runtime.dll"
    )
    if artifacts:
        locations = ", ".join(str(path) for path in artifacts)
        raise RuntimeError(f"prohibited Python.NET runtime artifact present: {locations}")


class LeanIndependentValidationEngine:
    """Run the pinned local LEAN executable with a pre-holdout-only case file."""

    def __init__(self, *, timeout_seconds: int = 1800) -> None:
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool):
            raise TypeError("timeout_seconds must be an integer")
        if timeout_seconds <= 0 or timeout_seconds > 1800:
            raise ValueError("timeout_seconds must be between 1 and 1800")
        dotnet = which("dotnet")
        if dotnet is None:
            raise RuntimeError("the repository-pinned dotnet executable is unavailable on PATH")
        self._dotnet = Path(dotnet).resolve()
        self._project = _PINNED_PROJECT
        if not self._project.is_file():
            raise RuntimeError("the repository-pinned LEAN validation project is unavailable")
        self._timeout_seconds = timeout_seconds

    def _verify_sdk(self) -> None:
        result = subprocess.run(
            (str(self._dotnet), "--version"),
            check=False,
            capture_output=True,
            cwd=self._project.parent,
            timeout=self._timeout_seconds,
        )
        version = result.stdout.decode("utf-8", errors="replace").strip()
        if result.returncode != 0 or version != "10.0.302":
            diagnostic = result.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(
                "LEAN validation requires .NET SDK 10.0.302; "
                f"selected {version or '<none>'}: {diagnostic}"
            )

    def execute(self, validation_case: IndependentValidationCase) -> IndependentEngineEvidence:
        """Execute one isolated local process; no provider, account, or broker is contacted."""
        _reject_python_runtime(self._project)
        self._verify_sdk()
        case_bytes = independent_validation_case_bytes(validation_case)
        with TemporaryDirectory(prefix="ai-trading-lab-lean-") as directory:
            case_path = Path(directory) / "independent-validation-case.json"
            case_path.write_bytes(case_bytes)
            result = subprocess.run(
                (
                    str(self._dotnet),
                    "run",
                    "--project",
                    str(self._project),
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
                cwd=self._project.parent,
                timeout=self._timeout_seconds,
            )
        if result.returncode != 0:
            diagnostic = result.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(
                f"LEAN validation process failed with exit {result.returncode}: {diagnostic}"
            )
        return independent_engine_evidence_from_bytes(result.stdout)


class RealDataLeanValidationEngine:
    """Byte-only runner for the canonical v4 real-data primitive boundary."""

    __slots__ = ("_dotnet", "_project", "_timeout_seconds")

    def __init__(self, *, timeout_seconds: int = 1800) -> None:
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool):
            raise TypeError("timeout_seconds must be an integer")
        if timeout_seconds <= 0 or timeout_seconds > 1800:
            raise ValueError("timeout_seconds must be between 1 and 1800")
        dotnet = which("dotnet")
        if dotnet is None:
            raise RuntimeError("the repository-pinned dotnet executable is unavailable on PATH")
        self._dotnet = Path(dotnet).resolve()
        self._project = _PINNED_PROJECT
        if not self._project.is_file():
            raise RuntimeError("the repository-pinned LEAN validation project is unavailable")
        self._timeout_seconds = timeout_seconds

    def _verify_sdk(self, environment: dict[str, str]) -> None:
        result = subprocess.run(
            (str(self._dotnet), "--version"),
            check=False,
            capture_output=True,
            cwd=self._project.parent,
            env=environment,
            stdin=subprocess.DEVNULL,
            timeout=self._timeout_seconds,
        )
        version = result.stdout.decode("utf-8", errors="replace").strip()
        if result.returncode != 0 or version != "10.0.302":
            raise RuntimeError("real-data LEAN validation requires the pinned .NET SDK")

    def execute(self, case_bytes: bytes) -> bytes:
        """Run one canonical case and return an independently decoded canonical byte copy."""
        case = real_data_lean_case_from_bytes(bytes(case_bytes))
        canonical = case.canonical_bytes()
        if canonical != case_bytes:
            raise ValueError("real-data LEAN case is not canonical")
        _reject_python_runtime(self._project)
        with TemporaryDirectory(prefix="ai-trading-lab-real-data-lean-") as directory:
            environment = _real_data_process_environment(self._dotnet, Path(directory))
            self._verify_sdk(environment)
            case_path = Path(directory) / "real-data-validation-case.json"
            case_path.write_bytes(canonical)
            result = subprocess.run(
                (
                    str(self._dotnet),
                    "run",
                    "--project",
                    str(self._project),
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
                cwd=self._project.parent,
                env=environment,
                stdin=subprocess.DEVNULL,
                timeout=self._timeout_seconds,
            )
        if result.returncode != 0:
            raise RuntimeError("real-data LEAN validation process failed closed")
        evidence = real_data_lean_evidence_from_bytes(bytes(result.stdout))
        if evidence.case_digest != case.digest:
            raise RuntimeError("real-data LEAN evidence did not bind the exact case")
        return bytes(evidence.canonical_bytes())
