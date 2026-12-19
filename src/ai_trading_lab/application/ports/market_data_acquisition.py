"""Application-owned byte boundary for authorized historical market-data acquisition."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from typing import Protocol
from urllib.parse import unquote

from ai_trading_lab.domain.data import (
    Availability,
    ContentHash,
    ContentHashAlgorithm,
    ContentIdentity,
    QualityAssessment,
    QualityFinding,
    QualitySeverity,
    QualityStatus,
    RawArtifact,
    SourceReference,
)
from ai_trading_lab.domain.identifiers import ProvenanceId, RawArtifactId, SourceId
from ai_trading_lab.domain.temporal import TimestampQuality, UtcTimestamp

_SENSITIVE_NAME = re.compile(
    r"(?:api[_-]?key|apikey|authorization|credential|password|secret|signature|token)",
    re.IGNORECASE,
)

_ARTIFACT_CHECKPOINT_FIELDS = frozenset(
    {
        "acquired_at",
        "byte_length",
        "content_sha256",
        "raw_artifact",
        "relative_path",
        "request_id",
        "status_code",
    }
)
_RAW_ARTIFACT_CHECKPOINT_FIELDS = frozenset(
    {
        "artifact_id",
        "content_type",
        "provenance_id",
        "quality",
        "recorded_at",
        "source",
        "source_availability_quality",
        "source_available_at",
    }
)
_SOURCE_CHECKPOINT_FIELDS = frozenset({"source_id", "source_reference"})
_QUALITY_CHECKPOINT_FIELDS = frozenset({"findings", "status"})
_FINDING_CHECKPOINT_FIELDS = frozenset({"code", "detail", "severity"})


def _require_plain_text(value: object, *, field_name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a string")
    if not value or value != value.strip():
        raise ValueError(f"{field_name} must be non-empty without surrounding whitespace")
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ValueError(f"{field_name} must not contain control characters")
    return value


def _repeatedly_unquote(value: str) -> str:
    current = value
    for _ in range(len(value) + 1):
        decoded = unquote(current)
        if decoded == current:
            return decoded
        current = decoded
    raise ValueError("URL text has excessive percent-encoding")


def _require_checkpoint_object(
    value: object, *, fields: frozenset[str], field_name: str
) -> dict[str, object]:
    if type(value) is not dict or set(value) != fields:
        raise ValueError(f"{field_name} fields are invalid")
    return value


def _require_checkpoint_text(value: object, *, field_name: str) -> str:
    if type(value) is not str:
        raise ValueError(f"{field_name} must be an exact string")
    return _require_plain_text(value, field_name=field_name)


def _require_checkpoint_integer(value: object, *, field_name: str) -> int:
    if type(value) is not int:
        raise ValueError(f"{field_name} must be an exact integer")
    return value


def _require_checkpoint_timestamp(value: object, *, field_name: str) -> UtcTimestamp:
    text = _require_checkpoint_text(value, field_name=field_name)
    return UtcTimestamp(datetime.fromisoformat(text.replace("Z", "+00:00")))


@dataclass(frozen=True, slots=True)
class HistoricalDataRequest:
    """One canonical, secret-free GET request at the application/provider boundary."""

    path: str
    query: tuple[tuple[str, str], ...] = ()
    request_id: str = field(init=False)

    def __post_init__(self) -> None:
        path = _require_plain_text(self.path, field_name="path")
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError("path must be an absolute API path without an authority")
        if "?" in path or "#" in path or "\\" in path:
            raise ValueError("path must not contain a query, fragment, or backslash")
        if not isinstance(self.query, tuple):
            raise TypeError("query must be a tuple")
        normalized: list[tuple[str, str]] = []
        for item in self.query:
            if not isinstance(item, tuple) or len(item) != 2:
                raise TypeError("query entries must be two-item tuples")
            name = _require_plain_text(item[0], field_name="query name")
            value = _require_plain_text(item[1], field_name="query value")
            if _SENSITIVE_NAME.search(_repeatedly_unquote(name)):
                raise ValueError("credentials and secrets are prohibited from request queries")
            normalized.append((name, value))
        canonical_query = tuple(sorted(normalized))
        names = tuple(name for name, _ in canonical_query)
        if len(names) != len(set(names)):
            raise ValueError("query parameter names must not repeat")
        object.__setattr__(self, "query", canonical_query)
        identity = json.dumps(
            {"method": "GET", "path": path, "query": canonical_query},
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        object.__setattr__(self, "request_id", sha256(identity).hexdigest())


@dataclass(frozen=True, slots=True)
class AcquiredArtifact:
    """Secret-free identity and integrity metadata for one immutable private raw response."""

    request_id: str
    content_sha256: str
    byte_length: int
    relative_path: str
    acquired_at: UtcTimestamp
    status_code: int
    raw_artifact: RawArtifact

    def __post_init__(self) -> None:
        for value, name in (
            (self.request_id, "request_id"),
            (self.content_sha256, "content_sha256"),
            (self.relative_path, "relative_path"),
        ):
            _require_plain_text(value, field_name=name)
        if len(self.request_id) != 64 or len(self.content_sha256) != 64:
            raise ValueError("request and content identities must be lowercase SHA-256 values")
        if any(character not in "0123456789abcdef" for character in self.request_id):
            raise ValueError("request_id must be lowercase hexadecimal")
        if any(character not in "0123456789abcdef" for character in self.content_sha256):
            raise ValueError("content_sha256 must be lowercase hexadecimal")
        if isinstance(self.byte_length, bool) or not isinstance(self.byte_length, int):
            raise TypeError("byte_length must be an integer")
        if self.byte_length < 0:
            raise ValueError("byte_length must not be negative")
        if not isinstance(self.acquired_at, UtcTimestamp):
            raise TypeError("acquired_at must be a UtcTimestamp")
        if isinstance(self.status_code, bool) or not isinstance(self.status_code, int):
            raise TypeError("status_code must be an integer")
        if self.status_code != 200:
            raise ValueError("only successful GET responses may become artifacts")
        if not isinstance(self.raw_artifact, RawArtifact):
            raise TypeError("raw_artifact must be a RawArtifact")
        if self.raw_artifact.artifact_id.value != f"{self.request_id}:{self.content_sha256}":
            raise ValueError("raw artifact identity must bind request and content identities")
        if self.raw_artifact.content.content_hash.digest != self.content_sha256:
            raise ValueError("raw artifact content digest must match content_sha256")
        if self.raw_artifact.content.byte_length != self.byte_length:
            raise ValueError("raw artifact length must match byte_length")
        if self.raw_artifact.availability.ingested_at != self.acquired_at:
            raise ValueError("raw artifact ingestion time must match acquired_at")

    def as_dict(self) -> dict[str, object]:
        """Return strict, secret-free checkpoint metadata including generic raw lineage."""
        raw = self.raw_artifact
        return {
            "acquired_at": self.acquired_at.value.isoformat().replace("+00:00", "Z"),
            "byte_length": self.byte_length,
            "content_sha256": self.content_sha256,
            "raw_artifact": {
                "artifact_id": raw.artifact_id.value,
                "content_type": raw.content_type,
                "provenance_id": raw.provenance_id.value,
                "quality": {
                    "findings": [
                        {
                            "code": finding.code,
                            "detail": finding.detail,
                            "severity": finding.severity.value,
                        }
                        for finding in raw.quality.findings
                    ],
                    "status": raw.quality.status.value,
                },
                "recorded_at": raw.recorded_at.value.isoformat().replace("+00:00", "Z"),
                "source": {
                    "source_id": raw.source.source_id.value,
                    "source_reference": raw.source.source_reference,
                },
                "source_availability_quality": (raw.availability.source_availability_quality.value),
                "source_available_at": raw.availability.source_available_at.value.isoformat().replace(
                    "+00:00", "Z"
                ),
            },
            "relative_path": self.relative_path,
            "request_id": self.request_id,
            "status_code": self.status_code,
        }

    @classmethod
    def from_dict(cls, value: object) -> AcquiredArtifact:
        """Reconstruct strict checkpoint metadata; reject missing or altered lineage fields."""
        try:
            artifact_value = _require_checkpoint_object(
                value,
                fields=_ARTIFACT_CHECKPOINT_FIELDS,
                field_name="artifact checkpoint",
            )
            raw_value = _require_checkpoint_object(
                artifact_value["raw_artifact"],
                fields=_RAW_ARTIFACT_CHECKPOINT_FIELDS,
                field_name="raw artifact checkpoint",
            )
            source_value = _require_checkpoint_object(
                raw_value["source"],
                fields=_SOURCE_CHECKPOINT_FIELDS,
                field_name="raw artifact source checkpoint",
            )
            quality_value = _require_checkpoint_object(
                raw_value["quality"],
                fields=_QUALITY_CHECKPOINT_FIELDS,
                field_name="raw artifact quality checkpoint",
            )
            findings_value = quality_value["findings"]
            if type(findings_value) is not list:
                raise ValueError("raw artifact findings must be an exact list")
            findings: list[QualityFinding] = []
            for item in findings_value:
                finding_value = _require_checkpoint_object(
                    item,
                    fields=_FINDING_CHECKPOINT_FIELDS,
                    field_name="raw artifact finding checkpoint",
                )
                findings.append(
                    QualityFinding(
                        _require_checkpoint_text(finding_value["code"], field_name="finding code"),
                        QualitySeverity(
                            _require_checkpoint_text(
                                finding_value["severity"], field_name="finding severity"
                            )
                        ),
                        _require_checkpoint_text(
                            finding_value["detail"], field_name="finding detail"
                        ),
                    )
                )
            acquired_at = _require_checkpoint_timestamp(
                artifact_value["acquired_at"], field_name="acquired_at"
            )
            content = ContentIdentity(
                ContentHash(
                    ContentHashAlgorithm.SHA256,
                    _require_checkpoint_text(
                        artifact_value["content_sha256"], field_name="content_sha256"
                    ),
                ),
                _require_checkpoint_integer(
                    artifact_value["byte_length"], field_name="byte_length"
                ),
            )
            availability = Availability(
                _require_checkpoint_timestamp(
                    raw_value["source_available_at"], field_name="source_available_at"
                ),
                TimestampQuality(
                    _require_checkpoint_text(
                        raw_value["source_availability_quality"],
                        field_name="source_availability_quality",
                    )
                ),
                acquired_at,
            )
            content_type = raw_value["content_type"]
            if content_type is not None and type(content_type) is not str:
                raise ValueError("content_type must be an exact string or null")
            raw_artifact = RawArtifact(
                RawArtifactId(
                    _require_checkpoint_text(raw_value["artifact_id"], field_name="artifact_id")
                ),
                ProvenanceId(
                    _require_checkpoint_text(raw_value["provenance_id"], field_name="provenance_id")
                ),
                SourceReference(
                    SourceId(
                        _require_checkpoint_text(source_value["source_id"], field_name="source_id")
                    ),
                    _require_checkpoint_text(
                        source_value["source_reference"], field_name="source_reference"
                    ),
                ),
                content,
                availability,
                _require_checkpoint_timestamp(raw_value["recorded_at"], field_name="recorded_at"),
                QualityAssessment(
                    QualityStatus(
                        _require_checkpoint_text(
                            quality_value["status"], field_name="quality status"
                        )
                    ),
                    tuple(findings),
                ),
                content_type=content_type,
            )
            artifact = cls(
                _require_checkpoint_text(artifact_value["request_id"], field_name="request_id"),
                _require_checkpoint_text(
                    artifact_value["content_sha256"], field_name="content_sha256"
                ),
                _require_checkpoint_integer(
                    artifact_value["byte_length"], field_name="byte_length"
                ),
                _require_checkpoint_text(
                    artifact_value["relative_path"], field_name="relative_path"
                ),
                acquired_at,
                _require_checkpoint_integer(
                    artifact_value["status_code"], field_name="status_code"
                ),
                raw_artifact,
            )
            if artifact.as_dict() != artifact_value:
                raise ValueError("artifact checkpoint is not canonical")
            return artifact
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("artifact checkpoint is invalid") from error


@dataclass(frozen=True, slots=True)
class AcquiredPayload:
    """One exact raw body plus immutable private-storage evidence."""

    artifact: AcquiredArtifact
    body: bytes = field(repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.artifact, AcquiredArtifact):
            raise TypeError("artifact must be AcquiredArtifact")
        if type(self.body) is not bytes:
            raise TypeError("body must be exact built-in bytes")
        if len(self.body) != self.artifact.byte_length:
            raise ValueError("body length does not match artifact metadata")
        if sha256(self.body).hexdigest() != self.artifact.content_sha256:
            raise ValueError("body digest does not match artifact metadata")


class HistoricalDataAcquisitionPort(Protocol):
    """Replaceable application boundary; only authorized GET semantics cross it."""

    def acquire(self, request: HistoricalDataRequest) -> AcquiredPayload:
        """Acquire and privately freeze one exact raw response."""

    def load(self, artifact: AcquiredArtifact) -> AcquiredPayload:
        """Load an already frozen raw response after integrity verification."""


def utc_timestamp(value: datetime) -> UtcTimestamp:
    """Construct the repository UTC timestamp type without accepting naive clocks."""
    return UtcTimestamp(value)
