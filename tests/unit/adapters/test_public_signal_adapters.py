"""Adversarial tests for the disabled M4 source boundaries."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import cast

import pytest

from ai_trading_lab.adapters.public_signals import (
    BenzingaAdapter,
    DisabledPublicSourceAdapter,
    ExternalDocumentTimelineFact,
    ExternalHttpResponse,
    GovernmentAnnouncementAdapter,
    HouseDisclosureAdapter,
    IssuerIrFeedAdapter,
    SecEdgarAdapter,
    SenateDisclosureAdapter,
    WireDiscoveryAdapter,
    deterministic_retry_at,
    parse_issuer_ir_feed,
    public_document_from_response,
)
from ai_trading_lab.application.ports.public_signals import (
    AcquisitionState,
    PublicSignalAcquisitionRequest,
)
from ai_trading_lab.domain.data import QualityAssessment, QualityStatus, SourceReference
from ai_trading_lab.domain.identifiers import (
    ProvenanceId,
    PublicDocumentId,
    RawArtifactId,
)
from ai_trading_lab.domain.public_signals import (
    PublicDocumentEnvelope,
    PublicSourcePolicy,
    RawRetentionMode,
    SourcePolicyEvidence,
    public_source_policy_definition,
)
from ai_trading_lab.domain.temporal import TimestampQuality, TimestampRole, UtcTimestamp


def _time(hour: int) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 8, 7, hour, tzinfo=UTC))


def _policy() -> PublicSourcePolicy:
    return PublicSourcePolicy.SYNTHETIC_METADATA_ONLY


def _response(**overrides: object) -> ExternalHttpResponse:
    return ExternalHttpResponse(
        final_reference="https://metadata.synthetic.test/releases/1",
        status_code=200,
        content_type="application/xml; charset=utf-8",
        content=b"<release/>",
        source_available_at=datetime(2026, 8, 7, 1, tzinfo=UTC),
    ).model_copy(update=overrides)


def _document(response: ExternalHttpResponse, policy: PublicSourcePolicy) -> PublicDocumentEnvelope:
    return public_document_from_response(
        response,
        policy,
        document_id=PublicDocumentId("document-1"),
        artifact_id=RawArtifactId("raw-1"),
        provenance_id=ProvenanceId("provenance-1"),
        requested_at=_time(0),
        ingested_at=_time(2),
        recorded_at=_time(3),
        quality=QualityAssessment(QualityStatus.ACCEPTED),
    )


def test_boundary_discards_metadata_only_raw_bytes_but_keeps_identity_and_timestamps() -> None:
    document = _document(
        _response(provider_received_at=datetime(2026, 8, 7, 1, 30, tzinfo=UTC)), _policy()
    )
    assert document.raw_bytes is None
    assert document.artifact.content.byte_length == len(b"<release/>")
    assert document.artifact.availability.source_available_at == _time(1)
    assert document.artifact.source_timestamps[0].role is TimestampRole.PROVIDER_RECEIVED_AT


def test_boundary_preserves_quality_bearing_first_seen_and_alerted_document_timeline_facts() -> (
    None
):
    document = _document(
        _response(
            timeline_facts=(
                ExternalDocumentTimelineFact(
                    role=TimestampRole.FIRST_SEEN_AT,
                    at=datetime(2026, 8, 7, 1, 5, tzinfo=UTC),
                    quality=TimestampQuality.INFERRED,
                    original_text="08/07/2026 01:05 UTC",
                    original_timezone="UTC",
                ),
                ExternalDocumentTimelineFact(
                    role=TimestampRole.ALERTED_AT,
                    at=datetime(2026, 8, 7, 2, tzinfo=UTC),
                    quality=TimestampQuality.KNOWN,
                ),
            )
        ),
        _policy(),
    )

    assert document.timeline is not None
    first_seen = document.timeline.fact(TimestampRole.FIRST_SEEN_AT)
    alerted = document.timeline.fact(TimestampRole.ALERTED_AT)
    assert first_seen is not None
    assert alerted is not None
    assert first_seen.quality is TimestampQuality.INFERRED
    assert alerted.quality is TimestampQuality.KNOWN


@pytest.mark.parametrize(
    "role",
    (
        TimestampRole.CALENDAR_EVENT_AT,
        TimestampRole.TRANSACTION_AT,
        TimestampRole.DISCLOSED_AT,
        TimestampRole.FILING_ACCEPTED_AT,
    ),
)
@pytest.mark.parametrize("missing_evidence", ("original_text", "original_timezone"))
def test_boundary_rejects_m4_source_timeline_fact_without_original_evidence(
    role: TimestampRole, missing_evidence: str
) -> None:
    original_text = None if missing_evidence == "original_text" else "source timestamp"
    original_timezone = None if missing_evidence == "original_timezone" else "UTC"

    with pytest.raises(ValueError, match="original source text and timezone evidence"):
        _document(
            _response(
                timeline_facts=(
                    ExternalDocumentTimelineFact(
                        role=role,
                        at=datetime(2026, 8, 7, 1, tzinfo=UTC),
                        quality=TimestampQuality.KNOWN,
                        original_text=original_text,
                        original_timezone=original_timezone,
                    ),
                )
            ),
            _policy(),
        )


def test_boundary_rejects_duplicate_generic_timeline_roles() -> None:
    fact = ExternalDocumentTimelineFact(
        role=TimestampRole.FIRST_SEEN_AT,
        at=datetime(2026, 8, 7, 1, tzinfo=UTC),
        quality=TimestampQuality.KNOWN,
    )
    with pytest.raises(ValueError, match="must not repeat"):
        ExternalHttpResponse(
            final_reference="https://ir.example.test/releases/1",
            status_code=200,
            content_type="application/xml",
            content=b"<release/>",
            timeline_facts=(fact, fact),
        )


def test_boundary_rejects_unknown_quality_for_a_present_generic_timeline_fact() -> None:
    with pytest.raises(ValueError, match="must not have unknown quality"):
        ExternalDocumentTimelineFact(
            role=TimestampRole.ALERTED_AT,
            at=datetime(2026, 8, 7, 2, tzinfo=UTC),
            quality=TimestampQuality.UNKNOWN,
        )


def test_boundary_rejects_generic_known_publication_after_claimed_availability() -> None:
    with pytest.raises(ValueError, match="publication time must not be after source availability"):
        _document(
            _response(
                timeline_facts=(
                    ExternalDocumentTimelineFact(
                        role=TimestampRole.SOURCE_PUBLISHED_AT,
                        at=datetime(2026, 8, 7, 2, tzinfo=UTC),
                        quality=TimestampQuality.KNOWN,
                    ),
                )
            ),
            _policy(),
        )


@pytest.mark.parametrize(
    ("response", "policy", "message"),
    (
        (
            _response(
                requested_reference="https://metadata.synthetic.test/request",
                final_reference="https://evil.synthetic.test/redirect",
            ),
            _policy(),
            "host is not allowed",
        ),
        (
            _response(redirect_references=("https://metadata.synthetic.test/redirect",)),
            _policy(),
            "requested reference",
        ),
        (
            _response(final_reference="http://metadata.synthetic.test/releases/1"),
            _policy(),
            "HTTPS",
        ),
        (_response(content_type="text/html"), _policy(), "content type"),
        (_response(content=b"x" * 257), _policy(), "byte limit"),
        (
            _response(source_published_at=datetime(2026, 8, 7, 2, tzinfo=UTC)),
            _policy(),
            "publication time",
        ),
    ),
)
def test_response_safety_rejects_redirect_mime_and_size_failures(
    response: ExternalHttpResponse, policy: PublicSourcePolicy, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _document(response, policy)


def test_hardened_ir_feed_parser_accepts_synthetic_atom_and_rejects_entities_and_oversize() -> None:
    feed = b"""<feed xmlns=\"http://www.w3.org/2005/Atom\"><entry><title>Fixture</title><link href=\"https://metadata.synthetic.test/r/1\"/><published>2026-08-07T01:00:00Z</published></entry></feed>"""
    entries = parse_issuer_ir_feed(feed, max_content_bytes=512)
    assert entries[0].reference == "https://metadata.synthetic.test/r/1"
    assert entries[0].published_at == datetime(2026, 8, 7, 1, tzinfo=UTC)
    with pytest.raises(ValueError, match="prohibited"):
        parse_issuer_ir_feed(b"<!DOCTYPE x [<!ENTITY a 'boom'>]><x>&a;</x>", max_content_bytes=512)
    with pytest.raises(ValueError, match="byte limit"):
        parse_issuer_ir_feed(b"x" * 513, max_content_bytes=512)


