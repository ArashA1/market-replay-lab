"""Build, independently reproduce, and compare bounded parameter screening evidence."""

from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from datetime import date, datetime
from decimal import Decimal, localcontext
from enum import Enum
from typing import Any, cast

from ai_trading_lab.application.ports.parameter_screening import ParameterScreeningPort
from ai_trading_lab.application.research_validation import (
    PreHoldoutResearchValidation,
    validate_pre_holdout_screening_preparation,
)
from ai_trading_lab.domain.data import KnowledgeCutoffs, PointInTimeQuery, QualityStatus
from ai_trading_lab.domain.historical import (
    CorporateActionKind,
    DailyBar,
    HistoricalSnapshot,
    accepted_for_research,
    select_corporate_actions_at,
    select_daily_bars_at,
    select_universe_memberships_at,
)
from ai_trading_lab.domain.identifiers import (
    ExperimentId,
    InstrumentId,
    StrategyId,
    VersionRef,
)
from ai_trading_lab.domain.parameter_screening import (
    ParameterScreeningCase,
    ParameterScreeningEvidence,
    ScreeningCellEvidence,
    ScreeningCellInput,
    ScreeningIdentity,
    ScreeningInstrumentWindow,
    ScreeningObservation,
    ScreeningSensitivityEvidence,
    canonical_screening_configurations,
    decimal_parameter_screening,
    parameter_screening_case_bytes,
    parameter_screening_case_from_bytes,
    parameter_screening_decimal_context,
    parameter_screening_evidence_bytes,
    parameter_screening_evidence_from_bytes,
)
from ai_trading_lab.domain.strategies import StrategyRef
from ai_trading_lab.domain.temporal import UtcTimestamp

_EVALUATION_SESSIONS = ((0, tuple(range(30, 35))), (1, tuple(range(40, 45))))

type _PreparedPath = tuple[str | int, ...]
type _PreparedTypeInventory = tuple[tuple[_PreparedPath, type[object]], ...]


@dataclass(frozen=True, slots=True, eq=False)
class _IdentityReference:
    """One deterministic graph path retaining the exact inventoried object."""

    path: _PreparedPath
    value: object = field(repr=False)


type _IdentitySnapshot = tuple[_IdentityReference, ...]
type _PreparedTupleShellInventory = _IdentitySnapshot


def _same_identity_snapshot(left: _IdentitySnapshot, right: _IdentitySnapshot) -> bool:
    """Compare deterministic paths and exact objects without value equality or hashing."""
    return len(left) == len(right) and all(
        left_ref.path == right_ref.path and left_ref.value is right_ref.value
        for left_ref, right_ref in zip(left, right, strict=True)
    )


def _identity_snapshots_disjoint(
    left: _IdentitySnapshot,
    right: _IdentitySnapshot,
) -> bool:
    """Prove graph disjointness by object identity while both snapshots retain their nodes."""
    right_by_identity = {id(reference.value): reference.value for reference in right}
    return all(
        right_by_identity.get(id(reference.value)) is not reference.value for reference in left
    )


def _require_exact_prepared(
    prepared: PreHoldoutResearchValidation,
) -> HistoricalSnapshot:
    """Recompute every screening-relevant sealed binding from exact owned contracts."""
    return validate_pre_holdout_screening_preparation(prepared)


def _fresh_cutoffs(cutoffs: KnowledgeCutoffs) -> KnowledgeCutoffs:
    """Copy the exact screening cutoff value-object graph without generic object traversal."""
    return KnowledgeCutoffs(
        UtcTimestamp(cutoffs.source_availability_cutoff.value),
        UtcTimestamp(cutoffs.local_ingestion_cutoff.value),
        UtcTimestamp(cutoffs.revision_availability_cutoff.value),
        UtcTimestamp(cutoffs.normalized_parsing_cutoff.value),
        UtcTimestamp(cutoffs.recording_cutoff.value),
    )


def _fresh_screening_identity(
    prepared: PreHoldoutResearchValidation,
) -> ScreeningIdentity:
    """Construct a case-owned identity graph with no prepared value-object aliases."""
    return ScreeningIdentity(
        ExperimentId(prepared.intake.experiment_id.value),
        StrategyRef(
            StrategyId(prepared.intake.strategy.strategy_id.value),
            VersionRef(prepared.intake.strategy.version.value),
        ),
        prepared.intake.digest,
        prepared.binding.fingerprint,
        prepared.binding.snapshot_digest,
        prepared.intake.configuration.digest,
        VersionRef(prepared.cost_policy.version.value),
        prepared.cost_policy.digest,
        VersionRef(prepared.split_plan.policy.version.value),
        prepared.split_plan.policy.digest,
        prepared.split_plan.digest,
        prepared.pre_holdout_identity,
        prepared.pre_holdout_digest,
        _fresh_cutoffs(prepared.intake.knowledge_cutoffs),
    )


