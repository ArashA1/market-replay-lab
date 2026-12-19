"""Regressions for the ordinary optional vectorbt parameter-screening adapter."""

from __future__ import annotations

import importlib
import inspect
import sys
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from typing import Any, cast

import pytest

import ai_trading_lab.adapters.research_engines.vectorbt as vectorbt_adapter
import ai_trading_lab.application.parameter_screening as screening_application
from ai_trading_lab.adapters.research_engines.vectorbt import (
    VectorbtParameterScreeningAdapter,
)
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
    ParameterScreeningCase,
    ParameterScreeningEvidence,
    decimal_parameter_screening,
    parameter_screening_case_bytes,
    parameter_screening_case_from_bytes,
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

_VECTORBT_INSTALLED = importlib.util.find_spec("vectorbt") is not None


class _VectorbtInterfaceProbe:
    """Expose trusted local computation while trapping prohibited application access."""

    _PROHIBITED = frozenset(
        {
            "AlpacaData",
            "BinanceData",
            "CCXTData",
            "ScheduleManager",
            "YFData",
            "messaging",
        }
    )

    def __init__(self, dependency: Any) -> None:
        self._dependency = dependency
        self.__spec__: Any = dependency.__spec__
        self.accesses: list[str] = []
        self.prohibited_accesses: list[str] = []

    def __getattr__(self, name: str) -> Any:
        self.accesses.append(name)
        if name in self._PROHIBITED:
            self.prohibited_accesses.append(name)
            raise AssertionError(f"adapter accessed prohibited vectorbt interface {name}")
        return getattr(self._dependency, name)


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
        raise AssertionError((commitment, claim, "vectorbt screening cannot release a holdout"))


def _prepared() -> PreHoldoutResearchValidation:
    fixture = build_synthetic_fixture_set()
    cost = ResearchCostPolicy(
        VersionRef("research-cost-v1"),
        CurrencyCode("USD"),
        Decimal("0.0005"),
        Decimal("0.01"),
    )
    split = WalkForwardSplitPolicy(VersionRef("walk-forward-v1"), 25, 5, 10, 5, 5, 10, 5)
    instruments = tuple(
        sorted(
            {
                bar.instrument.instrument_id
                for bar in fixture.snapshot.bars
                if bar.instrument.instrument_id != InstrumentId("bbb")
            },
            key=lambda value: value.value,
        )
    )
    intake = ResearchExperimentIntake(
        ExperimentId("m6-vectorbt-screening"),
        fixture.manifest.manifest_id,
        sha256(canonical_snapshot_bytes(fixture.snapshot)).hexdigest(),
        StrategyRef(StrategyId("synthetic-momentum-rvol"), VersionRef("strategy-v1")),
        instruments,
        CanonicalConfiguration(
            VersionRef("screening-source-v1"),
            (ConfigurationParameter("trading_enabled", False),),
        ),
        fixture.manifest.data_version,
        VersionRef("req-research-003"),
        cost.version,
        split.version,
        fixture.query,
        UtcTimestamp(datetime(2022, 4, 5, 1, tzinfo=UTC)),
    )
    return ResearchValidationService(_Ledger()).prepare_research_validation(
        fixture.snapshot, intake, cost, split
    )


