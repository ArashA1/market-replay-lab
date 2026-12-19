"""Disabled-by-default M4 public-source boundary adapters and hardened XML feed parsing.

This module intentionally has no HTTP client, credentials, browser integration, background loop,
or scheduler.  A future explicitly approved source connection may replace one disabled adapter
while reusing these boundary validation and domain-conversion functions.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import cast
from urllib.parse import urlsplit
from xml.etree.ElementTree import Element

from defusedxml import ElementTree  # type: ignore[import-untyped]
from defusedxml.common import DefusedXmlException  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, field_validator

from ai_trading_lab.application.ports.public_signals import (
    AcquisitionState,
    PublicSignalAcquisitionAdapter,
    PublicSignalAcquisitionRequest,
    PublicSignalAcquisitionResult,
)
from ai_trading_lab.domain.data import (
    Availability,
    ContentIdentity,
    QualityAssessment,
    RawArtifact,
    SourceReference,
    TimestampFact,
)
from ai_trading_lab.domain.identifiers import (
    ProvenanceId,
    PublicDocumentId,
    RawArtifactId,
    SourceId,
)
from ai_trading_lab.domain.provenance import validate_inert_source_reference
from ai_trading_lab.domain.public_signals import (
    AcquisitionMetadata,
    DocumentTimeline,
    PublicDocumentEnvelope,
    PublicSourceKind,
    PublicSourcePolicy,
    RawRetentionMode,
    public_source_policy_definition,
    source_policy_allows_reference,
)
from ai_trading_lab.domain.temporal import TimestampQuality, TimestampRole, UtcTimestamp, to_utc


class ExternalDocumentTimelineFact(BaseModel):
    """One untrusted source or local document fact with an explicit timestamp quality."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    role: TimestampRole
    at: datetime
    quality: TimestampQuality
    original_text: str | None = None
    original_timezone: str | None = None

    @field_validator("at")
    @classmethod
    def _validate_at(cls, value: datetime) -> datetime:
        return to_utc(value)

    @field_validator("role")
    @classmethod
    def _validate_role(cls, value: TimestampRole) -> TimestampRole:
        if value in {
            TimestampRole.AVAILABLE_AT,
            TimestampRole.INGESTED_AT,
            TimestampRole.RECORDED_AT,
            TimestampRole.DECISION_AT,
        }:
            raise ValueError(
                "document boundary facts must not replace dedicated availability or decision"
            )
        return value

    @field_validator("quality")
    @classmethod
    def _validate_quality(cls, value: TimestampQuality) -> TimestampQuality:
        if value is TimestampQuality.UNKNOWN:
            raise ValueError("a document timeline fact with a value must not have unknown quality")
        return value

    def to_domain(self) -> TimestampFact:
        """Convert an explicitly quality-bearing boundary fact into a trusted value object."""
        return TimestampFact(
            self.role,
            UtcTimestamp(self.at),
            self.quality,
            self.original_text,
            self.original_timezone,
        )


class ExternalHttpResponse(BaseModel):
    """Strict untrusted transport payload at the external-source boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    requested_reference: str | None = None
    final_reference: str
    redirect_references: tuple[str, ...] = ()
    status_code: int
    content_type: str
    content: bytes
    source_available_at: datetime | None = None
    source_published_at: datetime | None = None
    provider_received_at: datetime | None = None
    timeline_facts: tuple[ExternalDocumentTimelineFact, ...] = ()

    @field_validator("final_reference")
    @classmethod
    def _validate_final_reference(cls, value: str) -> str:
        validate_inert_source_reference(value)
        return value

    @field_validator("requested_reference")
    @classmethod
    def _validate_requested_reference(cls, value: str | None) -> str | None:
        if value is not None:
            validate_inert_source_reference(value)
        return value

    @field_validator("redirect_references")
    @classmethod
    def _validate_redirect_references(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for reference in value:
            validate_inert_source_reference(reference)
        return value

    @field_validator("content_type")
    @classmethod
    def _normalize_content_type(cls, value: str) -> str:
        normalized = value.split(";", maxsplit=1)[0].strip().lower()
        if not normalized or "/" not in normalized:
            raise ValueError("content_type must contain a media type")
        return normalized

    @field_validator("source_available_at", "source_published_at", "provider_received_at")
    @classmethod
    def _validate_timestamp(cls, value: datetime | None) -> datetime | None:
        return None if value is None else to_utc(value)

    @field_validator("timeline_facts")
    @classmethod
    def _validate_timeline_facts(
        cls, value: tuple[ExternalDocumentTimelineFact, ...]
    ) -> tuple[ExternalDocumentTimelineFact, ...]:
        roles = tuple(fact.role for fact in value)
        if len(roles) != len(set(roles)):
            raise ValueError("timeline_facts must not repeat a timestamp role")
        return value


class ExternalFeedEntry(BaseModel):
    """Strict parsed RSS/Atom boundary entry; titles and links are inert source data."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    title: str
    reference: str
    published_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def _validate_title(cls, value: str) -> str:
        if not value or value != value.strip():
            raise ValueError("title must be non-empty text without surrounding whitespace")
        return value

    @field_validator("reference")
    @classmethod
    def _validate_reference(cls, value: str) -> str:
        validate_inert_source_reference(value)
        return value

    @field_validator("published_at")
    @classmethod
    def _validate_published_at(cls, value: datetime | None) -> datetime | None:
        return None if value is None else to_utc(value)


