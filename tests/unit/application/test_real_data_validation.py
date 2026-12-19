from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from zoneinfo import ZoneInfo

import pytest

from ai_trading_lab.application.ports.market_data_acquisition import (
    AcquiredArtifact,
)
from ai_trading_lab.application.ports.real_data_probe import (
    PROVIDER_PROBE_CATEGORIES,
    REQUIRED_PROBE_CATEGORIES,
    FrozenProbeHorizon,
    PrivateProbeReport,
    ProbeCheckCategory,
    ProbeFailureClass,
    ProbeFailureDiagnostic,
    ProbeFailurePhase,
    ProviderProbeCheck,
    ProviderProbeEvidence,
    ProviderProbeProgress,
)
from ai_trading_lab.application.real_data_validation import MassiveAvailabilityProbe
from ai_trading_lab.domain.data import (
    Availability,
    ContentIdentity,
    QualityAssessment,
    QualityFinding,
    QualitySeverity,
    QualityStatus,
    RawArtifact,
    SourceReference,
)
from ai_trading_lab.domain.identifiers import ProvenanceId, RawArtifactId, SourceId
from ai_trading_lab.domain.real_data_validation import (
    PINNED_LEAN_CALENDAR_COMMIT,
    PINNED_LEAN_CALENDAR_VERSION,
    PRIVATE_DISK_RESERVE_BYTES,
    AcquisitionBudget,
    AvailabilityProbeStatus,
    XnysSession,
    completed_xnys_sessions,
    minute_sample_xnys_sessions,
)
from ai_trading_lab.domain.temporal import TimestampQuality, UtcTimestamp

_NOW = datetime(2026, 8, 19, 23, tzinfo=UTC)
_NEW_YORK = ZoneInfo("America/New_York")


@pytest.fixture(autouse=True)
def _stable_private_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep probe semantics independent of the validation host's current free space."""
    monkeypatch.setattr(
        "ai_trading_lab.application.real_data_validation.shutil.disk_usage",
        lambda _: SimpleNamespace(free=16 * 1024**3),
    )


def _passing_provider_checks() -> tuple[ProviderProbeCheck, ...]:
    return tuple(
        ProviderProbeCheck(category, True, f"{category.value} passed with synthetic evidence")
        for category in PROVIDER_PROBE_CATEGORIES
    )


