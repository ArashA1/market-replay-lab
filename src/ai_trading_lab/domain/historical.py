"""Immutable, point-in-time historical-market contracts owned by the trading core.

The types in this module intentionally describe historical research records, not provider payloads,
orders, positions, or executable trading instructions.  Every record retains a stable instrument
identity, provenance, and a separate knowledge timeline so later adapters cannot smuggle revised
or unavailable facts into a backtest.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256

from ai_trading_lab.domain.data import (
    ConflictStatus,
    ContentIdentity,
    KnowledgeTimeline,
    NormalizedProvenance,
    ObservationConflict,
    PointInTimeQuery,
    QualityAssessment,
    QualityStatus,
    RevisionConflictKind,
    RevisionKind,
    RevisionMetadata,
)
from ai_trading_lab.domain.identifiers import (
    ConflictId,
    InstrumentId,
    UniverseMembershipLineageId,
    VersionRef,
)
from ai_trading_lab.domain.instruments import (
    IdentityResolutionStatus,
    InstrumentRef,
    ListingAssignment,
    SymbolAssignment,
    resolve_listing_assignment,
    resolve_listing_symbol_assignment,
)
from ai_trading_lab.domain.snapshots import select_observation_conflicts_at
from ai_trading_lab.domain.temporal import UtcTimestamp


def _require_text(value: str, *, field: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if not value or value != value.strip():
        raise ValueError(f"{field} must be non-empty and contain no surrounding whitespace")


def _require_decimal(value: Decimal, *, field: str, positive: bool = False) -> None:
    if not isinstance(value, Decimal):
        raise TypeError(f"{field} must be a Decimal")
    if not value.is_finite():
        raise ValueError(f"{field} must be finite")
    if positive and value <= Decimal("0"):
        raise ValueError(f"{field} must be greater than zero")


def _require_date(value: date, *, field: str) -> None:
    if not isinstance(value, date):
        raise TypeError(f"{field} must be a date")


def _require_nonnegative_integer(value: object, *, field: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field} must be an integer")
    if value < 0:
        raise ValueError(f"{field} must not be negative")


@dataclass(frozen=True, slots=True)
class TradingSession:
    """One completed US-market session with immutable calendar evidence."""

    calendar_id: str
    session_date: date
    opens_at: UtcTimestamp
    closes_at: UtcTimestamp
    calendar_version: VersionRef
    provenance: NormalizedProvenance
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata

    def __post_init__(self) -> None:
        _require_text(self.calendar_id, field="calendar_id")
        _require_date(self.session_date, field="session_date")
        if not isinstance(self.opens_at, UtcTimestamp):
            raise TypeError("opens_at must be a UtcTimestamp")
        if not isinstance(self.closes_at, UtcTimestamp):
            raise TypeError("closes_at must be a UtcTimestamp")
        if self.closes_at <= self.opens_at:
            raise ValueError("closes_at must be after opens_at")
        if not isinstance(self.calendar_version, VersionRef):
            raise TypeError("calendar_version must be a VersionRef")
        _validate_evidence(self.provenance, self.knowledge, self.revision)

    def is_knowledge_eligible(self, query: PointInTimeQuery) -> bool:
        """Return whether this session was known under all five knowledge cutoffs."""
        if not isinstance(query, PointInTimeQuery):
            raise TypeError("query must be a PointInTimeQuery")
        return query.knowledge_cutoffs.includes(self.knowledge, self.revision)


class PriceBasis(StrEnum):
    """Declared source price basis; unknown adjustment state is not research-eligible."""

    UNADJUSTED = "unadjusted"
    ADJUSTED = "adjusted"
    ADJUSTMENT_STATUS_UNVERIFIED = "adjustment_status_unverified"


@dataclass(frozen=True, slots=True)
class DailyBar:
    """Strict Decimal OHLCV for one stable instrument and one completed session."""

    instrument: InstrumentRef
    session: TradingSession
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    data_version: VersionRef
    provenance: NormalizedProvenance
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata
    quality: QualityAssessment
    price_basis: PriceBasis = PriceBasis.UNADJUSTED

    def __post_init__(self) -> None:
        if not isinstance(self.instrument, InstrumentRef):
            raise TypeError("instrument must be an InstrumentRef")
        if not isinstance(self.session, TradingSession):
            raise TypeError("session must be a TradingSession")
        for value, field in (
            (self.open, "open"),
            (self.high, "high"),
            (self.low, "low"),
            (self.close, "close"),
        ):
            _require_decimal(value, field=field, positive=True)
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("low/high must bound open and close")
        if not isinstance(self.volume, int) or isinstance(self.volume, bool):
            raise TypeError("volume must be an integer")
        if self.volume < 0:
            raise ValueError("volume must not be negative")
        if not isinstance(self.data_version, VersionRef):
            raise TypeError("data_version must be a VersionRef")
        _validate_evidence(self.provenance, self.knowledge, self.revision)
        if not isinstance(self.quality, QualityAssessment):
            raise TypeError("quality must be a QualityAssessment")
        if not isinstance(self.price_basis, PriceBasis):
            raise TypeError("price_basis must be a PriceBasis")

    @property
    def session_date(self) -> date:
        """Expose the bar's session date without duplicating calendar identity."""
        return self.session.session_date

    def is_knowledge_eligible(self, query: PointInTimeQuery) -> bool:
        """Return whether the bar and its session were known under *query*."""
        if not isinstance(query, PointInTimeQuery):
            raise TypeError("query must be a PointInTimeQuery")
        return self.session.is_knowledge_eligible(query) and query.knowledge_cutoffs.includes(
            self.knowledge, self.revision
        )


