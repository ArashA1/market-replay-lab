"""Tests for strategy identity and classification vocabulary."""

from dataclasses import FrozenInstanceError
from typing import Any, cast

import pytest

from ai_trading_lab.domain.identifiers import StrategyId, VersionRef
from ai_trading_lab.domain.strategies import (
    StrategyFamily,
    StrategyRef,
    StrategySpecification,
    TradingHorizon,
)


def _strategy_ref() -> StrategyRef:
    return StrategyRef(StrategyId("momentum-001"), VersionRef("1.0.0"))


def test_strategy_vocabulary_is_explicit() -> None:
    assert {horizon.value for horizon in TradingHorizon} == {"day_trade", "swing"}
    assert {family.value for family in StrategyFamily} == {
        "momentum",
        "mean_reversion",
        "event_driven",
        "earnings",
        "other",
    }

    with pytest.raises(ValueError):
        TradingHorizon("long_term")
    with pytest.raises(ValueError):
        StrategyFamily("arbitrage")


def test_strategy_ref_requires_typed_identity_and_version() -> None:
    reference = _strategy_ref()

    assert reference.strategy_id == StrategyId("momentum-001")
    assert reference.version == VersionRef("1.0.0")

    with pytest.raises(TypeError):
        StrategyRef(cast(Any, "momentum-001"), VersionRef("1.0.0"))
    with pytest.raises(TypeError):
        StrategyRef(StrategyId("momentum-001"), cast(Any, "1.0.0"))


def test_strategy_specification_preserves_classification() -> None:
    specification = StrategySpecification(
        strategy=_strategy_ref(),
        name="Relative volume momentum",
        family=StrategyFamily.MOMENTUM,
        horizon=TradingHorizon.DAY_TRADE,
    )

    assert specification.strategy == _strategy_ref()
    assert specification.name == "Relative volume momentum"
    assert specification.family is StrategyFamily.MOMENTUM
    assert specification.horizon is TradingHorizon.DAY_TRADE


@pytest.mark.parametrize("invalid", ["", " ", " leading", "trailing "])
def test_strategy_specification_rejects_invalid_names(invalid: str) -> None:
    with pytest.raises(ValueError):
        StrategySpecification(
            _strategy_ref(), invalid, StrategyFamily.MOMENTUM, TradingHorizon.DAY_TRADE
        )


def test_strategy_specification_rejects_untyped_fields() -> None:
    reference = _strategy_ref()

    with pytest.raises(TypeError):
        StrategySpecification(
            cast(Any, "momentum-001"),
            "Momentum",
            StrategyFamily.MOMENTUM,
            TradingHorizon.DAY_TRADE,
        )
    with pytest.raises(TypeError):
        StrategySpecification(
            reference,
            cast(Any, 123),
            StrategyFamily.MOMENTUM,
            TradingHorizon.DAY_TRADE,
        )
    with pytest.raises(TypeError):
        StrategySpecification(
            reference, "Momentum", cast(Any, "momentum"), TradingHorizon.DAY_TRADE
        )
    with pytest.raises(TypeError):
        StrategySpecification(reference, "Momentum", StrategyFamily.MOMENTUM, cast(Any, "day"))


def test_strategy_objects_are_frozen_slotted_and_hashable() -> None:
    specification = StrategySpecification(
        _strategy_ref(), "Momentum", StrategyFamily.MOMENTUM, TradingHorizon.SWING
    )

    assert hash(specification) == hash(
        StrategySpecification(
            _strategy_ref(), "Momentum", StrategyFamily.MOMENTUM, TradingHorizon.SWING
        )
    )
    assert not hasattr(specification, "__dict__")
    with pytest.raises((FrozenInstanceError, AttributeError)):
        specification.name = "Changed"  # type: ignore[misc]
