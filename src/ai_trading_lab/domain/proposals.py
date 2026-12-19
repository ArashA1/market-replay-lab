"""Research-only trade proposals with no execution authority."""

from dataclasses import dataclass
from decimal import Decimal

from ai_trading_lab.domain.financial import Money
from ai_trading_lab.domain.identifiers import RecommendationId, TradeProposalId
from ai_trading_lab.domain.instruments import InstrumentRef
from ai_trading_lab.domain.strategies import StrategyRef, TradingHorizon
from ai_trading_lab.domain.temporal import UtcTimestamp


def _normalize_required_text(value: str, field_name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a string")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field_name} must not be blank")
    return normalized


def _normalize_non_empty_text_tuple(value: tuple[str, ...], field_name: str) -> tuple[str, ...]:
    if not isinstance(value, tuple):
        raise TypeError(f"{field_name} must be a tuple")
    if not value:
        raise ValueError(f"{field_name} must contain at least one condition")
    return tuple(_normalize_required_text(item, field_name) for item in value)


@dataclass(frozen=True, slots=True, kw_only=True)
class TradeProposal:
    """Non-executable research intent derived from a recommendation.

    Deliberately absent are account, route, broker payload, order parameters,
    approval, risk-override, and submission behavior.
    """

    id: TradeProposalId
    recommendation_id: RecommendationId
    instrument: InstrumentRef
    horizon: TradingHorizon
    strategy: StrategyRef
    created_at: UtcTimestamp
    expires_at: UtcTimestamp
    entry_conditions: tuple[str, ...]
    invalidation_conditions: tuple[str, ...]
    target_policy: str
    exit_policy: str
    proposed_maximum_loss: Money

    def __post_init__(self) -> None:
        if not isinstance(self.id, TradeProposalId):
            raise TypeError("id must be a TradeProposalId")
        if not isinstance(self.recommendation_id, RecommendationId):
            raise TypeError("recommendation_id must be a RecommendationId")
        if not isinstance(self.instrument, InstrumentRef):
            raise TypeError("instrument must be an InstrumentRef")
        if not isinstance(self.horizon, TradingHorizon):
            raise TypeError("horizon must be a TradingHorizon")
        if not isinstance(self.strategy, StrategyRef):
            raise TypeError("strategy must be a StrategyRef")
        if not isinstance(self.created_at, UtcTimestamp):
            raise TypeError("created_at must be a UtcTimestamp")
        if not isinstance(self.expires_at, UtcTimestamp):
            raise TypeError("expires_at must be a UtcTimestamp")
        if not isinstance(self.proposed_maximum_loss, Money):
            raise TypeError("proposed_maximum_loss must be Money")
        if self.proposed_maximum_loss.amount <= Decimal("0"):
            raise ValueError("proposed_maximum_loss must be greater than zero")

        if self.expires_at.value <= self.created_at.value:
            raise ValueError("expires_at must be after created_at")

        object.__setattr__(
            self,
            "entry_conditions",
            _normalize_non_empty_text_tuple(self.entry_conditions, "entry_conditions"),
        )
        object.__setattr__(
            self,
            "invalidation_conditions",
            _normalize_non_empty_text_tuple(
                self.invalidation_conditions,
                "invalidation_conditions",
            ),
        )
        object.__setattr__(
            self,
            "target_policy",
            _normalize_required_text(self.target_policy, "target_policy"),
        )
        object.__setattr__(
            self,
            "exit_policy",
            _normalize_required_text(self.exit_policy, "exit_policy"),
        )
