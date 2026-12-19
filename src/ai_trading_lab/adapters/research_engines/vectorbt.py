"""Ordinary outward adapter for optional local vectorbt parameter screening."""

from __future__ import annotations

from typing import Any

from ai_trading_lab.domain.identifiers import InstrumentId
from ai_trading_lab.domain.parameter_screening import (
    ParameterScreeningCase,
    ScreeningInstrumentWindow,
    make_parameter_screening_evidence,
    make_screening_cell_evidence,
    parameter_screening_case_from_bytes,
    parameter_screening_evidence_bytes,
    parameter_screening_evidence_from_bytes,
)


def _selected_ids(
    vectorbt: Any,
    windows: tuple[ScreeningInstrumentWindow, ...],
    *,
    momentum_threshold: float,
    relative_volume_threshold: float,
    minimum_close: float,
    minimum_median_dollar_volume: float,
) -> tuple[InstrumentId, ...]:
    """Use vectorbt arrays while keeping binary floats inside the outward adapter."""
    import numpy as np

    if not windows:
        return ()
    close = np.asarray(
        [[float(observation.close) for observation in window.observations] for window in windows],
        dtype=np.float64,
    )
    volume = np.asarray(
        [[observation.volume for observation in window.observations] for window in windows],
        dtype=np.int64,
    )
    adjusted_start = np.asarray(
        [float(window.split_adjusted_start_close) for window in windows],
        dtype=np.float64,
    )
    close_values = vectorbt.base.reshape_fns.to_2d_array(close)
    volume_values = vectorbt.base.reshape_fns.to_2d_array(volume)
    momentum = close_values[:, -1] / adjusted_start - 1.0
    median_volume = vectorbt.generic.nb.nanmedian_nb(volume_values[:, :-1].T)
    median_dollar_volume = vectorbt.generic.nb.nanmedian_nb(
        (close_values[:, :-1] * volume_values[:, :-1]).T
    )
    relative_volume = volume_values[:, -1] / median_volume
    selected = (
        (close_values[:, -1] >= minimum_close)
        & (median_dollar_volume >= minimum_median_dollar_volume)
        & (momentum >= momentum_threshold)
        & (relative_volume >= relative_volume_threshold)
    )
    return tuple(
        InstrumentId(window.instrument_id.value)
        for window, include in zip(windows, selected.tolist(), strict=True)
        if include
    )


def _evaluate(screening_case: ParameterScreeningCase) -> bytes:
    """Evaluate the exact six-case grid through the optional vectorbt dependency."""
    import vectorbt as vbt

    case_digest = screening_case.digest
    cells = []
    for configuration in screening_case.configurations:
        for cell in screening_case.cells:
            selected = _selected_ids(
                vbt,
                cell.windows,
                momentum_threshold=float(configuration.momentum_threshold),
                relative_volume_threshold=float(configuration.relative_volume_threshold),
                minimum_close=float(configuration.minimum_close),
                minimum_median_dollar_volume=float(configuration.minimum_median_dollar_volume),
            )
            cells.append(
                make_screening_cell_evidence(
                    configuration.configuration_id,
                    cell.fold_index,
                    cell.session_index,
                    selected,
                )
            )
    if screening_case.digest != case_digest:
        raise ValueError("screening case changed during vectorbt evaluation")
    return parameter_screening_evidence_bytes(
        make_parameter_screening_evidence(case_digest, tuple(cells))
    )


class VectorbtParameterScreeningAdapter:
    """Implement the application byte port without exposing vectorbt to the core."""

    def execute(self, case_bytes: bytes) -> bytes:
        screening_case = parameter_screening_case_from_bytes(case_bytes)
        evidence_bytes = _evaluate(screening_case)
        evidence = parameter_screening_evidence_from_bytes(evidence_bytes)
        if evidence.case_digest != screening_case.digest:
            raise ValueError("vectorbt evidence does not match the canonical case digest")
        return memoryview(evidence_bytes).tobytes()