def parse_issuer_ir_feed(
    content: bytes, *, max_content_bytes: int
) -> tuple[ExternalFeedEntry, ...]:
    """Parse a bounded RSS/Atom feed using defusedxml without fetching or following links."""
    if not isinstance(content, bytes):
        raise TypeError("content must be bytes")
    if not isinstance(max_content_bytes, int) or isinstance(max_content_bytes, bool):
        raise TypeError("max_content_bytes must be an integer")
    if max_content_bytes <= 0:
        raise ValueError("max_content_bytes must be positive")
    if len(content) > max_content_bytes:
        raise ValueError("XML feed exceeds the configured byte limit")
    try:
        root = cast(Element, ElementTree.fromstring(content))
    except (DefusedXmlException, ElementTree.ParseError) as error:
        raise ValueError("issuer feed is malformed or uses prohibited XML features") from error

    entries: list[ExternalFeedEntry] = []
    for element in root.iter():
        if _local_name(element.tag) not in {"item", "entry"}:
            continue
        title = _child_text(element, {"title"})
        reference = _entry_reference(element)
        published = _child_text(element, {"published", "updated", "pubdate"})
        if title is None or reference is None:
            continue
        entries.append(
            ExternalFeedEntry(
                title=title,
                reference=reference,
                published_at=_parse_feed_timestamp(published) if published is not None else None,
            )
        )
    return tuple(entries)


def public_document_from_response(
    response: ExternalHttpResponse,
    policy: PublicSourcePolicy,
    *,
    document_id: PublicDocumentId,
    artifact_id: RawArtifactId,
    provenance_id: ProvenanceId,
    requested_at: UtcTimestamp,
    ingested_at: UtcTimestamp,
    recorded_at: UtcTimestamp,
    quality: QualityAssessment,
) -> PublicDocumentEnvelope:
    """Convert one validated response to an immutable envelope after fail-closed safety checks."""
    if not isinstance(response, ExternalHttpResponse):
        raise TypeError("response must be an ExternalHttpResponse")
    if not isinstance(policy, PublicSourcePolicy):
        raise TypeError("policy must be a PublicSourcePolicy")
    for value, expected, field in (
        (document_id, PublicDocumentId, "document_id"),
        (artifact_id, RawArtifactId, "artifact_id"),
        (provenance_id, ProvenanceId, "provenance_id"),
        (requested_at, UtcTimestamp, "requested_at"),
        (ingested_at, UtcTimestamp, "ingested_at"),
        (recorded_at, UtcTimestamp, "recorded_at"),
        (quality, QualityAssessment, "quality"),
    ):
        if not isinstance(value, expected):
            raise TypeError(f"{field} must be a {expected.__name__}")
    policy_definition = public_source_policy_definition(policy)
    if not policy_definition.acquisition_enabled:
        raise ValueError("source policy is disabled pending external entitlement evidence")
    _validate_response_safety(response, policy)
    source = SourceReference(policy_definition.source_id, response.final_reference)
    requested_source = SourceReference(
        policy_definition.source_id,
        response.requested_reference or response.final_reference,
    )
    redirects = tuple(
        SourceReference(policy_definition.source_id, reference)
        for reference in response.redirect_references
    )
    source_available_at = (
        UtcTimestamp(response.source_available_at)
        if response.source_available_at is not None
        else ingested_at
    )
    if (
        response.source_published_at is not None
        and UtcTimestamp(response.source_published_at) > source_available_at
    ):
        raise ValueError("source publication time must not be after source availability")
    availability_quality = (
        TimestampQuality.KNOWN
        if response.source_available_at is not None
        else TimestampQuality.INFERRED
    )
    legacy_source_timestamps = tuple(
        timestamp
        for timestamp in (
            None
            if response.source_published_at is None
            else TimestampFact(
                TimestampRole.SOURCE_PUBLISHED_AT,
                UtcTimestamp(response.source_published_at),
                TimestampQuality.KNOWN,
            ),
            None
            if response.provider_received_at is None
            else TimestampFact(
                TimestampRole.PROVIDER_RECEIVED_AT,
                UtcTimestamp(response.provider_received_at),
                TimestampQuality.KNOWN,
            ),
        )
        if timestamp is not None
    )
    response_timestamps = tuple(fact.to_domain() for fact in response.timeline_facts)
    source_timestamps = (*legacy_source_timestamps, *response_timestamps)
    source_roles = tuple(timestamp.role for timestamp in source_timestamps)
    if len(source_roles) != len(set(source_roles)):
        raise ValueError("response timeline conflicts with legacy source timestamp fields")
    raw_source_timestamps = tuple(
        timestamp
        for timestamp in source_timestamps
        if timestamp.role not in {TimestampRole.PARSED_AT, TimestampRole.ALERTED_AT}
    )
    identity = ContentIdentity.from_bytes(response.content)
    artifact = RawArtifact(
        artifact_id,
        provenance_id,
        source,
        identity,
        Availability(source_available_at, availability_quality, ingested_at),
        recorded_at,
        quality,
        raw_source_timestamps,
        response.content_type,
    )
    artifact_roles = {timestamp.role for timestamp in raw_source_timestamps}
    timeline = DocumentTimeline(
        (
            *DocumentTimeline.from_artifact(artifact).facts,
            *(
                timestamp
                for timestamp in response_timestamps
                if timestamp.role not in artifact_roles
            ),
        )
    )
    return PublicDocumentEnvelope(
        document_id,
        policy_definition.source_kind,
        artifact,
        policy_definition.retention,
        policy_definition.retention_terms_version,
        AcquisitionMetadata(
            requested_at,
            requested_source,
            source,
            response.status_code,
            response.content_type,
            identity,
            len(response.content),
            redirects,
        ),
        policy,
        response.content
        if policy_definition.retention is RawRetentionMode.RETAIN_EXACT_BYTES
        else None,
        timeline,
    )


