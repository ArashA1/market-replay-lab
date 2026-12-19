"""Generic source-adapter contract with no provider implementation or network behavior."""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ai_trading_lab.domain.data import (
    Availability,
    QualityAssessment,
    SourceReference,
    TimestampFact,
    validate_raw_source_timestamps,
)
from ai_trading_lab.domain.relationships import (
    IssuerEndpoint,
    RelationshipEndpoint,
    SecurityEndpoint,
)
from ai_trading_lab.domain.temporal import UtcTimestamp


def _require_text(value: str, *, field: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if not value or value != value.strip():
        raise ValueError(f"{field} must be non-empty and contain no surrounding whitespace")


@dataclass(frozen=True, slots=True)
class SourceCaptureRequest:
    """A generic, non-provider-specific request associated with an approved endpoint type."""

    endpoint: RelationshipEndpoint
    requested_at: UtcTimestamp

    def __post_init__(self) -> None:
        if not isinstance(self.endpoint, (IssuerEndpoint, SecurityEndpoint)):
            raise TypeError("endpoint must be an IssuerEndpoint or SecurityEndpoint")
        if not isinstance(self.requested_at, UtcTimestamp):
            raise TypeError("requested_at must be a UtcTimestamp")


@dataclass(frozen=True, slots=True)
class CapturedRawContent:
    """Untrusted raw bytes and metadata returned by a future typed source adapter."""

    source: SourceReference
    content: bytes
    availability: Availability
    quality: QualityAssessment
    source_timestamps: tuple[TimestampFact, ...] = ()
    content_type: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.source, SourceReference):
            raise TypeError("source must be a SourceReference")
        if not isinstance(self.content, bytes):
            raise TypeError("content must be bytes")
        if not isinstance(self.availability, Availability):
            raise TypeError("availability must be an Availability")
        if not isinstance(self.quality, QualityAssessment):
            raise TypeError("quality must be a QualityAssessment")
        validate_raw_source_timestamps(self.source_timestamps)
        if self.content_type is not None:
            _require_text(self.content_type, field="content_type")


@runtime_checkable
class SourceAdapter(Protocol):
    """Replaceable typed boundary; concrete adapters are deliberately later milestone work."""

    def capture(self, request: SourceCaptureRequest) -> tuple[CapturedRawContent, ...]:
        """Return captured, untrusted raw content for *request* without normalizing it."""
        ...
