"""Focused contracts for the Milestone 6 research-validation core."""

from decimal import Decimal

import pytest

from ai_trading_lab.domain.financial import CurrencyCode
from ai_trading_lab.domain.identifiers import VersionRef
from ai_trading_lab.domain.research_validation import (
    CanonicalConfiguration,
    ConfigurationParameter,
    ResearchCostPolicy,
    SessionRange,
    WalkForwardSplitPolicy,
    build_walk_forward_plan,
)


def _split_policy() -> WalkForwardSplitPolicy:
    return WalkForwardSplitPolicy(
        version=VersionRef("walk-forward-v1"),
        train_sessions=25,
        validation_sessions=5,
        step_sessions=10,
        purge_sessions=5,
        embargo_sessions=5,
        holdout_sessions=10,
        label_horizon_sessions=5,
    )


def test_65_session_walk_forward_layout_is_exact_and_deterministic() -> None:
    plan = build_walk_forward_plan(65, _split_policy())

    assert [(fold.train, fold.purge, fold.validation, fold.embargo) for fold in plan.folds] == [
        (SessionRange(0, 24), SessionRange(25, 29), SessionRange(30, 34), SessionRange(35, 39)),
        (SessionRange(0, 34), SessionRange(35, 39), SessionRange(40, 44), SessionRange(45, 49)),
    ]
    assert plan.holdout_purge == SessionRange(50, 54)
    assert plan.untouched_holdout == SessionRange(55, 64)
    assert plan == build_walk_forward_plan(65, _split_policy())


@pytest.mark.parametrize("value", [0.1, float("nan"), float("inf")])
def test_configuration_rejects_binary_floats(value: float) -> None:
    with pytest.raises(TypeError, match="str, bool, built-in int, or Decimal"):
        ConfigurationParameter("threshold", value)  # type: ignore[arg-type]


def test_configuration_digest_preserves_scalar_types_and_decimal_value() -> None:
    decimal_configuration = CanonicalConfiguration(
        VersionRef("configuration-v1"),
        (ConfigurationParameter("threshold", Decimal("1.2500")),),
    )
    integer_configuration = CanonicalConfiguration(
        VersionRef("configuration-v1"),
        (ConfigurationParameter("threshold", 125),),
    )

    assert decimal_configuration.digest != integer_configuration.digest
    assert (
        decimal_configuration.canonical_bytes()
        == CanonicalConfiguration(
            VersionRef("configuration-v1"),
            (ConfigurationParameter("threshold", Decimal("1.25")),),
        ).canonical_bytes()
    )


def test_cost_policy_requires_versioned_finite_decimals() -> None:
    policy = ResearchCostPolicy(
        version=VersionRef("cost-policy-v1"),
        currency=CurrencyCode("USD"),
        proportional_rate=Decimal("0.0005"),
        fixed_cost=Decimal("0.01"),
    )

    assert (
        policy.digest
        == ResearchCostPolicy(
            version=VersionRef("cost-policy-v1"),
            currency=CurrencyCode("USD"),
            proportional_rate=Decimal("0.00050"),
            fixed_cost=Decimal("0.010"),
        ).digest
    )
    with pytest.raises(TypeError, match="proportional_rate must be a Decimal"):
        ResearchCostPolicy(
            version=VersionRef("cost-policy-v1"),
            currency=CurrencyCode("USD"),
            proportional_rate=0.0005,  # type: ignore[arg-type]
            fixed_cost=Decimal("0.01"),
        )


def test_split_policy_requires_purge_and_embargo_to_cover_label_horizon() -> None:
    with pytest.raises(ValueError, match="purge_sessions must cover"):
        WalkForwardSplitPolicy(
            version=VersionRef("walk-forward-v1"),
            train_sessions=25,
            validation_sessions=5,
            step_sessions=10,
            purge_sessions=4,
            embargo_sessions=5,
            holdout_sessions=10,
            label_horizon_sessions=5,
        )