class CorporateActionKind(StrEnum):
    """Corporate-action kinds used by the first historical-equities research pipeline."""

    SPLIT = "split"
    CASH_DIVIDEND = "cash_dividend"
    DELISTING = "delisting"


@dataclass(frozen=True, slots=True)
class CorporateAction:
    """Point-in-time corporate action; mutually exclusive economics avoid ambiguous adjustment."""

    action_id: str
    instrument: InstrumentRef
    effective_session: date
    kind: CorporateActionKind
    split_ratio: Decimal | None
    cash_amount: Decimal | None
    data_version: VersionRef
    provenance: NormalizedProvenance
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata
    quality: QualityAssessment

    def __post_init__(self) -> None:
        _require_text(self.action_id, field="action_id")
        if not isinstance(self.instrument, InstrumentRef):
            raise TypeError("instrument must be an InstrumentRef")
        _require_date(self.effective_session, field="effective_session")
        if not isinstance(self.kind, CorporateActionKind):
            raise TypeError("kind must be a CorporateActionKind")
        if self.kind is CorporateActionKind.SPLIT:
            if self.cash_amount is not None:
                raise ValueError("a split must not contain cash_amount")
            if self.split_ratio is None:
                raise ValueError("a split requires split_ratio")
            _require_decimal(self.split_ratio, field="split_ratio", positive=True)
        elif self.kind is CorporateActionKind.CASH_DIVIDEND:
            if self.split_ratio is not None:
                raise ValueError("a cash dividend must not contain split_ratio")
            if self.cash_amount is None:
                raise ValueError("a cash dividend requires cash_amount")
            _require_decimal(self.cash_amount, field="cash_amount", positive=True)
        elif self.split_ratio is not None or self.cash_amount is not None:
            raise ValueError("a delisting must not contain split_ratio or cash_amount")
        if not isinstance(self.data_version, VersionRef):
            raise TypeError("data_version must be a VersionRef")
        _validate_evidence(self.provenance, self.knowledge, self.revision)
        if not isinstance(self.quality, QualityAssessment):
            raise TypeError("quality must be a QualityAssessment")

    def is_knowledge_eligible(self, query: PointInTimeQuery) -> bool:
        """Return whether the action was visible under all independent cutoffs."""
        if not isinstance(query, PointInTimeQuery):
            raise TypeError("query must be a PointInTimeQuery")
        return query.knowledge_cutoffs.includes(self.knowledge, self.revision)


@dataclass(frozen=True, slots=True)
class UniverseMembership:
    """Effective-dated, point-in-time universe inclusion for benchmark and scanner eligibility."""

    lineage_id: UniverseMembershipLineageId
    universe_id: str
    instrument: InstrumentRef
    effective_from: date
    effective_until: date | None
    data_version: VersionRef
    provenance: NormalizedProvenance
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata

    def __post_init__(self) -> None:
        if not isinstance(self.lineage_id, UniverseMembershipLineageId):
            raise TypeError("lineage_id must be a UniverseMembershipLineageId")
        _require_text(self.universe_id, field="universe_id")
        if not isinstance(self.instrument, InstrumentRef):
            raise TypeError("instrument must be an InstrumentRef")
        _require_date(self.effective_from, field="effective_from")
        if self.effective_until is not None:
            _require_date(self.effective_until, field="effective_until")
            if self.effective_until <= self.effective_from:
                raise ValueError("effective_until must be after effective_from")
        if not isinstance(self.data_version, VersionRef):
            raise TypeError("data_version must be a VersionRef")
        _validate_evidence(self.provenance, self.knowledge, self.revision)

    def contains(self, session_date: date) -> bool:
        """Return whether the membership is economically effective on *session_date*."""
        _require_date(session_date, field="session_date")
        return session_date >= self.effective_from and (
            self.effective_until is None or session_date < self.effective_until
        )

    def is_knowledge_eligible(self, query: PointInTimeQuery) -> bool:
        """Return whether the membership was known under all independent cutoffs."""
        if not isinstance(query, PointInTimeQuery):
            raise TypeError("query must be a PointInTimeQuery")
        return query.knowledge_cutoffs.includes(self.knowledge, self.revision)


@dataclass(frozen=True, slots=True)
class UniverseMembershipAmbiguity:
    """Concurrent membership lineages that cannot be unioned into survivor-biased eligibility."""

    universe_id: str
    instrument_id: InstrumentId
    lineage_ids: tuple[UniverseMembershipLineageId, ...]

    def __post_init__(self) -> None:
        _require_text(self.universe_id, field="universe_id")
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        if not isinstance(self.lineage_ids, tuple) or len(self.lineage_ids) < 2:
            raise ValueError("lineage_ids must contain at least two membership lineages")
        if not all(isinstance(value, UniverseMembershipLineageId) for value in self.lineage_ids):
            raise TypeError("lineage_ids must contain UniverseMembershipLineageId values")
        canonical = tuple(sorted(self.lineage_ids, key=lambda value: value.value))
        if len(canonical) != len(set(canonical)):
            raise ValueError("lineage_ids must not repeat")
        object.__setattr__(self, "lineage_ids", canonical)


@dataclass(frozen=True, slots=True)
class HistoricalRevisionConflict:
    """Visible historical revision topology that must abstain rather than select a winner."""

    record_type: str
    lineage_id: str
    instrument_id: InstrumentId
    kind: RevisionConflictKind
    version_ids: tuple[VersionRef, ...]
    detail: str

    def __post_init__(self) -> None:
        _require_text(self.record_type, field="record_type")
        _require_text(self.lineage_id, field="lineage_id")
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        if not isinstance(self.kind, RevisionConflictKind):
            raise TypeError("kind must be a RevisionConflictKind")
        if (
            not isinstance(self.version_ids, tuple)
            or not self.version_ids
            or not all(isinstance(value, VersionRef) for value in self.version_ids)
        ):
            raise TypeError("version_ids must contain at least one VersionRef")
        _require_text(self.detail, field="detail")
        object.__setattr__(
            self,
            "version_ids",
            tuple(sorted(set(self.version_ids), key=lambda value: value.value)),
        )


