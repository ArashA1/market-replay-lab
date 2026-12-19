"""Contract tests for the non-promotional independent-validation boundary."""

from __future__ import annotations

import inspect

from ai_trading_lab.application.independent_validation import (
    IndependentValidationComparisonService,
    build_independent_validation_case,
)
from ai_trading_lab.application.ports.independent_validation import IndependentValidationEngine
from ai_trading_lab.domain.independent_validation import (
    IndependentEngineEvidence,
    IndependentValidationCase,
    IndependentValidationComparison,
    ValidationStatus,
)


def test_approved_typed_boundary_is_present() -> None:
    assert ValidationStatus.MATCH.value == "MATCH"
    assert ValidationStatus.MISMATCH.value == "MISMATCH"
    assert ValidationStatus.ENGINE_ERROR.value == "ENGINE_ERROR"
    assert inspect.isclass(IndependentValidationCase)
    assert inspect.isclass(IndependentEngineEvidence)
    assert inspect.isclass(IndependentValidationComparison)
    assert tuple(inspect.signature(build_independent_validation_case).parameters) == ("prepared",)
    assert tuple(inspect.signature(IndependentValidationEngine.execute).parameters) == (
        "self",
        "validation_case",
    )


def test_boundary_has_no_promotion_release_brokerage_or_live_operation() -> None:
    surfaces = " ".join(
        (
            inspect.getsource(IndependentValidationCase),
            inspect.getsource(IndependentEngineEvidence),
            inspect.getsource(IndependentValidationComparison),
            inspect.getsource(IndependentValidationComparisonService),
            inspect.getsource(IndependentValidationEngine),
        )
    ).lower()
    for prohibited in (
        "promote_strategy",
        "recommend_strategy",
        "release_holdout",
        "release_authority",
        "place_order",
        "submit_order",
        "connect_brokerage",
        "live_execution",
    ):
        assert prohibited not in surfaces
