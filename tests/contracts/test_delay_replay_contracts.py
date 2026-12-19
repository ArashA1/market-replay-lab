"""Safety and architecture contracts for the M6 saved-event delay replay slice."""

from __future__ import annotations

import ast
from pathlib import Path

from ai_trading_lab.domain.delay_replay import (
    REQUIRED_DELAY_SECONDS,
    DelayReplayExclusion,
    delay_replay_contract_field_names,
)

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATHS = (
    ROOT / "src" / "ai_trading_lab" / "domain" / "delay_replay.py",
    ROOT / "src" / "ai_trading_lab" / "application" / "delay_replay.py",
)


def _syntax_names() -> set[str]:
    names: set[str] = set()
    for path in MODULE_PATHS:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        names.update(
            node.name
            for node in ast.walk(tree)
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        )
    return names


def test_delay_contract_has_exact_offsets_and_independent_late_reasons() -> None:
    assert REQUIRED_DELAY_SECONDS == (1, 5, 15, 30, 60)
    assert {
        DelayReplayExclusion.AFTER_SOURCE_AVAILABILITY_CUTOFF,
        DelayReplayExclusion.AFTER_LOCAL_INGESTION_CUTOFF,
        DelayReplayExclusion.AFTER_REVISION_AVAILABILITY_CUTOFF,
        DelayReplayExclusion.AFTER_NORMALIZED_PARSING_CUTOFF,
        DelayReplayExclusion.AFTER_RECORDING_CUTOFF,
        DelayReplayExclusion.MISSING_VISIBLE_PREDECESSOR,
        DelayReplayExclusion.REVISION_TOPOLOGY_CONFLICT,
    } <= set(DelayReplayExclusion)


def test_delay_contract_has_no_transaction_or_performance_record_fields() -> None:
    forbidden_field_terms = {
        "entry",
        "exit",
        "fill",
        "order",
        "pnl",
        "portfolio",
        "position",
        "profit",
        "return",
        "round_trip",
    }

    field_names = delay_replay_contract_field_names()

    assert not {
        field_name
        for field_name in field_names
        for term in forbidden_field_terms
        if term in field_name.casefold()
    }


def test_delay_modules_expose_no_external_or_execution_operation() -> None:
    forbidden_operations = {
        "authorize",
        "connect",
        "download",
        "execute",
        "fetch",
        "login",
        "place_order",
        "request",
        "submit",
        "trade",
    }

    assert not (_syntax_names() & forbidden_operations)

    source = "\n".join(path.read_text(encoding="utf-8") for path in MODULE_PATHS)
    assert "import requests" not in source
    assert "import http" not in source
    assert "import os" not in source
    assert "getenv" not in source
