"""Offline concrete Massive-to-LEAN empirical wiring regression."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from typing import Self
from urllib.parse import parse_qsl, unquote, urlsplit
from urllib.request import Request

import pytest

from ai_trading_lab.adapters.massive import (
    _SPY_BENCHMARK_DETAIL_LABEL,
    MassiveHttpsClient,
    _CompletedProbe,
    _probe_artifact_order,
)
from ai_trading_lab.adapters.massive_empirical import (
    _MassiveEmpiricalBase,
    compose_massive_empirical_run,
)
from ai_trading_lab.adapters.massive_membership import (
    dated_spy_benchmark_request,
    dated_xnys_common_stock_membership_request,
)
from ai_trading_lab.adapters.research_engines.lean import RealDataLeanValidationEngine
from ai_trading_lab.application.ports.market_data_acquisition import HistoricalDataRequest
from ai_trading_lab.application.ports.real_data_probe import (
    PROVIDER_PROBE_CATEGORIES,
    FrozenProbeHorizon,
    PrivateProbeReport,
    ProviderProbeCheck,
    ProviderProbeEvidence,
)
from ai_trading_lab.domain.real_data_validation import (
    CALENDAR_VERSION,
    AcquisitionBudget,
    PrivateCorporateActionSource,
    RawArtifactIdentity,
    XnysSession,
    completed_xnys_sessions,
    minute_sample_xnys_sessions,
)
from ai_trading_lab.domain.real_data_validation_evidence import (
    LOCAL_OPERATIONAL_BENCHMARK_GUARDED_WRITE_CEILING,
    LOCAL_OPERATIONAL_BENCHMARK_TARGET_FILES,
    LOCAL_OPERATIONAL_GUARDED_WRITES_PER_REQUEST,
    LOCAL_OPERATIONAL_TARGET_FILES_PER_REQUEST,
    _acquisition_duration_breakdown,
    _growth_aware_metadata_checks,
)
from ai_trading_lab.domain.temporal import UtcTimestamp

_MINUTE_PATH = re.compile(
    r"/v2/aggs/ticker/(?P<ticker>[A-Z0-9.-]+)/range/1/minute/"
    r"(?P<first>\d{4}-\d{2}-\d{2})/(?P<last>\d{4}-\d{2}-\d{2})\Z"
)
_SCHEMA_12_SYNTHETIC_ROUTE_GUARDED_WRITES = 2_196


class _Clock:
    def __init__(self) -> None:
        self.value = 0.0

    def monotonic(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += seconds


class _Response:
    status = 200
    headers: Mapping[str, str] = {"Content-Type": "application/json; charset=utf-8"}

    def __init__(self, url: str, body: bytes) -> None:
        self._url = url
        self._body = body
        self._position = 0

    def read(self, amount: int = -1) -> bytes:
        length = len(self._body) - self._position if amount < 0 else amount
        result = self._body[self._position : self._position + length]
        self._position += len(result)
        return result

    def read1(self, amount: int = -1) -> bytes:
        return self.read(amount)

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: object | None,
    ) -> bool | None:
        return None


def _valid_figis(count: int) -> tuple[str, ...]:
    values: list[str] = []
    candidate = 0
    while len(values) < count:
        stem = f"BBG{candidate:08d}"
        for check_digit in range(10):
            value = f"{stem}{check_digit}"
            if MassiveHttpsClient._valid_composite_figi(value):
                values.append(value)
                break
        candidate += 1
    return tuple(values)


class _SyntheticMassive:
    """Exact fixed-host response source; it owns no socket or external dependency."""

    def __init__(self, sessions: tuple[XnysSession, ...]) -> None:
        common_tickers = tuple(f"T{index:02d}" for index in range(50))
        figis = _valid_figis(len(common_tickers) + 1)
        self.common_identity_by_ticker = dict(zip(common_tickers, figis[:-1], strict=True))
        self.spy_stable_id = figis[-1]
        self.identity_by_ticker = {**self.common_identity_by_ticker, "SPY": self.spy_stable_id}
        self.sessions = sessions
        self.index_by_date = {value.session_date.isoformat(): value.index for value in sessions}
        self.requests: list[str] = []

    @staticmethod
    def _json(value: object) -> bytes:
        return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
            "ascii"
        )

    def _price(self, ticker: str, session_index: int) -> int:
        if ticker == "SPY":
            return 1000 + session_index
        return 100 + int(ticker[1:]) + session_index

    def _membership(self, request_id: str) -> bytes:
        results = [
            {
                "active": True,
                "composite_figi": stable_id,
                "primary_exchange": "XNYS",
                "ticker": ticker,
                "type": "CS",
            }
            for ticker, stable_id in sorted(self.common_identity_by_ticker.items())
        ]
        return self._json(
            {"count": len(results), "request_id": request_id, "results": results, "status": "OK"}
        )

    def _grouped(self, request_id: str, session_date: str) -> bytes:
        index = self.index_by_date[session_date]
        timestamp = int(self.sessions[index].opens_at.value.timestamp() * 1000)
        results = [
            {
                "T": ticker,
                "c": self._price(ticker, index),
                "t": timestamp,
                "v": 200_000,
            }
            for ticker in sorted(self.identity_by_ticker)
        ]
        return self._json(
            {
                "adjusted": False,
                "count": len(results),
                "queryCount": len(results),
                "request_id": request_id,
                "results": results,
                "resultsCount": len(results),
                "status": "OK",
            }
        )

    def _minutes(self, request_id: str, ticker: str, first: str, last: str) -> bytes:
        first_index = self.index_by_date[first]
        last_index = self.index_by_date[last]
        results = []
        for session in self.sessions[first_index : last_index + 1]:
            price = self._price(ticker, session.index)
            results.append(
                {
                    "c": price,
                    "h": price,
                    "l": price,
                    "o": price,
                    "t": int(session.opens_at.value.timestamp() * 1000),
                    "v": 200_000,
                }
            )
        return self._json(
            {
                "adjusted": False,
                "count": len(results),
                "queryCount": len(results),
                "request_id": request_id,
                "results": results,
                "resultsCount": len(results),
                "status": "OK",
                "ticker": ticker,
            }
        )

    def open(self, request: Request, timeout: float | None = None) -> _Response:
        del timeout
        url = request.full_url
        self.requests.append(url)
        parsed = urlsplit(url)
        path = unquote(parsed.path)
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        request_id = sha256(url.encode("ascii")).hexdigest()
        if path == "/v3/reference/tickers/SPY":
            assert query == {"date": self.sessions[0].session_date.isoformat()}
            body = self._json(
                {
                    "request_id": request_id,
                    "results": {
                        "active": True,
                        "composite_figi": self.spy_stable_id,
                        "primary_exchange": "ARCX",
                        "ticker": "SPY",
                        "type": "ETF",
                    },
                    "status": "OK",
                }
            )
        elif path == "/v3/reference/tickers":
            assert query.get("date") == self.sessions[0].session_date.isoformat()
            body = self._membership(request_id)
        elif path.startswith("/v2/aggs/grouped/locale/us/market/stocks/"):
            body = self._grouped(request_id, path.rsplit("/", 1)[-1])
        elif (minute := _MINUTE_PATH.fullmatch(path)) is not None:
            body = self._minutes(
                request_id,
                minute.group("ticker"),
                minute.group("first"),
                minute.group("last"),
            )
        elif path == "/v3/reference/splits":
            body = self._json({"count": 0, "request_id": request_id, "results": [], "status": "OK"})
        elif path == "/v3/reference/dividends":
            body = self._json(
                {
                    "count": 1,
                    "request_id": request_id,
                    "results": [
                        {
                            "cash_amount": "EXACT_DECIMAL_0_25",
                            "currency": "USD",
                            "ex_dividend_date": self.sessions[450].session_date.isoformat(),
                            "id": "synthetic-dividend-t49-session-450",
                            "ticker": "T49",
                        }
                    ],
                    "status": "OK",
                }
            )
            body = body.replace(b'"EXACT_DECIMAL_0_25"', b"0.25")
        elif path.endswith("/events"):
            composite_figi = path.split("/")[-2]
            body = self._json(
                {
                    "request_id": request_id,
                    "results": {
                        "cik": "0000000001",
                        "composite_figi": composite_figi,
                        "events": [],
                        "name": "Synthetic issuer",
                    },
                    "status": "OK",
                }
            )
        else:
            raise AssertionError(f"unexpected synthetic request path: {path}")
        return _Response(url, body)


def _install_synthetic_probe(
    client: MassiveHttpsClient,
    horizon: FrozenProbeHorizon,
) -> _CompletedProbe:
    client.persist_probe_horizon(horizon)
    session0 = horizon.sessions[0].session_date.isoformat()
    last = horizon.sessions[-1].session_date.isoformat()
    sample = minute_sample_xnys_sessions(horizon.sessions)
    membership_request = dated_xnys_common_stock_membership_request(
        horizon.sessions[0].session_date
    )
    spy_request = dated_spy_benchmark_request(horizon.sessions[0].session_date)
    membership_figis = _valid_figis(51)
    membership_rows = [
        {
            "active": True,
            "composite_figi": membership_figis[index],
            "primary_exchange": "XNYS",
            "ticker": f"T{index:02d}",
            "type": "CS",
        }
        for index in range(50)
    ]
    inactive_records = [
        {
            "active": False,
            "cik": f"SYNTHETIC-CIK-{index}",
            "composite_figi": (
                "BBG000000016",
                "BBG000000025",
                "BBG000000034",
                "BBG000000043",
                "BBG000000052",
            )[index - 1],
            "delisted_utc": f"2025-01-{10 + index:02d}T00:00:00Z",
            "name": f"Synthetic Issuer {index}",
            "primary_exchange": "XNYS",
            "share_class_figi": f"SYNTHETIC-SHARE-{index}",
            "ticker": f"SYN{index}",
            "type": "CS",
        }
        for index in range(1, 6)
    ]
    inactive_candidates = client._inactive_candidates(
        inactive_records, horizon.sessions[0].session_date, horizon.sessions[-1].session_date
    )
    inactive_details = [
        {
            "active": True,
            "cik": candidate["cik"],
            "composite_figi": candidate["composite_figi"],
            "name": candidate["name"],
            "primary_exchange": "XNYS",
            "share_class_figi": candidate["share_class_figi"],
            "ticker": candidate["ticker"],
            "type": "CS",
        }
        for candidate in inactive_candidates
    ]
    inactive_details[0]["composite_figi"] = "BBG000000061"
    ticker_event_witness: dict[str, object] = {
        "active": True,
        "composite_figi": "BBG000000016",
        "primary_exchange": "XNYS",
        "ticker": "XYZ",
        "type": "CS",
    }
    requests = [
        HistoricalDataRequest(
            f"/v2/aggs/grouped/locale/us/market/stocks/{last}",
            (("adjusted", "false"), ("include_otc", "false")),
        ),
        membership_request,
        spy_request,
        HistoricalDataRequest(
            "/v3/reference/tickers",
            (
                ("active", "false"),
                ("exchange", "XNYS"),
                ("limit", "1000"),
                ("market", "stocks"),
                ("order", "desc"),
                ("sort", "ticker"),
                ("type", "CS"),
            ),
        ),
        *(
            HistoricalDataRequest(
                f"/v3/reference/tickers/{candidate['ticker']}", (("date", session0),)
            )
            for candidate in inactive_candidates
        ),
        *(
            HistoricalDataRequest(
                (
                    f"/v2/aggs/ticker/{ticker}/range/1/minute/"
                    f"{sample[0].session_date}/{sample[-1].session_date}"
                ),
                (("adjusted", "false"), ("limit", "50000"), ("sort", "asc")),
            )
            for ticker in ("IBM", "JPM", "KO")
        ),
        HistoricalDataRequest(
            "/v3/reference/splits",
            (
                ("execution_date.gte", session0),
                ("execution_date.lte", last),
                ("limit", "10"),
                ("order", "asc"),
                ("sort", "execution_date"),
            ),
        ),
        HistoricalDataRequest(
            "/v3/reference/dividends",
            (
                ("ex_dividend_date.gte", session0),
                ("ex_dividend_date.lte", last),
                ("limit", "10"),
                ("order", "asc"),
                ("sort", "ex_dividend_date"),
            ),
        ),
        client._ticker_event_witness_detail_request(horizon.sessions),
        client._ticker_events_request(ticker_event_witness),
    ]
    probe_artifact_order = _probe_artifact_order(1)
    assert len(requests) == len(probe_artifact_order)
    bodies: dict[str, object] = {
        "dated_xnys_membership_page_1": {
            "count": len(membership_rows),
            "results": membership_rows,
            "status": "OK",
        },
        _SPY_BENCHMARK_DETAIL_LABEL: {
            "results": {
                "active": True,
                "composite_figi": membership_figis[-1],
                "primary_exchange": "ARCX",
                "ticker": "SPY",
                "type": "ETF",
            },
            "status": "OK",
        },
        "inactive_xnys_common_stocks": {"results": inactive_candidates},
        **{
            label: {"results": detail}
            for label, detail in zip(probe_artifact_order[4:9], inactive_details, strict=True)
        },
        "ticker_event_witness_detail": {"results": ticker_event_witness},
        "ticker_events_sample": {
            "results": {
                "cik": "0001512673",
                "composite_figi": ticker_event_witness["composite_figi"],
                "events": [
                    {
                        "date": "2015-11-19",
                        "ticker_change": {"ticker": "SQ"},
                        "type": "ticker_change",
                    },
                    {
                        "date": "2025-01-21",
                        "ticker_change": {"ticker": "XYZ"},
                        "type": "ticker_change",
                    },
                ],
                "name": "Synthetic witness issuer",
            }
        },
    }
    checkpoint = client._provider_checkpoint(client._probe_bundle_id(horizon.sessions))
    stale_checkpoint_digest = str(checkpoint["state_sha256"])
    frozen = []
    with client.exclusive_bundle():
        artifacts = checkpoint["artifacts"]
        assert type(artifacts) is dict
        for label, request in zip(probe_artifact_order, requests, strict=True):
            payload = client._freeze(
                request,
                json.dumps(bodies.get(label, {"results": []}), separators=(",", ":")).encode(
                    "ascii"
                ),
                200,
            )
            artifacts[label] = payload.artifact.as_dict()
            frozen.append(payload.artifact)
        checkpoint = client._write_provider_checkpoint(checkpoint)
    assert checkpoint["state_sha256"] != stale_checkpoint_digest
    budget = AcquisitionBudget()
    # This helper exercises checkpoint mechanics with the historical pre-V5 fixture. The current
    # V5 production estimator is covered directly by test_massive.py and projects 393 requests.
    estimated_requests = 342
    estimated_bytes = 128 * 1024**2
    evidence = ProviderProbeEvidence(
        tuple(
            ProviderProbeCheck(category, True, f"{category.value} exact synthetic evidence")
            for category in PROVIDER_PROBE_CATEGORIES
        ),
        16,
        sha256(
            json.dumps(
                [artifact.as_dict() for artifact in frozen],
                ensure_ascii=True,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("ascii")
        ).hexdigest(),
        estimated_requests,
        estimated_bytes,
        16,
        999,
        25.0,
    )
    checkpoint_digest = str(checkpoint["state_sha256"])
    assert checkpoint_digest != stale_checkpoint_digest
    completion = _CompletedProbe(
        client.generation_id,
        client._probe_bundle_id(horizon.sessions),
        horizon.state_sha256,
        checkpoint_digest,
        evidence,
        budget,
    )
    client._completed_probe = completion
    client._network_requests = evidence.request_count
    client._network_bytes = evidence.response_bytes
    estimated_duration = budget.estimated_duration_seconds(
        estimated_requests,
        12.5,
        estimated_raw_bytes=estimated_bytes,
        existing_requests=evidence.request_count,
        existing_raw_bytes=evidence.response_bytes,
    )
    assert 0 < estimated_duration < budget.maximum_duration_seconds
    assert 25 + estimated_duration <= budget.maximum_duration_seconds
    required_free = budget.required_free_bytes(estimated_bytes)
    free_disk = 10**12
    report = PrivateProbeReport.from_value(
        {
            "artifact_count": evidence.artifact_count,
            "artifact_manifest_sha256": evidence.artifact_manifest_sha256,
            "blocker": None,
            "calendar": {
                "first_session": horizon.sessions[0].session_date.isoformat(),
                "last_session": horizon.sessions[-1].session_date.isoformat(),
                "session_count": 500,
                "version": CALENDAR_VERSION,
            },
            "checks": [
                *(item.as_dict() for item in evidence.checks),
                {
                    "evidence": (
                        f"current plus bulk projects {16 + estimated_requests} requests, "
                        f"{999 + estimated_bytes} bytes, "
                        f"{25 + estimated_duration} seconds; free {free_disk}, "
                        f"required {required_free}"
                    ),
                    "name": "request_byte_time_disk_estimates",
                    "passed": True,
                },
            ],
            "cheapest_paid_tier_fix": (
                "not applicable; the Basic probe passed and no purchase is authorized"
            ),
            "completed_at": "2026-08-20T23:01:00Z",
            "elapsed_seconds": 25,
            "estimated_bulk": {
                "duration_seconds": estimated_duration,
                "raw_bytes": estimated_bytes,
                "requests": estimated_requests,
            },
            "free_disk_bytes": free_disk,
            "minimum_request_interval_seconds": 12.5,
            "outcome": "PASS",
            "passed": True,
            "progress_snapshot_available": True,
            "request_count": 16,
            "required_free_disk_bytes": required_free,
            "response_bytes": 999,
            "schema_version": 4,
            "started_at": "2026-08-20T23:00:00Z",
        }
    )
    with client.exclusive_bundle():
        client._persist_metrics()
        client.persist_probe_report(report)
    return completion


def test_synthetic_probe_installer_uses_committed_detached_checkpoint(tmp_path: Path) -> None:
    started = datetime(2026, 8, 20, 23, tzinfo=UTC)
    sessions = completed_xnys_sessions(started)
    private = tmp_path / "private"
    repository = tmp_path / "repository"
    private.mkdir()
    repository.mkdir()
    clock = _Clock()
    client = MassiveHttpsClient(
        api_key="synthetic-route-secret",
        private_root=private,
        repository_root=repository,
        opener=_SyntheticMassive(sessions),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=lambda: started,
    )
    horizon = FrozenProbeHorizon(
        client.generation_id,
        CALENDAR_VERSION,
        UtcTimestamp(started),
        sessions,
    )

    completion = _install_synthetic_probe(client, horizon)
    committed = client.read_private_json("probe/provider-checkpoint.json")

    assert type(committed) is dict
    assert completion.checkpoint_sha256 == committed["state_sha256"]


def test_synthetic_dividend_fixture_uses_an_exact_json_number() -> None:
    sessions = completed_xnys_sessions(datetime(2026, 8, 20, 23, tzinfo=UTC))
    source = _SyntheticMassive(sessions)
    response = source.open(Request("https://api.massive.com/v3/reference/dividends"))
    body = response.read()
    decoded = json.loads(body, parse_float=Decimal)

    assert b'"cash_amount":0.25' in body
    assert decoded["results"][0]["cash_amount"] == Decimal("0.25")


@pytest.mark.skipif(
    os.environ.get("M7_V5_DURABLE_WRITE_BENCHMARK") != "1",
    reason="set M7_V5_DURABLE_WRITE_BENCHMARK=1 for the 393-request durable-write benchmark",
)
def test_v5_scale_guarded_publication_stays_inside_growth_aware_envelope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise real guarded persistence at V5 request scale without provider or LEAN access."""
    existing_requests = 17
    estimated_requests = 393
    started = datetime(2026, 8, 20, 23, tzinfo=UTC)
    sessions = completed_xnys_sessions(started)
    source = _SyntheticMassive(sessions)
    private = tmp_path / "private"
    repository = tmp_path / "repository"
    private.mkdir()
    repository.mkdir()
    clock = _Clock()
    client = MassiveHttpsClient(
        api_key="synthetic-v5-benchmark-secret",
        private_root=private,
        repository_root=repository,
        opener=source,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=lambda: started,
    )

    requests = tuple(
        HistoricalDataRequest(
            "/v3/reference/tickers",
            (
                ("cursor", f"offline-v5-{request_number:04d}"),
                ("date", sessions[0].session_date.isoformat()),
            ),
        )
        for request_number in range(existing_requests + estimated_requests)
    )
    for request in requests[:existing_requests]:
        client.acquire(request)

    with client.exclusive_bundle():
        initial_control = client._read_authority_control_direct()
        assert initial_control is not None
        initial_target_count = len(client._authority_state_files())
    assert initial_target_count <= 16 + existing_requests * 4

    original_publish = client._publish_guarded_authority
    original_read_receipts = client._read_verified_authority_receipt_chain
    original_verify_target = client._verify_authority_receipt_target
    active_target: str | None = None
    guarded_writes = 0
    cumulative_target_metadata_activity = 0
    unchanged_target_body_verifications: list[str] = []

    def reject_hot_receipt_reconstruction(
        *, expected_count: int, expected_head_sha256: str
    ) -> tuple[object, ...]:
        del expected_count, expected_head_sha256
        raise AssertionError("hot guarded publication reconstructed receipt history")

    def track_target_body_verification(relative: str, receipt: object) -> object:
        cached_fingerprint = client._verified_authority_targets.get(relative)
        live_fingerprint = client._authority_target_fingerprint(relative)
        if relative != active_target and cached_fingerprint == live_fingerprint:
            unchanged_target_body_verifications.append(relative)
        return original_verify_target(relative, receipt)  # type: ignore[arg-type]

    def track_guarded_publication(
        target: Path,
        content: bytes,
        *,
        immutable: bool,
        request_id: str,
        semantic_label: str,
        sequence: int,
    ) -> None:
        nonlocal active_target
        active_target = target.relative_to(client._private_root).as_posix()
        try:
            original_publish(
                target,
                content,
                immutable=immutable,
                request_id=request_id,
                semantic_label=semantic_label,
                sequence=sequence,
            )
        finally:
            active_target = None

    monkeypatch.setattr(
        client, "_read_verified_authority_receipt_chain", reject_hot_receipt_reconstruction
    )
    monkeypatch.setattr(client, "_verify_authority_receipt_target", track_target_body_verification)
    monkeypatch.setattr(client, "_publish_guarded_authority", track_guarded_publication)

    benchmark_started = perf_counter()
    for request in requests[existing_requests:]:
        before_control = client._verified_authority_control
        assert before_control is not None
        client.acquire(request)
        after_control = client._verified_authority_control
        assert after_control is not None
        request_guarded_writes = after_control.receipt_count - before_control.receipt_count
        assert 0 < request_guarded_writes <= 18
        guarded_writes += request_guarded_writes
        cumulative_target_metadata_activity += request_guarded_writes * len(
            client._verified_authority_targets
        )
    hot_phase_elapsed = perf_counter() - benchmark_started

    modeled_metadata_checks = _growth_aware_metadata_checks(estimated_requests, existing_requests)
    breakdown = _acquisition_duration_breakdown(
        estimated_requests=estimated_requests,
        minimum_request_interval_seconds=12.5,
        estimated_raw_bytes=1_215_534_911,
        existing_requests=existing_requests,
        existing_raw_bytes=999,
    )
    with client.exclusive_bundle():
        final_control = client._read_authority_control_direct()
        assert final_control is not None
        complete_target_paths = client._authority_state_files()

    assert len(source.requests) == existing_requests + estimated_requests
    assert guarded_writes <= estimated_requests * 18
    assert final_control.receipt_count - initial_control.receipt_count == guarded_writes
    assert cumulative_target_metadata_activity <= modeled_metadata_checks == 6_168_528
    assert unchanged_target_body_verifications == []
    assert len(complete_target_paths) <= 16 + (existing_requests + estimated_requests) * 4
    assert hot_phase_elapsed < breakdown.metadata_local_seconds == 3_734

    reconstructed_counts: list[int] = []
    reconstructed_target_paths: list[str] = []

    def track_complete_receipt_reconstruction(
        *, expected_count: int, expected_head_sha256: str
    ) -> tuple[object, ...]:
        reconstructed_counts.append(expected_count)
        return original_read_receipts(
            expected_count=expected_count,
            expected_head_sha256=expected_head_sha256,
        )

    def track_complete_target_verification(relative: str, receipt: object) -> object:
        reconstructed_target_paths.append(relative)
        return original_verify_target(relative, receipt)  # type: ignore[arg-type]

    monkeypatch.setattr(
        client, "_read_verified_authority_receipt_chain", track_complete_receipt_reconstruction
    )
    monkeypatch.setattr(
        client, "_verify_authority_receipt_target", track_complete_target_verification
    )
    client._verified_authority_targets.clear()
    client._ensure_authority_guard_resolved()
    complete_elapsed = perf_counter() - benchmark_started

    assert reconstructed_counts == [final_control.receipt_count]
    assert set(reconstructed_target_paths) == complete_target_paths
    assert set(client._verified_authority_targets) == complete_target_paths
    assert complete_elapsed < breakdown.metadata_local_seconds == 3_734
    assert all(url.startswith("https://api.massive.com/") for url in source.requests)
    print(
        json.dumps(
            {
                "bulk_requests": estimated_requests,
                "cache_loss_verified_targets": len(reconstructed_target_paths),
                "complete_elapsed_seconds": complete_elapsed,
                "guarded_writes": guarded_writes,
                "hot_phase_elapsed_seconds": hot_phase_elapsed,
                "measured_metadata_activity": cumulative_target_metadata_activity,
                "modeled_metadata_checks": modeled_metadata_checks,
                "modeled_metadata_seconds": breakdown.metadata_local_seconds,
                "target_files": len(complete_target_paths),
            },
            sort_keys=True,
        )
    )