@dataclass(frozen=True, slots=True)
class DailyBarSelection:
    """Selected bars plus every visible revision topology conflict that suppressed a bar."""

    bars: tuple[DailyBar, ...]
    unresolved_conflicts: tuple[HistoricalRevisionConflict, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.bars, tuple) or not all(
            isinstance(value, DailyBar) for value in self.bars
        ):
            raise TypeError("bars must be a tuple of DailyBar values")
        if not isinstance(self.unresolved_conflicts, tuple) or not all(
            isinstance(value, HistoricalRevisionConflict) for value in self.unresolved_conflicts
        ):
            raise TypeError(
                "unresolved_conflicts must be a tuple of HistoricalRevisionConflict values"
            )

    def __iter__(self) -> Iterator[DailyBar]:
        """Allow existing read-only iteration while retaining conflict-bearing selection state."""
        return iter(self.bars)


@dataclass(frozen=True, slots=True)
class CorporateActionSelection:
    """Selected actions plus every visible revision topology conflict that suppressed an action."""

    actions: tuple[CorporateAction, ...]
    unresolved_conflicts: tuple[HistoricalRevisionConflict, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.actions, tuple) or not all(
            isinstance(value, CorporateAction) for value in self.actions
        ):
            raise TypeError("actions must be a tuple of CorporateAction values")
        if not isinstance(self.unresolved_conflicts, tuple) or not all(
            isinstance(value, HistoricalRevisionConflict) for value in self.unresolved_conflicts
        ):
            raise TypeError(
                "unresolved_conflicts must be a tuple of HistoricalRevisionConflict values"
            )

    def __iter__(self) -> Iterator[CorporateAction]:
        """Allow existing read-only iteration while retaining conflict-bearing selection state."""
        return iter(self.actions)


@dataclass(frozen=True, slots=True)
class UniverseMembershipSelection:
    """Selected current memberships plus explicit overlapping-lineage abstention evidence."""

    memberships: tuple[UniverseMembership, ...]
    ambiguities: tuple[UniverseMembershipAmbiguity, ...]
    topology_conflicts: tuple[HistoricalRevisionConflict, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.memberships, tuple) or not all(
            isinstance(value, UniverseMembership) for value in self.memberships
        ):
            raise TypeError("memberships must be a tuple of UniverseMembership values")
        if not isinstance(self.ambiguities, tuple) or not all(
            isinstance(value, UniverseMembershipAmbiguity) for value in self.ambiguities
        ):
            raise TypeError("ambiguities must be a tuple of UniverseMembershipAmbiguity values")
        if not isinstance(self.topology_conflicts, tuple) or not all(
            isinstance(value, HistoricalRevisionConflict) for value in self.topology_conflicts
        ):
            raise TypeError(
                "topology_conflicts must be a tuple of HistoricalRevisionConflict values"
            )


def _revision_history[TRevision: (DailyBar, CorporateAction, UniverseMembership)](
    versions: tuple[TRevision, ...],
    *,
    label: str,
    immutable_identity: Callable[[TRevision], object],
) -> tuple[TRevision, ...]:
    """Validate one complete, linear immutable revision lineage.

    Callers must pass every retained version (for snapshot integrity) or every version visible
    under all five knowledge cutoffs (for point-in-time selection).  This deliberately refuses a
    branch, gap, or reused version ID instead of choosing an arbitrary economic winner.
    """
    if not versions:
        raise ValueError(f"{label} history must not be empty")
    version_ids = tuple(version.revision.version_id for version in versions)
    if len(set(version_ids)) != len(version_ids):
        raise ValueError(f"{label} history has duplicate version identity")
    originals = tuple(
        version for version in versions if version.revision.kind is RevisionKind.ORIGINAL
    )
    if len(originals) != 1:
        raise ValueError(f"{label} history must contain exactly one original")
    original = originals[0]
    if any(immutable_identity(version) != immutable_identity(original) for version in versions):
        raise ValueError(f"{label} lineage changes immutable identity")
    by_version = {version.revision.version_id: version for version in versions}
    children: dict[VersionRef, list[TRevision]] = {version_id: [] for version_id in by_version}
    for version in versions:
        predecessor = version.revision.predecessor_version_id
        if predecessor is None:
            continue
        if predecessor not in by_version:
            raise ValueError(f"{label} history has a missing predecessor")
        if (
            version.revision.revision_available_at
            < by_version[predecessor].revision.revision_available_at
        ):
            raise ValueError(f"{label} history revision availability regresses")
        children[predecessor].append(version)
    if any(len(successors) > 1 for successors in children.values()):
        raise ValueError(f"{label} history branches")
    ordered = [original]
    seen = {original.revision.version_id}
    current = original
    while children[current.revision.version_id]:
        successor = children[current.revision.version_id][0]
        successor_id = successor.revision.version_id
        if successor_id in seen:
            raise ValueError(f"{label} history contains a cycle")
        seen.add(successor_id)
        ordered.append(successor)
        current = successor
    if len(seen) != len(versions):
        raise ValueError(f"{label} history is disconnected from its original")
    return tuple(ordered)


