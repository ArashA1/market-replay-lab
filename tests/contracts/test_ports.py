"""Contract tests for application-owned persistence ports."""

from __future__ import annotations

from collections.abc import Sequence
from typing import get_type_hints

from ai_trading_lab.application.ports.experiments import ExperimentStore
from ai_trading_lab.application.ports.journals import JournalStore
from ai_trading_lab.application.ports.recommendations import RecommendationStore
from ai_trading_lab.domain.experiments import ExperimentManifest
from ai_trading_lab.domain.identifiers import ExperimentId, RecommendationId
from ai_trading_lab.domain.journals import JournalEntry
from ai_trading_lab.domain.recommendations import Recommendation


class FakeExperimentStore:
    """Minimal structural implementation used only to verify the port contract."""

    def __init__(self) -> None:
        self.saved: ExperimentManifest | None = None

    def save(self, manifest: ExperimentManifest) -> None:
        self.saved = manifest

    def get(self, experiment_id: ExperimentId) -> ExperimentManifest | None:
        del experiment_id
        return self.saved


class FakeRecommendationStore:
    """Minimal structural implementation used only to verify the port contract."""

    def __init__(self) -> None:
        self.saved: Recommendation | None = None

    def save(self, recommendation: Recommendation) -> None:
        self.saved = recommendation

    def get(self, recommendation_id: RecommendationId) -> Recommendation | None:
        del recommendation_id
        return self.saved


class FakeJournalStore:
    """Minimal append-only structural implementation used by contract tests."""

    def __init__(self) -> None:
        self.entries: list[JournalEntry] = []

    def append(self, entry: JournalEntry) -> None:
        self.entries.append(entry)

    def list_entries(self) -> Sequence[JournalEntry]:
        return tuple(self.entries)


def _accept_experiment_store(store: ExperimentStore) -> ExperimentStore:
    """Make structural compatibility visible to the static type checker."""
    return store


def _accept_recommendation_store(store: RecommendationStore) -> RecommendationStore:
    """Make structural compatibility visible to the static type checker."""
    return store


def _accept_journal_store(store: JournalStore) -> JournalStore:
    """Make structural compatibility visible to the static type checker."""
    return store


def _public_operations(protocol: type[object]) -> set[str]:
    """Return the explicitly declared public operations on a protocol."""
    return {
        name
        for name, value in vars(protocol).items()
        if not name.startswith("_") and callable(value)
    }


def test_fake_stores_satisfy_structural_protocols() -> None:
    """Adapters can satisfy the ports without inheriting from core classes."""
    experiment_store = _accept_experiment_store(FakeExperimentStore())
    recommendation_store = _accept_recommendation_store(FakeRecommendationStore())
    journal_store = _accept_journal_store(FakeJournalStore())

    assert isinstance(experiment_store, ExperimentStore)
    assert isinstance(recommendation_store, RecommendationStore)
    assert isinstance(journal_store, JournalStore)


def test_store_methods_use_domain_objects_and_identifiers() -> None:
    """Port annotations expose domain vocabulary, never adapter representations."""
    experiment_save_hints = get_type_hints(ExperimentStore.save)
    experiment_get_hints = get_type_hints(ExperimentStore.get)
    recommendation_save_hints = get_type_hints(RecommendationStore.save)
    recommendation_get_hints = get_type_hints(RecommendationStore.get)
    journal_append_hints = get_type_hints(JournalStore.append)
    journal_list_hints = get_type_hints(JournalStore.list_entries)

    assert experiment_save_hints == {"manifest": ExperimentManifest, "return": type(None)}
    assert experiment_get_hints == {
        "experiment_id": ExperimentId,
        "return": ExperimentManifest | None,
    }
    assert recommendation_save_hints == {
        "recommendation": Recommendation,
        "return": type(None),
    }
    assert recommendation_get_hints == {
        "recommendation_id": RecommendationId,
        "return": Recommendation | None,
    }
    assert journal_append_hints == {"entry": JournalEntry, "return": type(None)}
    assert journal_list_hints == {"return": Sequence[JournalEntry]}


def test_ports_expose_only_the_approved_persistence_operations() -> None:
    """Ports stay narrow, and the journal has no mutation operation."""
    assert _public_operations(ExperimentStore) == {"get", "save"}
    assert _public_operations(RecommendationStore) == {"get", "save"}
    assert _public_operations(JournalStore) == {"append", "list_entries"}