def _query_at_close(
    prepared: PreHoldoutResearchValidation,
    snapshot: HistoricalSnapshot,
    session_index: int,
) -> PointInTimeQuery:
    session = snapshot.sessions[session_index]
    cutoffs = prepared.intake.knowledge_cutoffs
    close = session.closes_at

    return PointInTimeQuery(
        KnowledgeCutoffs(
            min(cutoffs.source_availability_cutoff, close),
            min(cutoffs.local_ingestion_cutoff, close),
            min(cutoffs.revision_availability_cutoff, close),
            min(cutoffs.normalized_parsing_cutoff, close),
            min(cutoffs.recording_cutoff, close),
        ),
        close,
    )


def _split_adjusted_start(
    start_bar: DailyBar,
    snapshot: HistoricalSnapshot,
    query: PointInTimeQuery,
    session_index: int,
) -> Decimal:
    signal_date = snapshot.sessions[session_index].session_date
    value = start_bar.close
    with localcontext(parameter_screening_decimal_context()):
        for action in sorted(
            select_corporate_actions_at(snapshot.actions, query).actions,
            key=lambda item: (item.effective_session, item.kind.value, item.action_id),
        ):
            if (
                action.instrument.instrument_id == start_bar.instrument.instrument_id
                and action.kind is CorporateActionKind.SPLIT
                and start_bar.session_date < action.effective_session <= signal_date
            ):
                if action.quality.status is not QualityStatus.ACCEPTED:
                    raise ValueError("screening rejects a non-accepted corporate action")
                assert action.split_ratio is not None
                value /= action.split_ratio
    return value


def _eligible_windows(
    prepared: PreHoldoutResearchValidation,
    snapshot: HistoricalSnapshot,
    session_index: int,
) -> tuple[ScreeningInstrumentWindow, ...]:
    query = _query_at_close(prepared, snapshot, session_index)
    signal_date = snapshot.sessions[session_index].session_date
    dates = tuple(
        session.session_date
        for session in snapshot.sessions[session_index - 20 : session_index + 1]
    )
    bar_selection = select_daily_bars_at(snapshot.bars, query)
    action_selection = select_corporate_actions_at(snapshot.actions, query)
    membership_selection = select_universe_memberships_at(snapshot.memberships, query, signal_date)
    conflicted = {
        *(conflict.instrument_id for conflict in bar_selection.unresolved_conflicts),
        *(conflict.instrument_id for conflict in action_selection.unresolved_conflicts),
        *(conflict.instrument_id for conflict in membership_selection.topology_conflicts),
        *(ambiguity.instrument_id for ambiguity in membership_selection.ambiguities),
        *snapshot.unresolved_critical_instruments(query),
    }
    members = {
        membership.instrument.instrument_id for membership in membership_selection.memberships
    }
    bars_by_key = {
        (bar.instrument.instrument_id, bar.session_date): bar for bar in bar_selection.bars
    }
    windows: list[ScreeningInstrumentWindow] = []
    for instrument_id in sorted(members - conflicted, key=lambda value: value.value):
        window = tuple(bars_by_key.get((instrument_id, value)) for value in dates)
        if any(value is None for value in window):
            continue
        bars = tuple(value for value in window if value is not None)
        if any(not accepted_for_research(value) for value in bars):
            continue
        visible_actions = tuple(
            action
            for action in action_selection.actions
            if action.instrument.instrument_id == instrument_id
            and action.effective_session <= signal_date
        )
        if any(action.quality.status is not QualityStatus.ACCEPTED for action in visible_actions):
            continue
        windows.append(
            ScreeningInstrumentWindow(
                InstrumentId(instrument_id.value),
                tuple(
                    ScreeningObservation(session_index - 20 + offset, bar.close, bar.volume)
                    for offset, bar in enumerate(bars)
                ),
                _split_adjusted_start(bars[0], snapshot, query, session_index),
            )
        )
    return tuple(windows)


