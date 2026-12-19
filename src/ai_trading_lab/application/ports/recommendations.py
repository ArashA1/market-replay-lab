"""Application-owned persistence boundary for recommendations."""

from typing import Protocol, runtime_checkable

from ai_trading_lab.domain.identifiers import RecommendationId
from ai_trading_lab.domain.recommendations import Recommendation


@runtime_checkable
class RecommendationStore(Protocol):
    """Persist and retrieve immutable research recommendations."""

    def save(self, recommendation: Recommendation) -> None:
        """Persist *recommendation*."""
        ...

    def get(self, recommendation_id: RecommendationId) -> Recommendation | None:
        """Return the identified recommendation, or ``None`` when it is absent."""
        ...
