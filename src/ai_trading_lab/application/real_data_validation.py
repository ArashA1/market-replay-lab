"""Fail-closed application orchestration for the private Milestone 7 availability gate."""

from __future__ import annotations

import math
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path

from ai_trading_lab.application.deferred_real_data_validation import (
    AcquiredPrivateBundle,
    DeferredRealDataValidation,
    DeferredRealDataValidationFailure,
    PreHoldoutSelection,
)
from ai_trading_lab.application.ports.real_data_probe import (
    PROVIDER_PROBE_CATEGORIES,
    REQUIRED_PROBE_CATEGORIES,
    FrozenProbeHorizon,
    PrivateAvailabilityProbePort,
    PrivateProbeReport,
    ProbeCheckCategory,
    ProbeFailureDiagnostic,
    ProviderProbeCheck,
    probe_failure_class_literal,
    probe_failure_phase_literal,
)
from ai_trading_lab.domain.real_data_validation import (
    CALENDAR_VERSION,
    MINIMUM_REQUEST_INTERVAL_SECONDS,
    AcquisitionBudget,
    AvailabilityProbeStatus,
    XnysSession,
    completed_xnys_sessions,
)
from ai_trading_lab.domain.temporal import UtcTimestamp

__all__ = (
    "AcquiredPrivateBundle",
    "AvailabilityProbeFailure",
    "AvailabilityProbeReport",
    "DeferredRealDataValidation",
    "DeferredRealDataValidationFailure",
    "MassiveAvailabilityProbe",
    "PreHoldoutSelection",
)


@dataclass(frozen=True, slots=True)
class AvailabilityProbeReport:
    """Private aggregate result; raw provider values remain behind the outward boundary."""

    outcome: AvailabilityProbeStatus
    started_at: UtcTimestamp
    completed_at: UtcTimestamp
    calendar_version: str
    first_session: date
    last_session: date
    checks: tuple[ProviderProbeCheck, ...]
    request_count: int | None
    response_bytes: int | None
    elapsed_seconds: int | None
    minimum_request_interval_seconds: float
    estimated_bulk_requests: int
    estimated_bulk_raw_bytes: int
    estimated_bulk_duration_seconds: int
    free_disk_bytes: int
    required_free_disk_bytes: int
    artifact_count: int | None
    artifact_manifest_sha256: str | None
    progress_snapshot_available: bool
    cheapest_paid_tier_fix: str
    blocker: str | None
    failure_diagnostic: ProbeFailureDiagnostic | None

    def __post_init__(self) -> None:
        if type(self.checks) is not tuple or not all(
            type(value) is ProviderProbeCheck for value in self.checks
        ):
            raise TypeError("probe report checks must be an exact tuple of typed checks")
        categories = tuple(value.category for value in self.checks)
        if len(set(categories)) != len(categories):
            raise ValueError("probe report contains a duplicate semantic category")
        if set(categories) != set(REQUIRED_PROBE_CATEGORIES):
            raise ValueError("probe report must contain every semantic category exactly once")
        all_passed = all(value.passed for value in self.checks)
        if self.outcome is AvailabilityProbeStatus.PASS:
            if not all_passed or self.blocker is not None or self.failure_diagnostic is not None:
                raise ValueError("passing probe report requires every semantic category to pass")
        elif self.outcome is AvailabilityProbeStatus.BLOCKER:
            if (
                all_passed
                or not isinstance(self.blocker, str)
                or not self.blocker.strip()
                or type(self.failure_diagnostic) is not ProbeFailureDiagnostic
            ):
                raise ValueError("blocked probe report requires failed evidence and a blocker")
        else:
            raise TypeError("probe report outcome must be AvailabilityProbeStatus")
        if type(self.progress_snapshot_available) is not bool:
            raise TypeError("progress_snapshot_available must be an exact bool")
        progress_values = (
            self.request_count,
            self.response_bytes,
            self.elapsed_seconds,
            self.artifact_count,
            self.artifact_manifest_sha256,
        )
        if self.progress_snapshot_available:
            if any(value is None for value in progress_values):
                raise ValueError("available probe progress requires complete evidence")
            for value, name in (
                (self.request_count, "request_count"),
                (self.response_bytes, "response_bytes"),
                (self.elapsed_seconds, "elapsed_seconds"),
                (self.artifact_count, "artifact_count"),
            ):
                if type(value) is not int or value < 0:
                    raise ValueError(f"{name} must be a nonnegative integer")
            digest = self.artifact_manifest_sha256
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or any(character not in "0123456789abcdef" for character in digest)
            ):
                raise ValueError("artifact_manifest_sha256 must be lowercase SHA-256 hexadecimal")
        elif any(value is not None for value in progress_values):
            raise ValueError("unavailable probe progress must use explicit null evidence")
        if self.outcome is AvailabilityProbeStatus.PASS and not self.progress_snapshot_available:
            raise ValueError("passing probe report requires an atomic progress snapshot")
        if (
            isinstance(self.minimum_request_interval_seconds, bool)
            or not isinstance(self.minimum_request_interval_seconds, (int, float))
            or not math.isfinite(float(self.minimum_request_interval_seconds))
            or self.minimum_request_interval_seconds < MINIMUM_REQUEST_INTERVAL_SECONDS
        ):
            raise ValueError("minimum_request_interval_seconds must be finite and at least 12.5")

    @property
    def passed(self) -> bool:
        return self.outcome is AvailabilityProbeStatus.PASS and all(
            check.passed for check in self.checks
        )

    def as_dict(self) -> dict[str, object]:
        value: dict[str, object] = {
            "artifact_count": self.artifact_count,
            "artifact_manifest_sha256": self.artifact_manifest_sha256,
            "blocker": self.blocker,
            "calendar": {
                "first_session": self.first_session.isoformat(),
                "last_session": self.last_session.isoformat(),
                "session_count": 500,
                "version": self.calendar_version,
            },
            "checks": [value.as_dict() for value in self.checks],
            "cheapest_paid_tier_fix": self.cheapest_paid_tier_fix,
            "completed_at": self.completed_at.value.isoformat().replace("+00:00", "Z"),
            "elapsed_seconds": self.elapsed_seconds,
            "estimated_bulk": {
                "duration_seconds": self.estimated_bulk_duration_seconds,
                "raw_bytes": self.estimated_bulk_raw_bytes,
                "requests": self.estimated_bulk_requests,
            },
            "free_disk_bytes": self.free_disk_bytes,
            "outcome": self.outcome.value,
            "passed": self.passed,
            "minimum_request_interval_seconds": self.minimum_request_interval_seconds,
            "progress_snapshot_available": self.progress_snapshot_available,
            "request_count": self.request_count,
            "required_free_disk_bytes": self.required_free_disk_bytes,
            "response_bytes": self.response_bytes,
            "schema_version": 4,
            "started_at": self.started_at.value.isoformat().replace("+00:00", "Z"),
        }
        if self.failure_diagnostic is not None:
            value["probe_failure_class"] = probe_failure_class_literal(
                self.failure_diagnostic.failure_class
            )
            value["http_status"] = self.failure_diagnostic.http_status
            value["probe_failure_phase"] = (
                None
                if self.failure_diagnostic.phase is None
                else probe_failure_phase_literal(self.failure_diagnostic.phase)
            )
        return value


