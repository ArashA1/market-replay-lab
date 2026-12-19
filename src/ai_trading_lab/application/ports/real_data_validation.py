"""Byte-only outward ports for deferred Milestone 7 real-data validation."""

from __future__ import annotations

from typing import Protocol


class PrivateBulkAcquisitionPort(Protocol):
    """Execute the fixed two-stage topology using bounded canonical byte messages only."""

    def acquire_selection_inputs(self, plan_bytes: bytes) -> bytes: ...

    def acquire_selected_data(self, plan_bytes: bytes) -> bytes: ...


class PrivateHoldoutReleasePort(Protocol):
    """Register then atomically claim one sealed raw holdout using canonical bytes only."""

    def register_pre_holdout(self, commitment_bytes: bytes) -> bytes: ...

    def claim_holdout_once(self, commitment_bytes: bytes) -> bytes: ...


class RealDataLeanValidationPort(Protocol):
    """Execute one canonical byte case in the replaceable local LEAN boundary."""

    def execute(self, case_bytes: bytes) -> bytes: ...


class DurableEmpiricalAuthorityPort(Protocol):
    """Consume M7 empirical authority with non-reconstructible durable operations."""

    def reserve_acquisition(
        self,
        acquisition_scope_identity: str,
        *,
        generation_id: str,
        probe_summary_digest: str,
    ) -> None: ...

    def tombstone_acquisition(
        self,
        acquisition_scope_identity: str,
        *,
        failure_digest: str,
    ) -> None: ...

    def abort_failed_generation(self) -> None: ...

    def bind_raw_holdout(
        self,
        acquisition_scope_identity: str,
        raw_holdout_identity: str,
        *,
        plan_digest: str,
        bundle_digest: str,
    ) -> None: ...

    def claim_release(
        self,
        raw_holdout_identity: str,
        *,
        commitment_digest: str,
    ) -> None: ...

    def claim_terminal_attempt(
        self,
        raw_holdout_identity: str,
        *,
        release_identity: str,
        release_receipt_digest: str,
    ) -> None: ...
