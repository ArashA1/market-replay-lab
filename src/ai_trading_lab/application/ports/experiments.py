"""Application-owned persistence boundary for experiment manifests."""

from typing import Protocol, runtime_checkable

from ai_trading_lab.domain.experiments import ExperimentManifest
from ai_trading_lab.domain.identifiers import ExperimentId


@runtime_checkable
class ExperimentStore(Protocol):
    """Persist and retrieve immutable experiment manifests."""

    def save(self, manifest: ExperimentManifest) -> None:
        """Persist *manifest*."""
        ...

    def get(self, experiment_id: ExperimentId) -> ExperimentManifest | None:
        """Return the identified manifest, or ``None`` when it is absent."""
        ...
