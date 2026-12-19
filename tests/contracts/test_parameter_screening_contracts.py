"""Contract and prohibited-surface regressions for optional vectorbt screening."""

from __future__ import annotations

import inspect
from dataclasses import fields

from ai_trading_lab.adapters.research_engines.vectorbt import (
    VectorbtParameterScreeningAdapter,
)
from ai_trading_lab.application.parameter_screening import (
    ParameterScreeningService,
    build_parameter_screening_case,
)
from ai_trading_lab.application.ports.parameter_screening import ParameterScreeningPort
from ai_trading_lab.domain.parameter_screening import (
    ParameterScreeningCase,
    ParameterScreeningEvidence,
    ScreeningCellEvidence,
    ScreeningConfiguration,
    ScreeningSensitivityEvidence,
    parameter_screening_case_bytes,
    parameter_screening_case_from_bytes,
)


def test_framework_independent_screening_boundary_is_frozen_slotted_and_narrow() -> None:
    for contract in (
        ScreeningConfiguration,
        ParameterScreeningCase,
        ScreeningCellEvidence,
        ScreeningSensitivityEvidence,
        ParameterScreeningEvidence,
    ):
        assert vars(contract)["__dataclass_params__"].frozen is True
        assert "__slots__" in vars(contract)

    assert tuple(inspect.signature(build_parameter_screening_case).parameters) == ("prepared",)
    assert tuple(inspect.signature(ParameterScreeningPort.execute).parameters) == (
        "self",
        "case_bytes",
    )
    assert tuple(inspect.signature(parameter_screening_case_bytes).parameters) == (
        "screening_case",
    )
    assert tuple(inspect.signature(parameter_screening_case_from_bytes).parameters) == ("content",)
    assert tuple(field.name for field in fields(ParameterScreeningEvidence)) == (
        "case_digest",
        "cells",
        "sensitivity",
        "digest",
    )


def test_screening_boundary_exposes_no_prohibited_capability_or_metric() -> None:
    assert {
        name
        for name, value in vars(VectorbtParameterScreeningAdapter).items()
        if not name.startswith("_") and callable(value)
    } == {"execute"}
    assert {
        name
        for name, value in vars(ParameterScreeningPort).items()
        if not name.startswith("_") and callable(value)
    } == {"execute"}
    assert {
        name
        for name, value in vars(ParameterScreeningService).items()
        if not name.startswith("_") and callable(value)
    } == {"screen"}

    source = " ".join(
        (
            inspect.getsource(ParameterScreeningCase),
            inspect.getsource(ParameterScreeningEvidence),
            inspect.getsource(ParameterScreeningService),
            inspect.getsource(ParameterScreeningPort),
        )
    ).lower()
    for prohibited in (
        "total_return",
        "profit_and_loss",
        "sharpe_ratio",
        "profitability",
        "recommend_strategy",
        "promote_strategy",
        "provider_client",
        "network_request",
        "credential_lookup",
        "connect_broker",
        "place_order",
        "submit_order",
        "live_execution",
        "release_holdout",
    ):
        assert prohibited not in source