def test_named_external_sources_are_immutable_metadata_only_and_disabled_without_evidence() -> None:
    external_policies = (
        PublicSourcePolicy.SEC_EDGAR_UNENTITLED,
        PublicSourcePolicy.BENZINGA_UNENTITLED,
        PublicSourcePolicy.ISSUER_IR_UNENTITLED,
        PublicSourcePolicy.WIRE_DISCOVERY_UNENTITLED,
        PublicSourcePolicy.GOVERNMENT_UNENTITLED,
        PublicSourcePolicy.HOUSE_UNENTITLED,
        PublicSourcePolicy.SENATE_UNENTITLED,
    )
    for policy in external_policies:
        definition = public_source_policy_definition(policy)
        assert definition.evidence is SourcePolicyEvidence.NO_EXTERNAL_ENTITLEMENT
        assert definition.retention is RawRetentionMode.METADATA_ONLY
        assert not definition.acquisition_enabled
        with pytest.raises(ValueError, match="disabled pending external entitlement"):
            _document(_response(), policy)

    with pytest.raises(TypeError, match="PublicSourcePolicy"):
        _document(_response(), cast(PublicSourcePolicy, "unknown-source"))


def test_exact_byte_policy_is_clearly_synthetic_and_predeclared() -> None:
    definition = public_source_policy_definition(PublicSourcePolicy.SYNTHETIC_RETAIN_EXACT_BYTES)
    assert definition.evidence is SourcePolicyEvidence.SYNTHETIC_FIXTURE_ONLY
    assert definition.retention is RawRetentionMode.RETAIN_EXACT_BYTES
    assert definition.source_id.value == "synthetic-exact-bytes"