def build_parameter_screening_case(
    prepared: PreHoldoutResearchValidation,
) -> ParameterScreeningCase:
    """Export sessions 0-44 only from an exact, revalidated sealed pre-holdout result."""
    snapshot = _require_exact_prepared(prepared)
    if len(snapshot.sessions) != 55 or prepared.split_plan.untouched_holdout.start != 55:
        raise ValueError("screening requires the canonical sealed 55-session pre-holdout result")
    expected_folds = tuple(
        tuple(range(fold.validation.start, fold.validation.end + 1))
        for fold in prepared.split_plan.folds
    )
    if expected_folds != (tuple(range(30, 35)), tuple(range(40, 45))):
        raise ValueError("screening requires validation folds 30-34 and 40-44")
    identity = _fresh_screening_identity(prepared)
    cells = tuple(
        ScreeningCellInput(
            fold_index,
            session_index,
            _eligible_windows(prepared, snapshot, session_index),
        )
        for fold_index, sessions in _EVALUATION_SESSIONS
        for session_index in sessions
    )
    case = ParameterScreeningCase(
        identity,
        tuple(range(45)),
        canonical_screening_configurations(),
        cells,
    )
    if _require_exact_prepared(prepared) != snapshot:
        raise ValueError("exact source snapshot changed during screening export")
    return case


def _evidence_graph_identity_nodes(evidence: ParameterScreeningEvidence) -> _IdentitySnapshot:
    """Return identity-bearing evidence nodes after exact recursive type checks."""
    if type(evidence) is not ParameterScreeningEvidence:
        raise TypeError("evidence must be an exact ParameterScreeningEvidence")
    cells = evidence.cells
    if type(cells) is not tuple:
        raise TypeError("evidence cells must be an exact tuple")
    sensitivity = evidence.sensitivity
    if type(sensitivity) is not tuple:
        raise TypeError("evidence sensitivity must be an exact tuple")

    nodes = [
        _IdentityReference(("evidence",), evidence),
        _IdentityReference(("evidence", "cells"), cells),
        _IdentityReference(("evidence", "sensitivity"), sensitivity),
    ]
    for cell_index, cell in enumerate(cells):
        if type(cell) is not ScreeningCellEvidence:
            raise TypeError("evidence cells must contain exact ScreeningCellEvidence values")
        cell_path: _PreparedPath = ("evidence", "cells", cell_index)
        nodes.append(_IdentityReference(cell_path, cell))
        selected_ids = cell.selected_instrument_ids
        if type(selected_ids) is not tuple:
            raise TypeError("selected_instrument_ids must be an exact tuple")
        # Python has one exact empty-tuple singleton, so it cannot carry per-run identity.
        if selected_ids:
            nodes.append(_IdentityReference((*cell_path, "selected_instrument_ids"), selected_ids))
        for instrument_index, instrument_id in enumerate(selected_ids):
            if type(instrument_id) is not InstrumentId:
                raise TypeError("selected_instrument_ids must contain exact InstrumentId values")
            if type(instrument_id.value) is not str:
                raise TypeError("selected InstrumentId values must be built-in strings")
            nodes.append(
                _IdentityReference(
                    (*cell_path, "selected_instrument_ids", instrument_index),
                    instrument_id,
                )
            )
    for sensitivity_index, value in enumerate(sensitivity):
        if type(value) is not ScreeningSensitivityEvidence:
            raise TypeError(
                "evidence sensitivity must contain exact ScreeningSensitivityEvidence values"
            )
        nodes.append(_IdentityReference(("evidence", "sensitivity", sensitivity_index), value))
    evidence.__post_init__()
    return tuple(nodes)


