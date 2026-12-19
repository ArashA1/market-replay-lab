"""Tests for research-only, non-executable trade proposals."""

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from decimal import Decimal
from typing import cast

import pytest

from ai_trading_lab.domain.financial import CurrencyCode, Money
from ai_trading_lab.domain.identifiers import (
    InstrumentId,
    RecommendationId,
    StrategyId,
    TradeProposalId,
    VersionRef,
)
from ai_trading_lab.domain.instruments import AssetClass, InstrumentRef
from ai_trading_lab.domain.proposals import TradeProposal
from ai_trading_lab.domain.strategies import StrategyRef, TradingHorizon
from ai_trading_lab.domain.temporal import UtcTimestamp


def _timestamp(hour: int) -> UtcTimestamp:
    return UtcTimestamp(value=datetime(2026, 8, 5, hour, tzinfo=UTC))


def _proposal(
    *,
    maximum_loss: Money | None = None,
    created_at: UtcTimestamp | None = None,
    expires_at: UtcTimestamp | None = None,
    entry_conditions: tuple[str, ...] = ("Price confirms the research trigger",),
    invalidation_conditions: tuple[str, ...] = ("Research thesis is invalidated",),
) -> TradeProposal:
    return TradeProposal(
        id=TradeProposalId(value="proposal-1"),
        recommendation_id=RecommendationId(value="recommendation-1"),
        instrument=InstrumentRef(
            instrument_id=InstrumentId(value="instrument-1"),
            asset_class=AssetClass.EQUITY,
        ),
        horizon=TradingHorizon.SWING,
        strategy=StrategyRef(
            strategy_id=StrategyId(value="strategy-1"),
            version=VersionRef(value="strategy-v1"),
        ),
        created_at=created_at or _timestamp(12),
        expires_at=expires_at or _timestamp(16),
        entry_conditions=entry_conditions,
        invalidation_conditions=invalidation_conditions,
        target_policy="Evaluate the versioned research target policy.",
        exit_policy="Exit when the research thesis or time horizon expires.",
        proposed_maximum_loss=maximum_loss
        or Money(amount=Decimal("125.00"), currency=CurrencyCode(value="USD")),
    )


def _attempt_mutation(instance: object, attribute: str, value: object) -> None:
    setattr(instance, attribute, value)


def test_trade_proposal_captures_only_non_executable_research_intent() -> None:
    proposal = _proposal()

    assert proposal.proposed_maximum_loss.amount == Decimal("125.00")
    assert proposal.entry_conditions == ("Price confirms the research trigger",)
    assert proposal.invalidation_conditions == ("Research thesis is invalidated",)
    for forbidden_attribute in (
        "account",
        "approval",
        "broker_payload",
        "order",
        "risk_override",
        "route",
        "submit",
    ):
        assert not hasattr(proposal, forbidden_attribute)


@pytest.mark.parametrize("amount", [Decimal("0"), Decimal("-0.01")])
def test_trade_proposal_requires_a_positive_maximum_loss(amount: Decimal) -> None:
    with pytest.raises(ValueError, match="greater than zero"):
        _proposal(maximum_loss=Money(amount=amount, currency=CurrencyCode(value="USD")))


def test_trade_proposal_requires_future_expiration_and_explicit_conditions() -> None:
    with pytest.raises(ValueError, match="after created_at"):
        _proposal(expires_at=_timestamp(12))
    with pytest.raises(ValueError, match="at least one"):
        _proposal(entry_conditions=())
    with pytest.raises(ValueError, match="must not be blank"):
        _proposal(invalidation_conditions=(" ",))
    with pytest.raises(TypeError, match="tuple"):
        _proposal(entry_conditions=cast(tuple[str, ...], ["condition"]))


def test_trade_proposal_is_frozen_slotted_and_hashable() -> None:
    proposal = _proposal()

    assert hash(proposal) == hash(_proposal())
    assert not hasattr(proposal, "__dict__")
    with pytest.raises(FrozenInstanceError):
        _attempt_mutation(proposal, "target_policy", "changed")