class FakeProbeClient:
    def __init__(
        self,
        root: Path,
        *,
        blocker: str | None = None,
        private: dict[str, object] | None = None,
        mutate_after_snapshot: bool = False,
        minimum_request_interval_seconds: float = 12.5,
        monotonic_elapsed_seconds: float | None = None,
        probe_request_count: int = 11,
        probe_response_bytes: int | None = None,
        estimated_bulk_requests: int = 290,
        estimated_bulk_raw_bytes: int = 128 * 1024**2,
        failure_diagnostic: ProbeFailureDiagnostic | None = None,
    ) -> None:
        self.root = root
        self.blocker = blocker
        self._private = private if private is not None else {}
        self._mutate_after_snapshot = mutate_after_snapshot
        self._minimum_request_interval_seconds = minimum_request_interval_seconds
        self._monotonic_elapsed_seconds = monotonic_elapsed_seconds
        self._probe_request_count = probe_request_count
        self._probe_response_bytes = probe_response_bytes
        self._estimated_bulk_requests = estimated_bulk_requests
        self._estimated_bulk_raw_bytes = estimated_bulk_raw_bytes
        self._failure_diagnostic = (
            failure_diagnostic
            if failure_diagnostic is not None
            else ProbeFailureDiagnostic.unknown()
        )
        self._request_count = 0
        self._byte_count = 0
        self._progress_artifacts: tuple[AcquiredArtifact, ...] = ()
        self.probe_calls = 0
        self.bundle_entries = 0
        self._bundle_depth = 0
        self.last_sessions: tuple[XnysSession, ...] = ()
        self.last_budget: AcquisitionBudget | None = None
        self.generation_aborted = False
        self.diagnostic_calls = 0

    @property
    def generation_id(self) -> str:
        return "0" * 32

    @property
    def network_requests(self) -> int:
        return self._request_count

    @property
    def network_bytes(self) -> int:
        return self._byte_count

    @property
    def elapsed_seconds(self) -> float:
        if self._monotonic_elapsed_seconds is not None:
            return self._monotonic_elapsed_seconds
        return self._request_count * self._minimum_request_interval_seconds

    @property
    def minimum_request_interval_seconds(self) -> float:
        return self._minimum_request_interval_seconds

    @contextmanager
    def exclusive_bundle(self) -> Iterator[None]:
        self.bundle_entries += 1
        self._bundle_depth += 1
        try:
            yield
        finally:
            self._bundle_depth -= 1

    def persist_probe_horizon(self, horizon: FrozenProbeHorizon) -> None:
        assert self._bundle_depth > 0
        value = horizon.as_dict()
        self._private["probe/horizon.json"] = value

    def persist_probe_report(self, report: PrivateProbeReport) -> None:
        assert self._bundle_depth > 0
        summary = json.loads(report.canonical_json)
        assert type(summary) is dict
        sequence = summary.get("request_count")
        assert type(sequence) is int
        self._private["final-summary.json"] = {
            "generation_id": self.generation_id,
            "request_id": report.report_sha256,
            "schema_version": 1,
            "semantic_label": "final_probe_summary",
            "sequence": sequence,
            "summary": summary,
            "summary_sha256": report.report_sha256,
            "target_path": "final-summary.json",
        }

    def abort_generation(self) -> None:
        assert self._bundle_depth > 0
        self.generation_aborted = True

    def probe_availability(
        self, sessions: tuple[XnysSession, ...], budget: AcquisitionBudget
    ) -> ProviderProbeEvidence:
        assert self._bundle_depth > 0
        self.probe_calls += 1
        self.last_sessions = sessions
        self.last_budget = budget
        if self.blocker is not None:
            raise RuntimeError(self.blocker)
        artifacts = tuple(self._artifact(index) for index in range(11))
        self._progress_artifacts = artifacts
        self._request_count += self._probe_request_count
        self._byte_count += (
            sum(value.byte_length for value in artifacts)
            if self._probe_response_bytes is None
            else self._probe_response_bytes
        )
        evidence = ProviderProbeEvidence(
            _passing_provider_checks(),
            len(artifacts),
            sha256(str(tuple(value.request_id for value in artifacts)).encode("ascii")).hexdigest(),
            self._estimated_bulk_requests,
            self._estimated_bulk_raw_bytes,
            self._request_count,
            self._byte_count,
            self.elapsed_seconds,
        )
        if self._mutate_after_snapshot:
            self._request_count += 1000
            self._byte_count += 1000
        return evidence

    def probe_progress(self, sessions: tuple[XnysSession, ...]) -> ProviderProbeProgress:
        assert self._bundle_depth > 0
        assert len(sessions) == 500
        manifest = json.dumps(
            [artifact.as_dict() for artifact in self._progress_artifacts],
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        return ProviderProbeProgress(
            len(self._progress_artifacts),
            sha256(manifest).hexdigest(),
            self._request_count,
            self._byte_count,
            self.elapsed_seconds,
            self._failure_diagnostic,
        )

    def probe_failure_diagnostic(self) -> ProbeFailureDiagnostic:
        assert self._bundle_depth > 0
        self.diagnostic_calls += 1
        return self._failure_diagnostic

    def write_private_json(self, relative_path: str, value: object, *, replace: bool) -> Path:
        if not replace and relative_path in self._private:
            assert self._private[relative_path] == value
        self._private[relative_path] = value
        return self.root / relative_path

    def read_private_json(self, relative_path: str) -> object | None:
        return self._private.get(relative_path)

    @staticmethod
    def _artifact(index: int) -> AcquiredArtifact:
        body = f"artifact-{index}".encode()
        digest = sha256(body).hexdigest()
        request_id = sha256(f"request-{index}".encode()).hexdigest()
        at = UtcTimestamp(_NOW)
        raw = RawArtifact(
            RawArtifactId(f"{request_id}:{digest}"),
            ProvenanceId(f"synthetic:{request_id}"),
            SourceReference(SourceId("synthetic"), f"synthetic://artifact/{index}"),
            ContentIdentity.from_bytes(body),
            Availability(at, TimestampQuality.INFERRED, at),
            at,
            QualityAssessment(
                QualityStatus.UNCERTAIN,
                (
                    QualityFinding(
                        "synthetic_test",
                        QualitySeverity.WARNING,
                        "Synthetic application-port fixture.",
                    ),
                ),
            ),
            content_type="application/json",
        )
        return AcquiredArtifact(
            request_id,
            digest,
            len(body),
            f"raw/{request_id}/{digest}.json",
            at,
            200,
            raw,
        )


class PartialFailureProbeClient(FakeProbeClient):
    def probe_availability(
        self, sessions: tuple[XnysSession, ...], budget: AcquisitionBudget
    ) -> ProviderProbeEvidence:
        self.probe_calls += 1
        self.last_sessions = sessions
        self.last_budget = budget
        artifact = self._artifact(0)
        self._progress_artifacts = (artifact,)
        self._request_count = 4
        self._byte_count = 123
        raise RuntimeError("synthetic semantic failure after partial freeze")


class UnavailableProgressProbeClient(PartialFailureProbeClient):
    def probe_progress(self, sessions: tuple[XnysSession, ...]) -> ProviderProbeProgress:
        del sessions
        raise RuntimeError("synthetic corrupt checkpoint")


def test_calendar_is_exact_and_excludes_carter_closure() -> None:
    sessions = completed_xnys_sessions(_NOW)

    assert len(sessions) == 500
    assert sessions[-1].session_date == date(2026, 8, 19)
    assert date(2025, 1, 9) not in {value.session_date for value in sessions}
    assert tuple(value.index for value in sessions) == tuple(range(500))
    assert all(value.closes_at.value.tzinfo is not None for value in sessions)


def test_calendar_does_not_release_an_unfinished_session() -> None:
    before_close = datetime(2026, 8, 19, 15, 0, tzinfo=_NEW_YORK)
    sessions = completed_xnys_sessions(before_close, count=2)
    assert sessions[-1].session_date == date(2026, 8, 18)


def test_minute_sample_includes_latest_pinned_early_close_and_regular_coverage() -> None:
    sessions = completed_xnys_sessions(_NOW)
    sample = minute_sample_xnys_sessions(sessions)

    assert PINNED_LEAN_CALENDAR_VERSION == "QuantConnect.Lean-2.5.17924-market-hours-v1"
    assert PINNED_LEAN_CALENDAR_COMMIT == "5767a8f870e7d1b746b665fe7664b5d9f62c8142"
    assert {value.session_date for value in sessions if value.early_close} == {
        date(2024, 11, 29),
        date(2024, 12, 24),
        date(2025, 7, 3),
        date(2025, 11, 28),
        date(2025, 12, 24),
    }
    assert len(sample) == 5
    assert tuple(value.early_close for value in sample) == (False, False, False, False, True)
    assert sample[-1].session_date == date(2025, 12, 24)
    assert sample[-1].closes_at.value == datetime(2025, 12, 24, 18, tzinfo=UTC)
    assert all(value.closes_at.value.astimezone(_NEW_YORK).hour == 16 for value in sample[:-1])


def test_minute_sample_fails_closed_without_a_qualifying_early_close() -> None:
    sessions = completed_xnys_sessions(_NOW)
    missing = tuple(replace(value, early_close=False) for value in sessions)

    with pytest.raises(ValueError, match="no qualifying early-close"):
        minute_sample_xnys_sessions(missing)


def test_minute_sample_rejects_malformed_early_close_boundary() -> None:
    sessions = completed_xnys_sessions(_NOW)
    target = next(value for value in sessions if value.session_date == date(2025, 12, 24))
    malformed = tuple(
        replace(
            value,
            closes_at=UtcTimestamp(datetime(2025, 12, 24, 21, tzinfo=UTC)),
        )
        if value is target
        else value
        for value in sessions
    )

    with pytest.raises(ValueError, match="malformed XNYS boundaries"):
        minute_sample_xnys_sessions(malformed)


def test_budget_enforces_twice_raw_plus_reserve() -> None:
    budget = AcquisitionBudget()
    assert budget.required_free_bytes(100) == 2 * 1024**3 + 200
    assert (
        budget.estimated_duration_seconds(
            500,
            estimated_raw_bytes=budget.maximum_raw_bytes,
        )
        == 11_837
    )
    assert budget.estimated_duration_seconds(1, estimated_raw_bytes=0) == 19
    assert budget.estimated_duration_seconds(290, 60.0, estimated_raw_bytes=0) == 19_291
    with pytest.raises(ValueError, match="cannot relax"):
        AcquisitionBudget(maximum_requests=501)
    with pytest.raises(ValueError, match="cannot relax"):
        AcquisitionBudget(maximum_raw_bytes=5 * 1024**3 + 1)
    with pytest.raises(ValueError, match="cannot relax"):
        AcquisitionBudget(maximum_duration_seconds=3 * 60 * 60 + 1)
    with pytest.raises(ValueError, match="cannot weaken"):
        AcquisitionBudget(private_disk_reserve_bytes=PRIVATE_DISK_RESERVE_BYTES - 1)
    equal_boundary = AcquisitionBudget(private_disk_reserve_bytes=PRIVATE_DISK_RESERVE_BYTES)
    stricter_boundary = AcquisitionBudget(private_disk_reserve_bytes=PRIVATE_DISK_RESERVE_BYTES + 1)
    assert equal_boundary.required_free_bytes(0) == PRIVATE_DISK_RESERVE_BYTES
    assert stricter_boundary.required_free_bytes(0) == PRIVATE_DISK_RESERVE_BYTES + 1


def test_probe_projection_uses_actual_configured_request_interval(tmp_path: Path) -> None:
    report = MassiveAvailabilityProbe(
        FakeProbeClient(tmp_path, minimum_request_interval_seconds=60.0),
        private_root=tmp_path,
        now=lambda: _NOW,
    ).run()

    assert report.outcome is AvailabilityProbeStatus.BLOCKER
    assert report.minimum_request_interval_seconds == 60.0
    assert report.estimated_bulk_duration_seconds == 19_431
    assert report.blocker == "bulk estimate violates a request, byte, duration, or disk cap"


def test_probe_projection_includes_monotonic_elapsed_when_wall_is_fixed(tmp_path: Path) -> None:
    report = MassiveAvailabilityProbe(
        FakeProbeClient(tmp_path, monotonic_elapsed_seconds=2.0),
        private_root=tmp_path,
        budget=AcquisitionBudget(maximum_duration_seconds=5657),
        now=lambda: _NOW,
    ).run()

    assert report.elapsed_seconds == 2
    assert report.estimated_bulk_duration_seconds == 5656
    assert report.outcome is AvailabilityProbeStatus.BLOCKER
    assert report.blocker == "bulk estimate violates a request, byte, duration, or disk cap"
    estimate = next(
        check
        for check in report.checks
        if check.category is ProbeCheckCategory.REQUEST_BYTE_TIME_DISK_ESTIMATES
    )
    assert "5658 seconds" in estimate.evidence


def test_real_probe_metrics_use_growth_aware_guarded_write_complexity(tmp_path: Path) -> None:
    report = MassiveAvailabilityProbe(
        FakeProbeClient(
            tmp_path,
            monotonic_elapsed_seconds=214.434175,
            probe_request_count=17,
            probe_response_bytes=999,
            estimated_bulk_requests=393,
            estimated_bulk_raw_bytes=1_215_534_911,
        ),
        private_root=tmp_path,
        now=lambda: _NOW,
    ).run()

    assert report.outcome is AvailabilityProbeStatus.PASS
    assert report.request_count == 17
    assert report.response_bytes == 999
    assert report.elapsed_seconds == 215
    assert report.estimated_bulk_requests == 393
    assert report.estimated_bulk_raw_bytes == 1_215_534_911
    assert report.estimated_bulk_duration_seconds == 8_657
    assert report.blocker is None
    estimate = next(
        check
        for check in report.checks
        if check.category is ProbeCheckCategory.REQUEST_BYTE_TIME_DISK_ESTIMATES
    )
    assert estimate.passed
    assert "410 requests" in estimate.evidence
    assert "1215535910 bytes" in estimate.evidence
    assert "9911 seconds" not in estimate.evidence
    assert "8872 seconds" in estimate.evidence


def test_budget_rejects_hostile_integer_and_budget_subclasses(tmp_path: Path) -> None:
    class HostileInt(int):
        def __lt__(self, other: object) -> bool:
            return False

        def __le__(self, other: object) -> bool:
            return False

        def __gt__(self, other: object) -> bool:
            return False

    class WeakBudget(AcquisitionBudget):
        def required_free_bytes(self, estimated_raw_bytes: int) -> int:
            return 0

    with pytest.raises(TypeError, match="integer"):
        AcquisitionBudget(private_disk_reserve_bytes=HostileInt(1))
    with pytest.raises(TypeError, match="integer"):
        AcquisitionBudget(maximum_raw_bytes=HostileInt(6 * 1024**3))
    with pytest.raises(TypeError, match="exact AcquisitionBudget"):
        MassiveAvailabilityProbe(
            FakeProbeClient(tmp_path),
            private_root=tmp_path,
            budget=WeakBudget(),
            now=lambda: _NOW,
        )


def test_probe_passes_complete_synthetic_provider_evidence(tmp_path: Path) -> None:
    client = FakeProbeClient(tmp_path)
    report = MassiveAvailabilityProbe(
        client,
        private_root=tmp_path,
        now=lambda: _NOW,
    ).run()

    assert report.outcome is AvailabilityProbeStatus.PASS
    assert report.passed
    assert report.request_count == 11
    assert report.estimated_bulk_requests == 290
    assert report.estimated_bulk_duration_seconds == 5656
    assert client.last_budget == AcquisitionBudget()
    assert client.bundle_entries == 1
    assert client._bundle_depth == 0
    assert client.generation_aborted is False
    assert all(check.passed for check in report.checks)
    assert tuple(check.category for check in report.checks) == REQUIRED_PROBE_CATEGORIES
    report_sha256 = PrivateProbeReport.from_value(report.as_dict()).report_sha256
    final_summary = cast(dict[str, object], client.read_private_json("final-summary.json"))
    assert final_summary["generation_id"] == client.generation_id
    assert final_summary["request_id"] == report_sha256
    assert final_summary["semantic_label"] == "final_probe_summary"
    assert final_summary["sequence"] == 11
    assert final_summary["summary_sha256"] == report_sha256
    assert final_summary["target_path"] == "final-summary.json"
    assert cast(dict[str, object], final_summary["summary"])["passed"] is True
    horizon = cast(dict[str, object], client.read_private_json("probe/horizon.json"))
    assert len(cast(list[object], horizon["sessions"])) == 500


def test_probe_report_uses_one_atomic_provider_metrics_snapshot(tmp_path: Path) -> None:
    client = FakeProbeClient(tmp_path, mutate_after_snapshot=True)

    report = MassiveAvailabilityProbe(
        client,
        private_root=tmp_path,
        now=lambda: _NOW,
    ).run()

    assert client.network_requests == 1011
    assert report.outcome is AvailabilityProbeStatus.PASS
    assert report.request_count == 11
    assert report.response_bytes is not None
    assert report.response_bytes < client.network_bytes
    assert report.elapsed_seconds == 138


@pytest.mark.parametrize(
    "budget",
    (
        AcquisitionBudget(maximum_requests=100),
        AcquisitionBudget(maximum_raw_bytes=1024**2),
        AcquisitionBudget(maximum_duration_seconds=1000),
    ),
)
def test_probe_estimates_use_injected_budget_limits(
    tmp_path: Path, budget: AcquisitionBudget
) -> None:
    report = MassiveAvailabilityProbe(
        FakeProbeClient(tmp_path),
        private_root=tmp_path,
        budget=budget,
        now=lambda: _NOW,
    ).run()

    estimate_check = next(
        check
        for check in report.checks
        if check.category is ProbeCheckCategory.REQUEST_BYTE_TIME_DISK_ESTIMATES
    )
    assert report.outcome is AvailabilityProbeStatus.BLOCKER
    assert not estimate_check.passed
    assert report.blocker == "bulk estimate violates a request, byte, duration, or disk cap"


@pytest.mark.parametrize(
    "budget",
    (
        AcquisitionBudget(maximum_requests=300),
        AcquisitionBudget(maximum_raw_bytes=128 * 1024**2),
        AcquisitionBudget(maximum_duration_seconds=3625),
    ),
)
def test_probe_estimates_include_cumulative_probe_usage(
    tmp_path: Path, budget: AcquisitionBudget
) -> None:
    report = MassiveAvailabilityProbe(
        FakeProbeClient(tmp_path),
        private_root=tmp_path,
        budget=budget,
        now=lambda: _NOW,
    ).run()

    assert report.outcome is AvailabilityProbeStatus.BLOCKER
    assert report.blocker == "bulk estimate violates a request, byte, duration, or disk cap"


def test_probe_records_safe_blocker_without_continuing(tmp_path: Path) -> None:
    hostile = "request deadbeef failed with status 403 https://unsafe.invalid/?api_key=secret"
    client = FakeProbeClient(tmp_path, blocker=hostile)
    report = MassiveAvailabilityProbe(
        client,
        private_root=tmp_path,
        now=lambda: _NOW,
    ).run()

    assert report.outcome is AvailabilityProbeStatus.BLOCKER
    assert not report.passed
    assert report.request_count == 0
    assert tuple(check.category for check in report.checks) == REQUIRED_PROBE_CATEGORIES
    assert all(not check.passed for check in report.checks)
    assert report.cheapest_paid_tier_fix == "not established from the API evidence; do not upgrade"
    assert report.blocker == "mandatory same-generation probe failed closed"
    assert report.failure_diagnostic == ProbeFailureDiagnostic.unknown()
    assert hostile not in json.dumps(report.as_dict())


@pytest.mark.parametrize("failure_class", tuple(ProbeFailureClass))
def test_every_typed_failure_class_propagates_to_blocked_probe_report(
    tmp_path: Path, failure_class: ProbeFailureClass
) -> None:
    status = 418 if failure_class is ProbeFailureClass.PROVIDER_HTTP_STATUS_REJECTION else None
    diagnostic = ProbeFailureDiagnostic(failure_class, status)
    client = FakeProbeClient(
        tmp_path,
        blocker="hostile exception text with https://unsafe.invalid/?token=secret",
        failure_diagnostic=diagnostic,
    )

    report = MassiveAvailabilityProbe(client, private_root=tmp_path, now=lambda: _NOW).run()
    value = report.as_dict()

    assert report.outcome is AvailabilityProbeStatus.BLOCKER
    assert report.failure_diagnostic == diagnostic
    assert value["probe_failure_class"] == failure_class.value
    assert value["http_status"] == status
    assert value["probe_failure_phase"] is None
    rendered = json.dumps(value, sort_keys=True)
    assert not any(
        unsafe in rendered
        for unsafe in ("unsafe.invalid", "token=secret", "hostile exception text")
    )


@pytest.mark.parametrize(
    ("status", "expected"),
    (
        (100, 100),
        (599, 599),
        (99, None),
        (600, None),
        (True, None),
        (200.0, None),
        ("200", None),
        (None, None),
    ),
)
def test_probe_failure_diagnostic_accepts_only_exact_bounded_http_status(
    status: object, expected: int | None
) -> None:
    diagnostic = ProbeFailureDiagnostic.from_values(
        ProbeFailureClass.PROVIDER_HTTP_STATUS_REJECTION.value, status
    )

    assert diagnostic.http_status == expected


def test_checkpoint_failure_phase_propagates_as_one_closed_report_value(tmp_path: Path) -> None:
    diagnostic = ProbeFailureDiagnostic(
        ProbeFailureClass.LOCAL_ARTIFACT_PERSISTENCE_OR_INTEGRITY,
        None,
        ProbeFailurePhase.PRECOMMIT_CAS,
    )
    client = FakeProbeClient(tmp_path, blocker="private ignored", failure_diagnostic=diagnostic)

    report = MassiveAvailabilityProbe(client, private_root=tmp_path, now=lambda: _NOW).run()

    assert report.as_dict()["probe_failure_phase"] == "precommit-cas"


def test_hostile_failure_class_normalizes_without_retaining_unsafe_detail() -> None:
    hostile = "https://provider.invalid/private?api_key=secret request-id=abc headers payload"

    diagnostic = ProbeFailureDiagnostic.from_values(hostile, 500)

    assert diagnostic == ProbeFailureDiagnostic(ProbeFailureClass.UNEXPECTED_INTERNAL_FAILURE)
    assert hostile not in json.dumps(diagnostic.as_dict())


def test_failed_probe_reports_atomic_metrics_and_partial_artifact_evidence(
    tmp_path: Path,
) -> None:
    client = PartialFailureProbeClient(tmp_path)

    report = MassiveAvailabilityProbe(
        client,
        private_root=tmp_path,
        now=lambda: _NOW,
    ).run()

    artifact = client._progress_artifacts[0]
    expected_manifest = json.dumps(
        [artifact.as_dict()], ensure_ascii=True, separators=(",", ":"), sort_keys=True
    ).encode("ascii")
    assert report.outcome is AvailabilityProbeStatus.BLOCKER
    assert report.request_count == 4
    assert report.response_bytes == 123
    assert report.elapsed_seconds == 50
    assert report.artifact_count == 1
    assert report.artifact_manifest_sha256 == sha256(expected_manifest).hexdigest()
    assert report.blocker == "mandatory same-generation probe failed closed"
    assert report.failure_diagnostic == ProbeFailureDiagnostic.unknown()


def test_failed_probe_uses_explicit_nulls_when_atomic_progress_is_unavailable(
    tmp_path: Path,
) -> None:
    diagnostic = ProbeFailureDiagnostic(ProbeFailureClass.LOCAL_ARTIFACT_PERSISTENCE_OR_INTEGRITY)
    client = UnavailableProgressProbeClient(tmp_path, failure_diagnostic=diagnostic)

    report = MassiveAvailabilityProbe(
        client,
        private_root=tmp_path,
        now=lambda: _NOW,
    ).run()

    assert report.outcome is AvailabilityProbeStatus.BLOCKER
    assert report.progress_snapshot_available is False
    assert report.request_count is None
    assert report.response_bytes is None
    assert report.elapsed_seconds is None
    assert report.artifact_count is None
    assert report.artifact_manifest_sha256 is None
    assert report.blocker == "mandatory same-generation probe failed closed"
    assert report.failure_diagnostic == diagnostic
    assert client.diagnostic_calls == 1
    assert client.read_private_json("final-summary.json") is None
    assert client.generation_aborted is True


def test_probe_checks_disk_reserve_before_provider_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeProbeClient(tmp_path)
    monkeypatch.setattr(
        "ai_trading_lab.application.real_data_validation.shutil.disk_usage",
        lambda _: SimpleNamespace(free=0),
    )

    report = MassiveAvailabilityProbe(
        client,
        private_root=tmp_path,
        now=lambda: _NOW,
    ).run()

    assert report.outcome is AvailabilityProbeStatus.BLOCKER
    assert client.probe_calls == 0
    assert report.blocker == "mandatory same-generation probe failed closed"


@pytest.mark.parametrize(("offset", "expected_probe_calls"), ((-1, 0), (0, 1), (1, 1)))
def test_probe_preflight_reserves_twice_the_maximum_raw_budget_plus_two_gib(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    offset: int,
    expected_probe_calls: int,
) -> None:
    budget = AcquisitionBudget()
    floor = budget.required_free_bytes(budget.maximum_raw_bytes)
    client = FakeProbeClient(tmp_path)
    monkeypatch.setattr(
        "ai_trading_lab.application.real_data_validation.shutil.disk_usage",
        lambda _: SimpleNamespace(free=floor + offset),
    )

    report = MassiveAvailabilityProbe(
        client,
        private_root=tmp_path,
        budget=budget,
        now=lambda: _NOW,
    ).run()

    assert client.probe_calls == expected_probe_calls
    if offset < 0:
        assert report.outcome is AvailabilityProbeStatus.BLOCKER
        assert report.blocker == "mandatory same-generation probe failed closed"
    else:
        assert report.outcome is AvailabilityProbeStatus.PASS


def test_each_probe_run_creates_a_fresh_current_generation_horizon(tmp_path: Path) -> None:
    private: dict[str, object] = {}
    first = FakeProbeClient(tmp_path, blocker="first blocker", private=private)
    MassiveAvailabilityProbe(first, private_root=tmp_path, now=lambda: _NOW).run()

    later = FakeProbeClient(tmp_path, blocker="second blocker", private=private)
    MassiveAvailabilityProbe(
        later,
        private_root=tmp_path,
        now=lambda: datetime(2026, 8, 27, 23, tzinfo=UTC),
    ).run()

    frozen_dates = tuple(value.session_date for value in later.last_sessions)
    assert frozen_dates[-1] == date(2026, 8, 27)
    assert frozen_dates != tuple(value.session_date for value in first.last_sessions)
    horizon = FrozenProbeHorizon.from_dict(private["probe/horizon.json"])
    assert horizon.generation_id == later.generation_id


def test_passing_report_publication_failure_aborts_generation_before_propagation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeProbeClient(tmp_path)

    def fail_publication(_report: PrivateProbeReport) -> None:
        raise OSError("synthetic final-summary fsync ambiguity")

    monkeypatch.setattr(client, "persist_probe_report", fail_publication)
    with pytest.raises(OSError, match="fsync ambiguity"):
        MassiveAvailabilityProbe(client, private_root=tmp_path, now=lambda: _NOW).run()

    assert client.generation_aborted is True


def test_provider_probe_evidence_requires_every_category_exactly_once() -> None:
    checks = _passing_provider_checks()

    with pytest.raises(ValueError, match="every provider category"):
        ProviderProbeEvidence(
            checks[:-1],
            11,
            "0" * 64,
            290,
            128 * 1024**2,
            0,
            0,
            0.0,
        )
    with pytest.raises(ValueError, match="duplicate"):
        ProviderProbeEvidence(
            (*checks[:-1], checks[0]),
            11,
            "0" * 64,
            290,
            128 * 1024**2,
            0,
            0,
            0.0,
        )


def test_provider_probe_evidence_rejects_unknown_failed_or_evidence_free_checks() -> None:
    with pytest.raises(TypeError, match="ProbeCheckCategory"):
        ProviderProbeCheck(
            "unknown_category",  # type: ignore[arg-type]
            True,
            "synthetic evidence",
        )
    with pytest.raises(ValueError, match="non-empty"):
        ProviderProbeCheck(ProbeCheckCategory.SPLITS, True, "   ")

    checks = _passing_provider_checks()
    failed = (replace(checks[0], passed=False), *checks[1:])
    with pytest.raises(ValueError, match="failed semantic category"):
        ProviderProbeEvidence(
            failed,
            11,
            "0" * 64,
            290,
            128 * 1024**2,
            0,
            0,
            0.0,
        )
