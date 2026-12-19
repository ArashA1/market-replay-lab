"""Local DuckDB/Parquet immutable historical snapshot storage; no provider or execution surface."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from ai_trading_lab.application.historical_snapshot_codec import (
    canonical_snapshot_bytes,
    snapshot_from_canonical_bytes,
)
from ai_trading_lab.domain.data import ContentHash, ContentHashAlgorithm, ContentIdentity
from ai_trading_lab.domain.historical import HistoricalSnapshot
from ai_trading_lab.domain.identifiers import VersionRef

_SCHEMA_VERSION = VersionRef("m3-historical-snapshot-parquet-v3")


@dataclass(frozen=True, slots=True)
class ParquetArtifact:
    """Verified immutable artifact bound to its manifest and complete canonical input content."""

    path: Path
    content: ContentIdentity
    input_content: ContentIdentity
    manifest_digest: str
    row_count: int
    schema_version: VersionRef

    def __post_init__(self) -> None:
        if not isinstance(self.path, Path):
            raise TypeError("path must be a pathlib.Path")
        if not isinstance(self.content, ContentIdentity) or not isinstance(
            self.input_content, ContentIdentity
        ):
            raise TypeError("content and input_content must be ContentIdentity values")
        if len(self.manifest_digest) != 64 or any(
            character not in "0123456789abcdef" for character in self.manifest_digest
        ):
            raise ValueError("manifest_digest must be a lowercase SHA-256 digest")
        if self.row_count != 1:
            raise ValueError(
                "a historical snapshot artifact must contain exactly one canonical row"
            )
        if not isinstance(self.schema_version, VersionRef):
            raise TypeError("schema_version must be a VersionRef")


class ImmutableParquetArtifactCatalog:
    """Persist, verify, and reconstruct full immutable snapshots through a local DuckDB catalog."""

    def __init__(self, catalog_database_path: Path, artifact_root: Path) -> None:
        if not isinstance(catalog_database_path, Path) or not isinstance(artifact_root, Path):
            raise TypeError("catalog_database_path and artifact_root must be pathlib.Path values")
        self._artifact_root = artifact_root.resolve(strict=False)
        self._artifact_root.mkdir(parents=True, exist_ok=True)
        self._connection = duckdb.connect(str(catalog_database_path))
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS historical_snapshot_parquet_catalog (
                artifact_sha256 VARCHAR PRIMARY KEY,
                artifact_byte_length BIGINT NOT NULL,
                relative_path VARCHAR NOT NULL UNIQUE,
                manifest_digest VARCHAR NOT NULL UNIQUE,
                input_sha256 VARCHAR NOT NULL,
                input_byte_length BIGINT NOT NULL,
                row_count BIGINT NOT NULL,
                schema_version VARCHAR NOT NULL
            )
            """
        )

    def close(self) -> None:
        """Close the local catalog connection."""
        self._connection.close()

    def write_snapshot(self, snapshot: HistoricalSnapshot) -> ParquetArtifact:
        """Publish exact canonical snapshot content once; reject a second input for its manifest."""
        if not isinstance(snapshot, HistoricalSnapshot):
            raise TypeError("snapshot must be a HistoricalSnapshot")
        if snapshot.manifest.bar_count != len(snapshot.bars):
            raise ValueError("snapshot manifest bar_count does not match input bars")
        input_bytes = canonical_snapshot_bytes(snapshot)
        input_content = ContentIdentity.from_bytes(input_bytes)
        existing = self._entry_for_manifest(snapshot.manifest.digest)
        if existing is not None:
            if existing.input_content != input_content:
                raise ValueError("a distinct immutable input already uses this manifest digest")
            self._verify_artifact(existing)
            return existing
        target = self._artifact_root / f"historical-snapshot-{snapshot.manifest.digest}.parquet"
        with TemporaryDirectory(dir=self._artifact_root) as temporary_directory:
            temporary_path = Path(temporary_directory) / "historical-snapshot.parquet"
            self._connection.execute("DROP TABLE IF EXISTS _historical_snapshot_export")
            self._connection.execute(
                "CREATE TEMP TABLE _historical_snapshot_export (canonical_json VARCHAR NOT NULL)"
            )
            self._connection.execute(
                "INSERT INTO _historical_snapshot_export VALUES (?)", [input_bytes.decode("ascii")]
            )
            escaped_path = str(temporary_path).replace("'", "''")
            self._connection.execute(
                "COPY _historical_snapshot_export TO '" + escaped_path + "' (FORMAT PARQUET)"
            )
            content = ContentIdentity.from_bytes(temporary_path.read_bytes())
            try:
                os.link(temporary_path, target)
            except FileExistsError:
                published = ContentIdentity.from_bytes(target.read_bytes())
                if published != content:
                    raise ValueError(
                        "immutable Parquet target exists with different bytes"
                    ) from None
        artifact = ParquetArtifact(
            target,
            content,
            input_content,
            snapshot.manifest.digest,
            1,
            _SCHEMA_VERSION,
        )
        self._append_catalog_entry(artifact)
        return artifact

    def read_snapshot(self, artifact: object) -> HistoricalSnapshot:
        """Verify catalog/file/input identities and reconstruct full typed records fail-closed."""
        if not isinstance(artifact, ParquetArtifact):
            raise TypeError("artifact must be a ParquetArtifact")
        registered = self._entry_for_manifest(artifact.manifest_digest)
        if registered != artifact:
            raise ValueError("artifact is not the exact immutable catalog entry for its manifest")
        self._verify_artifact(artifact)
        escaped_path = str(artifact.path).replace("'", "''")
        try:
            rows = self._connection.execute(
                "SELECT canonical_json FROM read_parquet('" + escaped_path + "')"
            ).fetchall()
        except duckdb.Error as error:
            raise ValueError("cataloged Parquet artifact is corrupt or unreadable") from error
        if len(rows) != artifact.row_count or len(rows) != 1 or not isinstance(rows[0][0], str):
            raise ValueError("cataloged Parquet row count or schema is invalid")
        canonical_input = rows[0][0].encode("ascii")
        if ContentIdentity.from_bytes(canonical_input) != artifact.input_content:
            raise ValueError("cataloged Parquet canonical input fails identity verification")
        snapshot = snapshot_from_canonical_bytes(canonical_input)
        if snapshot.digest != artifact.manifest_digest:
            raise ValueError("reconstructed snapshot manifest digest differs from catalog identity")
        if snapshot.manifest.bar_count != len(snapshot.bars):
            raise ValueError("reconstructed snapshot fails manifest bar-count validation")
        return snapshot

    def _verify_artifact(self, artifact: ParquetArtifact) -> None:
        if not artifact.path.is_file():
            raise ValueError("cataloged artifact is missing")
        if ContentIdentity.from_bytes(artifact.path.read_bytes()) != artifact.content:
            raise ValueError("cataloged artifact bytes fail content-identity verification")

    def _append_catalog_entry(self, artifact: ParquetArtifact) -> None:
        existing = self._entry_for_manifest(artifact.manifest_digest)
        if existing is not None:
            if existing != artifact:
                raise ValueError(
                    "manifest digest is already registered with distinct immutable content"
                )
            return
        self._connection.execute(
            "INSERT INTO historical_snapshot_parquet_catalog VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                artifact.content.content_hash.digest,
                artifact.content.byte_length,
                str(artifact.path.relative_to(self._artifact_root)),
                artifact.manifest_digest,
                artifact.input_content.content_hash.digest,
                artifact.input_content.byte_length,
                artifact.row_count,
                artifact.schema_version.value,
            ],
        )

    def _entry_for_manifest(self, manifest_digest: str) -> ParquetArtifact | None:
        row = self._connection.execute(
            """
            SELECT artifact_sha256, artifact_byte_length, relative_path, input_sha256,
                   input_byte_length, row_count, schema_version
            FROM historical_snapshot_parquet_catalog WHERE manifest_digest = ?
            """,
            [manifest_digest],
        ).fetchone()
        if row is None:
            return None
        return ParquetArtifact(
            self._artifact_root / row[2],
            _identity_from_catalog(str(row[0]), int(row[1])),
            _identity_from_catalog(str(row[3]), int(row[4])),
            manifest_digest,
            int(row[5]),
            VersionRef(row[6]),
        )


def _identity_from_catalog(digest: str, byte_length: int) -> ContentIdentity:
    """Reconstruct a SHA-256 identity without loading artifact bytes before integrity verification."""
    return ContentIdentity(ContentHash(ContentHashAlgorithm.SHA256, digest), byte_length)
