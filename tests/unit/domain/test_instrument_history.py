"""Adversarial tests for versioned, conflict-safe instrument identity assignments."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime
from itertools import permutations
from typing import Any, cast

import pytest

from ai_trading_lab.domain.data import (
    Availability,
    ContentIdentity,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    NormalizedProvenance,
    PointInTimeQuery,
    RawArtifactReference,
    RevisionKind,
    RevisionMetadata,
)
from ai_trading_lab.domain.identifiers import (
    IdentityAssignmentId,
    InstrumentId,
    IssuerId,
    ListingId,
    ProvenanceId,
    RawArtifactId,
    VenueId,
    VersionRef,
)
from ai_trading_lab.domain.instruments import (
    ExternalIdentifierAssignment,
    IdentityAssignmentHistoryValidation,
    IdentityAssignmentMetadata,
    IdentityResolutionStatus,
    IssuerAssignment,
    ListingAssignment,
    SymbolAssignment,
    VenueAssignment,
    audit_identity_assignment_history,
    resolve_external_identifier_assignment,
    resolve_instrument_issuer_assignment,
    resolve_listing_assignment,
    resolve_listing_symbol_assignment,
    resolve_listing_venue_assignment,
    resolve_symbol_assignment,
)
from ai_trading_lab.domain.temporal import EffectiveTimeRange, TimestampQuality, UtcTimestamp


def _timestamp(hour: int) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 8, 5, hour, tzinfo=UTC))


def _provenance() -> NormalizedProvenance:
    return NormalizedProvenance(
        ProvenanceId("provenance-1"),
        (
            RawArtifactReference(
                RawArtifactId("raw-1"),
                ContentIdentity.from_bytes(b"raw"),
                Availability(_timestamp(10), TimestampQuality.KNOWN, _timestamp(11)),
                _timestamp(11),
            ),
        ),
        VersionRef("schema-v1"),
        VersionRef("serialization-v1"),
        VersionRef("normalizer-v1"),
    )


def _metadata(
    assignment_id: str,
    version: str = "v1",
    *,
    kind: RevisionKind = RevisionKind.ORIGINAL,
    predecessor: str | None = None,
    available_hour: int = 10,
) -> IdentityAssignmentMetadata:
    return IdentityAssignmentMetadata(
        IdentityAssignmentId(assignment_id),
        _provenance(),
        KnowledgeTimeline(
            Availability(
                _timestamp(available_hour), TimestampQuality.KNOWN, _timestamp(available_hour + 1)
            ),
            _timestamp(available_hour + 2),
            _timestamp(available_hour + 3),
        ),
        RevisionMetadata(
            kind,
            VersionRef(version),
            VersionRef(predecessor) if predecessor is not None else None,
            _timestamp(available_hour),
        ),
    )


def _query(*, cutoff_hour: int = 13, effective_hour: int = 10) -> PointInTimeQuery:
    return PointInTimeQuery(
        KnowledgeCutoffs(
            _timestamp(cutoff_hour),
            _timestamp(cutoff_hour),
            _timestamp(cutoff_hour),
            _timestamp(cutoff_hour),
            _timestamp(cutoff_hour),
        ),
        _timestamp(effective_hour),
    )


def _effective_time(start: int = 9, end: int | None = 16) -> EffectiveTimeRange:
    return EffectiveTimeRange(_timestamp(start), _timestamp(end) if end is not None else None)


def test_stable_security_identity_has_separate_versioned_assignments() -> None:
    instrument_id = InstrumentId("instrument-1")
    listing_id = ListingId("listing-1")
    effective_time = _effective_time()
    issuer = IssuerAssignment(
        instrument_id, IssuerId("issuer-1"), effective_time, _metadata("issuer-assignment")
    )
    listing = ListingAssignment(
        instrument_id, listing_id, effective_time, _metadata("listing-assignment")
    )
    venue = VenueAssignment(
        listing_id, VenueId("venue-xnas"), effective_time, _metadata("venue-assignment")
    )
    symbol = SymbolAssignment(listing_id, "ACME", effective_time, _metadata("symbol-assignment"))
    external = ExternalIdentifierAssignment(
        instrument_id,
        "isin",
        "US0000000001",
        effective_time,
        _metadata("external-assignment"),
    )

    assert issuer.instrument_id == instrument_id
    assert listing.listing_id == listing_id
    assert venue.venue_id == VenueId("venue-xnas")
    assert symbol.symbol == "ACME"
    assert external.value == "US0000000001"
    assert symbol.metadata.provenance.normalizer_version == VersionRef("normalizer-v1")
    assert not hasattr(symbol, "instrument_id")
    assert not hasattr(listing, "symbol")

    with pytest.raises(TypeError, match="history must be a tuple"):
        IdentityAssignmentHistoryValidation(cast(Any, [issuer]), None)


def test_identity_assignment_metadata_rejects_revision_after_recording() -> None:
    valid = _metadata("causality")
    with pytest.raises(ValueError, match="revision_available_at must not be after recorded_at"):
        IdentityAssignmentMetadata(
            valid.assignment_id,
            valid.provenance,
            valid.knowledge,
            RevisionMetadata(
                RevisionKind.ORIGINAL,
                VersionRef("late-v1"),
                None,
                _timestamp(20),
            ),
        )

    raw_reference = valid.provenance.raw_artifacts[0]
    late_raw_reference = replace(
        raw_reference,
        availability=Availability(_timestamp(15), TimestampQuality.KNOWN, _timestamp(16)),
        recorded_at=_timestamp(16),
    )
    with pytest.raises(ValueError, match="contributing raw artifact"):
        IdentityAssignmentMetadata(
            valid.assignment_id,
            replace(valid.provenance, raw_artifacts=(late_raw_reference,)),
            valid.knowledge,
            valid.revision,
        )


def test_symbol_history_resolves_each_effective_period_without_mutating_instrument_identity() -> (
    None
):
    old = SymbolAssignment(
        ListingId("listing-1"), "OLD", _effective_time(9, 12), _metadata("old-symbol")
    )
    new = SymbolAssignment(
        ListingId("listing-1"), "NEW", _effective_time(12, None), _metadata("new-symbol")
    )

    old_resolution = resolve_symbol_assignment((old, new), "OLD", _query(effective_hour=10))
    new_resolution = resolve_symbol_assignment((old, new), "NEW", _query(effective_hour=13))

    assert old_resolution.status is IdentityResolutionStatus.EXACT_MATCH
    assert old_resolution.assignment is old
    assert new_resolution.status is IdentityResolutionStatus.EXACT_MATCH
    assert new_resolution.assignment is new


def test_identity_resolver_preserves_ticker_reuse_as_an_explicit_conflict() -> None:
    first = SymbolAssignment(
        ListingId("listing-1"), "ACME", _effective_time(9, 16), _metadata("symbol-a")
    )
    second = SymbolAssignment(
        ListingId("listing-2"), "ACME", _effective_time(10, 17), _metadata("symbol-b")
    )

    resolution = resolve_symbol_assignment((first, second), "ACME", _query(effective_hour=11))

    assert resolution.status is IdentityResolutionStatus.CONFLICT
    assert resolution.assignment is None
    assert resolution.unresolved_conflict is not None
    assert resolution.unresolved_conflict.assignment_ids == (
        IdentityAssignmentId("symbol-a"),
        IdentityAssignmentId("symbol-b"),
    )


def test_late_learned_assignment_cannot_leak_before_each_knowledge_cutoff() -> None:
    learned_late = SymbolAssignment(
        ListingId("listing-1"),
        "LATE",
        _effective_time(),
        _metadata("late-symbol", available_hour=15),
    )

    before = resolve_symbol_assignment((learned_late,), "LATE", _query(cutoff_hour=14))
    after = resolve_symbol_assignment((learned_late,), "LATE", _query(cutoff_hour=18))

    assert before.status is IdentityResolutionStatus.NO_MATCH
    assert after.status is IdentityResolutionStatus.EXACT_MATCH
    assert after.assignment is learned_late


def test_revised_assignment_does_not_leave_the_superseded_symbol_visible() -> None:
    original = SymbolAssignment(
        ListingId("listing-1"), "OLD", _effective_time(), _metadata("symbol-a", "v1")
    )
    correction = SymbolAssignment(
        ListingId("listing-1"),
        "NEW",
        _effective_time(),
        _metadata(
            "symbol-a",
            "v2",
            kind=RevisionKind.CORRECTION,
            predecessor="v1",
            available_hour=14,
        ),
    )

    old = resolve_symbol_assignment((original, correction), "OLD", _query(cutoff_hour=17))
    new = resolve_symbol_assignment((original, correction), "NEW", _query(cutoff_hour=17))

    assert old.status is IdentityResolutionStatus.NO_MATCH
    assert new.status is IdentityResolutionStatus.EXACT_MATCH
    assert new.assignment is correction


def test_listing_and_external_identifier_resolvers_are_conflict_safe() -> None:
    first_listing = ListingAssignment(
        InstrumentId("instrument-1"),
        ListingId("listing-1"),
        _effective_time(),
        _metadata("listing-a"),
    )
    second_listing = ListingAssignment(
        InstrumentId("instrument-1"),
        ListingId("listing-2"),
        _effective_time(),
        _metadata("listing-b"),
    )
    external = ExternalIdentifierAssignment(
        InstrumentId("instrument-1"),
        "isin",
        "US0000000001",
        _effective_time(),
        _metadata("external-a"),
    )

    listings = resolve_listing_assignment(
        (first_listing, second_listing), InstrumentId("instrument-1"), _query()
    )
    identifier = resolve_external_identifier_assignment(
        (external,), "isin", "US0000000001", _query()
    )

    assert listings.status is IdentityResolutionStatus.CONFLICT
    assert identifier.status is IdentityResolutionStatus.EXACT_MATCH
    assert identifier.assignment is external


def test_listing_symbol_issuer_and_venue_resolvers_preserve_concurrent_mappings() -> None:
    concurrent_symbols = (
        SymbolAssignment(ListingId("listing-1"), "AAA", _effective_time(), _metadata("symbol-a")),
        SymbolAssignment(ListingId("listing-1"), "BBB", _effective_time(), _metadata("symbol-b")),
    )
    concurrent_issuers = (
        IssuerAssignment(
            InstrumentId("instrument-1"),
            IssuerId("issuer-a"),
            _effective_time(),
            _metadata("issuer-a"),
        ),
        IssuerAssignment(
            InstrumentId("instrument-1"),
            IssuerId("issuer-b"),
            _effective_time(),
            _metadata("issuer-b"),
        ),
    )
    concurrent_venues = (
        VenueAssignment(
            ListingId("listing-1"),
            VenueId("venue-a"),
            _effective_time(),
            _metadata("venue-a"),
        ),
        VenueAssignment(
            ListingId("listing-1"),
            VenueId("venue-b"),
            _effective_time(),
            _metadata("venue-b"),
        ),
    )

    symbol = resolve_listing_symbol_assignment(concurrent_symbols, ListingId("listing-1"), _query())
    issuer = resolve_instrument_issuer_assignment(
        concurrent_issuers, InstrumentId("instrument-1"), _query()
    )
    venue = resolve_listing_venue_assignment(concurrent_venues, ListingId("listing-1"), _query())

    assert symbol.status is IdentityResolutionStatus.CONFLICT
    assert issuer.status is IdentityResolutionStatus.CONFLICT
    assert venue.status is IdentityResolutionStatus.CONFLICT
    assert symbol.unresolved_conflict is not None
    assert symbol.unresolved_conflict.assignment_ids == (
        IdentityAssignmentId("symbol-a"),
        IdentityAssignmentId("symbol-b"),
    )


def test_future_identity_branch_does_not_change_past_resolution() -> None:
    original = SymbolAssignment(
        ListingId("listing-1"), "AAA", _effective_time(), _metadata("symbol-history", "v1")
    )
    future_a = SymbolAssignment(
        ListingId("listing-1"),
        "BBB",
        _effective_time(),
        _metadata(
            "symbol-history",
            "v2",
            kind=RevisionKind.CORRECTION,
            predecessor="v1",
            available_hour=20,
        ),
    )
    future_b = SymbolAssignment(
        ListingId("listing-1"),
        "CCC",
        _effective_time(),
        _metadata(
            "symbol-history",
            "v3",
            kind=RevisionKind.RESTATEMENT,
            predecessor="v1",
            available_hour=20,
        ),
    )

    historical = resolve_symbol_assignment((future_b, original, future_a), "AAA", _query())
    later = resolve_listing_symbol_assignment(
        (future_b, original, future_a), ListingId("listing-1"), _query(cutoff_hour=23)
    )

    assert historical.status is IdentityResolutionStatus.EXACT_MATCH
    assert historical.assignment is original
    assert later.status is IdentityResolutionStatus.CONFLICT


def test_identity_full_history_audit_reports_future_branch_separately() -> None:
    original = SymbolAssignment(
        ListingId("listing-1"), "AAA", _effective_time(), _metadata("symbol-history", "v1")
    )
    future_a = SymbolAssignment(
        ListingId("listing-1"),
        "BBB",
        _effective_time(),
        _metadata(
            "symbol-history",
            "v2",
            kind=RevisionKind.CORRECTION,
            predecessor="v1",
            available_hour=20,
        ),
    )
    future_b = SymbolAssignment(
        ListingId("listing-1"),
        "CCC",
        _effective_time(),
        _metadata(
            "symbol-history",
            "v3",
            kind=RevisionKind.RESTATEMENT,
            predecessor="v1",
            available_hour=20,
        ),
    )

    audit = audit_identity_assignment_history((original, future_a, future_b))

    assert audit.history is None
    assert audit.unresolved_conflict is not None
    assert audit.unresolved_conflict.detail == "branched identity history"


def test_identity_history_rejects_heterogeneous_assignment_families_canonically() -> None:
    symbol = SymbolAssignment(
        ListingId("listing-1"),
        "ACME",
        _effective_time(),
        _metadata("mixed-history", "v1"),
    )
    issuer = IssuerAssignment(
        InstrumentId("instrument-1"),
        IssuerId("issuer-1"),
        _effective_time(),
        _metadata(
            "mixed-history",
            "v2",
            kind=RevisionKind.CORRECTION,
            predecessor="v1",
            available_hour=14,
        ),
    )

    audit = audit_identity_assignment_history((symbol, issuer))
    resolution = resolve_symbol_assignment((issuer, symbol), "ACME", _query(cutoff_hour=17))
    listing_symbol = resolve_listing_symbol_assignment(
        (issuer, symbol), ListingId("listing-1"), _query(cutoff_hour=17)
    )

    assert audit.unresolved_conflict is not None
    assert audit.unresolved_conflict.detail == "heterogeneous assignment family"
    assert resolution.status is IdentityResolutionStatus.CONFLICT
    assert resolution.unresolved_conflict == audit.unresolved_conflict
    assert listing_symbol.status is IdentityResolutionStatus.CONFLICT


def test_heterogeneous_family_changes_are_visible_to_issuer_and_venue_resolvers() -> None:
    issuer = IssuerAssignment(
        InstrumentId("instrument-1"),
        IssuerId("issuer-1"),
        _effective_time(),
        _metadata("issuer-mixed", "v1"),
    )
    issuer_family_change = SymbolAssignment(
        ListingId("listing-other"),
        "OTHER",
        _effective_time(),
        _metadata(
            "issuer-mixed",
            "v2",
            kind=RevisionKind.CORRECTION,
            predecessor="v1",
            available_hour=14,
        ),
    )
    venue = VenueAssignment(
        ListingId("listing-1"),
        VenueId("venue-1"),
        _effective_time(),
        _metadata("venue-mixed", "v1"),
    )
    venue_family_change = IssuerAssignment(
        InstrumentId("instrument-other"),
        IssuerId("issuer-other"),
        _effective_time(),
        _metadata(
            "venue-mixed",
            "v2",
            kind=RevisionKind.CORRECTION,
            predecessor="v1",
            available_hour=14,
        ),
    )

    issuer_resolution = resolve_instrument_issuer_assignment(
        (issuer_family_change, issuer), InstrumentId("instrument-1"), _query(cutoff_hour=17)
    )
    venue_resolution = resolve_listing_venue_assignment(
        (venue_family_change, venue), ListingId("listing-1"), _query(cutoff_hour=17)
    )

    assert issuer_resolution.status is IdentityResolutionStatus.CONFLICT
    assert venue_resolution.status is IdentityResolutionStatus.CONFLICT


def test_unrelated_heterogeneous_identity_history_does_not_block_valid_query() -> None:
    valid = SymbolAssignment(
        ListingId("listing-valid"), "GOOD", _effective_time(), _metadata("valid-family", "v1")
    )
    unrelated_symbol = SymbolAssignment(
        ListingId("listing-bad"), "BAD", _effective_time(), _metadata("unrelated-mixed", "v1")
    )
    unrelated_issuer = IssuerAssignment(
        InstrumentId("instrument-other"),
        IssuerId("issuer-other"),
        _effective_time(),
        _metadata(
            "unrelated-mixed",
            "v2",
            kind=RevisionKind.CORRECTION,
            predecessor="v1",
            available_hour=14,
        ),
    )

    resolution = resolve_symbol_assignment(
        (unrelated_issuer, valid, unrelated_symbol), "GOOD", _query(cutoff_hour=17)
    )

    assert resolution.status is IdentityResolutionStatus.EXACT_MATCH
    assert resolution.assignment is valid


def test_identity_resolution_aggregates_applicable_conflicts_independent_of_input_order() -> None:
    first_original = SymbolAssignment(
        ListingId("listing-1"), "ACME", _effective_time(), _metadata("history-a", "v1")
    )
    first_orphan = SymbolAssignment(
        ListingId("listing-1"),
        "ACME",
        _effective_time(),
        _metadata(
            "history-a",
            "v2",
            kind=RevisionKind.CORRECTION,
            predecessor="missing-a",
        ),
    )
    second_original = SymbolAssignment(
        ListingId("listing-2"), "ACME", _effective_time(), _metadata("history-b", "v1")
    )
    second_orphan = SymbolAssignment(
        ListingId("listing-2"),
        "ACME",
        _effective_time(),
        _metadata(
            "history-b",
            "v2",
            kind=RevisionKind.CORRECTION,
            predecessor="missing-b",
        ),
    )
    candidates = (first_original, first_orphan, second_original, second_orphan)

    resolutions = tuple(
        resolve_symbol_assignment(candidate, "ACME", _query(cutoff_hour=17))
        for candidate in permutations(candidates)
    )

    assert all(resolution == resolutions[0] for resolution in resolutions)
    assert resolutions[0].status is IdentityResolutionStatus.CONFLICT
    assert resolutions[0].unresolved_conflict is not None
    assert resolutions[0].unresolved_conflict.assignment_ids == (
        IdentityAssignmentId("history-a"),
        IdentityAssignmentId("history-b"),
    )


def test_unrelated_malformed_identity_history_does_not_block_valid_query() -> None:
    valid = SymbolAssignment(
        ListingId("listing-valid"), "GOOD", _effective_time(), _metadata("valid-history", "v1")
    )
    unrelated_original = SymbolAssignment(
        ListingId("listing-bad"), "BAD", _effective_time(), _metadata("bad-history", "v1")
    )
    unrelated_orphan = SymbolAssignment(
        ListingId("listing-bad"),
        "BAD",
        _effective_time(),
        _metadata(
            "bad-history",
            "v2",
            kind=RevisionKind.CORRECTION,
            predecessor="missing",
        ),
    )

    resolution = resolve_symbol_assignment(
        (unrelated_orphan, valid, unrelated_original), "GOOD", _query(cutoff_hour=17)
    )

    assert resolution.status is IdentityResolutionStatus.EXACT_MATCH
    assert resolution.assignment is valid


def test_expired_malformed_histories_do_not_block_four_current_identity_mappings() -> None:
    expired_symbol_lookup = (
        SymbolAssignment(
            ListingId("listing-expired"),
            "GOOD",
            _effective_time(1, 2),
            _metadata("expired-symbol-lookup", "v1"),
        ),
        SymbolAssignment(
            ListingId("listing-expired"),
            "GOOD",
            _effective_time(1, 2),
            _metadata(
                "expired-symbol-lookup",
                "v2",
                kind=RevisionKind.CORRECTION,
                predecessor="missing",
            ),
        ),
    )
    current_symbol_lookup = SymbolAssignment(
        ListingId("listing-current"),
        "GOOD",
        _effective_time(),
        _metadata("current-symbol-lookup"),
    )
    expired_listing_symbol = (
        SymbolAssignment(
            ListingId("listing-query"),
            "OLD",
            _effective_time(1, 2),
            _metadata("expired-listing-symbol", "v1"),
        ),
        SymbolAssignment(
            ListingId("listing-query"),
            "OLD",
            _effective_time(1, 2),
            _metadata(
                "expired-listing-symbol",
                "v2",
                kind=RevisionKind.CORRECTION,
                predecessor="missing",
            ),
        ),
    )
    current_listing_symbol = SymbolAssignment(
        ListingId("listing-query"),
        "CURRENT",
        _effective_time(),
        _metadata("current-listing-symbol"),
    )
    expired_issuer = (
        IssuerAssignment(
            InstrumentId("instrument-query"),
            IssuerId("issuer-expired"),
            _effective_time(1, 2),
            _metadata("expired-issuer", "v1"),
        ),
        IssuerAssignment(
            InstrumentId("instrument-query"),
            IssuerId("issuer-expired"),
            _effective_time(1, 2),
            _metadata(
                "expired-issuer",
                "v2",
                kind=RevisionKind.CORRECTION,
                predecessor="missing",
            ),
        ),
    )
    current_issuer = IssuerAssignment(
        InstrumentId("instrument-query"),
        IssuerId("issuer-current"),
        _effective_time(),
        _metadata("current-issuer"),
    )
    expired_venue = (
        VenueAssignment(
            ListingId("listing-venue-query"),
            VenueId("venue-expired"),
            _effective_time(1, 2),
            _metadata("expired-venue", "v1"),
        ),
        VenueAssignment(
            ListingId("listing-venue-query"),
            VenueId("venue-expired"),
            _effective_time(1, 2),
            _metadata(
                "expired-venue",
                "v2",
                kind=RevisionKind.CORRECTION,
                predecessor="missing",
            ),
        ),
    )
    current_venue = VenueAssignment(
        ListingId("listing-venue-query"),
        VenueId("venue-current"),
        _effective_time(),
        _metadata("current-venue"),
    )

    current_query = _query(cutoff_hour=17, effective_hour=10)
    symbol_lookup = resolve_symbol_assignment(
        (*expired_symbol_lookup, current_symbol_lookup), "GOOD", current_query
    )
    listing_symbol = resolve_listing_symbol_assignment(
        (*expired_listing_symbol, current_listing_symbol),
        ListingId("listing-query"),
        current_query,
    )
    issuer = resolve_instrument_issuer_assignment(
        (*expired_issuer, current_issuer), InstrumentId("instrument-query"), current_query
    )
    venue = resolve_listing_venue_assignment(
        (*expired_venue, current_venue), ListingId("listing-venue-query"), current_query
    )

    assert symbol_lookup.assignment is current_symbol_lookup
    assert listing_symbol.assignment is current_listing_symbol
    assert issuer.assignment is current_issuer
    assert venue.assignment is current_venue
    assert all(
        resolution.status is IdentityResolutionStatus.EXACT_MATCH
        for resolution in (symbol_lookup, listing_symbol, issuer, venue)
    )

    expired_query = _query(cutoff_hour=17, effective_hour=1)
    assert (
        resolve_symbol_assignment(expired_symbol_lookup, "GOOD", expired_query).status
        is IdentityResolutionStatus.CONFLICT
    )
    assert (
        resolve_listing_symbol_assignment(
            expired_listing_symbol, ListingId("listing-query"), expired_query
        ).status
        is IdentityResolutionStatus.CONFLICT
    )
    assert (
        resolve_instrument_issuer_assignment(
            expired_issuer, InstrumentId("instrument-query"), expired_query
        ).status
        is IdentityResolutionStatus.CONFLICT
    )
    assert (
        resolve_listing_venue_assignment(
            expired_venue, ListingId("listing-venue-query"), expired_query
        ).status
        is IdentityResolutionStatus.CONFLICT
    )


def test_all_zero_one_conflict_identity_resolvers_are_input_order_independent() -> None:
    symbols = (
        SymbolAssignment(ListingId("listing-1"), "AAA", _effective_time(), _metadata("symbol-a")),
        SymbolAssignment(ListingId("listing-1"), "BBB", _effective_time(), _metadata("symbol-b")),
    )
    issuers = (
        IssuerAssignment(
            InstrumentId("instrument-1"),
            IssuerId("issuer-a"),
            _effective_time(),
            _metadata("issuer-a"),
        ),
        IssuerAssignment(
            InstrumentId("instrument-1"),
            IssuerId("issuer-b"),
            _effective_time(),
            _metadata("issuer-b"),
        ),
    )
    venues = (
        VenueAssignment(
            ListingId("listing-1"), VenueId("venue-a"), _effective_time(), _metadata("venue-a")
        ),
        VenueAssignment(
            ListingId("listing-1"), VenueId("venue-b"), _effective_time(), _metadata("venue-b")
        ),
    )

    assert resolve_listing_symbol_assignment(
        symbols, ListingId("listing-1"), _query()
    ) == resolve_listing_symbol_assignment(
        tuple(reversed(symbols)), ListingId("listing-1"), _query()
    )
    assert resolve_instrument_issuer_assignment(
        issuers, InstrumentId("instrument-1"), _query()
    ) == resolve_instrument_issuer_assignment(
        tuple(reversed(issuers)), InstrumentId("instrument-1"), _query()
    )
    assert resolve_listing_venue_assignment(
        venues, ListingId("listing-1"), _query()
    ) == resolve_listing_venue_assignment(tuple(reversed(venues)), ListingId("listing-1"), _query())


@pytest.mark.parametrize("field", ["symbol", "scheme", "value"])
@pytest.mark.parametrize("invalid", ["", " ", " leading", "trailing "])
def test_text_identity_assignments_reject_ambiguous_text(field: str, invalid: str) -> None:
    effective_time = _effective_time()
    metadata = _metadata("text-assignment")
    if field == "symbol":
        with pytest.raises(ValueError):
            SymbolAssignment(ListingId("listing-1"), invalid, effective_time, metadata)
    else:
        values: dict[str, object] = {
            "instrument_id": InstrumentId("instrument-1"),
            "scheme": "isin",
            "value": "US0000000001",
            "effective_time": effective_time,
            "metadata": metadata,
        }
        values[field] = invalid
        with pytest.raises(ValueError):
            ExternalIdentifierAssignment(**cast(Any, values))


def test_assignments_reject_untyped_ids_effective_ranges_and_metadata() -> None:
    with pytest.raises(TypeError):
        IssuerAssignment(
            cast(Any, "instrument-1"),
            IssuerId("issuer-1"),
            _effective_time(),
            _metadata("issuer-a"),
        )
    with pytest.raises(TypeError):
        ListingAssignment(
            InstrumentId("instrument-1"),
            cast(Any, "listing-1"),
            _effective_time(),
            _metadata("listing-a"),
        )
    with pytest.raises(TypeError):
        VenueAssignment(
            ListingId("listing-1"),
            cast(Any, "venue-xnas"),
            _effective_time(),
            _metadata("venue-a"),
        )
    with pytest.raises(TypeError):
        SymbolAssignment(
            ListingId("listing-1"), "ACME", cast(Any, _timestamp(9)), _metadata("symbol-a")
        )


def test_identity_assignments_are_frozen_slotted_and_hashable() -> None:
    assignment = IssuerAssignment(
        InstrumentId("instrument-1"),
        IssuerId("issuer-1"),
        _effective_time(),
        _metadata("issuer-a"),
    )

    assert hash(assignment) == hash(
        IssuerAssignment(
            InstrumentId("instrument-1"),
            IssuerId("issuer-1"),
            _effective_time(),
            _metadata("issuer-a"),
        )
    )
    assert not hasattr(assignment, "__dict__")
    with pytest.raises(FrozenInstanceError):
        assignment.issuer_id = IssuerId("issuer-2")  # type: ignore[misc]
