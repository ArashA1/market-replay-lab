"""Focused financial and topology regressions for M7 empirical primitives."""

from __future__ import annotations

from decimal import Decimal
from hashlib import sha256

import pytest

from ai_trading_lab.application.empirical_primitives import (
    EmpiricalInstrumentSeries,
    EmpiricalSessionBar,
    _exact_series_scope,
    _portfolio,
)
from ai_trading_lab.domain.parameter_screening import canonical_screening_configurations
from ai_trading_lab.domain.real_data_validation import (
    CorporateActionType,
    FrozenUniverse,
    PortfolioRole,
    PrivateCorporateActionSource,
    RawArtifactIdentity,
    SessionRange,
)


def _stable_id(value: str) -> str:
    return f"sid-v1-{sha256(value.encode('ascii')).hexdigest()}"


_UNIVERSE = FrozenUniverse(
    tuple(_stable_id(f"id-{index:02d}") for index in range(50)),
    _stable_id("spy"),
    19,
)
_BARS = tuple(
    EmpiricalSessionBar(
        index,
        Decimal("100"),
        Decimal("100"),
        1_000_000,
        200_000,
        200_000,
    )
    for index in range(500)
)


def _series(stable_id: str) -> EmpiricalInstrumentSeries:
    return EmpiricalInstrumentSeries(stable_id, _BARS)


def _selected_series() -> tuple[EmpiricalInstrumentSeries, ...]:
    return tuple(_series(value) for value in _UNIVERSE.selected_instrument_ids)


def test_exact_series_scope_rejects_missing_duplicate_substituted_and_non_spy_series() -> None:
    selected = _selected_series()
    benchmark = _series(_stable_id("spy"))

    assert set(_exact_series_scope(_UNIVERSE, selected, benchmark)) == set(
        _UNIVERSE.selected_instrument_ids
    )
    with pytest.raises(ValueError, match="count"):
        _exact_series_scope(_UNIVERSE, selected[:-1], benchmark)
    with pytest.raises(ValueError, match="duplicate"):
        _exact_series_scope(_UNIVERSE, (*selected[:-1], selected[0]), benchmark)
    with pytest.raises(ValueError, match="substituted"):
        _exact_series_scope(
            _UNIVERSE, (*selected[:-1], _series(_stable_id("replacement"))), benchmark
        )
    with pytest.raises(ValueError, match="SPY"):
        _exact_series_scope(_UNIVERSE, selected, _series(_stable_id("not-spy")))


def test_entry_session_split_is_evidenced_but_does_not_change_post_action_entry_quantity() -> None:
    selected = _selected_series()
    series_by_id = {value.stable_instrument_id: value for value in selected}
    stable_id = sorted(_UNIVERSE.selected_instrument_ids)[0]
    source = PrivateCorporateActionSource(
        RawArtifactIdentity(f"selected:actions:{stable_id}", "a" * 64, 1),
        "entry-session-split",
        stable_id,
        406,
        CorporateActionType.SPLIT,
        split_ratio=Decimal("2"),
    )

    portfolio = _portfolio(
        SessionRange(405, 410),
        PortfolioRole.STRATEGY,
        _UNIVERSE,
        canonical_screening_configurations()[0],
        series_by_id,
        (source,),
    )

    entry = next(
        order
        for order in portfolio.orders
        if order.stable_instrument_id == stable_id and order.session_index == 406
    )
    exit_order = next(
        order
        for order in portfolio.orders
        if order.stable_instrument_id == stable_id and order.session_index == 410
    )
    assert entry.quantity == exit_order.quantity
    assert tuple(value.action_id for value in portfolio.corporate_actions) == (
        "entry-session-split",
    )


def test_empirical_prices_reject_binary_float_authority() -> None:
    with pytest.raises(ValueError, match="Decimals"):
        EmpiricalSessionBar(0, 100.0, Decimal("100"), 1, 1, 1)  # type: ignore[arg-type]
