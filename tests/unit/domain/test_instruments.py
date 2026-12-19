"""Tests for stable instrument references."""

from dataclasses import FrozenInstanceError
from typing import Any, cast

import pytest

from ai_trading_lab.domain.identifiers import InstrumentId
from ai_trading_lab.domain.instruments import AssetClass, InstrumentRef


def test_asset_class_vocabulary_includes_an_explicit_unknown_state() -> None:
    assert {asset_class.value for asset_class in AssetClass} == {
        "equity",
        "etf",
        "option",
        "unknown",
    }
    assert AssetClass("unknown") is AssetClass.UNKNOWN

    with pytest.raises(ValueError):
        AssetClass("crypto")


def test_instrument_ref_preserves_stable_identity_without_symbol_behavior() -> None:
    reference = InstrumentRef(InstrumentId("instrument-001"), AssetClass.EQUITY)

    assert reference.instrument_id == InstrumentId("instrument-001")
    assert reference.asset_class is AssetClass.EQUITY
    assert not hasattr(reference, "symbol")


def test_instrument_ref_rejects_untyped_fields() -> None:
    with pytest.raises(TypeError):
        InstrumentRef(cast(Any, "instrument-001"), AssetClass.EQUITY)
    with pytest.raises(TypeError):
        InstrumentRef(InstrumentId("instrument-001"), cast(Any, "equity"))


def test_instrument_ref_is_frozen_slotted_and_hashable() -> None:
    reference = InstrumentRef(InstrumentId("instrument-001"), AssetClass.ETF)

    assert hash(reference) == hash(InstrumentRef(InstrumentId("instrument-001"), AssetClass.ETF))
    assert not hasattr(reference, "__dict__")
    with pytest.raises((FrozenInstanceError, AttributeError)):
        reference.asset_class = AssetClass.UNKNOWN  # type: ignore[misc]
