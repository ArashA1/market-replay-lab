"""Strategy identity and classification vocabulary."""

from dataclasses import dataclass
from enum import StrEnum

from ai_trading_lab.domain.identifiers import StrategyId, VersionRef


class TradingHorizon(StrEnum):
    """Approved high-level decision horizons."""

    DAY_TRADE = "day_trade"
    SWING = "swing"


class StrategyFamily(StrEnum):
    """Broad, framework-independent strategy classifications."""

    MOMENTUM = "momentum"
    MEAN_REVERSION = "mean_reversion"
    EVENT_DRIVEN = "event_driven"
    EARNINGS = "earnings"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class StrategyRef:
    """Reference to an exact strategy identity and version."""

    strategy_id: StrategyId
    version: VersionRef

    def __post_init__(self) -> None:
        if not isinstance(self.strategy_id, StrategyId):
            raise TypeError("strategy_id must be a StrategyId")
        if not isinstance(self.version, VersionRef):
            raise TypeError("version must be a VersionRef")


@dataclass(frozen=True, slots=True)
class StrategySpecification:
    """Minimal permanent description of a strategy definition."""

    strategy: StrategyRef
    name: str
    family: StrategyFamily
    horizon: TradingHorizon

    def __post_init__(self) -> None:
        if not isinstance(self.strategy, StrategyRef):
            raise TypeError("strategy must be a StrategyRef")
        if not isinstance(self.name, str):
            raise TypeError("name must be a string")
        if not self.name or self.name != self.name.strip():
            raise ValueError("name must be non-empty and contain no surrounding whitespace")
        if not isinstance(self.family, StrategyFamily):
            raise TypeError("family must be a StrategyFamily")
        if not isinstance(self.horizon, TradingHorizon):
            raise TypeError("horizon must be a TradingHorizon")
