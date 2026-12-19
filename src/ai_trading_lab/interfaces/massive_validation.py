"""Private local CLI for the mandatory Massive availability probe."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ai_trading_lab.adapters.massive import MassiveHttpsClient
from ai_trading_lab.adapters.massive_empirical import compose_massive_empirical_run
from ai_trading_lab.application.ports.empirical_diagnostics import (
    empirical_observation_dict,
    unknown_empirical_observation,
)
from ai_trading_lab.application.ports.real_data_probe import (
    ProbeFailureDiagnostic,
    probe_failure_class_literal,
)
from ai_trading_lab.application.real_data_validation import MassiveAvailabilityProbe

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_PRIVATE_ROOT = Path.home() / "Private" / "ai-trading-lab-data" / "m7-massive"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Probe the authorized private Massive Stocks Basic boundary; no account, purchase, "
            "broker, recommendation, or execution operation is available."
        )
    )
    parser.add_argument("command", choices=("probe", "empirical-run"))
    return parser


def main(arguments: list[str] | None = None) -> int:
    """Run one fresh-generation, fail-closed provider availability probe."""
    options = _parser().parse_args(arguments)
    if options.command == "empirical-run":
        return _empirical_run()
    client = MassiveHttpsClient.from_environment(
        private_root=_PRIVATE_ROOT,
        repository_root=_REPOSITORY_ROOT,
    )
    report = MassiveAvailabilityProbe(client, private_root=_PRIVATE_ROOT).run()
    print(json.dumps(report.as_dict(), ensure_ascii=True, separators=(",", ":"), sort_keys=True))
    return 0 if report.passed else 2


def _empirical_run() -> int:
    """Run one fixed future-authorized empirical lifecycle with sanitized output only."""
    try:
        client = MassiveHttpsClient.from_environment(
            private_root=_PRIVATE_ROOT,
            repository_root=_REPOSITORY_ROOT,
        )
        probe = MassiveAvailabilityProbe(client, private_root=_PRIVATE_ROOT).run()
        if not probe.passed:
            diagnostic = probe.failure_diagnostic
            if type(diagnostic) is not ProbeFailureDiagnostic:
                diagnostic = ProbeFailureDiagnostic.unknown()
            output: dict[str, object] = {
                "blocker": "mandatory same-generation probe failed closed",
                "http_status": diagnostic.http_status,
                "outcome": "REJECT",
                "probe_failure_class": probe_failure_class_literal(diagnostic.failure_class),
                "schema_version": 1,
                "trading_enabled": False,
            }
        else:
            evidence = compose_massive_empirical_run(client).run()
            output = evidence.as_dict()
            if type(output) is dict and output.get("blocker") is not None:
                try:
                    candidate = object.__getattribute__(evidence, "failure_diagnostic")
                except BaseException:
                    candidate = None
                output.update(empirical_observation_dict(candidate))
    except BaseException:
        output = {
            "blocker": "empirical run failed closed",
            "outcome": "REJECT",
            "schema_version": 1,
            "trading_enabled": False,
            **empirical_observation_dict(unknown_empirical_observation()),
        }
    print(json.dumps(output, ensure_ascii=True, separators=(",", ":"), sort_keys=True))
    return 0 if output["outcome"] == "WATCH" else 2


if __name__ == "__main__":
    raise SystemExit(main())
