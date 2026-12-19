"""Application-owned append-only persistence boundary for journal entries."""

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from ai_trading_lab.domain.journals import JournalEntry


@runtime_checkable
class JournalStore(Protocol):
    """Append and read immutable journal entries without mutation operations."""

    def append(self, entry: JournalEntry) -> None:
        """Append *entry* to the journal."""
        ...

    def list_entries(self) -> Sequence[JournalEntry]:
        """Return journal entries in persistence-defined order."""
        ...