def deterministic_retry_at(
    attempted_at: UtcTimestamp,
    *,
    consecutive_failures: int,
    base_delay: timedelta,
    maximum_delay: timedelta,
) -> UtcTimestamp:
    """Return a bounded exponential retry time without scheduling or attempting a source call."""
    if not isinstance(attempted_at, UtcTimestamp):
        raise TypeError("attempted_at must be a UtcTimestamp")
    if not isinstance(consecutive_failures, int) or isinstance(consecutive_failures, bool):
        raise TypeError("consecutive_failures must be an integer")
    if consecutive_failures < 0:
        raise ValueError("consecutive_failures must be nonnegative")
    if not isinstance(base_delay, timedelta) or not isinstance(maximum_delay, timedelta):
        raise TypeError("backoff delays must be timedelta values")
    if base_delay <= timedelta() or maximum_delay < base_delay:
        raise ValueError("backoff delays must be positive and ordered")
    retry_delay = _bounded_exponential_delay(
        base_delay,
        maximum_delay,
        max(consecutive_failures - 1, 0),
    )
    try:
        retry_at = attempted_at.value + retry_delay
    except OverflowError as error:
        raise ValueError("capped retry timestamp cannot be represented") from error
    return UtcTimestamp(retry_at)


def _bounded_exponential_delay(
    base_delay: timedelta,
    maximum_delay: timedelta,
    exponent: int,
) -> timedelta:
    """Cap exponential backoff before constructing an unrepresentable timedelta."""
    base_microseconds = _timedelta_microseconds(base_delay)
    maximum_microseconds = _timedelta_microseconds(maximum_delay)
    quotient, remainder = divmod(maximum_microseconds, base_microseconds)
    cap_multiplier = quotient + int(remainder != 0)

    # This bound keeps the shift small even when a caller supplies an arbitrarily large int.
    if exponent >= cap_multiplier.bit_length():
        return maximum_delay
    multiplier = 1 << exponent
    if multiplier >= cap_multiplier:
        return maximum_delay
    return timedelta(microseconds=base_microseconds * multiplier)


def _timedelta_microseconds(value: timedelta) -> int:
    """Return the exact integer microseconds represented by one timedelta."""
    return ((value.days * 86_400 + value.seconds) * 1_000_000) + value.microseconds


@dataclass(frozen=True, slots=True)
class DisabledPublicSourceAdapter(PublicSignalAcquisitionAdapter):
    """A replaceable source adapter that intentionally makes no network attempt by default."""

    source_id: SourceId
    source_kind: PublicSourceKind

    def acquire(self, request: PublicSignalAcquisitionRequest) -> PublicSignalAcquisitionResult:
        if not isinstance(request, PublicSignalAcquisitionRequest):
            raise TypeError("request must be a PublicSignalAcquisitionRequest")
        if (
            request.source.source_id != self.source_id
            or request.source_kind is not self.source_kind
        ):
            raise ValueError("request does not match this disabled source adapter")
        return PublicSignalAcquisitionResult(
            self.source_id,
            self.source_kind,
            AcquisitionState.DISABLED,
        )