def _case_graph_identity_nodes(screening_case: ParameterScreeningCase) -> _IdentitySnapshot:
    """Inventory every mutable or identity-sensitive node in an exact engine case."""
    if type(screening_case) is not ParameterScreeningCase:
        raise TypeError("screening case must be an exact ParameterScreeningCase")
    screening_case.__post_init__()

    identity = screening_case.identity
    nodes = [
        _IdentityReference(("case",), screening_case),
        _IdentityReference(("case", "identity"), identity),
        _IdentityReference(("case", "identity", "experiment_id"), identity.experiment_id),
        _IdentityReference(("case", "identity", "strategy"), identity.strategy),
        _IdentityReference(
            ("case", "identity", "strategy", "strategy_id"), identity.strategy.strategy_id
        ),
        _IdentityReference(("case", "identity", "strategy", "version"), identity.strategy.version),
        _IdentityReference(
            ("case", "identity", "cost_policy_version"), identity.cost_policy_version
        ),
        _IdentityReference(
            ("case", "identity", "split_policy_version"), identity.split_policy_version
        ),
        _IdentityReference(("case", "identity", "knowledge_cutoffs"), identity.knowledge_cutoffs),
        _IdentityReference(
            ("case", "identity", "knowledge_cutoffs", "source_availability_cutoff"),
            identity.knowledge_cutoffs.source_availability_cutoff,
        ),
        _IdentityReference(
            ("case", "identity", "knowledge_cutoffs", "local_ingestion_cutoff"),
            identity.knowledge_cutoffs.local_ingestion_cutoff,
        ),
        _IdentityReference(
            ("case", "identity", "knowledge_cutoffs", "revision_availability_cutoff"),
            identity.knowledge_cutoffs.revision_availability_cutoff,
        ),
        _IdentityReference(
            ("case", "identity", "knowledge_cutoffs", "normalized_parsing_cutoff"),
            identity.knowledge_cutoffs.normalized_parsing_cutoff,
        ),
        _IdentityReference(
            ("case", "identity", "knowledge_cutoffs", "recording_cutoff"),
            identity.knowledge_cutoffs.recording_cutoff,
        ),
        _IdentityReference(
            ("case", "exported_session_indices"), screening_case.exported_session_indices
        ),
        _IdentityReference(("case", "configurations"), screening_case.configurations),
        _IdentityReference(("case", "cells"), screening_case.cells),
    ]
    for configuration_index, configuration in enumerate(screening_case.configurations):
        nodes.append(
            _IdentityReference(("case", "configurations", configuration_index), configuration)
        )
    for cell_index, cell in enumerate(screening_case.cells):
        cell_path: _PreparedPath = ("case", "cells", cell_index)
        nodes.append(_IdentityReference(cell_path, cell))
        # Python has one exact empty-tuple singleton, so it cannot carry case identity.
        if cell.windows:
            nodes.append(_IdentityReference((*cell_path, "windows"), cell.windows))
        for window_index, window in enumerate(cell.windows):
            window_path: _PreparedPath = (*cell_path, "windows", window_index)
            nodes.extend(
                (
                    _IdentityReference(window_path, window),
                    _IdentityReference((*window_path, "instrument_id"), window.instrument_id),
                    _IdentityReference((*window_path, "observations"), window.observations),
                )
            )
            nodes.extend(
                _IdentityReference((*window_path, "observations", index), observation)
                for index, observation in enumerate(window.observations)
            )
    return tuple(nodes)


def _prepared_graph_identity_nodes(
    prepared: PreHoldoutResearchValidation,
) -> _IdentitySnapshot:
    """Inventory exact prepared-owned identity-bearing records, excluding immutable shells."""
    _require_exact_prepared(prepared)
    nodes: list[_IdentityReference] = []
    seen: set[int] = set()

    def visit(value: object, path: _PreparedPath) -> None:
        if value is None:
            return
        value_type = type(value)
        if value_type in {str, bool, int, Decimal, date, datetime} or isinstance(value, Enum):
            return
        value_identity = id(value)
        if value_identity in seen:
            return
        seen.add(value_identity)
        if value_type is tuple:
            values = cast(tuple[object, ...], value)
            # Exact revalidation canonically replaces some tuple shells. Their owned elements
            # remain identity-bearing, while the exact built-in tuple itself is immutable.
            for index, item in enumerate(values):
                visit(item, (*path, index))
            return
        if not is_dataclass(value):
            raise TypeError("prepared graph contains a non-owned object")
        nodes.append(_IdentityReference(path, value))
        for record_field in fields(cast(Any, value)):
            visit(getattr(value, record_field.name), (*path, record_field.name))

    visit(prepared, ("prepared",))
    return tuple(nodes)