def _visible_history_or_conflict[TRevision: (DailyBar, CorporateAction, UniverseMembership)](
    versions: tuple[TRevision, ...],
    *,
    record_type: str,
    lineage_id: str,
    instrument_id: InstrumentId,
    label: str,
    immutable_identity: Callable[[TRevision], object],
) -> tuple[tuple[TRevision, ...] | None, HistoricalRevisionConflict | None]:
    """Validate one all-five-cutoff-visible subgraph without discarding malformed evidence.

    Snapshot construction audits complete retained histories separately.  This selector deliberately
    handles an independently cut-off visible subset that is missing its predecessor by preserving a
    deterministic conflict and withholding every non-original version from selection.
    """
    try:
        return _revision_history(versions, label=label, immutable_identity=immutable_identity), None
    except ValueError as error:
        detail = str(error)
        kind = (
            RevisionConflictKind.MISSING_PREDECESSOR
            if "missing predecessor" in detail or "exactly one original" in detail
            else RevisionConflictKind.MALFORMED
        )
        return None, HistoricalRevisionConflict(
            record_type,
            lineage_id,
            instrument_id,
            kind,
            tuple(value.revision.version_id for value in versions),
            detail,
        )


def _membership_history(
    lineage_id: UniverseMembershipLineageId,
    versions: tuple[UniverseMembership, ...],
) -> tuple[UniverseMembership, ...]:
    """Validate one lineage without relying on input order or current membership fields."""
    if any(version.lineage_id != lineage_id for version in versions):
        raise ValueError("membership history lineage mismatch")
    return _revision_history(
        versions,
        label="membership",
        immutable_identity=lambda value: (value.universe_id, value.instrument),
    )


def _validate_bar_histories(bars: tuple[DailyBar, ...]) -> None:
    grouped: dict[tuple[InstrumentId, date], list[DailyBar]] = {}
    for bar in bars:
        grouped.setdefault((bar.instrument.instrument_id, bar.session_date), []).append(bar)
    for key in sorted(grouped, key=lambda value: (value[0].value, value[1])):
        _revision_history(
            tuple(grouped[key]),
            label="daily bar",
            immutable_identity=lambda value: (value.instrument.instrument_id, value.session_date),
        )


def _validate_action_histories(actions: tuple[CorporateAction, ...]) -> None:
    grouped: dict[str, list[CorporateAction]] = {}
    for action in actions:
        grouped.setdefault(action.action_id, []).append(action)
    for action_id in sorted(grouped):
        _revision_history(
            tuple(grouped[action_id]),
            label="corporate action",
            immutable_identity=lambda value: (value.action_id, value.instrument),
        )


def select_daily_bars_at(bars: tuple[DailyBar, ...], query: PointInTimeQuery) -> DailyBarSelection:
    """Select terminal visible bars and preserve malformed visible revision subgraphs."""
    if not isinstance(bars, tuple) or not all(isinstance(value, DailyBar) for value in bars):
        raise TypeError("bars must be a tuple of DailyBar values")
    if not isinstance(query, PointInTimeQuery):
        raise TypeError("query must be a PointInTimeQuery")
    grouped: dict[tuple[InstrumentId, date], list[DailyBar]] = {}
    for bar in bars:
        if bar.is_knowledge_eligible(query):
            grouped.setdefault((bar.instrument.instrument_id, bar.session_date), []).append(bar)
    selected: list[DailyBar] = []
    conflicts: list[HistoricalRevisionConflict] = []
    for key in sorted(grouped, key=lambda value: (value[0].value, value[1])):
        history, conflict = _visible_history_or_conflict(
            tuple(grouped[key]),
            record_type="daily_bar",
            lineage_id=f"{key[0].value}:{key[1].isoformat()}",
            instrument_id=key[0],
            label="daily bar",
            immutable_identity=lambda value: (value.instrument.instrument_id, value.session_date),
        )
        if conflict is not None:
            conflicts.append(conflict)
            continue
        assert history is not None
        terminal = history[-1]
        if terminal.revision.kind is not RevisionKind.RETRACTION:
            selected.append(terminal)
    return DailyBarSelection(tuple(selected), tuple(conflicts))


def select_corporate_actions_at(
    actions: tuple[CorporateAction, ...], query: PointInTimeQuery
) -> CorporateActionSelection:
    """Select terminal visible actions and preserve malformed visible revision subgraphs."""
    if not isinstance(actions, tuple) or not all(
        isinstance(value, CorporateAction) for value in actions
    ):
        raise TypeError("actions must be a tuple of CorporateAction values")
    if not isinstance(query, PointInTimeQuery):
        raise TypeError("query must be a PointInTimeQuery")
    grouped: dict[str, list[CorporateAction]] = {}
    for action in actions:
        if action.is_knowledge_eligible(query):
            grouped.setdefault(action.action_id, []).append(action)
    selected: list[CorporateAction] = []
    conflicts: list[HistoricalRevisionConflict] = []
    for action_id in sorted(grouped):
        versions = tuple(grouped[action_id])
        history, conflict = _visible_history_or_conflict(
            versions,
            record_type="corporate_action",
            lineage_id=action_id,
            instrument_id=versions[0].instrument.instrument_id,
            label="corporate action",
            immutable_identity=lambda value: (value.action_id, value.instrument),
        )
        if conflict is not None:
            conflicts.append(conflict)
            continue
        assert history is not None
        terminal = history[-1]
        if terminal.revision.kind is not RevisionKind.RETRACTION:
            selected.append(terminal)
    return CorporateActionSelection(tuple(selected), tuple(conflicts))


def _validate_membership_histories(memberships: tuple[UniverseMembership, ...]) -> None:
    """Validate all retained histories during immutable snapshot construction and decode."""
    grouped: dict[UniverseMembershipLineageId, list[UniverseMembership]] = {}
    for membership in memberships:
        grouped.setdefault(membership.lineage_id, []).append(membership)
    for lineage_id in sorted(grouped, key=lambda value: value.value):
        _membership_history(lineage_id, tuple(grouped[lineage_id]))