class AvailabilityProbeFailure(RuntimeError):
    """The frozen horizon or provider evidence is unsafe or incomplete."""


class MassiveAvailabilityProbe:
    """Run the mandatory gate through a provider-neutral semantic application port."""

    def __init__(
        self,
        client: PrivateAvailabilityProbePort,
        *,
        private_root: Path,
        budget: AcquisitionBudget | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        if budget is not None and type(budget) is not AcquisitionBudget:
            raise TypeError("budget must be an exact AcquisitionBudget")
        self._client = client
        self._private_root = private_root
        self._budget = budget if budget is not None else AcquisitionBudget()
        self._now = now if now is not None else lambda: datetime.now(UTC)

    def _frozen_horizon(self) -> tuple[UtcTimestamp, tuple[XnysSession, ...]]:
        started_at = UtcTimestamp(self._now())
        sessions = completed_xnys_sessions(started_at.value)
        if len(sessions) != 500 or tuple(item.index for item in sessions) != tuple(range(500)):
            raise AvailabilityProbeFailure("local calendar did not produce exactly 500 sessions")
        self._client.persist_probe_horizon(
            FrozenProbeHorizon(self._client.generation_id, CALENDAR_VERSION, started_at, sessions)
        )
        return started_at, sessions

    def run(self) -> AvailabilityProbeReport:
        with self._client.exclusive_bundle():
            return self._run_locked()

    def _run_locked(self) -> AvailabilityProbeReport:
        started_at, sessions = self._frozen_horizon()
        checks_by_category: dict[ProbeCheckCategory, ProviderProbeCheck] = {}
        blocker: str | None = None
        failure_diagnostic: ProbeFailureDiagnostic | None = None
        artifact_count: int | None = 0
        artifact_manifest_sha256: str | None = sha256(b"[]").hexdigest()
        progress_snapshot_available = True
        estimated_requests = 0
        estimated_bytes = 0
        minimum_request_interval_seconds = self._client.minimum_request_interval_seconds
        estimated_duration_seconds = 0
        request_count: int | None = self._client.network_requests
        response_bytes: int | None = self._client.network_bytes
        elapsed_seconds: float | None = self._client.elapsed_seconds
        try:
            free_bytes = shutil.disk_usage(self._private_root).free
            required_free = self._budget.required_free_bytes(self._budget.maximum_raw_bytes)
            if free_bytes < required_free:
                raise AvailabilityProbeFailure(
                    "private disk is below the pre-provider operational reserve"
                )
            provider = self._client.probe_availability(sessions, self._budget)
            artifact_count = provider.artifact_count
            artifact_manifest_sha256 = provider.artifact_manifest_sha256
            estimated_requests = provider.estimated_bulk_requests
            estimated_bytes = provider.estimated_bulk_raw_bytes
            request_count = provider.request_count
            response_bytes = provider.response_bytes
            elapsed_seconds = provider.elapsed_seconds
            checks_by_category.update((item.category, item) for item in provider.checks)
            self._enforce_probe_caps(request_count, response_bytes, elapsed_seconds)
            free_bytes = shutil.disk_usage(self._private_root).free
            required_free = self._budget.required_free_bytes(estimated_bytes)
            projected_requests = request_count + estimated_requests
            projected_bytes = response_bytes + estimated_bytes
            estimated_duration_seconds = self._budget.estimated_duration_seconds(
                estimated_requests,
                minimum_request_interval_seconds,
                estimated_raw_bytes=estimated_bytes,
                existing_requests=request_count,
                existing_raw_bytes=response_bytes,
            )
            projected_duration = elapsed_seconds + estimated_duration_seconds
            estimates_pass = (
                projected_requests <= self._budget.maximum_requests
                and projected_bytes <= self._budget.maximum_raw_bytes
                and projected_duration <= self._budget.maximum_duration_seconds
                and free_bytes >= required_free
            )
            checks_by_category[ProbeCheckCategory.REQUEST_BYTE_TIME_DISK_ESTIMATES] = (
                ProviderProbeCheck(
                    ProbeCheckCategory.REQUEST_BYTE_TIME_DISK_ESTIMATES,
                    estimates_pass,
                    (
                        f"current plus bulk projects {projected_requests} requests, "
                        f"{projected_bytes} bytes, {math.ceil(projected_duration)} seconds; free "
                        f"{free_bytes}, required {required_free}"
                    ),
                )
            )
            if not estimates_pass:
                blocker = "bulk estimate violates a request, byte, duration, or disk cap"
        except Exception:
            blocker = "mandatory same-generation probe failed closed"
            try:
                progress = self._client.probe_progress(sessions)
            except Exception:
                artifact_count = None
                artifact_manifest_sha256 = None
                request_count = None
                response_bytes = None
                elapsed_seconds = None
                progress_snapshot_available = False
                try:
                    durable_diagnostic = self._client.probe_failure_diagnostic()
                except Exception:
                    pass
                else:
                    if type(durable_diagnostic) is ProbeFailureDiagnostic:
                        failure_diagnostic = durable_diagnostic
            else:
                failure_diagnostic = progress.failure_diagnostic
                artifact_count = progress.artifact_count
                artifact_manifest_sha256 = progress.artifact_manifest_sha256
                request_count = progress.request_count
                response_bytes = progress.response_bytes
                elapsed_seconds = progress.elapsed_seconds
            free_bytes = shutil.disk_usage(self._private_root).free
            required_free = self._budget.required_free_bytes(self._budget.maximum_raw_bytes)
            for category in PROVIDER_PROBE_CATEGORIES:
                checks_by_category.setdefault(
                    category,
                    ProviderProbeCheck(
                        category,
                        False,
                        f"not established because the provider probe blocked: {blocker}",
                    ),
                )
            checks_by_category[ProbeCheckCategory.REQUEST_BYTE_TIME_DISK_ESTIMATES] = (
                ProviderProbeCheck(
                    ProbeCheckCategory.REQUEST_BYTE_TIME_DISK_ESTIMATES,
                    False,
                    f"not established because the provider probe blocked: {blocker}",
                )
            )

        completed_at = UtcTimestamp(self._now())
        checks = tuple(checks_by_category[category] for category in REQUIRED_PROBE_CATEGORIES)
        pass_state = blocker is None and all(check.passed for check in checks)
        if not pass_state and failure_diagnostic is None:
            failure_diagnostic = ProbeFailureDiagnostic.unknown()
        report = AvailabilityProbeReport(
            AvailabilityProbeStatus.PASS if pass_state else AvailabilityProbeStatus.BLOCKER,
            started_at,
            completed_at,
            CALENDAR_VERSION,
            sessions[0].session_date,
            sessions[-1].session_date,
            checks,
            request_count,
            response_bytes,
            math.ceil(elapsed_seconds) if elapsed_seconds is not None else None,
            minimum_request_interval_seconds,
            estimated_requests,
            estimated_bytes,
            estimated_duration_seconds,
            free_bytes,
            required_free,
            artifact_count,
            artifact_manifest_sha256,
            progress_snapshot_available,
            (
                "not applicable; the Basic probe passed and no purchase is authorized"
                if pass_state
                else "not established from the API evidence; do not upgrade"
            ),
            blocker,
            failure_diagnostic,
        )
        if pass_state:
            try:
                self._client.persist_probe_report(PrivateProbeReport.from_value(report.as_dict()))
            except BaseException:
                self._client.abort_generation()
                raise
        else:
            self._client.abort_generation()
        return report

    def _enforce_probe_caps(
        self, request_count: int, response_bytes: int, elapsed_seconds: float
    ) -> None:
        if request_count > self._budget.maximum_requests:
            raise AvailabilityProbeFailure("availability probe exceeded 500 requests")
        if response_bytes > self._budget.maximum_raw_bytes:
            raise AvailabilityProbeFailure("availability probe exceeded 5 GiB of raw responses")
        if elapsed_seconds > self._budget.maximum_duration_seconds:
            raise AvailabilityProbeFailure("availability probe exceeded three hours")