@pytest.mark.skipif(
    "LEAN_VALIDATION_DOTNET" not in os.environ,
    reason="set LEAN_VALIDATION_DOTNET to exercise the complete actual LEAN route",
)
def test_complete_concrete_offline_route_reaches_watch_through_two_actual_lean_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dotnet = Path(os.environ["LEAN_VALIDATION_DOTNET"])
    monkeypatch.setenv("PATH", f"{dotnet.parent}{os.pathsep}{os.environ['PATH']}")
    started = datetime(2026, 8, 20, 23, tzinfo=UTC)
    sessions = completed_xnys_sessions(started)
    source = _SyntheticMassive(sessions)
    private = tmp_path / "private"
    repository = tmp_path / "repository"
    private.mkdir()
    repository.mkdir()
    clock = _Clock()
    client = MassiveHttpsClient(
        api_key="synthetic-route-secret",
        private_root=private,
        repository_root=repository,
        opener=source,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=lambda: started,
    )
    horizon = FrozenProbeHorizon(
        client.generation_id,
        CALENDAR_VERSION,
        UtcTimestamp(started),
        sessions,
    )
    _install_synthetic_probe(client, horizon)
    lean_calls = 0
    action_trace: list[tuple[str, str, str, int, int]] = []
    original_execute = RealDataLeanValidationEngine.execute
    original_action_sources = _MassiveEmpiricalBase._action_sources

    def counted_execute(engine: RealDataLeanValidationEngine, case_bytes: bytes) -> bytes:
        nonlocal lean_calls
        lean_calls += 1
        return original_execute(engine, case_bytes)

    def traced_action_sources(
        adapter: _MassiveEmpiricalBase,
        stable_id: str,
        artifact: RawArtifactIdentity,
        values: list[dict[str, object]],
    ) -> tuple[PrivateCorporateActionSource, ...]:
        sources = original_action_sources(adapter, stable_id, artifact, values)
        action_trace.append(
            (artifact.semantic_label, adapter._state.stage, stable_id, len(values), len(sources))
        )
        return sources

    monkeypatch.setattr(RealDataLeanValidationEngine, "execute", counted_execute)
    monkeypatch.setattr(_MassiveEmpiricalBase, "_action_sources", traced_action_sources)

    output = compose_massive_empirical_run(client).run().as_dict()

    assert output["outcome"] == "WATCH", output
    assert output["trading_enabled"] is False
    assert output["blocker"] is None
    assert lean_calls == 2
    assert any(
        label == "selected:actions:" + stable_id
        and stage == "selected-started"
        and value_count > 0
        and source_count > 0
        for label, stage, stable_id, value_count, source_count in action_trace
    )
    assert any(
        label == "holdout:actions:" + stable_id
        and stage == "claimed"
        and value_count > 0
        and source_count > 0
        for label, stage, stable_id, value_count, source_count in action_trace
    )
    assert len(source.requests) == 126
    with client.exclusive_bundle():
        control = client._read_authority_control_direct()
        assert control is not None
        target_files = len(client._authority_state_files())
    assert control.receipt_count == _SCHEMA_12_SYNTHETIC_ROUTE_GUARDED_WRITES
    assert control.receipt_count <= LOCAL_OPERATIONAL_BENCHMARK_GUARDED_WRITE_CEILING
    assert target_files == LOCAL_OPERATIONAL_BENCHMARK_TARGET_FILES
    assert (LOCAL_OPERATIONAL_BENCHMARK_GUARDED_WRITE_CEILING + len(source.requests) - 1) // len(
        source.requests
    ) == LOCAL_OPERATIONAL_GUARDED_WRITES_PER_REQUEST
    assert (target_files + len(source.requests) - 1) // len(
        source.requests
    ) == LOCAL_OPERATIONAL_TARGET_FILES_PER_REQUEST
    client._verified_authority_targets.clear()
    client._ensure_authority_guard_resolved()
    assert all(url.startswith("https://api.massive.com/") for url in source.requests)
    serialized = json.dumps(output, sort_keys=True)
    assert "synthetic-route-secret" not in serialized
    assert str(private) not in serialized
    authority_root = private / "m7-empirical-authority-v1"
    assert any(authority_root.rglob("release/record.json"))
    assert any(authority_root.rglob("terminal/record.json"))
