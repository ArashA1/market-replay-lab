"""Tests for reproducible experiment-manifest references."""

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from ai_trading_lab.domain.experiments import DataSnapshotRef, ExperimentManifest
from ai_trading_lab.domain.identifiers import (
    DataSnapshotId,
    ExperimentId,
    StrategyId,
    VersionRef,
)
from ai_trading_lab.domain.strategies import StrategyRef
from ai_trading_lab.domain.temporal import UtcTimestamp


def _timestamp(hour: int = 12) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 8, 5, hour, 0, tzinfo=UTC))


def _strategy() -> StrategyRef:
    return StrategyRef(StrategyId("momentum-001"), VersionRef("strategy-v1"))


def _snapshot() -> DataSnapshotRef:
    return DataSnapshotRef(
        snapshot_id=DataSnapshotId("snapshot-001"),
        data_version=VersionRef("data-v1"),
        created_at=_timestamp(11),
    )


def _manifest() -> ExperimentManifest:
    return ExperimentManifest(
        experiment_id=ExperimentId("experiment-001"),
        strategy=_strategy(),
        data_snapshot=_snapshot(),
        configuration_digest="sha256:configuration-001",
        code_version=VersionRef("git:abc123"),
        cost_assumption_version=VersionRef("costs-v1"),
        created_at=_timestamp(),
    )


def test_data_snapshot_ref_preserves_identity_version_and_creation_time() -> None:
    snapshot = _snapshot()

    assert snapshot.snapshot_id == DataSnapshotId("snapshot-001")
    assert snapshot.data_version == VersionRef("data-v1")
    assert snapshot.created_at == _timestamp(11)


def test_data_snapshot_ref_created_at_is_non_identity_audit_metadata() -> None:
    first = _snapshot()
    later_audit_record = DataSnapshotRef(
        first.snapshot_id,
        first.data_version,
        _timestamp(12),
    )

    assert first == later_audit_record
    assert hash(first) == hash(later_audit_record)


def test_data_snapshot_ref_rejects_untyped_fields() -> None:
    with pytest.raises(TypeError):
        DataSnapshotRef(cast(Any, "snapshot-001"), VersionRef("data-v1"), _timestamp())
    with pytest.raises(TypeError):
        DataSnapshotRef(DataSnapshotId("snapshot-001"), cast(Any, "data-v1"), _timestamp())
    with pytest.raises(TypeError):
        DataSnapshotRef(
            DataSnapshotId("snapshot-001"), VersionRef("data-v1"), cast(Any, datetime.now(UTC))
        )


def test_experiment_manifest_preserves_all_reproducibility_references() -> None:
    manifest = _manifest()

    assert manifest.experiment_id == ExperimentId("experiment-001")
    assert manifest.strategy == _strategy()
    assert manifest.data_snapshot == _snapshot()
    assert manifest.configuration_digest == "sha256:configuration-001"
    assert manifest.code_version == VersionRef("git:abc123")
    assert manifest.cost_assumption_version == VersionRef("costs-v1")
    assert manifest.created_at == _timestamp()


@pytest.mark.parametrize("invalid", ["", " ", " leading", "trailing "])
def test_experiment_manifest_rejects_invalid_configuration_digest(invalid: str) -> None:
    manifest = _manifest()

    with pytest.raises(ValueError):
        ExperimentManifest(
            manifest.experiment_id,
            manifest.strategy,
            manifest.data_snapshot,
            invalid,
            manifest.code_version,
            manifest.cost_assumption_version,
            manifest.created_at,
        )


@pytest.mark.parametrize(
    ("field", "invalid"),
    [
        ("experiment_id", "experiment-001"),
        ("strategy", "momentum-001"),
        ("data_snapshot", "snapshot-001"),
        ("configuration_digest", 123),
        ("code_version", "git:abc123"),
        ("cost_assumption_version", "costs-v1"),
        ("created_at", datetime(2026, 8, 5, tzinfo=UTC)),
    ],
)
def test_experiment_manifest_rejects_untyped_fields(field: str, invalid: object) -> None:
    manifest = _manifest()
    values: dict[str, object] = {
        "experiment_id": manifest.experiment_id,
        "strategy": manifest.strategy,
        "data_snapshot": manifest.data_snapshot,
        "configuration_digest": manifest.configuration_digest,
        "code_version": manifest.code_version,
        "cost_assumption_version": manifest.cost_assumption_version,
        "created_at": manifest.created_at,
    }
    values[field] = invalid

    with pytest.raises(TypeError):
        ExperimentManifest(**cast(Any, values))


def test_experiment_refs_are_frozen_slotted_and_hashable() -> None:
    manifest = _manifest()

    assert hash(manifest) == hash(_manifest())
    assert not hasattr(manifest, "__dict__")
    with pytest.raises((FrozenInstanceError, AttributeError)):
        manifest.configuration_digest = "changed"  # type: ignore[misc]
