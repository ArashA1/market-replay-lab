"""Tests for strongly typed identifiers and version references."""

from collections.abc import Callable
from dataclasses import FrozenInstanceError
from typing import Any, cast

import pytest

from ai_trading_lab.domain.identifiers import (
    DataSnapshotId,
    EvidenceId,
    ExperimentId,
    InstrumentId,
    JournalEntryId,
    ProvenanceId,
    RecommendationId,
    StrategyId,
    TradeProposalId,
    VersionRef,
)

TEXT_TYPES: tuple[Callable[[str], object], ...] = (
    InstrumentId,
    StrategyId,
    ExperimentId,
    DataSnapshotId,
    RecommendationId,
    TradeProposalId,
    EvidenceId,
    ProvenanceId,
    JournalEntryId,
    VersionRef,
)


@pytest.mark.parametrize("factory", TEXT_TYPES)
def test_text_value_objects_preserve_valid_values(factory: Callable[[str], object]) -> None:
    value = factory("stable-reference-v1")

    assert str(value) == "stable-reference-v1"
    assert value == factory("stable-reference-v1")
    assert hash(value) == hash(factory("stable-reference-v1"))
    assert not hasattr(value, "__dict__")


@pytest.mark.parametrize("factory", TEXT_TYPES)
@pytest.mark.parametrize("invalid", ["", " ", "\t", " leading", "trailing "])
def test_text_value_objects_reject_empty_or_surrounding_whitespace(
    factory: Callable[[str], object], invalid: str
) -> None:
    with pytest.raises(ValueError):
        factory(invalid)


@pytest.mark.parametrize("factory", TEXT_TYPES)
def test_text_value_objects_reject_non_strings(factory: Callable[[str], object]) -> None:
    with pytest.raises(TypeError):
        factory(cast(Any, 123))


def test_identifier_types_do_not_compare_as_interchangeable() -> None:
    assert cast(object, InstrumentId("shared")) != StrategyId("shared")
    assert cast(object, ExperimentId("shared")) != DataSnapshotId("shared")


def test_identifiers_are_immutable() -> None:
    identifier = InstrumentId("instrument-1")

    with pytest.raises((FrozenInstanceError, AttributeError)):
        identifier.value = "instrument-2"  # type: ignore[misc]