def test_backoff_is_deterministic_bounded_and_does_not_schedule_work() -> None:
    assert deterministic_retry_at(
        _time(1),
        consecutive_failures=4,
        base_delay=timedelta(seconds=5),
        maximum_delay=timedelta(seconds=20),
    ) == UtcTimestamp(datetime(2026, 8, 7, 1, 0, 20, tzinfo=UTC))


def test_backoff_caps_before_intermediate_timedelta_overflow() -> None:
    attempted_at = _time(1)
    expected_retry_at = UtcTimestamp(datetime(2026, 8, 11, 1, tzinfo=UTC))

    for consecutive_failures in (31, 10**100):
        assert (
            deterministic_retry_at(
                attempted_at,
                consecutive_failures=consecutive_failures,
                base_delay=timedelta(days=3),
                maximum_delay=timedelta(days=4),
            )
            == expected_retry_at
        )


def test_backoff_accepts_zero_failures_as_the_base_delay() -> None:
    assert deterministic_retry_at(
        _time(1),
        consecutive_failures=0,
        base_delay=timedelta(seconds=5),
        maximum_delay=timedelta(seconds=20),
    ) == UtcTimestamp(datetime(2026, 8, 7, 1, 0, 5, tzinfo=UTC))


def test_backoff_fails_closed_only_when_capped_timestamp_cannot_be_represented() -> None:
    with pytest.raises(ValueError, match="capped retry timestamp cannot be represented"):
        deterministic_retry_at(
            UtcTimestamp(datetime.max.replace(tzinfo=UTC)),
            consecutive_failures=31,
            base_delay=timedelta(days=3),
            maximum_delay=timedelta(days=4),
        )


@pytest.mark.parametrize(
    "adapter",
    (
        SecEdgarAdapter(),
        BenzingaAdapter(),
        IssuerIrFeedAdapter(),
        WireDiscoveryAdapter(),
        GovernmentAnnouncementAdapter(),
        HouseDisclosureAdapter(),
        SenateDisclosureAdapter(),
    ),
)
def test_every_public_source_adapter_is_disabled_by_default(
    adapter: DisabledPublicSourceAdapter,
) -> None:
    source_id = adapter.source_id
    source_kind = adapter.source_kind
    request = PublicSignalAcquisitionRequest(
        SourceReference(source_id, f"https://example.test/{source_id.value}"), source_kind, _time(1)
    )
    result = adapter.acquire(request)
    assert result.state is AcquisitionState.DISABLED
    assert result.batch.documents == ()