def _prepared_tuple_shell_inventory(
    prepared: PreHoldoutResearchValidation,
    *,
    expected_types: _PreparedTypeInventory | None = None,
) -> tuple[_PreparedTypeInventory, _PreparedTupleShellInventory]:
    """Inventory exact retained non-empty tuple shells without invoking validation."""
    expected_by_path = dict(expected_types) if expected_types is not None else None
    actual_types: list[tuple[_PreparedPath, type[object]]] = []
    tuple_shells: list[_IdentityReference] = []

    def visit(value: object, path: _PreparedPath) -> None:
        value_type = type(value)
        if expected_by_path is not None:
            expected_type = expected_by_path.get(path)
            if expected_type is None or value_type is not expected_type:
                raise ValueError("parameter screening engine changed the prepared graph shape")
        actual_types.append((path, value_type))
        if value is None:
            return
        if value_type in {str, bool, int, Decimal, date, datetime} or issubclass(value_type, Enum):
            return
        if value_type is tuple:
            values = cast(tuple[object, ...], value)
            if values:
                tuple_shells.append(_IdentityReference(path, values))
            for index, item in enumerate(values):
                visit(item, (*path, index))
            return
        if not is_dataclass(value_type):
            raise TypeError("prepared graph contains a non-owned object")
        for record_field in fields(value_type):
            visit(getattr(value, record_field.name), (*path, record_field.name))

    visit(prepared, ("prepared",))
    inventory = tuple(actual_types)
    if expected_types is not None and inventory != expected_types:
        raise ValueError("parameter screening engine changed the prepared graph shape")
    return inventory, tuple(tuple_shells)


def _require_unchanged_case(
    screening_case: ParameterScreeningCase,
    *,
    digest: str,
    graph: _IdentitySnapshot,
) -> None:
    """Reject engine-side case mutation or identity-node substitution."""
    current_graph = _case_graph_identity_nodes(screening_case)
    if not _same_identity_snapshot(current_graph, graph):
        raise ValueError("parameter screening engine changed its immutable case graph")
    if screening_case.digest != digest:
        raise ValueError("parameter screening engine changed its sealed case content")


def _require_unchanged_prepared(
    prepared: PreHoldoutResearchValidation,
    *,
    case_digest: str,
    graph: _IdentitySnapshot,
    graph_types: _PreparedTypeInventory,
    tuple_shells: _PreparedTupleShellInventory,
    disjoint_graphs: tuple[_IdentitySnapshot, ...],
) -> _PreparedTupleShellInventory:
    """Reject prepared graph/content replacement or aliases after an engine call."""
    _, current_tuple_shells = _prepared_tuple_shell_inventory(
        prepared,
        expected_types=graph_types,
    )
    if not _same_identity_snapshot(current_tuple_shells, tuple_shells):
        raise ValueError(
            "parameter screening engine changed the prepared source graph retained tuple shell"
        )
    current_graph = _prepared_graph_identity_nodes(prepared)
    current_case_digest = build_parameter_screening_case(prepared).digest
    if not _same_identity_snapshot(current_graph, graph):
        raise ValueError("parameter screening engine changed the prepared source graph")
    if current_case_digest != case_digest:
        raise ValueError("parameter screening engine changed the prepared screening content")
    if any(
        not _identity_snapshots_disjoint(current_graph, other_graph)
        for other_graph in disjoint_graphs
    ):
        raise ValueError("prepared source graph must remain disjoint from engine-owned graphs")
    _, refreshed_tuple_shells = _prepared_tuple_shell_inventory(
        prepared,
        expected_types=graph_types,
    )
    return refreshed_tuple_shells


type _AdapterRun = tuple[bytes, bytes]


def _execute_and_freeze(
    port: ParameterScreeningPort,
    case_bytes: bytes,
) -> _AdapterRun:
    """Copy a transport result as the immediate next operation after the port returns."""
    returned = port.execute(case_bytes)
    if type(returned) is not bytes:
        raise TypeError("parameter screening adapter must return exact built-in bytes")
    frozen = memoryview(returned).tobytes()
    if type(frozen) is not bytes or frozen is returned:
        raise RuntimeError("parameter screening adapter result was not independently frozen")
    return returned, frozen


