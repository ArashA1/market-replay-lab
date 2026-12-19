"""Local CLI for two-run, fail-closed independent LEAN validation."""

from __future__ import annotations

import argparse
from pathlib import Path

from ai_trading_lab.adapters.research_engines.lean import LeanIndependentValidationEngine
from ai_trading_lab.application.independent_validation import (
    IndependentValidationComparisonService,
    independent_engine_evidence_bytes,
    independent_validation_case_from_bytes,
    independent_validation_comparison_bytes,
)
from ai_trading_lab.domain.independent_validation import ValidationStatus


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run a bounded pre-holdout validation case twice in local LEAN."
    )
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--evidence-out", type=Path)
    parser.add_argument("--comparison-out", type=Path)
    parser.add_argument("--require-match", action="store_true")
    return parser


def main(arguments: list[str] | None = None) -> int:
    """Run the outward adapter twice and persist deterministic evidence when requested."""
    options = _parser().parse_args(arguments)
    validation_case = independent_validation_case_from_bytes(options.case.read_bytes())
    engine = LeanIndependentValidationEngine()
    service = IndependentValidationComparisonService(engine)
    comparison, first_evidence = service.compare_with_evidence(validation_case)
    if options.evidence_out is not None and first_evidence is not None:
        options.evidence_out.write_bytes(independent_engine_evidence_bytes(first_evidence))
    if options.comparison_out is not None:
        options.comparison_out.write_bytes(independent_validation_comparison_bytes(comparison))
    print(independent_validation_comparison_bytes(comparison).decode("ascii"))
    if options.require_match and comparison.status is not ValidationStatus.MATCH:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