def select_universe_memberships_at(
    memberships: tuple[UniverseMembership, ...],
    query: PointInTimeQuery,
    session_date: date,
) -> UniverseMembershipSelection:
    """Select current visible revisions and exclude concurrent independent memberships.

    The revision topology is evaluated only from versions visible under all query cutoffs.  A later
    correction consequently cannot rewrite an earlier historical scan.  Economic effectiveness is
    tested only after the visible lineage's terminal revision has been selected.
    """
    if not isinstance(memberships, tuple) or not all(
        isinstance(value, UniverseMembership) for value in memberships
    ):
        raise TypeError("memberships must be a tuple of UniverseMembership values")
    if not isinstance(query, PointInTimeQuery):
        raise TypeError("query must be a PointInTimeQuery")
    _require_date(session_date, field="session_date")
    grouped: dict[UniverseMembershipLineageId, list[UniverseMembership]] = {}
    for membership in memberships:
        grouped.setdefault(membership.lineage_id, []).append(membership)
    selected: list[UniverseMembership] = []
    topology_conflicts: list[HistoricalRevisionConflict] = []
    for lineage_id in sorted(grouped, key=lambda value: value.value):
        visible = tuple(
            value for value in grouped[lineage_id] if value.is_knowledge_eligible(query)
        )
        if not visible:
            continue
        history, conflict = _visible_history_or_conflict(
            visible,
            record_type="universe_membership",
            lineage_id=lineage_id.value,
            instrument_id=visible[0].instrument.instrument_id,
            label="membership",
            immutable_identity=lambda value: (value.universe_id, value.instrument),
        )
        if conflict is not None:
            topology_conflicts.append(conflict)
            continue
        assert history is not None
        current = history[-1]
        if current.revision.kind is not RevisionKind.RETRACTION and current.contains(session_date):
            selected.append(current)
    by_key: dict[tuple[str, InstrumentId], list[UniverseMembership]] = {}
    for membership in selected:
        by_key.setdefault((membership.universe_id, membership.instrument.instrument_id), []).append(
            membership
        )
    ambiguities = tuple(
        UniverseMembershipAmbiguity(
            universe_id,
            instrument_id,
            tuple(value.lineage_id for value in values),
        )
        for (universe_id, instrument_id), values in sorted(
            by_key.items(), key=lambda item: (item[0][0], item[0][1].value)
        )
        if len(values) > 1
    )
    ambiguous_keys = {(ambiguity.universe_id, ambiguity.instrument_id) for ambiguity in ambiguities}
    memberships_without_ambiguity = tuple(
        sorted(
            (
                membership
                for membership in selected
                if (membership.universe_id, membership.instrument.instrument_id)
                not in ambiguous_keys
            ),
            key=lambda value: (
                value.universe_id,
                value.instrument.instrument_id.value,
                value.lineage_id.value,
                value.revision.version_id.value,
            ),
        )
    )
    return UniverseMembershipSelection(
        memberships_without_ambiguity,
        ambiguities,
        tuple(
            sorted(
                topology_conflicts,
                key=lambda value: (value.instrument_id.value, value.lineage_id, value.version_ids),
            )
        ),
    )


@dataclass(frozen=True, slots=True)
class HistoricalDatasetManifest:
    """Canonical immutable snapshot identity for a local historical research dataset."""

    manifest_id: str
    data_version: VersionRef
    calendar_version: VersionRef
    source_artifacts: tuple[ContentIdentity, ...]
    bar_count: int
    session_count: int
    created_at: UtcTimestamp

    def __post_init__(self) -> None:
        _require_text(self.manifest_id, field="manifest_id")
        if not isinstance(self.data_version, VersionRef):
            raise TypeError("data_version must be a VersionRef")
        if not isinstance(self.calendar_version, VersionRef):
            raise TypeError("calendar_version must be a VersionRef")
        if not isinstance(self.source_artifacts, tuple):
            raise TypeError("source_artifacts must be a tuple")
        if not self.source_artifacts or not all(
            isinstance(item, ContentIdentity) for item in self.source_artifacts
        ):
            raise ValueError("source_artifacts must contain ContentIdentity values")
        canonical_artifacts = tuple(
            sorted(
                self.source_artifacts,
                key=lambda item: (
                    item.content_hash.algorithm.value,
                    item.content_hash.digest,
                    item.byte_length,
                ),
            )
        )
        if len(canonical_artifacts) != len(set(canonical_artifacts)):
            raise ValueError("source_artifacts must not repeat an exact content identity")
        object.__setattr__(self, "source_artifacts", canonical_artifacts)
        for value, field in ((self.bar_count, "bar_count"), (self.session_count, "session_count")):
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(f"{field} must be an integer")
            if value < 0:
                raise ValueError(f"{field} must not be negative")
        if not isinstance(self.created_at, UtcTimestamp):
            raise TypeError("created_at must be a UtcTimestamp")

    def canonical_bytes(self) -> bytes:
        """Return deterministic bytes; audit timestamp is deliberately outside manifest identity."""
        payload = {
            "bar_count": self.bar_count,
            "calendar_version": self.calendar_version.value,
            "data_version": self.data_version.value,
            "manifest_id": self.manifest_id,
            "session_count": self.session_count,
            "source_artifacts": [
                {
                    "algorithm": item.content_hash.algorithm.value,
                    "byte_length": item.byte_length,
                    "digest": item.content_hash.digest,
                }
                for item in self.source_artifacts
            ],
        }
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
            "ascii"
        )

    @property
    def digest(self) -> str:
        """Return the SHA-256 identity of the canonical manifest, excluding created_at."""
        return sha256(self.canonical_bytes()).hexdigest()


class ConflictCriticality(StrEnum):
    """Explicit scanner impact for every retained conflict-to-instrument mapping."""

    CRITICAL = "critical"
    NONCRITICAL = "noncritical"