class SecEdgarAdapter(DisabledPublicSourceAdapter):
    """Disabled SEC EDGAR adapter placeholder with no client or network capability."""

    def __init__(self) -> None:
        super().__init__(SourceId("sec-edgar"), PublicSourceKind.SEC_EDGAR)


class BenzingaAdapter(DisabledPublicSourceAdapter):
    """Disabled Benzinga adapter placeholder with no account or credential capability."""

    def __init__(self) -> None:
        super().__init__(SourceId("benzinga"), PublicSourceKind.BENZINGA)


class IssuerIrFeedAdapter(DisabledPublicSourceAdapter):
    """Disabled issuer IR RSS/Atom adapter placeholder; feed parsing remains local only."""

    def __init__(self) -> None:
        super().__init__(SourceId("issuer-ir"), PublicSourceKind.ISSUER_IR)


class WireDiscoveryAdapter(DisabledPublicSourceAdapter):
    """Disabled wire discovery adapter placeholder for permitted release sources."""

    def __init__(self) -> None:
        super().__init__(SourceId("wire-discovery"), PublicSourceKind.WIRE_DISCOVERY)


class GovernmentAnnouncementAdapter(DisabledPublicSourceAdapter):
    """Disabled government-announcement adapter placeholder with no browser or HTTP behavior."""

    def __init__(self) -> None:
        super().__init__(SourceId("government"), PublicSourceKind.GOVERNMENT)


class HouseDisclosureAdapter(DisabledPublicSourceAdapter):
    """Disabled House disclosure adapter placeholder with no account or source connection."""

    def __init__(self) -> None:
        super().__init__(SourceId("house"), PublicSourceKind.HOUSE)


class SenateDisclosureAdapter(DisabledPublicSourceAdapter):
    """Disabled Senate disclosure adapter placeholder with no account or source connection."""

    def __init__(self) -> None:
        super().__init__(SourceId("senate"), PublicSourceKind.SENATE)


def _validate_response_safety(response: ExternalHttpResponse, policy: PublicSourcePolicy) -> None:
    policy_definition = public_source_policy_definition(policy)
    if not 200 <= response.status_code < 300:
        raise ValueError("source response status must be a successful 2xx code")
    if response.content_type not in policy_definition.allowed_content_types:
        raise ValueError("source response content type is not allowed by policy")
    if len(response.content) > policy_definition.max_content_bytes:
        raise ValueError("source response exceeds the configured byte limit")
    if response.redirect_references and response.requested_reference is None:
        raise ValueError("source response redirect route must retain the requested reference")
    requested_reference = response.requested_reference or response.final_reference
    redirect_count = len(response.redirect_references) + int(
        requested_reference != response.final_reference
    )
    if redirect_count > policy_definition.max_redirects:
        raise ValueError("source response exceeds the configured redirect limit")
    references = (requested_reference, *response.redirect_references, response.final_reference)
    if not (
        not response.redirect_references and requested_reference == response.final_reference
    ) and len(references) != len(set(references)):
        raise ValueError("source response redirect chain contains a loop")
    for item in references:
        parsed = urlsplit(item)
        if parsed.scheme.casefold() != "https" or parsed.hostname is None:
            raise ValueError("source response references must use HTTPS absolute URLs")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("source response references must not contain URI userinfo")
        try:
            port = parsed.port
        except ValueError as error:
            raise ValueError("source response reference has an invalid port") from error
        if port not in {None, 443}:
            raise ValueError("source response reference must use the HTTPS default port")
        source_reference = SourceReference(policy_definition.source_id, item)
        if not source_policy_allows_reference(policy, source_reference):
            raise ValueError("source response reference host is not allowed by policy")


def _local_name(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", maxsplit=1)[-1].casefold()


def _child_text(element: Element, names: set[str]) -> str | None:
    for child in element:
        if _local_name(child.tag) in names and child.text is not None:
            text = child.text.strip()
            if text:
                return text
    return None


def _entry_reference(element: Element) -> str | None:
    for child in element:
        if _local_name(child.tag) != "link":
            continue
        href = child.attrib.get("href")
        if href is not None and href.strip():
            return href.strip()
        if child.text is not None and child.text.strip():
            return child.text.strip()
    return None


def _parse_feed_timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError) as error:
            raise ValueError(
                "feed entry timestamp is not an accepted ISO or RFC 2822 timestamp"
            ) from error
    return to_utc(parsed)
