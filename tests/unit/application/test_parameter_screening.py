"""Focused regressions for canonical byte-port parameter screening."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime
from decimal import (
    ROUND_DOWN,
    ROUND_HALF_EVEN,
    ROUND_UP,
    Clamped,
    Context,
    Decimal,
    DefaultContext,
    DivisionByZero,
    FloatOperation,
    Inexact,
    InvalidOperation,
    Overflow,
    Rounded,
    Subnormal,
    Underflow,
    getcontext,
    localcontext,
    setcontext,
)
from hashlib import sha256
from typing import Any, cast

import pytest

import ai_trading_lab.application.parameter_screening as screening_application
import ai_trading_lab.domain.parameter_screening as screening_domain
from ai_trading_lab.application.historical_fixtures import build_synthetic_fixture_set
from ai_trading_lab.application.historical_snapshot_codec import canonical_snapshot_bytes
from ai_trading_lab.application.parameter_screening import (
    ParameterScreeningService,
    build_parameter_screening_case,
)
from ai_trading_lab.application.ports.research_validation import HoldoutReleaseClaim
from ai_trading_lab.application.research_validation import (
    PreHoldoutResearchValidation,
    ResearchValidationService,
)
from ai_trading_lab.domain.financial import CurrencyCode
from ai_trading_lab.domain.identifiers import (
    ExperimentId,
    InstrumentId,
    StrategyId,
    VersionRef,
)
from ai_trading_lab.domain.parameter_screening import (
    PARAMETER_SCREENING_CASE_MAX_BYTES,
    PARAMETER_SCREENING_EVIDENCE_MAX_BYTES,
    ParameterScreeningCase,
    ParameterScreeningEvidence,
    ScreeningCellEvidence,
    decimal_parameter_screening,
    make_parameter_screening_evidence,
    make_screening_cell_evidence,
    parameter_screening_case_bytes,
    parameter_screening_case_from_bytes,
    parameter_screening_decimal_context,
    parameter_screening_evidence_bytes,
    parameter_screening_evidence_from_bytes,
)
from ai_trading_lab.domain.research_validation import (
    CanonicalConfiguration,
    ConfigurationParameter,
    HoldoutReleaseCommitment,
    ResearchCostPolicy,
    ResearchExperimentIntake,
    WalkForwardSplitPolicy,
)
from ai_trading_lab.domain.strategies import StrategyRef
from ai_trading_lab.domain.temporal import UtcTimestamp


class _Ledger:
    def __init__(self) -> None:
        self.commitment: HoldoutReleaseCommitment | None = None

    def register_canonical_commitment(self, commitment: HoldoutReleaseCommitment) -> bool:
        if self.commitment is None:
            self.commitment = commitment
        return self.commitment == commitment

    def claim_matching_release(
        self,
        commitment: HoldoutReleaseCommitment,
        claim: HoldoutReleaseClaim,
    ) -> bool:
        raise AssertionError("parameter screening must never request holdout release")


def _prepared(
    *,
    code_version: str = "req-research-003",
    source_close_delta: Decimal | None = None,
) -> PreHoldoutResearchValidation:
    fixture = build_synthetic_fixture_set()
    snapshot = fixture.snapshot
    if source_close_delta is not None:
        first_bar = snapshot.bars[0]
        snapshot = replace(
            snapshot,
            bars=(
                replace(first_bar, close=first_bar.close + source_close_delta),
                *snapshot.bars[1:],
            ),
        )
    cost_policy = ResearchCostPolicy(
        VersionRef("research-cost-v1"),
        CurrencyCode("USD"),
        Decimal("0.0005"),
        Decimal("0.01"),
    )
    split_policy = WalkForwardSplitPolicy(VersionRef("walk-forward-v1"), 25, 5, 10, 5, 5, 10, 5)
    instrument_ids = tuple(
        sorted(
            {
                bar.instrument.instrument_id
                for bar in snapshot.bars
                if bar.instrument.instrument_id != InstrumentId("bbb")
            },
            key=lambda value: value.value,
        )
    )
    intake = ResearchExperimentIntake(
        ExperimentId("m6-vectorbt-screening"),
        snapshot.manifest.manifest_id,
        sha256(canonical_snapshot_bytes(snapshot)).hexdigest(),
        StrategyRef(StrategyId("synthetic-momentum-rvol"), VersionRef("strategy-v1")),
        instrument_ids,
        CanonicalConfiguration(
            VersionRef("screening-source-v1"),
            (ConfigurationParameter("trading_enabled", False),),
        ),
        snapshot.manifest.data_version,
        VersionRef(code_version),
        cost_policy.version,
        split_policy.version,
        fixture.query,
        UtcTimestamp(datetime(2022, 4, 5, 1, tzinfo=UTC)),
    )
    return ResearchValidationService(_Ledger()).prepare_research_validation(
        snapshot, intake, cost_policy, split_policy
    )


def _fresh_bytes(content: bytes) -> bytes:
    return bytes(bytearray(content))


class _DecimalAdapter:
    def __init__(self) -> None:
        self.calls: list[bytes] = []
        self.results: list[bytes] = []

    def execute(self, case_bytes: bytes) -> bytes:
        self.calls.append(_fresh_bytes(case_bytes))
        screening_case = parameter_screening_case_from_bytes(case_bytes)
        result = _fresh_bytes(
            parameter_screening_evidence_bytes(decimal_parameter_screening(screening_case))
        )
        self.results.append(result)
        return result


class _StaticAdapter:
    def __init__(self, responses: tuple[object, ...]) -> None:
        self.responses = responses
        self.calls = 0

    def execute(self, case_bytes: bytes) -> bytes:
        del case_bytes
        response = self.responses[self.calls]
        self.calls += 1
        if isinstance(response, BaseException):
            raise response
        return cast(bytes, response)


def _canonical_json(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
        "ascii"
    )


def _decimal_context_state(context: Context) -> tuple[object, ...]:
    return (
        context.prec,
        context.rounding,
        context.Emin,
        context.Emax,
        context.capitals,
        context.clamp,
        tuple(context.flags.items()),
        tuple(context.traps.items()),
    )


def _restore_decimal_context(context: Context, saved: Context) -> None:
    context.prec = saved.prec
    context.rounding = saved.rounding
    context.Emin = saved.Emin
    context.Emax = saved.Emax
    context.capitals = saved.capitals
    context.clamp = saved.clamp
    for signal, enabled in saved.flags.items():
        context.flags[signal] = enabled
    for signal, enabled in saved.traps.items():
        context.traps[signal] = enabled


@pytest.fixture
def restored_decimal_contexts() -> Iterator[None]:
    saved_default = DefaultContext.copy()
    current = getcontext()
    saved_current = current.copy()
    try:
        yield
    finally:
        _restore_decimal_context(DefaultContext, saved_default)
        _restore_decimal_context(current, saved_current)
        setcontext(current)


def _make_context_hostile(context: Context, *, trap_every_signal: bool) -> None:
    context.prec = 3
    context.rounding = ROUND_UP
    context.Emin = -5
    context.Emax = 5
    context.capitals = 0
    context.clamp = 1
    for signal in context.flags:
        context.flags[signal] = True
    for signal in context.traps:
        context.traps[signal] = trap_every_signal


def _five_million_liquidity_case(
    screening_case: ParameterScreeningCase,
) -> tuple[ParameterScreeningCase, InstrumentId, str, int, int]:
    first_cell = screening_case.cells[0]
    first_window = first_cell.windows[0]
    prior_observations = tuple(
        replace(observation, close=Decimal("20"), volume=250_000)
        for observation in first_window.observations[:-1]
    )
    current_observation = replace(
        first_window.observations[-1],
        close=Decimal("21"),
        volume=300_000,
    )
    five_million_window = replace(
        first_window,
        observations=(*prior_observations, current_observation),
        split_adjusted_start_close=Decimal("20"),
    )
    modified_case = replace(
        screening_case,
        cells=(
            replace(
                first_cell,
                windows=(five_million_window, *first_cell.windows[1:]),
            ),
            *screening_case.cells[1:],
        ),
    )
    return (
        modified_case,
        five_million_window.instrument_id,
        modified_case.configurations[0].configuration_id,
        first_cell.fold_index,
        first_cell.session_index,
    )


def _exact_liquidity_gate_case(
    screening_case: ParameterScreeningCase,
    *,
    prior_close: Decimal,
) -> tuple[ParameterScreeningCase, InstrumentId, str, int, int]:
    first_cell = screening_case.cells[0]
    first_window = first_cell.windows[0]
    prior_observations = tuple(
        replace(observation, close=prior_close, volume=1_000_000)
        for observation in first_window.observations[:-1]
    )
    current_observation = replace(
        first_window.observations[-1],
        close=Decimal("11"),
        volume=1_250_000,
    )
    boundary_window = replace(
        first_window,
        observations=(*prior_observations, current_observation),
        split_adjusted_start_close=Decimal("10"),
    )
    modified_case = replace(
        screening_case,
        cells=(
            replace(
                first_cell,
                windows=(boundary_window, *first_cell.windows[1:]),
            ),
            *screening_case.cells[1:],
        ),
    )
    return (
        modified_case,
        boundary_window.instrument_id,
        modified_case.configurations[0].configuration_id,
        first_cell.fold_index,
        first_cell.session_index,
    )


def _selected_ids_at(
    evidence: ParameterScreeningEvidence,
    *,
    configuration_id: str,
    fold_index: int,
    session_index: int,
) -> tuple[InstrumentId, ...]:
    return next(
        cell.selected_instrument_ids
        for cell in evidence.cells
        if cell.configuration_id == configuration_id
        and cell.fold_index == fold_index
        and cell.session_index == session_index
    )


@pytest.fixture(scope="module")
def prepared_fixture() -> PreHoldoutResearchValidation:
    return _prepared()


@pytest.fixture(scope="module")
def case_and_bytes_fixture(
    prepared_fixture: PreHoldoutResearchValidation,
) -> tuple[ParameterScreeningCase, bytes]:
    screening_case = build_parameter_screening_case(prepared_fixture)
    return screening_case, parameter_screening_case_bytes(screening_case)


def test_exact_grid_folds_sessions_and_case_transport_exclude_holdout(
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    screening_case, content = case_and_bytes_fixture

    assert screening_case.exported_session_indices == tuple(range(45))
    assert tuple((cell.fold_index, cell.session_index) for cell in screening_case.cells) == (
        *((0, index) for index in range(30, 35)),
        *((1, index) for index in range(40, 45)),
    )
    assert len(screening_case.configurations) == 6
    assert len(content) <= PARAMETER_SCREENING_CASE_MAX_BYTES
    restored = parameter_screening_case_from_bytes(content)
    assert restored == screening_case
    assert parameter_screening_case_bytes(restored) == content
    payload_text = content.decode("ascii")
    for prohibited in (
        "holdout_seal",
        "release_request",
        "release_authority",
        "release_ledger",
        'session_index":45',
        'session_index":55',
    ):
        assert prohibited not in payload_text


def test_case_and_evidence_codecs_round_trip_exact_transport_boundaries(
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    screening_case, _ = case_and_bytes_fixture
    first_cell = screening_case.cells[0]
    first_window = first_cell.windows[0]
    bounded_observation = replace(
        first_window.observations[0],
        close=Decimal("1e-99"),
        volume=(1 << 63) - 1,
    )
    bounded_window = replace(
        first_window,
        observations=(bounded_observation, *first_window.observations[1:]),
    )
    bounded_cell = replace(first_cell, windows=(bounded_window, *first_cell.windows[1:]))
    bounded_case = replace(
        screening_case,
        identity=replace(
            screening_case.identity,
            experiment_id=ExperimentId("x" * 256),
        ),
        cells=(bounded_cell, *screening_case.cells[1:]),
    )

    case_content = parameter_screening_case_bytes(bounded_case)
    assert parameter_screening_case_from_bytes(case_content) == bounded_case

    boundary_instrument_id = InstrumentId("y" * 256)
    boundary_cells = tuple(
        make_screening_cell_evidence(
            configuration.configuration_id,
            cell.fold_index,
            cell.session_index,
            (boundary_instrument_id,),
        )
        for configuration in bounded_case.configurations
        for cell in bounded_case.cells
    )
    boundary_evidence = make_parameter_screening_evidence(bounded_case.digest, boundary_cells)
    evidence_content = parameter_screening_evidence_bytes(boundary_evidence)
    assert parameter_screening_evidence_from_bytes(evidence_content) == boundary_evidence


@pytest.mark.parametrize(
    "close",
    (
        Decimal("1e-100"),
        Decimal("1000000000000000000.0000000000000000001"),
    ),
)
def test_case_construction_rejects_decimal_transport_exponent_and_magnitude_bounds(
    close: Decimal,
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    first_observation = case_and_bytes_fixture[0].cells[0].windows[0].observations[0]

    with localcontext(Context(prec=1)):
        with pytest.raises(ValueError, match="decimal transport"):
            replace(first_observation, close=close)


def test_case_and_evidence_construction_reject_signed_63_bit_overflow(
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    screening_case, _ = case_and_bytes_fixture
    first_observation = screening_case.cells[0].windows[0].observations[0]
    evidence = decimal_parameter_screening(screening_case)

    with pytest.raises(ValueError, match="transport"):
        replace(first_observation, volume=1 << 63)
    with pytest.raises(ValueError, match="transport"):
        replace(evidence.sensitivity[0], union_count=1 << 63)


@pytest.mark.parametrize("identifier", ("x" * 257, "control\nidentifier"))
def test_case_and_evidence_construction_reject_text_transport_bounds(
    identifier: str,
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    screening_case, _ = case_and_bytes_fixture

    with pytest.raises(ValueError, match="transport"):
        replace(screening_case.identity, experiment_id=ExperimentId(identifier))
    with pytest.raises(ValueError, match="transport"):
        make_screening_cell_evidence(
            screening_case.configurations[0].configuration_id,
            screening_case.cells[0].fold_index,
            screening_case.cells[0].session_index,
            (InstrumentId(identifier),),
        )


def test_construction_rejects_transport_collection_bounds(
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    screening_case, _ = case_and_bytes_fixture
    first_cell = screening_case.cells[0]
    first_window = first_cell.windows[0]
    too_many_windows = tuple(
        replace(first_window, instrument_id=InstrumentId(f"window-{index:03d}"))
        for index in range(129)
    )
    too_many_selected = tuple(InstrumentId(f"selected-{index:03d}") for index in range(129))

    with pytest.raises(ValueError, match="transport window limit"):
        replace(first_cell, windows=too_many_windows)
    with pytest.raises(ValueError, match="selected-instrument transport limit"):
        make_screening_cell_evidence(
            screening_case.configurations[0].configuration_id,
            first_cell.fold_index,
            first_cell.session_index,
            too_many_selected,
        )


def test_screening_decimal_context_is_fresh_explicit_and_default_independent(
    restored_decimal_contexts: None,
) -> None:
    del restored_decimal_contexts
    _make_context_hostile(DefaultContext, trap_every_signal=False)
    hostile_default_state = _decimal_context_state(DefaultContext)

    first = parameter_screening_decimal_context()
    first.flags[Inexact] = True
    second = parameter_screening_decimal_context()

    assert first is not second
    assert (second.prec, second.rounding) == (28, ROUND_HALF_EVEN)
    assert (second.Emin, second.Emax) == (-999, 999)
    assert (second.capitals, second.clamp) == (1, 0)
    assert not any(second.flags.values())
    assert {signal for signal, enabled in second.traps.items() if enabled} == {
        Clamped,
        DivisionByZero,
        FloatOperation,
        InvalidOperation,
        Overflow,
        Subnormal,
        Underflow,
    }
    assert second.traps[Inexact] is False
    assert second.traps[Rounded] is False
    assert _decimal_context_state(DefaultContext) == hostile_default_state


def test_exact_liquidity_context_is_fresh_explicit_and_rounding_trapped(
    restored_decimal_contexts: None,
) -> None:
    del restored_decimal_contexts
    _make_context_hostile(DefaultContext, trap_every_signal=False)
    hostile_default_state = _decimal_context_state(DefaultContext)

    first = screening_domain._exact_liquidity_decimal_context()
    first.flags[Inexact] = True
    second = screening_domain._exact_liquidity_decimal_context()

    assert first is not second
    assert (second.prec, second.rounding) == (137, ROUND_HALF_EVEN)
    assert (second.Emin, second.Emax) == (-999, 999)
    assert (second.capitals, second.clamp) == (1, 0)
    assert not any(second.flags.values())
    assert all(second.traps.values())
    assert _decimal_context_state(DefaultContext) == hostile_default_state


@pytest.mark.parametrize("hostile_source", ("default", "current", "both"))
def test_authoritative_output_and_five_million_gate_ignore_hostile_decimal_contexts(
    hostile_source: str,
    restored_decimal_contexts: None,
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    del restored_decimal_contexts
    screening_case, target_id, configuration_id, fold_index, session_index = (
        _five_million_liquidity_case(case_and_bytes_fixture[0])
    )
    expected = decimal_parameter_screening(screening_case)
    expected_bytes = parameter_screening_evidence_bytes(expected)
    expected_selections = tuple(cell.selected_instrument_ids for cell in expected.cells)
    expected_digests = (
        expected.case_digest,
        expected.digest,
        tuple(cell.digest for cell in expected.cells),
        tuple(value.digest for value in expected.sensitivity),
    )
    assert target_id not in _selected_ids_at(
        expected,
        configuration_id=configuration_id,
        fold_index=fold_index,
        session_index=session_index,
    )

    current = getcontext()
    if hostile_source in {"default", "both"}:
        _make_context_hostile(DefaultContext, trap_every_signal=False)
    if hostile_source in {"current", "both"}:
        _make_context_hostile(current, trap_every_signal=True)
    default_state = _decimal_context_state(DefaultContext)
    current_state = _decimal_context_state(current)

    actual = decimal_parameter_screening(screening_case)
    actual_bytes = parameter_screening_evidence_bytes(actual)

    assert actual == expected
    assert tuple(cell.selected_instrument_ids for cell in actual.cells) == expected_selections
    assert (
        actual.case_digest,
        actual.digest,
        tuple(cell.digest for cell in actual.cells),
        tuple(value.digest for value in actual.sensitivity),
    ) == expected_digests
    assert actual_bytes == expected_bytes
    assert target_id not in _selected_ids_at(
        actual,
        configuration_id=configuration_id,
        fold_index=fold_index,
        session_index=session_index,
    )
    assert _decimal_context_state(DefaultContext) == default_state
    assert _decimal_context_state(current) == current_state


@pytest.mark.parametrize(
    ("prior_close", "expected_selected"),
    (
        (Decimal("9.999999999999999999999999999"), False),
        (Decimal("10"), True),
        (Decimal("10.000000000000000000000000001"), True),
    ),
    ids=("below-even-median-rounding-edge", "equal-inclusive", "above"),
)
def test_exact_median_dollar_volume_gate_preserves_below_equal_and_above(
    prior_close: Decimal,
    expected_selected: bool,
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    screening_case, target_id, configuration_id, fold_index, session_index = (
        _exact_liquidity_gate_case(case_and_bytes_fixture[0], prior_close=prior_close)
    )
    configuration = screening_case.configurations[0]

    if not expected_selected:
        assert prior_close < Decimal("10")
        with localcontext(parameter_screening_decimal_context()):
            dollar_volume = prior_close * Decimal(1_000_000)
            assert dollar_volume < configuration.minimum_median_dollar_volume
            assert (
                screening_domain._median_decimal((dollar_volume, dollar_volume))
                == configuration.minimum_median_dollar_volume
            )

    evidence = decimal_parameter_screening(screening_case)
    selected = _selected_ids_at(
        evidence,
        configuration_id=configuration_id,
        fold_index=fold_index,
        session_index=session_index,
    )

    assert (target_id in selected) is expected_selected


def test_exact_liquidity_edge_ignores_ambient_context_without_changing_normal_evidence(
    restored_decimal_contexts: None,
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    del restored_decimal_contexts
    ordinary_case = case_and_bytes_fixture[0]
    edge_case, target_id, configuration_id, fold_index, session_index = _exact_liquidity_gate_case(
        ordinary_case,
        prior_close=Decimal("9.999999999999999999999999999"),
    )
    ordinary_expected = parameter_screening_evidence_bytes(
        decimal_parameter_screening(ordinary_case)
    )
    edge_expected = parameter_screening_evidence_bytes(decimal_parameter_screening(edge_case))

    current = getcontext()
    _make_context_hostile(DefaultContext, trap_every_signal=False)
    _make_context_hostile(current, trap_every_signal=True)
    default_state = _decimal_context_state(DefaultContext)
    current_state = _decimal_context_state(current)

    ordinary_actual = parameter_screening_evidence_bytes(decimal_parameter_screening(ordinary_case))
    edge_actual = parameter_screening_evidence_bytes(decimal_parameter_screening(edge_case))
    edge_evidence = parameter_screening_evidence_from_bytes(edge_actual)

    assert ordinary_actual == ordinary_expected
    assert edge_actual == edge_expected
    assert target_id not in _selected_ids_at(
        edge_evidence,
        configuration_id=configuration_id,
        fold_index=fold_index,
        session_index=session_index,
    )
    assert _decimal_context_state(DefaultContext) == default_state
    assert _decimal_context_state(current) == current_state


@pytest.mark.parametrize(
    "non_finite",
    (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")),
)
def test_authoritative_non_finite_intermediates_fail_closed(
    non_finite: Decimal,
    monkeypatch: pytest.MonkeyPatch,
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    monkeypatch.setattr(screening_domain, "_median_decimal", lambda _values: non_finite)

    with pytest.raises(ValueError, match="authoritative median volume must remain finite"):
        decimal_parameter_screening(case_and_bytes_fixture[0])


def test_authoritative_invalid_decimal_signal_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    def invalid_median(_values: tuple[Decimal, ...]) -> Decimal:
        raise InvalidOperation

    monkeypatch.setattr(screening_domain, "_median_decimal", invalid_median)

    with pytest.raises(
        ValueError,
        match="authoritative screening arithmetic must remain finite and valid",
    ):
        decimal_parameter_screening(case_and_bytes_fixture[0])


def test_core_decimal_evidence_is_deterministic_and_ambient_context_independent(
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    screening_case, _ = case_and_bytes_fixture
    expected = parameter_screening_evidence_bytes(decimal_parameter_screening(screening_case))

    for context in (
        Context(prec=7, rounding=ROUND_DOWN),
        Context(prec=50, rounding=ROUND_UP),
    ):
        with localcontext(context):
            actual = parameter_screening_evidence_bytes(decimal_parameter_screening(screening_case))
        assert actual == expected
    assert len(parameter_screening_evidence_from_bytes(expected).cells) == 60


def test_screening_excludes_median_dollar_volume_between_one_and_ten_million(
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    screening_case, _ = case_and_bytes_fixture
    first_cell = screening_case.cells[0]
    first_window = first_cell.windows[0]
    prior_observations = tuple(
        replace(observation, close=Decimal("20"), volume=250_000)
        for observation in first_window.observations[:-1]
    )
    current_observation = replace(
        first_window.observations[-1],
        close=Decimal("21"),
        volume=300_000,
    )
    between_thresholds = replace(
        first_window,
        observations=(*prior_observations, current_observation),
        split_adjusted_start_close=Decimal("20"),
    )
    modified_case = replace(
        screening_case,
        cells=(
            replace(
                first_cell,
                windows=(between_thresholds, *first_cell.windows[1:]),
            ),
            *screening_case.cells[1:],
        ),
    )
    configuration = modified_case.configurations[0]
    median_dollar_volume = Decimal("20") * Decimal(250_000)

    assert Decimal("1000000") < median_dollar_volume < Decimal("10000000")
    assert configuration.minimum_median_dollar_volume == Decimal("10000000")
    assert current_observation.close >= configuration.minimum_close
    assert current_observation.close / Decimal("20") - Decimal(1) >= Decimal(0)
    assert Decimal(current_observation.volume) / Decimal(250_000) >= Decimal(1)

    evidence = decimal_parameter_screening(modified_case)
    target_cell = next(
        cell
        for cell in evidence.cells
        if cell.configuration_id == configuration.configuration_id
        and cell.fold_index == first_cell.fold_index
        and cell.session_index == first_cell.session_index
    )
    assert between_thresholds.instrument_id not in target_cell.selected_instrument_ids


def _add_extra(payload: dict[str, Any]) -> None:
    payload["unexpected"] = None


def _remove_identity(payload: dict[str, Any]) -> None:
    del payload["identity"]


def _shorten_sessions(payload: dict[str, Any]) -> None:
    cast(list[object], payload["exported_session_indices"]).pop()


def _boolean_session(payload: dict[str, Any]) -> None:
    cast(list[object], payload["exported_session_indices"])[0] = True


def _float_volume(payload: dict[str, Any]) -> None:
    cells = cast(list[dict[str, Any]], payload["cells"])
    cells[0]["windows"][0]["observations"][0]["volume"] = 1.5


def _noncanonical_decimal(payload: dict[str, Any]) -> None:
    cells = cast(list[dict[str, Any]], payload["cells"])
    cells[0]["windows"][0]["observations"][0]["close"] = "01e0"


def _wrong_configuration_digest(payload: dict[str, Any]) -> None:
    cast(list[object], payload["configuration_digests"])[0] = "0" * 64


def _duplicate_cell(payload: dict[str, Any]) -> None:
    cells = cast(list[object], payload["cells"])
    cells.append(cells[-1])


@pytest.mark.parametrize(
    "mutation",
    (
        _add_extra,
        _remove_identity,
        _shorten_sessions,
        _boolean_session,
        _float_volume,
        _noncanonical_decimal,
        _wrong_configuration_digest,
        _duplicate_cell,
    ),
)
def test_case_codec_rejects_schema_type_bound_grid_and_shape_mutations(
    mutation: Callable[[dict[str, Any]], None],
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    _, content = case_and_bytes_fixture
    payload = cast(dict[str, Any], json.loads(content))
    mutation(payload)

    with pytest.raises(ValueError, match=r"screening case|canonical"):
        parameter_screening_case_from_bytes(_canonical_json(payload))


@pytest.mark.parametrize(
    "content_factory",
    (
        lambda content: b" " + content,
        lambda content: b"\xff" + content,
        lambda content: b'{"cells":[],"cells":' + content.removeprefix(b'{"cells":'),
        lambda content: content.replace(b'"fold_index":0', b'"fold_index":1.0', 1),
        lambda content: b" " * (PARAMETER_SCREENING_CASE_MAX_BYTES + 1),
    ),
)
def test_case_codec_rejects_noncanonical_duplicate_float_nonascii_and_oversize_bytes(
    content_factory: Callable[[bytes], bytes],
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    _, content = case_and_bytes_fixture

    with pytest.raises(ValueError, match=r"screening case|canonical|byte limit"):
        parameter_screening_case_from_bytes(content_factory(content))


def test_case_codec_rejects_bytes_subclasses_before_parsing(
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    class _BytesSubclass(bytes):
        pass

    _, content = case_and_bytes_fixture
    with pytest.raises(TypeError, match="exact built-in bytes"):
        parameter_screening_case_from_bytes(_BytesSubclass(content))


def test_service_uses_two_equal_canonical_byte_calls_and_core_parity(
    prepared_fixture: PreHoldoutResearchValidation,
) -> None:
    adapter = _DecimalAdapter()
    result = ParameterScreeningService(adapter).screen(prepared_fixture)

    assert len(adapter.calls) == 2
    assert adapter.calls[0] == adapter.calls[1]
    assert adapter.calls[0] is not adapter.calls[1]
    assert adapter.results[0] == adapter.results[1]
    assert adapter.results[0] is not adapter.results[1]
    assert result == decimal_parameter_screening(
        parameter_screening_case_from_bytes(adapter.calls[0])
    )


def test_service_copies_each_transport_return_before_any_observable_followup(
    monkeypatch: pytest.MonkeyPatch,
    prepared_fixture: PreHoldoutResearchValidation,
) -> None:
    events: list[str] = []

    class _OrderedAdapter(_DecimalAdapter):
        def execute(self, case_bytes: bytes) -> bytes:
            response = super().execute(case_bytes)
            events.append("return")
            return response

    builtin_memoryview = memoryview

    def observing_memoryview(value: Any) -> memoryview:
        events.append("copy")
        return builtin_memoryview(value)

    monkeypatch.setattr(screening_application, "memoryview", observing_memoryview, raising=False)
    ParameterScreeningService(_OrderedAdapter()).screen(prepared_fixture)

    return_positions = tuple(index for index, value in enumerate(events) if value == "return")
    assert len(return_positions) == 2
    assert all(events[index + 1] == "copy" for index in return_positions)


def test_captured_first_run_bytes_survive_nested_buffer_mutation_and_restoration(
    monkeypatch: pytest.MonkeyPatch,
    prepared_fixture: PreHoldoutResearchValidation,
) -> None:
    """Keep the first frozen evidence independent of adapter-owned nested mutable state."""
    screening_case = build_parameter_screening_case(prepared_fixture)
    canonical = parameter_screening_evidence_bytes(decimal_parameter_screening(screening_case))

    class _NestedMutationRestoringAdapter:
        def __init__(self) -> None:
            self.calls = 0
            self.state: dict[str, dict[str, bytearray]] = {}
            self.first_returned: bytes | None = None

        def execute(self, case_bytes: bytes) -> bytes:
            assert parameter_screening_case_from_bytes(case_bytes) == screening_case
            self.calls += 1
            if self.calls == 1:
                self.state = {"first_run": {"payload": bytearray(canonical)}}
                self.first_returned = bytes(self.state["first_run"]["payload"])
                return self.first_returned

            nested_payload = self.state["first_run"]["payload"]
            original = nested_payload[0]
            nested_payload[0] ^= 1
            assert bytes(nested_payload) != canonical
            nested_payload[0] = original
            assert bytes(nested_payload) == canonical
            return _fresh_bytes(canonical)

    adapter = _NestedMutationRestoringAdapter()
    captured: list[bytes] = []
    execute_and_freeze = screening_application._execute_and_freeze

    def observe_capture(port: Any, case_bytes: bytes) -> tuple[bytes, bytes]:
        returned, frozen = execute_and_freeze(port, case_bytes)
        captured.append(frozen)
        return returned, frozen

    monkeypatch.setattr(screening_application, "_execute_and_freeze", observe_capture)
    result = ParameterScreeningService(adapter).screen(prepared_fixture)

    assert result == decimal_parameter_screening(screening_case)
    assert adapter.calls == 2
    assert len(captured) == 2
    assert captured[0] == canonical
    assert captured[0] is not adapter.first_returned


def _wrong_case_digest_bytes(case_bytes: bytes) -> bytes:
    evidence = parameter_screening_evidence_bytes(
        decimal_parameter_screening(parameter_screening_case_from_bytes(case_bytes))
    )
    payload = cast(dict[str, Any], json.loads(evidence))
    payload["case_digest"] = "0" * 64
    return _canonical_json(payload)


def _valid_core_mismatch(case_bytes: bytes) -> bytes:
    screening_case = parameter_screening_case_from_bytes(case_bytes)
    cells = tuple(
        make_screening_cell_evidence(
            configuration.configuration_id,
            cell.fold_index,
            cell.session_index,
            (),
        )
        for configuration in screening_case.configurations
        for cell in screening_case.cells
    )
    return parameter_screening_evidence_bytes(
        make_parameter_screening_evidence(screening_case.digest, cells)
    )


class _TransformingAdapter:
    def __init__(self, transform: Callable[[bytes], bytes]) -> None:
        self.transform = transform
        self.calls = 0

    def execute(self, case_bytes: bytes) -> bytes:
        self.calls += 1
        return _fresh_bytes(self.transform(case_bytes))


@pytest.mark.parametrize(
    ("adapter", "message"),
    (
        (_StaticAdapter((RuntimeError("synthetic adapter error"),)), "synthetic adapter error"),
        (_StaticAdapter((b"{}",)), "typed reconstruction"),
        (_TransformingAdapter(_wrong_case_digest_bytes), "sealed case"),
        (_TransformingAdapter(_valid_core_mismatch), "core Decimal logic"),
    ),
)
def test_service_fails_closed_on_error_malformed_wrong_digest_and_core_mismatch(
    adapter: object,
    message: str,
    prepared_fixture: PreHoldoutResearchValidation,
) -> None:
    with pytest.raises((RuntimeError, ValueError), match=message):
        ParameterScreeningService(cast(Any, adapter)).screen(prepared_fixture)


def test_service_rejects_two_distinct_valid_runs_that_do_not_match(
    prepared_fixture: PreHoldoutResearchValidation,
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    screening_case, case_bytes = case_and_bytes_fixture
    canonical = parameter_screening_evidence_bytes(decimal_parameter_screening(screening_case))
    mismatch = _valid_core_mismatch(case_bytes)

    with pytest.raises(ValueError, match="two canonical parameter screening adapter runs"):
        ParameterScreeningService(
            _StaticAdapter((_fresh_bytes(canonical), _fresh_bytes(mismatch)))
        ).screen(prepared_fixture)


def test_service_rejects_reused_return_identity_and_non_exact_bytes(
    prepared_fixture: PreHoldoutResearchValidation,
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    screening_case, _ = case_and_bytes_fixture
    canonical = parameter_screening_evidence_bytes(decimal_parameter_screening(screening_case))
    shared = _fresh_bytes(canonical)

    with pytest.raises(ValueError, match="distinct bytes objects"):
        ParameterScreeningService(_StaticAdapter((shared, shared))).screen(prepared_fixture)

    class _BytesSubclass(bytes):
        pass

    with pytest.raises(TypeError, match="exact built-in bytes"):
        ParameterScreeningService(_StaticAdapter((_BytesSubclass(canonical),))).screen(
            prepared_fixture
        )


def test_evidence_codec_rejects_oversize_and_noncanonical_bytes(
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    screening_case, _ = case_and_bytes_fixture
    canonical = parameter_screening_evidence_bytes(decimal_parameter_screening(screening_case))
    assert len(canonical) <= PARAMETER_SCREENING_EVIDENCE_MAX_BYTES
    assert (
        parameter_screening_evidence_bytes(parameter_screening_evidence_from_bytes(canonical))
        == canonical
    )

    for candidate in (
        b" " + canonical,
        b" " * (PARAMETER_SCREENING_EVIDENCE_MAX_BYTES + 1),
        canonical.replace(b'"fold_index":0', b'"fold_index":false', 1),
    ):
        with pytest.raises(ValueError, match=r"screening evidence|canonical|byte limit"):
            parameter_screening_evidence_from_bytes(candidate)


def test_legitimate_application_issued_preparation_screens(
    prepared_fixture: PreHoldoutResearchValidation,
) -> None:
    assert build_parameter_screening_case(prepared_fixture)
    assert ParameterScreeningService(_DecimalAdapter()).screen(prepared_fixture)


def test_equal_content_and_coordinated_projection_replacement_remain_rejected() -> None:
    first = _prepared()
    replacement_projection = replace(first._pre_holdout_snapshot)
    assert canonical_snapshot_bytes(first._pre_holdout_snapshot) == canonical_snapshot_bytes(
        replacement_projection
    )
    assert first._pre_holdout_snapshot is not replacement_projection

    object.__setattr__(first, "_pre_holdout_snapshot", replacement_projection)
    first.__post_init__()

    with pytest.raises(ValueError, match="pre-holdout projection identity"):
        build_parameter_screening_case(first)
    with pytest.raises(ValueError, match="pre-holdout projection identity"):
        ParameterScreeningService(_DecimalAdapter()).screen(first)


def test_cross_preparation_hybrid_is_unissued_even_when_self_consistent(
    prepared_fixture: PreHoldoutResearchValidation,
) -> None:
    first = prepared_fixture
    second = _prepared(
        code_version="req-research-003-b",
        source_close_delta=Decimal("0.01"),
    )
    hybrid = replace(first)
    for field_name in (
        "intake",
        "cost_policy",
        "split_plan",
        "binding",
        "holdout_seal",
        "pre_holdout_identity",
        "pre_holdout_digest",
        "_pre_holdout_snapshot",
    ):
        object.__setattr__(hybrid, field_name, getattr(second, field_name))

    with pytest.raises(ValueError, match="not issued by the application-owned source authority"):
        build_parameter_screening_case(hybrid)
    assert build_parameter_screening_case(second)


def test_complete_cells_reject_missing_and_duplicates(
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    screening_case, _ = case_and_bytes_fixture
    evidence = decimal_parameter_screening(screening_case)

    with pytest.raises(ValueError, match="every configuration"):
        ParameterScreeningEvidence(
            evidence.case_digest,
            evidence.cells[:-1],
            evidence.sensitivity,
            evidence.digest,
        )
    duplicate_cells: tuple[ScreeningCellEvidence, ...] = (
        evidence.cells[0],
        *evidence.cells[:-1],
    )
    with pytest.raises(ValueError, match="incomplete screening cells"):
        make_parameter_screening_evidence(evidence.case_digest, duplicate_cells)


def test_configuration_contract_rejects_binary_float_thresholds(
    case_and_bytes_fixture: tuple[ParameterScreeningCase, bytes],
) -> None:
    configuration = case_and_bytes_fixture[0].configurations[0]
    with pytest.raises(TypeError, match="Decimal"):
        replace(configuration, momentum_threshold=cast(Any, 0.05))
