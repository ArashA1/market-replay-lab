"""Contract coverage for the M6 local-only provider evaluation and replay foundation."""

from __future__ import annotations

import ast
from pathlib import Path

from ai_trading_lab.domain.provider_bakeoff import (
    ProviderCandidate,
    ProviderCapability,
    ProviderEvidenceOrigin,
)

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATHS = (
    ROOT / "src" / "ai_trading_lab" / "domain" / "provider_bakeoff.py",
    ROOT / "src" / "ai_trading_lab" / "application" / "provider_bakeoff.py",
)


def _function_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def test_bakeoff_contract_has_exact_candidates_and_generic_required_capabilities() -> None:
    assert tuple(ProviderCandidate) == (
        ProviderCandidate.ALPACA_FREE,
        ProviderCandidate.FMP_BASIC,
        ProviderCandidate.SEC_EDGAR,
        ProviderCandidate.ISSUER_IR,
    )


def test_bakeoff_contract_distinguishes_local_contract_origins_from_sourced_empirical_origin() -> (
    None
):
    assert tuple(ProviderEvidenceOrigin) == (
        ProviderEvidenceOrigin.LOCAL_DOCUMENTATION_METADATA,
        ProviderEvidenceOrigin.LOCAL_SYNTHETIC_REPLAY,
        ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
    )

    domain_source = MODULE_PATHS[0].read_text(encoding="utf-8")
    assert "class CompositeProviderStackOutcome" in domain_source
    assert "def production_usable" in domain_source
    assert "empirical_evidence_complete" in domain_source
    assert "is_empirically_verified" not in domain_source
    assert "SOURCED_EMPIRICAL" in domain_source
    assert tuple(ProviderCapability) == (
        ProviderCapability.COVERAGE,
        ProviderCapability.POINT_IN_TIME_TIMESTAMPS,
        ProviderCapability.EARNINGS_TIMING,
        ProviderCapability.ESTIMATE_HISTORY,
        ProviderCapability.NEWS_LATENCY,
        ProviderCapability.CORPORATE_ACTIONS,
        ProviderCapability.RATE_LIMITS,
        ProviderCapability.PROVENANCE,
        ProviderCapability.ENTITLEMENT,
    )


def test_bakeoff_modules_expose_no_provider_activation_or_external_client_operation() -> None:
    forbidden_operations = {
        "authorize",
        "connect",
        "download",
        "fetch",
        "login",
        "refresh",
        "request",
        "submit",
        "trade",
    }

    operation_names = set().union(*(_function_names(path) for path in MODULE_PATHS))

    assert not (operation_names & forbidden_operations)