@dataclass(frozen=True, slots=True)
class CriticalInstrumentConflict:
    """Bind a retained conflict history to one affected stable instrument explicitly."""

    instrument_id: InstrumentId
    conflict_id: ConflictId
    criticality: ConflictCriticality = ConflictCriticality.CRITICAL

    def __post_init__(self) -> None:
        if not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId")
        if not isinstance(self.conflict_id, ConflictId):
            raise TypeError("conflict_id must be a ConflictId")
        if not isinstance(self.criticality, ConflictCriticality):
            raise TypeError("criticality must be a ConflictCriticality")


@dataclass(frozen=True, slots=True)
class HistoricalSnapshot:
    """Immutable ingestion result consumed by scanner/backtest and persisted as one audit unit.

    A caller cannot hand bare bars to research services: sessions, actions, memberships, identity
    assignments, and unresolved critical conflicts travel with the exact snapshot that supplied the
    bars.  That avoids silently dropping a known conflict at a later call boundary.
    """

    manifest: HistoricalDatasetManifest
    sessions: tuple[TradingSession, ...]
    bars: tuple[DailyBar, ...]
    actions: tuple[CorporateAction, ...]
    memberships: tuple[UniverseMembership, ...]
    identity_assignments: tuple[ListingAssignment | SymbolAssignment, ...]
    observation_conflicts: tuple[ObservationConflict, ...]
    critical_conflicts: tuple[CriticalInstrumentConflict, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.manifest, HistoricalDatasetManifest):
            raise TypeError("manifest must be a HistoricalDatasetManifest")
        for values, value_type, field in (
            (self.sessions, TradingSession, "sessions"),
            (self.bars, DailyBar, "bars"),
            (self.actions, CorporateAction, "actions"),
            (self.memberships, UniverseMembership, "memberships"),
            (self.observation_conflicts, ObservationConflict, "observation_conflicts"),
            (self.critical_conflicts, CriticalInstrumentConflict, "critical_conflicts"),
        ):
            if not isinstance(values, tuple) or not all(
                isinstance(value, value_type) for value in values
            ):
                raise TypeError(f"{field} must be a tuple of {value_type.__name__} values")
        if not isinstance(self.identity_assignments, tuple) or not all(
            isinstance(value, (ListingAssignment, SymbolAssignment))
            for value in self.identity_assignments
        ):
            raise TypeError(
                "identity_assignments must contain ListingAssignment or SymbolAssignment"
            )
        session_dates = tuple(session.session_date for session in self.sessions)
        if len(session_dates) != len(set(session_dates)):
            raise ValueError("sessions must not repeat a session date")
        canonical_sessions = {session.session_date: session for session in self.sessions}
        for bar in self.bars:
            canonical_session = canonical_sessions.get(bar.session_date)
            if canonical_session is None or bar.session != canonical_session:
                raise ValueError(
                    "a bar must retain the exact canonical snapshot session for its date"
                )
        for action in self.actions:
            if action.effective_session not in canonical_sessions:
                raise ValueError(
                    "a corporate action effective_session must match a completed snapshot session"
                )
        if self.manifest.bar_count != len(self.bars):
            raise ValueError("manifest bar_count must equal immutable snapshot bar count")
        if self.manifest.session_count != len(self.sessions):
            raise ValueError("manifest session_count must equal immutable snapshot session count")
        _validate_bar_histories(self.bars)
        _validate_action_histories(self.actions)
        _validate_membership_histories(self.memberships)
        conflict_ids = {conflict.conflict_id for conflict in self.observation_conflicts}
        linked_conflict_ids = {link.conflict_id for link in self.critical_conflicts}
        if linked_conflict_ids != conflict_ids:
            raise ValueError(
                "every retained observation conflict requires an affected-instrument classification"
            )
        if len(set(self.critical_conflicts)) != len(self.critical_conflicts):
            raise ValueError("critical conflict links must not repeat")
        link_identities = tuple(
            (link.instrument_id, link.conflict_id) for link in self.critical_conflicts
        )
        if len(set(link_identities)) != len(link_identities):
            raise ValueError("a conflict instrument mapping must have one explicit classification")
        for conflict in self.observation_conflicts:
            mapped_instrument_ids = frozenset(
                link.instrument_id
                for link in self.critical_conflicts
                if link.conflict_id == conflict.conflict_id
            )
            if mapped_instrument_ids != frozenset(conflict.affected_instrument_ids):
                raise ValueError(
                    "conflict instrument mappings must exactly match authoritative affected instruments"
                )
        unresolved_conflict_ids = {
            conflict.conflict_id
            for conflict in self.observation_conflicts
            if conflict.status is ConflictStatus.UNRESOLVED
        }
        if any(
            link.conflict_id in unresolved_conflict_ids
            and link.criticality is not ConflictCriticality.CRITICAL
            for link in self.critical_conflicts
        ):
            raise ValueError(
                "a retained unresolved conflict cannot have a noncritical instrument classification"
            )

    @property
    def digest(self) -> str:
        """Expose the manifest/catalog digest; outputs bind full content at the application edge."""
        return self.manifest.digest

    def unresolved_critical_instruments(self, query: PointInTimeQuery) -> frozenset[InstrumentId]:
        """Return critical instruments whose conflict status is visible and unresolved at *query*."""
        visible = {
            conflict.conflict_id
            for conflict in select_observation_conflicts_at(self.observation_conflicts, query)
            if conflict.status is ConflictStatus.UNRESOLVED
        }
        return frozenset(
            link.instrument_id
            for link in self.critical_conflicts
            if link.conflict_id in visible and link.criticality is ConflictCriticality.CRITICAL
        )

    def display_symbol(self, instrument_id: InstrumentId, query: PointInTimeQuery) -> str | None:
        """Resolve the display symbol through visible listing and symbol assignments at one session."""
        listing = resolve_listing_assignment(self.identity_assignments, instrument_id, query)
        if listing.status is not IdentityResolutionStatus.EXACT_MATCH:
            return None
        assert isinstance(listing.assignment, ListingAssignment)
        symbol = resolve_listing_symbol_assignment(
            self.identity_assignments, listing.assignment.listing_id, query
        )
        if symbol.status is not IdentityResolutionStatus.EXACT_MATCH:
            return None
        assert isinstance(symbol.assignment, SymbolAssignment)
        return symbol.assignment.symbol


