"""Reproducible experiment-manifest vocabulary."""

from dataclasses import dataclass, field

from ai_trading_lab.domain.identifiers import DataSnapshotId, ExperimentId, VersionRef
from ai_trading_lab.domain.strategies import StrategyRef
from ai_trading_lab.domain.temporal import UtcTimestamp


def _require_digest(value: str) -> None:
    if not isinstance(value, str):
        raise TypeError("configuration_digest must be a string")
    if not value or value != value.strip():
        raise ValueError(
            "configuration_digest must be non-empty and contain no surrounding whitespace"
        )


@dataclass(frozen=True, slots=True)
class DataSnapshotRef:
    """Reference to an immutable data snapshot defined by the generic data foundation."""

    snapshot_id: DataSnapshotId
    data_version: VersionRef
    created_at: UtcTimestamp = field(compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.snapshot_id, DataSnapshotId):
            raise TypeError("snapshot_id must be a DataSnapshotId")
        if not isinstance(self.data_version, VersionRef):
            raise TypeError("data_version must be a VersionRef")
        if not isinstance(self.created_at, UtcTimestamp):
            raise TypeError("created_at must be a UtcTimestamp")


@dataclass(frozen=True, slots=True)
class ExperimentManifest:
    """Inputs required to identify a reproducible experiment, without running it."""

    experiment_id: ExperimentId
    strategy: StrategyRef
    data_snapshot: DataSnapshotRef
    configuration_digest: str
    code_version: VersionRef
    cost_assumption_version: VersionRef
    created_at: UtcTimestamp

    def __post_init__(self) -> None:
        if not isinstance(self.experiment_id, ExperimentId):
            raise TypeError("experiment_id must be an ExperimentId")
        if not isinstance(self.strategy, StrategyRef):
            raise TypeError("strategy must be a StrategyRef")
        if not isinstance(self.data_snapshot, DataSnapshotRef):
            raise TypeError("data_snapshot must be a DataSnapshotRef")
        _require_digest(self.configuration_digest)
        if not isinstance(self.code_version, VersionRef):
            raise TypeError("code_version must be a VersionRef")
        if not isinstance(self.cost_assumption_version, VersionRef):
            raise TypeError("cost_assumption_version must be a VersionRef")
        if not isinstance(self.created_at, UtcTimestamp):
            raise TypeError("created_at must be a UtcTimestamp")
