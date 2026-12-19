"""Domain invariants for independent validation evidence."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from ai_trading_lab.application.independent_validation import (
    independent_engine_evidence_from_bytes,
    independent_validation_case_from_bytes,
)
from ai_trading_lab.domain.identifiers import InstrumentId
from ai_trading_lab.domain.independent_validation import ValidationStatus

_FIXTURE_DIRECTORY = Path(__file__).parents[2] / "fixtures" / "milestone7"


def test_case_and_evidence_enforce_bounded_complete_shapes() -> None:
    validation_case = independent_validation_case_from_bytes(
        (_FIXTURE_DIRECTORY / "independent-validation-case.json").read_bytes()
    )
    evidence = independent_engine_evidence_from_bytes(
        (_FIXTURE_DIRECTORY / "independent-engine-evidence.json").read_bytes()
    )

    assert len(validation_case.sessions) == 55
    assert len(validation_case.expected_signals) == 6
    assert len(evidence.orders) == len(evidence.fills) == 10
    assert len(evidence.fees) == len(evidence.slippage) == 10
    assert evidence.portfolio_values[-1].gross_exposure == 0
    assert tuple(ValidationStatus) == (
        ValidationStatus.MATCH,
        ValidationStatus.MISMATCH,
        ValidationStatus.ENGINE_ERROR,
    )

    with pytest.raises(ValueError, match="exactly sessions 0-54"):
        replace(validation_case, sessions=validation_case.sessions[:-1])
    with pytest.raises(ValueError, match="five MOO and five MOC"):
        replace(evidence, orders=evidence.orders[:-1])


def test_typed_case_rejects_future_membership_and_critical_observations() -> None:
    validation_case = independent_validation_case_from_bytes(
        (_FIXTURE_DIRECTORY / "independent-validation-case.json").read_bytes()
    )
    eee_index = next(
        index
        for index, item in enumerate(validation_case.memberships)
        if item.instrument_id == InstrumentId("eee")
    )
    future_memberships = list(validation_case.memberships)
    future_memberships[eee_index] = replace(
        future_memberships[eee_index], effective_to=date(2022, 3, 30)
    )
    with pytest.raises(ValueError, match="membership dates"):
        replace(validation_case, memberships=tuple(future_memberships))

    with pytest.raises(ValueError, match="critically conflicted"):
        replace(
            validation_case,
            bars=(
                replace(validation_case.bars[0], instrument_id=InstrumentId("bbb")),
                *validation_case.bars[1:],
            ),
        )