def _exact_below_gate_rounding_case(
    screening_case: ParameterScreeningCase,
) -> tuple[ParameterScreeningCase, InstrumentId, str, int, int]:
    first_cell = screening_case.cells[0]
    first_window = first_cell.windows[0]
    prior = tuple(
        replace(
            observation,
            close=Decimal("9.999999999999999999999999999"),
            volume=1_000_000,
        )
        for observation in first_window.observations[:-1]
    )
    current = replace(
        first_window.observations[-1],
        close=Decimal("11"),
        volume=1_250_000,
    )
    edge_window = replace(
        first_window,
        observations=(*prior, current),
        split_adjusted_start_close=Decimal("10"),
    )
    edge_case = replace(
        screening_case,
        cells=(
            replace(first_cell, windows=(edge_window, *first_cell.windows[1:])),
            *screening_case.cells[1:],
        ),
    )
    return (
        edge_case,
        edge_window.instrument_id,
        edge_case.configurations[0].configuration_id,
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


def test_adapter_api_is_only_the_application_owned_byte_port() -> None:
    assert tuple(inspect.signature(VectorbtParameterScreeningAdapter).parameters) == ()
    assert tuple(inspect.signature(VectorbtParameterScreeningAdapter.execute).parameters) == (
        "self",
        "case_bytes",
    )


def test_adapter_strictly_decodes_and_reencodes_canonical_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screening_case = build_parameter_screening_case(_prepared())
    case_bytes = parameter_screening_case_bytes(screening_case)
    expected = parameter_screening_evidence_bytes(decimal_parameter_screening(screening_case))
    observed: list[ParameterScreeningCase] = []

    def evaluate(case: ParameterScreeningCase) -> bytes:
        observed.append(case)
        return expected

    monkeypatch.setattr(vectorbt_adapter, "_evaluate", evaluate)
    actual = VectorbtParameterScreeningAdapter().execute(case_bytes)

    assert observed == [screening_case]
    assert actual == expected
    assert actual is not expected
    assert parameter_screening_evidence_from_bytes(actual).case_digest == screening_case.digest


def test_adapter_rejects_malformed_noncanonical_and_wrong_digest_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screening_case = build_parameter_screening_case(_prepared())
    case_bytes = parameter_screening_case_bytes(screening_case)
    adapter = VectorbtParameterScreeningAdapter()

    monkeypatch.setattr(vectorbt_adapter, "_evaluate", lambda _case: b"{}")
    with pytest.raises(ValueError, match="typed reconstruction"):
        adapter.execute(case_bytes)

    valid = parameter_screening_evidence_bytes(decimal_parameter_screening(screening_case))
    wrong = valid.replace(screening_case.digest.encode("ascii"), b"0" * 64, 1)
    monkeypatch.setattr(vectorbt_adapter, "_evaluate", lambda _case: wrong)
    with pytest.raises(ValueError, match="case digest"):
        adapter.execute(case_bytes)


@pytest.mark.skipif(not _VECTORBT_INSTALLED, reason="research-vectorbt extra is not installed")
def test_real_adapter_uses_only_supplied_sealed_bytes_and_local_computation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_vectorbt: Any = importlib.import_module("vectorbt")
    probe = _VectorbtInterfaceProbe(real_vectorbt)
    monkeypatch.setitem(sys.modules, "vectorbt", cast(Any, probe))

    screening_case = build_parameter_screening_case(_prepared())
    case_bytes = parameter_screening_case_bytes(screening_case)
    reconstructed = parameter_screening_case_from_bytes(case_bytes)
    expected = decimal_parameter_screening(reconstructed)

    assert reconstructed.exported_session_indices == tuple(range(45))
    assert tuple((cell.fold_index, cell.session_index) for cell in reconstructed.cells) == tuple(
        (fold_index, session_index)
        for fold_index, sessions in ((0, range(30, 35)), (1, range(40, 45)))
        for session_index in sessions
    )
    assert all(
        observation.session_index <= 44
        for cell in reconstructed.cells
        for window in cell.windows
        for observation in window.observations
    )
    for prohibited_transport_text in (
        b"account",
        b"broker",
        b"credential",
        b"execution",
        b"messaging",
        b"network",
        b"provider",
        b"recommend",
        b"release",
        b"scheduler",
    ):
        assert prohibited_transport_text not in case_bytes.lower()

    actual_bytes = VectorbtParameterScreeningAdapter().execute(case_bytes)
    actual = parameter_screening_evidence_from_bytes(actual_bytes)

    assert actual == expected
    assert set(probe.accesses) == {"base", "generic"}
    assert probe.prohibited_accesses == []


@pytest.mark.skipif(not _VECTORBT_INSTALLED, reason="research-vectorbt extra is not installed")
def test_real_adapter_matches_core_decimal_logic_in_two_runs() -> None:
    prepared = _prepared()
    expected = decimal_parameter_screening(build_parameter_screening_case(prepared))

    actual = ParameterScreeningService(VectorbtParameterScreeningAdapter()).screen(prepared)

    assert actual == expected
    assert len(actual.cells) == 60
    assert len(actual.sensitivity) == 10
    assert (
        parameter_screening_evidence_from_bytes(parameter_screening_evidence_bytes(actual))
        == actual
    )


@pytest.mark.skipif(not _VECTORBT_INSTALLED, reason="research-vectorbt extra is not installed")
def test_real_adapter_rounding_disagreement_is_rejected_by_service_core_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepared = _prepared()
    edge_case, target_id, configuration_id, fold_index, session_index = (
        _exact_below_gate_rounding_case(build_parameter_screening_case(prepared))
    )
    edge_bytes = parameter_screening_case_bytes(edge_case)
    authoritative = decimal_parameter_screening(edge_case)
    raw_adapter = parameter_screening_evidence_from_bytes(
        VectorbtParameterScreeningAdapter().execute(edge_bytes)
    )

    assert target_id not in _selected_ids_at(
        authoritative,
        configuration_id=configuration_id,
        fold_index=fold_index,
        session_index=session_index,
    )
    assert target_id in _selected_ids_at(
        raw_adapter,
        configuration_id=configuration_id,
        fold_index=fold_index,
        session_index=session_index,
    )
    assert raw_adapter != authoritative

    monkeypatch.setattr(
        screening_application,
        "build_parameter_screening_case",
        lambda _prepared: parameter_screening_case_from_bytes(edge_bytes),
    )

    with pytest.raises(ValueError, match="does not match core Decimal logic"):
        ParameterScreeningService(VectorbtParameterScreeningAdapter()).screen(prepared)