class ParameterScreeningService:
    """Fail-closed two-run comparison against core Decimal selections."""

    def __init__(self, port: ParameterScreeningPort) -> None:
        if not callable(getattr(port, "execute", None)):
            raise TypeError("port must implement the ParameterScreeningPort protocol")
        self._port = port

    def screen(
        self,
        prepared: PreHoldoutResearchValidation,
    ) -> ParameterScreeningEvidence:
        """Require exact source integrity, canonical transport, and two-run Decimal parity."""
        case = build_parameter_screening_case(prepared)
        second_case = build_parameter_screening_case(prepared)
        case_digest = case.digest
        second_case_digest = second_case.digest
        if second_case_digest != case_digest:
            raise ValueError("independently constructed screening cases do not match")
        prepared_graph = _prepared_graph_identity_nodes(prepared)
        prepared_graph_types, prepared_tuple_shells = _prepared_tuple_shell_inventory(prepared)
        case_graph = _case_graph_identity_nodes(case)
        second_case_graph = _case_graph_identity_nodes(second_case)
        if not _identity_snapshots_disjoint(case_graph, second_case_graph):
            raise ValueError("independently constructed screening cases must be graph-disjoint")
        if not _identity_snapshots_disjoint(
            case_graph, prepared_graph
        ) or not _identity_snapshots_disjoint(second_case_graph, prepared_graph):
            raise ValueError("screening cases must be graph-disjoint from prepared source evidence")
        case_bytes = parameter_screening_case_bytes(case)
        second_case_bytes = parameter_screening_case_bytes(second_case)
        if case_bytes != second_case_bytes:
            raise ValueError("independently serialized screening cases do not match")
        if parameter_screening_case_from_bytes(case_bytes).digest != case_digest:
            raise ValueError("canonical screening case transport changed its digest")
        if parameter_screening_case_from_bytes(second_case_bytes).digest != second_case_digest:
            raise ValueError("second canonical screening case transport changed its digest")
        expected = decimal_parameter_screening(case)
        expected_bytes = parameter_screening_evidence_bytes(expected)
        del expected

        first_returned, first_bytes = _execute_and_freeze(self._port, case_bytes)
        prepared_tuple_shells = _require_unchanged_prepared(
            prepared,
            case_digest=case_digest,
            graph=prepared_graph,
            graph_types=prepared_graph_types,
            tuple_shells=prepared_tuple_shells,
            disjoint_graphs=(case_graph, second_case_graph),
        )
        _require_unchanged_case(case, digest=case_digest, graph=case_graph)
        _require_unchanged_case(
            second_case,
            digest=second_case_digest,
            graph=second_case_graph,
        )
        if parameter_screening_case_bytes(case) != case_bytes:
            raise ValueError("first screening case changed after adapter execution")
        if parameter_screening_case_bytes(second_case) != second_case_bytes:
            raise ValueError("second screening case changed before adapter execution")
        first = parameter_screening_evidence_from_bytes(first_bytes)
        if first.case_digest != case_digest:
            raise ValueError("parameter screening evidence does not match the sealed case")
        del first
        second_returned, second_bytes = _execute_and_freeze(
            self._port,
            second_case_bytes,
        )
        prepared_tuple_shells = _require_unchanged_prepared(
            prepared,
            case_digest=case_digest,
            graph=prepared_graph,
            graph_types=prepared_graph_types,
            tuple_shells=prepared_tuple_shells,
            disjoint_graphs=(case_graph, second_case_graph),
        )
        _require_unchanged_case(case, digest=case_digest, graph=case_graph)
        _require_unchanged_case(
            second_case,
            digest=second_case_digest,
            graph=second_case_graph,
        )
        if parameter_screening_case_bytes(case) != case_bytes:
            raise ValueError("first screening case changed during the second adapter execution")
        if parameter_screening_case_bytes(second_case) != second_case_bytes:
            raise ValueError("second screening case changed after adapter execution")
        if second_returned is first_returned:
            raise ValueError("parameter screening adapter runs must return distinct bytes objects")
        if second_bytes is first_bytes:
            raise ValueError("parameter screening adapter copies must have distinct allocations")
        second = parameter_screening_evidence_from_bytes(second_bytes)
        if second.case_digest != second_case_digest:
            raise ValueError("parameter screening evidence does not match the sealed case")
        del second
        if first_bytes != second_bytes:
            raise ValueError("two canonical parameter screening adapter runs do not match")
        if first_bytes != expected_bytes:
            raise ValueError(
                "parameter screening adapter evidence does not match core Decimal logic"
            )
        _require_unchanged_prepared(
            prepared,
            case_digest=case_digest,
            graph=prepared_graph,
            graph_types=prepared_graph_types,
            tuple_shells=prepared_tuple_shells,
            disjoint_graphs=(case_graph, second_case_graph),
        )
        _require_unchanged_case(case, digest=case_digest, graph=case_graph)
        _require_unchanged_case(
            second_case,
            digest=second_case_digest,
            graph=second_case_graph,
        )
        result = parameter_screening_evidence_from_bytes(expected_bytes)
        if result.case_digest != case_digest:
            raise ValueError("authoritative screening evidence does not match the sealed case")
        if parameter_screening_evidence_bytes(result) != expected_bytes:
            raise ValueError("authoritative screening evidence changed before return")
        return result