@dataclass(frozen=True, slots=True)
class ScannerCandidate:
    """Explainable research-only scanner result, never an order or recommendation."""

    instrument: InstrumentRef
    symbol: str
    as_of_session: date
    momentum: Decimal
    relative_volume: Decimal
    close: Decimal
    trailing_median_dollar_volume: Decimal
    data_version: VersionRef
    snapshot_digest: str
    scanner_version: VersionRef
    rank: int
    eligibility: str = "eligible"
    quality_status: QualityStatus = QualityStatus.ACCEPTED

    def __post_init__(self) -> None:
        if not isinstance(self.instrument, InstrumentRef):
            raise TypeError("instrument must be an InstrumentRef")
        _require_text(self.symbol, field="symbol")
        _require_date(self.as_of_session, field="as_of_session")
        for value, field in (
            (self.momentum, "momentum"),
            (self.relative_volume, "relative_volume"),
            (self.close, "close"),
            (self.trailing_median_dollar_volume, "trailing_median_dollar_volume"),
        ):
            _require_decimal(value, field=field, positive=field != "momentum")
        if not isinstance(self.data_version, VersionRef):
            raise TypeError("data_version must be a VersionRef")
        if not isinstance(self.scanner_version, VersionRef):
            raise TypeError("scanner_version must be a VersionRef")
        if not isinstance(self.rank, int) or isinstance(self.rank, bool) or self.rank < 1:
            raise ValueError("rank must be a positive integer")
        _require_text(self.eligibility, field="eligibility")
        if self.eligibility != "eligible":
            raise ValueError("a ScannerCandidate must carry eligible status")
        if self.quality_status is not QualityStatus.ACCEPTED:
            raise ValueError("a ScannerCandidate must have accepted quality")
        if len(self.snapshot_digest) != 64 or any(
            character not in "0123456789abcdef" for character in self.snapshot_digest
        ):
            raise ValueError("snapshot_digest must be a lowercase SHA-256 digest")


class BacktestAggregateStatus(StrEnum):
    """Whether every entered position has a resolved exit for aggregate statistics."""

    COMPLETE = "complete"
    INCOMPLETE_POSITIONS = "incomplete_positions"


