"""Immutable typed DuckDB/Parquet historical snapshot storage regressions."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from ai_trading_lab.adapters.storage.duckdb_historical import ImmutableParquetArtifactCatalog
from ai_trading_lab.application.historical_fixtures import build_synthetic_fixture_set
from ai_trading_lab.application.historical_research import scan_momentum_relative_volume
from ai_trading_lab.application.historical_snapshot_codec import (
    canonical_snapshot_bytes,
    snapshot_from_canonical_bytes,
)
from ai_trading_lab.application.ports.historical import HistoricalSnapshotStore
from ai_trading_lab.domain.data import PointInTimeQuery, RevisionKind
from ai_trading_lab.domain.identifiers import InstrumentId, ListingId, VersionRef
from ai_trading_lab.domain.instruments import ListingAssignment, SymbolAssignment


def test_parquet_catalog_round_trips_full_typed_snapshot_and_scanner_boundary(
    tmp_path: Path,
) -> None:
    fixture = build_synthetic_fixture_set()
    catalog = ImmutableParquetArtifactCatalog(tmp_path / "catalog.duckdb", tmp_path / "artifacts")
    try:
        assert isinstance(catalog, HistoricalSnapshotStore)
        artifact = catalog.write_snapshot(fixture.snapshot)
        restored = catalog.read_snapshot(artifact)
        assert artifact.row_count == 1
        assert artifact.manifest_digest == fixture.manifest.digest
        assert canonical_snapshot_bytes(restored) == canonical_snapshot_bytes(fixture.snapshot)
        assert {action.action_id for action in restored.actions} == {
            action.action_id for action in fixture.actions
        }
        assert {
            (
                membership.lineage_id,
                membership.instrument.instrument_id,
                membership.effective_until,
            )
            for membership in restored.memberships
        } == {
            (
                membership.lineage_id,
                membership.instrument.instrument_id,
                membership.effective_until,
            )
            for membership in fixture.memberships
        }
        assert restored.critical_conflicts == fixture.snapshot.critical_conflicts
        assert restored.observation_conflicts == fixture.observation_conflicts
        assert restored.observation_conflicts[0].affected_instrument_ids == (InstrumentId("bbb"),)
        scan = scan_momentum_relative_volume(
            snapshot=restored,
            query=PointInTimeQuery(fixture.query, fixture.sessions[-1].closes_at),
            as_of_session=fixture.sessions[-1].session_date,
        )
        assert "bbb" in {item.instrument_id.value for item in scan.exclusions}
        assert catalog.write_snapshot(fixture.snapshot) == artifact
    finally:
        catalog.close()


def test_parquet_catalog_rejects_distinct_input_same_manifest_and_corrupt_bytes(
    tmp_path: Path,
) -> None:
    fixture = build_synthetic_fixture_set()
    catalog = ImmutableParquetArtifactCatalog(tmp_path / "catalog.duckdb", tmp_path / "artifacts")
    try:
        artifact = catalog.write_snapshot(fixture.snapshot)
        first = fixture.bars[0]
        changed_bar = replace(first, close=first.close + 1, high=first.high + 1)
        changed_snapshot = replace(fixture.snapshot, bars=(changed_bar, *fixture.bars[1:]))
        with pytest.raises(ValueError, match="distinct immutable input"):
            catalog.write_snapshot(changed_snapshot)
        artifact.path.write_bytes(b"not parquet")
        with pytest.raises(ValueError, match="content-identity"):
            catalog.read_snapshot(artifact)
    finally:
        catalog.close()


def test_canonical_snapshot_decode_rejects_an_unmapped_retained_conflict() -> None:
    fixture = build_synthetic_fixture_set()
    payload = json.loads(canonical_snapshot_bytes(fixture.snapshot))
    payload["critical_conflicts"] = []

    with pytest.raises(ValueError, match="fails typed historical reconstruction"):
        snapshot_from_canonical_bytes(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
        )


def test_canonical_snapshot_decode_rejects_remapped_conflict_instrument() -> None:
    fixture = build_synthetic_fixture_set()
    payload = json.loads(canonical_snapshot_bytes(fixture.snapshot))
    payload["critical_conflicts"][0]["instrument_id"] = "aaa"

    with pytest.raises(ValueError, match="fails typed historical reconstruction"):
        snapshot_from_canonical_bytes(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
        )


def test_snapshot_codec_rejects_bar_embedded_session_mismatch_and_round_trips_canonical_session() -> (
    None
):
    fixture = build_synthetic_fixture_set()
    encoded = canonical_snapshot_bytes(fixture.snapshot)
    restored = snapshot_from_canonical_bytes(encoded)
    assert restored.bars[0].session == next(
        session
        for session in restored.sessions
        if session.session_date == restored.bars[0].session_date
    )

    payload = json.loads(encoded)
    payload["bars"][0]["session"]["calendar_id"] = "m3-tampered-calendar"
    with pytest.raises(ValueError, match="fails typed historical reconstruction"):
        snapshot_from_canonical_bytes(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
        )


def test_snapshot_codec_rejects_action_outside_completed_session_calendar() -> None:
    fixture = build_synthetic_fixture_set()
    payload = json.loads(canonical_snapshot_bytes(fixture.snapshot))
    action = next(
        action for action in payload["actions"] if action["action_id"] == "synthetic-split-aaa"
    )
    action["effective_session"] = "2022-03-19"

    with pytest.raises(ValueError, match="fails typed historical reconstruction"):
        snapshot_from_canonical_bytes(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
        )


def test_snapshot_codec_requires_lossless_canonical_bytes() -> None:
    fixture = build_synthetic_fixture_set()
    canonical = canonical_snapshot_bytes(fixture.snapshot)
    assert canonical_snapshot_bytes(snapshot_from_canonical_bytes(canonical)) == canonical

    malformed_optional = json.loads(canonical)
    delisting = next(
        action for action in malformed_optional["actions"] if action["kind"] == "delisting"
    )
    assert delisting["split_ratio"] is None
    delisting["split_ratio"] = 1
    with pytest.raises(ValueError, match="not canonical"):
        snapshot_from_canonical_bytes(
            json.dumps(malformed_optional, sort_keys=True, separators=(",", ":")).encode("ascii")
        )

    unknown_field = json.loads(canonical)
    unknown_field["manifest"]["unexpected"] = "must not survive canonical decoding"
    with pytest.raises(ValueError, match="not canonical"):
        snapshot_from_canonical_bytes(
            json.dumps(unknown_field, sort_keys=True, separators=(",", ":")).encode("ascii")
        )


def test_canonical_snapshot_decode_preserves_and_rejects_malformed_membership_lineages() -> None:
    fixture = build_synthetic_fixture_set()
    payload = json.loads(canonical_snapshot_bytes(fixture.snapshot))
    assert all("lineage_id" in membership for membership in payload["memberships"])

    duplicate_version_payload = json.loads(json.dumps(payload))
    duplicate_version_payload["memberships"].append(duplicate_version_payload["memberships"][0])
    with pytest.raises(ValueError, match="fails typed historical reconstruction"):
        snapshot_from_canonical_bytes(
            json.dumps(duplicate_version_payload, sort_keys=True, separators=(",", ":")).encode(
                "ascii"
            )
        )

    ambiguous_topology_payload = json.loads(json.dumps(payload))
    duplicate_original = json.loads(json.dumps(ambiguous_topology_payload["memberships"][0]))
    duplicate_original["revision"]["version_id"] = "m3-duplicate-membership-original-v1"
    ambiguous_topology_payload["memberships"].append(duplicate_original)
    with pytest.raises(ValueError, match="fails typed historical reconstruction"):
        snapshot_from_canonical_bytes(
            json.dumps(ambiguous_topology_payload, sort_keys=True, separators=(",", ":")).encode(
                "ascii"
            )
        )


def test_canonical_snapshot_bytes_and_scanner_digest_ignore_revision_tuple_order() -> None:
    fixture = build_synthetic_fixture_set()
    bar = next(
        value
        for value in fixture.bars
        if value.instrument.instrument_id == InstrumentId("aaa")
        and value.session_date == fixture.sessions[40].session_date
    )
    action = next(value for value in fixture.actions if value.action_id == "synthetic-split-aaa")
    corrected_bar = replace(
        bar,
        close=bar.close + 1,
        high=bar.high + 1,
        revision=replace(
            bar.revision,
            kind=RevisionKind.CORRECTION,
            version_id=VersionRef("m3-canonical-bar-correction-v1"),
            predecessor_version_id=bar.revision.version_id,
        ),
    )
    corrected_action = replace(
        action,
        split_ratio=action.split_ratio + 1 if action.split_ratio is not None else None,
        revision=replace(
            action.revision,
            kind=RevisionKind.CORRECTION,
            version_id=VersionRef("m3-canonical-action-correction-v1"),
            predecessor_version_id=action.revision.version_id,
        ),
    )
    ordered = replace(
        fixture.snapshot,
        manifest=replace(fixture.manifest, bar_count=len(fixture.bars) + 1),
        bars=(*fixture.bars, corrected_bar),
        actions=(*fixture.actions, corrected_action),
    )
    swapped = replace(
        ordered,
        bars=tuple(reversed(ordered.bars)),
        actions=tuple(reversed(ordered.actions)),
    )
    query = PointInTimeQuery(fixture.query, fixture.sessions[-1].closes_at)

    assert canonical_snapshot_bytes(ordered) == canonical_snapshot_bytes(swapped)
    assert scan_momentum_relative_volume(
        snapshot=ordered, query=query, as_of_session=fixture.sessions[-1].session_date
    ) == scan_momentum_relative_volume(
        snapshot=swapped, query=query, as_of_session=fixture.sessions[-1].session_date
    )


def test_canonical_snapshot_bytes_ignore_tied_identity_assignment_input_order() -> None:
    fixture = build_synthetic_fixture_set()
    metadata = fixture.identity_assignments[0].metadata
    effective_time = fixture.identity_assignments[0].effective_time
    tied_listing = ListingAssignment(
        InstrumentId("canonical-tied-instrument"),
        ListingId("canonical-tied-listing"),
        effective_time,
        metadata,
    )
    tied_symbol = SymbolAssignment(
        ListingId("canonical-tied-listing"), "TIED", effective_time, metadata
    )
    ordered = replace(
        fixture.snapshot,
        identity_assignments=(*fixture.identity_assignments, tied_listing, tied_symbol),
    )
    reversed_input = replace(
        ordered,
        identity_assignments=(*fixture.identity_assignments, tied_symbol, tied_listing),
    )

    canonical = canonical_snapshot_bytes(ordered)
    assert canonical == canonical_snapshot_bytes(reversed_input)
    assert canonical_snapshot_bytes(snapshot_from_canonical_bytes(canonical)) == canonical


@pytest.mark.parametrize("malformed", (True, "1", 1.0))
@pytest.mark.parametrize(
    "path",
    (
        ("manifest", "source_artifacts", 0, "byte_length"),
        ("manifest", "bar_count"),
        ("manifest", "session_count"),
        ("bars", 0, "volume"),
    ),
)
def test_snapshot_codec_rejects_non_integer_authoritative_payloads(
    path: tuple[str | int, ...], malformed: object
) -> None:
    fixture = build_synthetic_fixture_set()
    payload = json.loads(canonical_snapshot_bytes(fixture.snapshot))
    target = payload
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = malformed

    with pytest.raises(ValueError, match="fails typed historical reconstruction"):
        snapshot_from_canonical_bytes(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
        )
