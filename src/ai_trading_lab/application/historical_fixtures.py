"""Checked legal static samples and clearly synthetic deterministic Milestone 3 fixtures."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from ai_trading_lab.domain.data import (
    Availability,
    ConflictStatus,
    ContentIdentity,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    NormalizedObservation,
    NormalizedProvenance,
    ObservationConflict,
    ObservationConflictEvidence,
    PointInTimeQuery,
    QualityAssessment,
    QualityFinding,
    QualitySeverity,
    QualityStatus,
    RawArtifact,
    RawArtifactReference,
    RevisionKind,
    RevisionMetadata,
    SourceReference,
)
from ai_trading_lab.domain.historical import (
    ConflictCriticality,
    CorporateAction,
    CorporateActionKind,
    CriticalInstrumentConflict,
    DailyBar,
    HistoricalDatasetManifest,
    HistoricalSnapshot,
    PriceBasis,
    TradingSession,
    UniverseMembership,
)
from ai_trading_lab.domain.identifiers import (
    ConflictId,
    IdentityAssignmentId,
    InstrumentId,
    ListingId,
    NormalizedObservationId,
    ObservationLineageId,
    ProvenanceId,
    RawArtifactId,
    SourceId,
    UniverseMembershipLineageId,
    VersionRef,
)
from ai_trading_lab.domain.instruments import (
    AssetClass,
    IdentityAssignmentMetadata,
    InstrumentRef,
    ListingAssignment,
    SymbolAssignment,
)
from ai_trading_lab.domain.temporal import EffectiveTimeRange, TimestampQuality, UtcTimestamp

_AAPL_SHA256 = "eec55683c145ebbeda7cc9aec08477f2988709bc5246a66db04b9ad0c3693668"
_SPY_SHA256 = "8dbf1740e1336d6808d2aeb1a2c3f67d17731564f901c40a25256a1ba9c2a952"
_DATA_VERSION = VersionRef("m3-synthetic-historical-v1")
_CALENDAR_VERSION = VersionRef("m3-synthetic-us-session-calendar-v1")
_NEW_YORK = ZoneInfo("America/New_York")
_US_EQUITY_CLOSURES_2022 = frozenset(
    {
        date(2022, 1, 17),  # Martin Luther King Jr. Day
        date(2022, 2, 21),  # Washington's Birthday / Presidents' Day
        date(2022, 4, 15),  # Good Friday (outside this compact fixture's 65 sessions)
    }
)


@dataclass(frozen=True, slots=True)
class HistoricalFixtureSet:
    """Synthetic data only: compact deterministic coverage for M3 behavior and safety gates."""

    manifest: HistoricalDatasetManifest
    sessions: tuple[TradingSession, ...]
    bars: tuple[DailyBar, ...]
    actions: tuple[CorporateAction, ...]
    memberships: tuple[UniverseMembership, ...]
    snapshot: HistoricalSnapshot
    symbols: dict[InstrumentId, str]
    symbol_history: tuple[SymbolAssignment, ...]
    identity_assignments: tuple[ListingAssignment | SymbolAssignment, ...]
    unresolved_critical_conflicts: frozenset[InstrumentId]
    duplicate_conflict_bars: tuple[DailyBar, DailyBar]
    observation_conflicts: tuple[ObservationConflict, ...]
    query: KnowledgeCutoffs


@dataclass(frozen=True, slots=True)
class LegalStaticSample:
    """Two locally retained, byte-verified CC BY source files normalized without live access."""

    manifest: HistoricalDatasetManifest
    sessions: tuple[TradingSession, ...]
    bars: tuple[DailyBar, ...]
    snapshot: HistoricalSnapshot
    raw_artifacts: tuple[RawArtifact, ...]
    query: KnowledgeCutoffs


@dataclass(frozen=True, slots=True)
class FixtureHistoricalSource:
    """Local immutable fixture source implementing the historical read boundary without a network."""

    snapshot: HistoricalSnapshot

    def historical_manifest(self) -> HistoricalDatasetManifest:
        return self.snapshot.manifest

    def historical_snapshot(self) -> HistoricalSnapshot:
        return self.snapshot

    def daily_bars(self, query: PointInTimeQuery) -> tuple[DailyBar, ...]:
        return tuple(bar for bar in self.snapshot.bars if bar.is_knowledge_eligible(query))

    def corporate_actions(self, query: PointInTimeQuery) -> tuple[CorporateAction, ...]:
        return tuple(
            action for action in self.snapshot.actions if action.is_knowledge_eligible(query)
        )

    def universe_memberships(self, query: PointInTimeQuery) -> tuple[UniverseMembership, ...]:
        return tuple(
            membership
            for membership in self.snapshot.memberships
            if membership.is_knowledge_eligible(query)
        )


def build_synthetic_fixture_set() -> HistoricalFixtureSet:
    """Return the explicitly synthetic eight-instrument, 65-session M3 regression dataset."""
    evidence = _synthetic_evidence()
    sessions = tuple(_session(index=index, evidence=evidence) for index in range(65))
    instruments = (
        ("aaa", "AAA", AssetClass.EQUITY),
        ("bbb", "BBB", AssetClass.EQUITY),
        ("ccc", "CCC", AssetClass.EQUITY),
        ("ddd", "DDD", AssetClass.EQUITY),
        ("eee", "EEE", AssetClass.EQUITY),
        ("renamed", "NEW", AssetClass.EQUITY),
        ("spy-synthetic", "SPY_SYN", AssetClass.ETF),
        ("qqq-synthetic", "QQQ_SYN", AssetClass.ETF),
    )
    symbols = {InstrumentId(identifier): symbol for identifier, symbol, _ in instruments}
    refs = {
        InstrumentId(identifier): InstrumentRef(InstrumentId(identifier), asset_class)
        for identifier, _, asset_class in instruments
    }
    bars: list[DailyBar] = []
    missing_session = sessions[32].session_date
    for instrument_offset, (identifier, _, _) in enumerate(instruments):
        reference = refs[InstrumentId(identifier)]
        for index, session in enumerate(sessions):
            if identifier == "ccc" and session.session_date == missing_session:
                continue
            close = Decimal("90") + Decimal(instrument_offset * 4) + Decimal(index) / Decimal("2")
            if identifier == "aaa" and index >= 42:
                close /= Decimal("2")
            volume = 220_000 + (index * 1_000) + (instrument_offset * 300)
            quality = _accepted_quality()
            if identifier == "qqq-synthetic" and index == 64:
                quality = QualityAssessment(
                    QualityStatus.UNCERTAIN,
                    (
                        QualityFinding(
                            "synthetic-quality-abstention",
                            QualitySeverity.WARNING,
                            "Clearly synthetic uncertain final bar used to exercise scanner abstention.",
                        ),
                    ),
                )
            bars.append(
                DailyBar(
                    reference,
                    session,
                    close - Decimal("0.40"),
                    close + Decimal("0.60"),
                    close - Decimal("0.90"),
                    close,
                    volume,
                    _DATA_VERSION,
                    evidence[0],
                    evidence[1],
                    evidence[2],
                    quality,
                )
            )
    actions = (
        CorporateAction(
            "synthetic-split-aaa",
            refs[InstrumentId("aaa")],
            sessions[42].session_date,
            CorporateActionKind.SPLIT,
            Decimal("2"),
            None,
            _DATA_VERSION,
            evidence[0],
            evidence[1],
            evidence[2],
            _accepted_quality(),
        ),
        CorporateAction(
            "synthetic-dividend-ddd",
            refs[InstrumentId("ddd")],
            sessions[45].session_date,
            CorporateActionKind.CASH_DIVIDEND,
            None,
            Decimal("0.50"),
            _DATA_VERSION,
            evidence[0],
            evidence[1],
            evidence[2],
            _accepted_quality(),
        ),
        CorporateAction(
            "synthetic-delisting-eee",
            refs[InstrumentId("eee")],
            sessions[60].session_date,
            CorporateActionKind.DELISTING,
            None,
            None,
            _DATA_VERSION,
            evidence[0],
            evidence[1],
            evidence[2],
            _accepted_quality(),
        ),
    )
    memberships = tuple(
        UniverseMembership(
            UniverseMembershipLineageId(f"synthetic-universe-membership-{identifier}"),
            "synthetic-us-equities-etfs",
            reference,
            sessions[0].session_date,
            sessions[60].session_date if identifier == "eee" else None,
            _DATA_VERSION,
            evidence[0],
            evidence[1],
            evidence[2],
        )
        for identifier, _, _ in instruments
        for reference in (refs[InstrumentId(identifier)],)
    )
    duplicate_original = next(
        bar
        for bar in bars
        if bar.instrument.instrument_id == InstrumentId("bbb")
        and bar.session_date == sessions[55].session_date
    )
    duplicate_conflict = DailyBar(
        duplicate_original.instrument,
        duplicate_original.session,
        duplicate_original.open,
        duplicate_original.high + Decimal("1"),
        duplicate_original.low,
        duplicate_original.close + Decimal("1"),
        duplicate_original.volume,
        duplicate_original.data_version,
        duplicate_original.provenance,
        duplicate_original.knowledge,
        duplicate_original.revision,
        duplicate_original.quality,
    )
    first_conflicting_observation = NormalizedObservation(
        NormalizedObservationId("synthetic-bbb-duplicate-a"),
        ObservationLineageId("synthetic-daily-bar-bbb-a"),
        "synthetic_daily_bar",
        evidence[0],
        evidence[1],
        EffectiveTimeRange(duplicate_original.session.opens_at),
        evidence[2],
        duplicate_original.quality,
    )
    second_conflicting_observation = NormalizedObservation(
        NormalizedObservationId("synthetic-bbb-duplicate-b"),
        ObservationLineageId("synthetic-daily-bar-bbb-b"),
        "synthetic_daily_bar",
        evidence[0],
        evidence[1],
        EffectiveTimeRange(duplicate_original.session.opens_at),
        evidence[2],
        duplicate_conflict.quality,
    )
    observation_conflict = ObservationConflict(
        ConflictId("synthetic-bbb-unresolved-conflict"),
        (
            ObservationConflictEvidence.from_observation(first_conflicting_observation),
            ObservationConflictEvidence.from_observation(second_conflicting_observation),
        ),
        ConflictStatus.UNRESOLVED,
        "Two clearly synthetic duplicate BBB bar payloads disagree and must not be selected.",
        evidence[1],
        evidence[2],
        (InstrumentId("bbb"),),
    )
    manifest = HistoricalDatasetManifest(
        "synthetic-m3-fixture-v1",
        _DATA_VERSION,
        _CALENDAR_VERSION,
        (ContentIdentity.from_bytes(b"synthetic-m3-fixture-v1"),),
        len(bars),
        len(sessions),
        _timestamp(datetime(2022, 4, 4, 23, 0, tzinfo=UTC)),
    )
    symbol_history = _symbol_history(sessions, evidence)
    identity_assignments = _identity_assignments(
        refs, instruments, sessions, evidence, symbol_history
    )
    snapshot = HistoricalSnapshot(
        manifest,
        sessions,
        tuple(bars),
        actions,
        memberships,
        identity_assignments,
        (observation_conflict,),
        (
            CriticalInstrumentConflict(
                InstrumentId("bbb"),
                observation_conflict.conflict_id,
                ConflictCriticality.CRITICAL,
            ),
        ),
    )
    return HistoricalFixtureSet(
        manifest,
        sessions,
        tuple(bars),
        actions,
        memberships,
        snapshot,
        symbols,
        symbol_history,
        identity_assignments,
        frozenset({InstrumentId("bbb")}),
        (duplicate_original, duplicate_conflict),
        (observation_conflict,),
        _cutoffs(datetime(2022, 4, 5, 0, 0, tzinfo=UTC)),
    )


def load_legal_static_sample(raw_directory: Path) -> LegalStaticSample:
    """Verify original licensed bytes then parse a 65-session AAPL/SPY local sample.

    This function never fetches a URL. The caller supplies the retained raw originals acquired under
    the documented legal gate, and parsing rejects a modified file rather than normalizing it.
    """
    if not isinstance(raw_directory, Path):
        raise TypeError("raw_directory must be a pathlib.Path")
    aapl_bytes = (raw_directory / "AAPL.csv").read_bytes()
    spy_bytes = (raw_directory / "SPY.csv").read_bytes()
    aapl_identity = ContentIdentity.from_bytes(aapl_bytes)
    spy_identity = ContentIdentity.from_bytes(spy_bytes)
    if aapl_identity.content_hash.digest != _AAPL_SHA256:
        raise ValueError("AAPL.csv does not match the verified Mendeley source bytes")
    if spy_identity.content_hash.digest != _SPY_SHA256:
        raise ValueError("SPY.csv does not match the verified Zenodo source bytes")
    acquired_at = _timestamp(datetime(2026, 8, 7, 3, 59, tzinfo=UTC))
    raw_artifacts = (
        _raw_artifact(
            "m3-raw-aapl",
            "mendeley-data",
            aapl_identity,
            "https://data.mendeley.com/public-files/datasets/jgh6szrkcc/files/8113d5e9-1095-4213-a1d1-35482fa868fc/file_downloaded",
            acquired_at,
            source_availability_quality=TimestampQuality.INFERRED,
        ),
        _raw_artifact(
            "m3-raw-spy",
            "zenodo",
            spy_identity,
            "https://zenodo.org/records/15388840/files/SPY.csv",
            acquired_at,
            source_availability_quality=TimestampQuality.INFERRED,
        ),
    )
    aapl_rows = _read_csv_rows(aapl_bytes, ("Date", "Close", "High", "Low", "Open", "Volume"))
    spy_rows = _read_csv_rows(spy_bytes, ("Date", "Open", "High", "Low", "Close", "Volume"))
    aapl_by_date = {row["Date"]: row for row in aapl_rows}
    shared = [row for row in spy_rows if row["Date"] in aapl_by_date][:65]
    if len(shared) != 65:
        raise ValueError("legal static samples do not have the required 65 shared sessions")
    evidence_aapl = _evidence_from_raw(raw_artifacts[0], "m3-legal-aapl")
    evidence_spy = _evidence_from_raw(raw_artifacts[1], "m3-legal-spy")
    sessions = tuple(
        _session_for_date(_parse_date(row["Date"]), index, evidence_spy)
        for index, row in enumerate(shared)
    )
    bars: list[DailyBar] = []
    for index, row in enumerate(shared):
        session = sessions[index]
        aapl = aapl_by_date[row["Date"]]
        bars.append(
            _bar_from_row(
                InstrumentRef(InstrumentId("aapl"), AssetClass.EQUITY), session, aapl, evidence_aapl
            )
        )
        bars.append(
            _bar_from_row(
                InstrumentRef(InstrumentId("spy"), AssetClass.ETF), session, row, evidence_spy
            )
        )
    manifest = HistoricalDatasetManifest(
        "m3-legal-static-aapl-spy-v1",
        VersionRef("m3-legal-static-normalizer-v1"),
        VersionRef("m3-legal-static-calendar-v1"),
        (aapl_identity, spy_identity),
        len(bars),
        len(sessions),
        acquired_at,
    )
    snapshot = HistoricalSnapshot(
        manifest,
        sessions,
        tuple(bars),
        (),
        (),
        (),
        (),
        (),
    )
    return LegalStaticSample(
        manifest,
        sessions,
        tuple(bars),
        snapshot,
        raw_artifacts,
        _cutoffs(datetime(2026, 8, 7, 4, 10, tzinfo=UTC)),
    )


def _timestamp(value: datetime) -> UtcTimestamp:
    return UtcTimestamp(value)


def _cutoffs(value: datetime) -> KnowledgeCutoffs:
    timestamp = _timestamp(value)
    return KnowledgeCutoffs(timestamp, timestamp, timestamp, timestamp, timestamp)


def _accepted_quality() -> QualityAssessment:
    return QualityAssessment(QualityStatus.ACCEPTED)


def _synthetic_evidence() -> tuple[NormalizedProvenance, KnowledgeTimeline, RevisionMetadata]:
    artifact = _raw_artifact(
        "synthetic-m3-raw",
        "synthetic-fixture",
        ContentIdentity.from_bytes(b"synthetic-m3-fixture-v1"),
        "synthetic-m3-fixture-v1",
        _timestamp(datetime(2021, 12, 31, 21, 0, tzinfo=UTC)),
    )
    return _evidence_from_raw(artifact, "synthetic-m3")


def _raw_artifact(
    artifact_id: str,
    source_id: str,
    content: ContentIdentity,
    source_reference: str,
    acquired_at: UtcTimestamp,
    source_availability_quality: TimestampQuality = TimestampQuality.KNOWN,
) -> RawArtifact:
    availability = Availability(acquired_at, source_availability_quality, acquired_at)
    return RawArtifact(
        RawArtifactId(artifact_id),
        ProvenanceId(f"provenance-{artifact_id}"),
        SourceReference(SourceId(source_id), source_reference),
        content,
        availability,
        acquired_at,
        _accepted_quality(),
        content_type="text/csv",
    )


def _evidence_from_raw(
    raw: RawArtifact, label: str
) -> tuple[NormalizedProvenance, KnowledgeTimeline, RevisionMetadata]:
    parsed_at = _timestamp(raw.recorded_at.value + timedelta(minutes=1))
    recorded_at = _timestamp(raw.recorded_at.value + timedelta(minutes=2))
    provenance = NormalizedProvenance(
        ProvenanceId(f"provenance-{label}"),
        (RawArtifactReference.from_artifact(raw),),
        VersionRef("m3-historical-schema-v1"),
        VersionRef("m3-canonical-json-v1"),
        VersionRef("m3-historical-normalizer-v1"),
    )
    knowledge = KnowledgeTimeline(raw.availability, parsed_at, recorded_at)
    revision = RevisionMetadata(
        RevisionKind.ORIGINAL,
        VersionRef(f"version-{label}"),
        None,
        _timestamp(raw.recorded_at.value + timedelta(seconds=30)),
    )
    return provenance, knowledge, revision


def _session(
    index: int, evidence: tuple[NormalizedProvenance, KnowledgeTimeline, RevisionMetadata]
) -> TradingSession:
    session_date = date(2022, 1, 3)
    remaining = index
    while remaining:
        session_date += timedelta(days=1)
        if _is_us_equity_session(session_date):
            remaining -= 1
    return _session_for_date(session_date, index, evidence)


def _session_for_date(
    session_date: date,
    index: int,
    evidence: tuple[NormalizedProvenance, KnowledgeTimeline, RevisionMetadata],
) -> TradingSession:
    del index
    opens_at = _timestamp(datetime.combine(session_date, time(9, 30), tzinfo=_NEW_YORK))
    closes_at = _timestamp(datetime.combine(session_date, time(16, 0), tzinfo=_NEW_YORK))
    return TradingSession(
        "synthetic-us-equities" if session_date.year == 2022 else "legal-static-us-equities",
        session_date,
        opens_at,
        closes_at,
        _CALENDAR_VERSION
        if session_date.year == 2022
        else VersionRef("m3-legal-static-calendar-v1"),
        evidence[0],
        evidence[1],
        evidence[2],
    )


def _symbol_history(
    sessions: tuple[TradingSession, ...],
    evidence: tuple[NormalizedProvenance, KnowledgeTimeline, RevisionMetadata],
) -> tuple[SymbolAssignment, ...]:
    old_until = _timestamp(datetime.combine(sessions[35].session_date, time.min, tzinfo=UTC))
    first = SymbolAssignment(
        ListingId("listing-renamed"),
        "OLD",
        EffectiveTimeRange(
            _timestamp(datetime.combine(sessions[0].session_date, time.min, tzinfo=UTC)), old_until
        ),
        IdentityAssignmentMetadata(
            IdentityAssignmentId("symbol-history-old"), evidence[0], evidence[1], evidence[2]
        ),
    )
    second = SymbolAssignment(
        ListingId("listing-renamed"),
        "NEW",
        EffectiveTimeRange(old_until),
        IdentityAssignmentMetadata(
            IdentityAssignmentId("symbol-history-new"), evidence[0], evidence[1], evidence[2]
        ),
    )
    return first, second


def _identity_assignments(
    refs: dict[InstrumentId, InstrumentRef],
    instruments: tuple[tuple[str, str, AssetClass], ...],
    sessions: tuple[TradingSession, ...],
    evidence: tuple[NormalizedProvenance, KnowledgeTimeline, RevisionMetadata],
    renamed_history: tuple[SymbolAssignment, ...],
) -> tuple[ListingAssignment | SymbolAssignment, ...]:
    """Build effective-dated listing/symbol assignments; display labels are never a future map."""
    start = sessions[0].opens_at
    assignments: list[ListingAssignment | SymbolAssignment] = []
    for identifier, symbol, _ in instruments:
        instrument_id = InstrumentId(identifier)
        listing_id = ListingId(f"listing-{identifier}")
        assignments.append(
            ListingAssignment(
                instrument_id,
                listing_id,
                EffectiveTimeRange(start),
                IdentityAssignmentMetadata(
                    IdentityAssignmentId(f"listing-history-{identifier}"),
                    evidence[0],
                    evidence[1],
                    evidence[2],
                ),
            )
        )
        if instrument_id != InstrumentId("renamed"):
            assignments.append(
                SymbolAssignment(
                    listing_id,
                    symbol,
                    EffectiveTimeRange(start),
                    IdentityAssignmentMetadata(
                        IdentityAssignmentId(f"symbol-history-{identifier}"),
                        evidence[0],
                        evidence[1],
                        evidence[2],
                    ),
                )
            )
    del refs
    assignments.extend(renamed_history)
    return tuple(assignments)


def _is_us_equity_session(session_date: date) -> bool:
    return session_date.weekday() < 5 and session_date not in _US_EQUITY_CLOSURES_2022


def _read_csv_rows(content: bytes, fields: tuple[str, ...]) -> list[dict[str, str]]:
    rows = list(csv.DictReader(content.decode("utf-8").splitlines()))
    if not rows or tuple(rows[0]) != fields or any(tuple(row) != fields for row in rows):
        raise ValueError("raw CSV schema differs from the documented legal static sample")
    return rows


def _parse_date(value: str) -> date:
    try:
        return datetime.strptime(value, "%m/%d/%Y").date()
    except ValueError as error:
        raise ValueError("raw CSV date is not M/D/YYYY") from error


def _bar_from_row(
    instrument: InstrumentRef,
    session: TradingSession,
    row: dict[str, str],
    evidence: tuple[NormalizedProvenance, KnowledgeTimeline, RevisionMetadata],
) -> DailyBar:
    try:
        open_value = Decimal(row["Open"])
        high = Decimal(row["High"])
        low = Decimal(row["Low"])
        close = Decimal(row["Close"])
        volume = int(row["Volume"])
    except (KeyError, ValueError) as error:
        raise ValueError("raw CSV contains an invalid OHLCV value") from error
    return DailyBar(
        instrument,
        session,
        open_value,
        high,
        low,
        close,
        volume,
        VersionRef("m3-legal-static-normalizer-v1"),
        evidence[0],
        evidence[1],
        evidence[2],
        QualityAssessment(
            QualityStatus.UNCERTAIN,
            (
                QualityFinding(
                    "source-price-basis-unverified",
                    QualitySeverity.WARNING,
                    "The external CSV does not independently prove whether its daily prices are unadjusted.",
                ),
            ),
        ),
        PriceBasis.ADJUSTMENT_STATUS_UNVERIFIED,
    )