@dataclass(frozen=True, slots=True)
class BacktestResult:
    """Experimental aggregate research evidence, explicitly not a profitability assertion."""

    strategy_version: VersionRef
    snapshot_digest: str
    cost_model_version: VersionRef
    start_session: date
    end_session: date
    strategy_return: Decimal | None
    benchmark_return: Decimal | None
    gross_return: Decimal | None
    benchmark_gross_return: Decimal | None
    turnover: Decimal
    hit_rate: Decimal | None
    max_drawdown: Decimal | None
    trade_count: int
    skipped_fill_count: int
    fill_count: int
    scanner_version: VersionRef
    configuration: tuple[str, ...]
    exclusions: tuple[str, ...]
    quality_warnings: tuple[str, ...]
    warnings: tuple[str, ...]
    benchmark_turnover: Decimal = Decimal("0")
    benchmark_trade_count: int = 0
    strategy_entry_count: int = 0
    benchmark_entry_count: int = 0
    strategy_unexited_position_count: int = 0
    benchmark_unexited_position_count: int = 0
    strategy_unexited_entry_notional: Decimal = Decimal("0")
    benchmark_unexited_entry_notional: Decimal = Decimal("0")
    strategy_unexited_entry_cost: Decimal = Decimal("0")
    benchmark_unexited_entry_cost: Decimal = Decimal("0")
    aggregate_status: BacktestAggregateStatus = BacktestAggregateStatus.COMPLETE
    experimental_label: str = "experimental historical simulation; not a profitability claim"

    def __post_init__(self) -> None:
        if not isinstance(self.strategy_version, VersionRef):
            raise TypeError("strategy_version must be a VersionRef")
        if not isinstance(self.cost_model_version, VersionRef):
            raise TypeError("cost_model_version must be a VersionRef")
        if len(self.snapshot_digest) != 64 or any(
            character not in "0123456789abcdef" for character in self.snapshot_digest
        ):
            raise ValueError("snapshot_digest must be a lowercase SHA-256 digest")
        _require_date(self.start_session, field="start_session")
        _require_date(self.end_session, field="end_session")
        if self.end_session < self.start_session:
            raise ValueError("end_session must not be before start_session")
        for value, field in (
            (self.strategy_return, "strategy_return"),
            (self.benchmark_return, "benchmark_return"),
            (self.gross_return, "gross_return"),
            (self.benchmark_gross_return, "benchmark_gross_return"),
            (self.hit_rate, "hit_rate"),
            (self.max_drawdown, "max_drawdown"),
        ):
            if value is not None:
                _require_decimal(value, field=field)
        _require_decimal(self.turnover, field="turnover")
        _require_decimal(self.benchmark_turnover, field="benchmark_turnover")
        for value, field in (
            (self.strategy_unexited_entry_notional, "strategy_unexited_entry_notional"),
            (self.benchmark_unexited_entry_notional, "benchmark_unexited_entry_notional"),
            (self.strategy_unexited_entry_cost, "strategy_unexited_entry_cost"),
            (self.benchmark_unexited_entry_cost, "benchmark_unexited_entry_cost"),
        ):
            _require_decimal(value, field=field)
        for count, field in (
            (self.trade_count, "trade_count"),
            (self.benchmark_trade_count, "benchmark_trade_count"),
            (self.strategy_entry_count, "strategy_entry_count"),
            (self.benchmark_entry_count, "benchmark_entry_count"),
            (self.strategy_unexited_position_count, "strategy_unexited_position_count"),
            (self.benchmark_unexited_position_count, "benchmark_unexited_position_count"),
            (self.skipped_fill_count, "skipped_fill_count"),
            (self.fill_count, "fill_count"),
        ):
            _require_nonnegative_integer(count, field=field)
        if self.strategy_entry_count != self.trade_count + self.strategy_unexited_position_count:
            raise ValueError(
                "strategy_entry_count must include every completed or unexited position"
            )
        if self.benchmark_entry_count != (
            self.benchmark_trade_count + self.benchmark_unexited_position_count
        ):
            raise ValueError(
                "benchmark_entry_count must include every completed or unexited position"
            )
        if self.turnover != Decimal(self.trade_count * 2 + self.strategy_unexited_position_count):
            raise ValueError("turnover must count every executed strategy entry and exit")
        if self.benchmark_turnover != Decimal(
            self.benchmark_trade_count * 2 + self.benchmark_unexited_position_count
        ):
            raise ValueError(
                "benchmark_turnover must count every executed benchmark entry and exit"
            )
        for count, notional, cost, side in (
            (
                self.strategy_unexited_position_count,
                self.strategy_unexited_entry_notional,
                self.strategy_unexited_entry_cost,
                "strategy",
            ),
            (
                self.benchmark_unexited_position_count,
                self.benchmark_unexited_entry_notional,
                self.benchmark_unexited_entry_cost,
                "benchmark",
            ),
        ):
            if count == 0 and (notional != Decimal("0") or cost != Decimal("0")):
                raise ValueError(f"{side} unresolved entry amount requires an unexited position")
            if count > 0 and (notional <= Decimal("0") or cost <= Decimal("0")):
                raise ValueError(f"{side} unexited positions require positive entry amounts")
        if not isinstance(self.aggregate_status, BacktestAggregateStatus):
            raise TypeError("aggregate_status must be a BacktestAggregateStatus")
        strategy_statistics = (
            self.strategy_return,
            self.gross_return,
            self.hit_rate,
            self.max_drawdown,
        )
        benchmark_statistics = (self.benchmark_return, self.benchmark_gross_return)
        has_unexited_position = self.strategy_unexited_position_count > 0 or (
            self.benchmark_unexited_position_count > 0
        )
        if self.aggregate_status is BacktestAggregateStatus.COMPLETE:
            if has_unexited_position:
                raise ValueError("complete aggregates cannot retain an unexited position")
            if any(value is None for value in (*strategy_statistics, *benchmark_statistics)):
                raise ValueError("complete aggregates require every headline statistic")
        elif not has_unexited_position:
            raise ValueError("incomplete aggregates require an entered-but-unexited position")
        if self.strategy_unexited_position_count > 0:
            if any(value is not None for value in strategy_statistics):
                raise ValueError("strategy statistics must be withheld for unexited positions")
        elif any(value is None for value in strategy_statistics):
            raise ValueError("strategy statistics require resolved positions")
        if self.benchmark_unexited_position_count > 0:
            if any(value is not None for value in benchmark_statistics):
                raise ValueError("benchmark statistics must be withheld for unexited positions")
        elif any(value is None for value in benchmark_statistics):
            raise ValueError("benchmark statistics require resolved positions")
        if not isinstance(self.scanner_version, VersionRef):
            raise TypeError("scanner_version must be a VersionRef")
        for values, field in (
            (self.configuration, "configuration"),
            (self.exclusions, "exclusions"),
            (self.quality_warnings, "quality_warnings"),
        ):
            if not isinstance(values, tuple) or not all(
                isinstance(value, str) and value.strip() for value in values
            ):
                raise TypeError(f"{field} must be a tuple of non-empty strings")
        if not isinstance(self.warnings, tuple) or not all(
            isinstance(warning, str) and warning.strip() for warning in self.warnings
        ):
            raise TypeError("warnings must be a tuple of non-empty strings")
        _require_text(self.experimental_label, field="experimental_label")
        if "not a profitability claim" not in self.experimental_label:
            raise ValueError("experimental_label must disclaim profitability")


def _validate_evidence(
    provenance: NormalizedProvenance,
    knowledge: KnowledgeTimeline,
    revision: RevisionMetadata,
) -> None:
    if not isinstance(provenance, NormalizedProvenance):
        raise TypeError("provenance must be a NormalizedProvenance")
    if not isinstance(knowledge, KnowledgeTimeline):
        raise TypeError("knowledge must be a KnowledgeTimeline")
    provenance.validate_knowledge_timeline(knowledge)
    if not isinstance(revision, RevisionMetadata):
        raise TypeError("revision must be a RevisionMetadata")
    if revision.revision_available_at < knowledge.availability.source_available_at:
        raise ValueError("revision_available_at must not be before source_available_at")
    if revision.revision_available_at > knowledge.recorded_at:
        raise ValueError("revision_available_at must not be after recorded_at")


def accepted_for_research(bar: DailyBar) -> bool:
    """Return the strict quality gate used by deterministic scanner and backtest services."""
    if not isinstance(bar, DailyBar):
        raise TypeError("bar must be a DailyBar")
    return bar.quality.status is QualityStatus.ACCEPTED and bar.price_basis is PriceBasis.UNADJUSTED
