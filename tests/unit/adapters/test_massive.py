from __future__ import annotations

import json
import math
import os
import shutil
import traceback
from base64 import b64encode
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from dataclasses import fields, replace
from datetime import UTC, date, datetime, timedelta
from email.message import Message
from hashlib import sha256
from http.client import IncompleteRead
from io import BytesIO
from multiprocessing import get_context
from pathlib import Path
from threading import Event
from time import perf_counter
from types import SimpleNamespace
from typing import Any, Self, cast
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pytest

from ai_trading_lab.adapters.massive import (
    _CHECKPOINT_SCHEMA_VERSION,
    _FAILED_PROBE_TRANSACTION_REASON,
    _INACTIVE_DETAIL_LABELS,
    _INACTIVE_IDENTITY_CANDIDATE_LIMIT,
    _PROBE_ARTIFACT_ORDER,
    _SAMPLE_TICKERS,
    _SPY_BENCHMARK_DETAIL_LABEL,
    _SYSTEM_CA_BUNDLE,
    _TICKER_EVENT_WITNESS_CURRENT_TICKER,
    _TICKER_EVENT_WITNESS_DETAIL_LABEL,
    _TICKER_EVENT_WITNESS_EFFECTIVE_DATE,
    _TICKER_EVENT_WITNESS_HISTORICAL_TICKER,
    _USER_AGENT,
    MassiveAcquisitionError,
    MassiveAuthorizationError,
    MassiveHttpsClient,
    MassiveResponseDriftError,
    _AuthorityReceipt,
    _CompletedProbe,
    _FailedProbeProgress,
    _MassiveMetricsPersistenceError,
    _MassiveProviderStatusError,
    _MassiveResponseContractError,
    _MassiveRetryableProviderStatusError,
    _PrivateFileRead,
    _probe_artifact_order,
    _strict_metrics_state,
)
from ai_trading_lab.adapters.massive_membership import (
    dated_spy_benchmark_request,
    dated_xnys_common_stock_membership_request,
)
from ai_trading_lab.application.ports.market_data_acquisition import (
    AcquiredArtifact,
    AcquiredPayload,
    HistoricalDataRequest,
)
from ai_trading_lab.application.ports.real_data_probe import (
    PROVIDER_PROBE_CATEGORIES,
    FrozenProbeHorizon,
    PrivateProbeReport,
    ProbeFailureClass,
    ProbeFailureDiagnostic,
    ProbeFailurePhase,
    ProviderProbeCheck,
    ProviderProbeEvidence,
    ProviderProbeProgress,
)
from ai_trading_lab.application.real_data_validation import MassiveAvailabilityProbe
from ai_trading_lab.domain.real_data_validation import (
    CALENDAR_VERSION,
    MAXIMUM_DURATION_SECONDS,
    AcquisitionBudget,
    AvailabilityProbeStatus,
    XnysSession,
    completed_xnys_sessions,
    minute_sample_xnys_sessions,
)
from ai_trading_lab.domain.temporal import UtcTimestamp


def _membership_figi(index: int) -> str:
    prefix = f"BBG{index:08d}"
    checksum = 0
    for position, character in enumerate(prefix):
        numeric = int(character) if character.isdigit() else ord(character) - ord("A") + 10
        product = numeric * (1 if position % 2 == 0 else 2)
        checksum += product // 10 + product % 10
    return f"{prefix}{(-checksum) % 10}"


def _active_membership_rows(count: int = 50) -> list[dict[str, object]]:
    return [
        {
            "active": True,
            "composite_figi": _membership_figi(index),
            "primary_exchange": "XNYS",
            "ticker": f"T{index:04d}",
            "type": "CS",
        }
        for index in range(count)
    ]


def _spy_benchmark_detail() -> dict[str, object]:
    return {
        "active": True,
        "composite_figi": _membership_figi(9_000),
        "primary_exchange": "ARCX",
        "ticker": "SPY",
        "type": "ETF",
    }


class FakeClock:
    def __init__(self) -> None:
        self.value = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.value += seconds


class ScriptedClock(FakeClock):
    def __init__(self) -> None:
        super().__init__()
        self.wall_value = 0.0

    def now(self) -> datetime:
        return datetime(2026, 8, 19, 23, tzinfo=UTC) + timedelta(seconds=self.wall_value)

    def sleep(self, seconds: float) -> None:
        super().sleep(seconds)
        self.wall_value += seconds

    def advance(self, seconds: float, *, wall: bool = True, monotonic: bool = True) -> None:
        if wall:
            self.wall_value += seconds
        if monotonic:
            self.value += seconds


class FakeResponse:
    def __init__(
        self,
        url: str,
        body: bytes = b'{"results":[]}',
        *,
        maximum_chunk_bytes: int | None = None,
    ) -> None:
        self.status = 200
        self.headers: Mapping[str, str] = {"Content-Type": "application/json; charset=utf-8"}
        self._url = url
        self._body = body
        self._maximum_chunk_bytes = maximum_chunk_bytes
        self._position = 0

    def read(self, amount: int = -1) -> bytes:
        remaining = len(self._body) - self._position
        length = remaining if amount < 0 else min(amount, remaining)
        if self._maximum_chunk_bytes is not None:
            length = min(length, self._maximum_chunk_bytes)
        result = self._body[self._position : self._position + length]
        self._position += length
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


class UnavailableFinalUrlResponse(FakeResponse):
    def geturl(self) -> str:
        raise OSError("synthetic unavailable final response URL")


class UnavailableFinalUrlHTTPError(HTTPError):
    def geturl(self) -> str:
        raise OSError("synthetic unavailable final HTTP-error URL")


class EqualityConfusableStatus:
    def __eq__(self, other: object) -> bool:
        del other
        raise AssertionError("non-integer status equality must not be evaluated")


class StatefulHTTPError(HTTPError):
    def __init__(self, url: str, statuses: tuple[object, ...], body: bytes = b"x") -> None:
        if not statuses:
            raise ValueError("statuses must not be empty")
        self._statuses = statuses
        self.code_read_count = 0
        super().__init__(url, 599, "private-stateful-status-detail", Message(), BytesIO(body))

    @property
    def code(self) -> int:
        status = self._statuses[min(self.code_read_count, len(self._statuses) - 1)]
        self.code_read_count += 1
        if isinstance(status, BaseException):
            raise status
        return cast(int, status)

    @code.setter
    def code(self, value: int) -> None:
        del value


class FakeOpener:
    def __init__(self, responses: list[FakeResponse | HTTPError | URLError]) -> None:
        self.responses = responses
        self.requests: list[Request] = []
        self.timeouts: list[float | None] = []

    def open(self, request: Request, timeout: float | None = None) -> FakeResponse:
        self.requests.append(request)
        self.timeouts.append(timeout)
        response = self.responses.pop(0)
        if isinstance(response, (HTTPError, URLError)):
            raise response
        return response


class FailingErrorBody:
    def read(self, amount: int = -1) -> bytes:
        raise OSError("synthetic HTTP error-body read failure")

    def read1(self, amount: int = -1) -> bytes:
        return self.read(amount)

    def close(self) -> None:
        return None


class IncompleteResponse(FakeResponse):
    def read(self, amount: int = -1) -> bytes:
        raise IncompleteRead(b"partial", 10)


class SlowChunkResponse(FakeResponse):
    def __init__(self, url: str, clock: FakeClock) -> None:
        super().__init__(url, maximum_chunk_bytes=1)
        self._clock = clock

    def read(self, amount: int = -1) -> bytes:
        self._clock.sleep(0.6)
        return super().read(amount)


class FragmentingRead1Response(FakeResponse):
    def __init__(self, url: str, body: bytes, *, fragment_bytes: int) -> None:
        super().__init__(url, body)
        self._fragment_bytes = fragment_bytes
        self.read_amounts: list[int] = []
        self.read1_amounts: list[int] = []

    def read(self, amount: int = -1) -> bytes:
        self.read_amounts.append(amount)
        return super().read(amount)

    def read1(self, amount: int = -1) -> bytes:
        self.read1_amounts.append(amount)
        return FakeResponse.read(self, min(amount, self._fragment_bytes))


class TrickleFragmentResponse(FragmentingRead1Response):
    def __init__(
        self,
        url: str,
        body: bytes,
        *,
        clock: ScriptedClock,
        fragment_bytes: int,
        seconds_per_fragment: float,
    ) -> None:
        super().__init__(url, body, fragment_bytes=fragment_bytes)
        self._clock = clock
        self._seconds_per_fragment = seconds_per_fragment
        self.transport_fragments = 0

    def read(self, amount: int = -1) -> bytes:
        self.read_amounts.append(amount)
        remaining = len(self._body) - self._position if amount < 0 else amount
        fragments: list[bytes] = []
        while remaining > 0 and self._position < len(self._body):
            self._clock.advance(self._seconds_per_fragment, wall=False)
            self.transport_fragments += 1
            fragment = FakeResponse.read(self, min(remaining, self._fragment_bytes))
            fragments.append(fragment)
            remaining -= len(fragment)
        return b"".join(fragments)

    def read1(self, amount: int = -1) -> bytes:
        self._clock.advance(self._seconds_per_fragment, wall=False)
        self.transport_fragments += 1
        return super().read1(amount)


class InterruptingRead1Response(FakeResponse):
    def __init__(self, url: str, body: bytes, *, interrupt_after_bytes: int) -> None:
        super().__init__(url, body)
        self._interrupt_after_bytes = interrupt_after_bytes
        self.read1_calls = 0

    def read1(self, amount: int = -1) -> bytes:
        self.read1_calls += 1
        if self._position >= self._interrupt_after_bytes:
            raise KeyboardInterrupt("synthetic interrupted response read")
        return FakeResponse.read(self, min(amount, self._interrupt_after_bytes - self._position))


class FailingRead1Response(FakeResponse):
    def read1(self, amount: int = -1) -> bytes:
        raise OSError("synthetic response read failure")


def _client(
    tmp_path: Path,
    opener: FakeOpener,
    clock: FakeClock,
    *,
    api_key: str = "unit-test-secret",
    now: Callable[[], datetime] | None = None,
    maximum_attempts: int = 4,
) -> MassiveHttpsClient:
    private = tmp_path / "private"
    repository = tmp_path / "repository"
    private.mkdir(parents=True, exist_ok=True)
    repository.mkdir(parents=True, exist_ok=True)
    return MassiveHttpsClient(
        api_key=api_key,
        private_root=private,
        repository_root=repository,
        opener=opener,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=now if now is not None else lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
        maximum_attempts=maximum_attempts,
    )


def _bundle_id(client: MassiveHttpsClient) -> str:
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    return client._probe_bundle_id(sessions)


def _new_probe_checkpoint(client: MassiveHttpsClient) -> dict[str, object]:
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    if client.read_private_json("probe/horizon.json") is None:
        client.persist_probe_horizon(
            FrozenProbeHorizon(
                client.generation_id,
                CALENDAR_VERSION,
                UtcTimestamp(datetime(2026, 8, 19, 23, tzinfo=UTC)),
                sessions,
            )
        )
    return client._provider_checkpoint(client._probe_bundle_id(sessions))


def _minute_bar(observed_at: datetime, **changes: object) -> dict[str, object]:
    value: dict[str, object] = {
        "c": 10.25,
        "h": 10.5,
        "l": 9.75,
        "o": 10.0,
        "t": int(observed_at.timestamp() * 1000),
        "v": 100,
    }
    value.update(changes)
    return value


def _sample_minute_bars(
    sessions: tuple[XnysSession, ...],
    *,
    dense_regular: bool,
    premarket_counts: tuple[int, ...] = (0, 0, 0, 0, 0),
    after_hours_counts: tuple[int, ...] = (0, 0, 0, 0, 0),
) -> list[dict[str, object]]:
    bars: list[dict[str, object]] = []
    assert len(sessions) == len(premarket_counts) == len(after_hours_counts) == 5
    for session, premarket_count, after_hours_count in zip(
        sessions, premarket_counts, after_hours_counts, strict=True
    ):
        opened_at = session.opens_at.value
        closed_at = session.closes_at.value
        for offset in range(premarket_count, 0, -1):
            bars.append(_minute_bar(opened_at - timedelta(minutes=offset)))
        if dense_regular:
            current = opened_at
            while current < closed_at:
                bars.append(_minute_bar(current))
                current += timedelta(minutes=1)
        else:
            bars.extend((_minute_bar(opened_at), _minute_bar(closed_at - timedelta(minutes=1))))
        for offset in range(after_hours_count):
            bars.append(_minute_bar(closed_at + timedelta(minutes=offset)))
    return bars


def _minute_payload(ticker: str, bars: list[dict[str, object]]) -> dict[str, object]:
    return {
        "adjusted": False,
        "count": len(bars),
        "queryCount": len(bars),
        "results": bars,
        "resultsCount": len(bars),
        "status": "OK",
        "ticker": ticker,
    }


def _install_clean_canary_checkpoint(client: MassiveHttpsClient) -> AcquiredPayload:
    request = HistoricalDataRequest(
        "/v2/aggs/grouped/locale/us/market/stocks/2026-08-19",
        (("adjusted", "false"), ("include_otc", "false")),
    )
    checkpoint = _new_probe_checkpoint(client)
    with client.exclusive_bundle():
        payload = client._freeze(request, b'{"results":[]}', 200)
        cast(dict[str, object], checkpoint["artifacts"])["grouped_daily_canary"] = (
            payload.artifact.as_dict()
        )
        client._write_provider_checkpoint(checkpoint)
    return payload


def _coherently_substitute_frozen_horizon(
    client: MassiveHttpsClient, tmp_path: Path, mutation: str
) -> None:
    horizon_path = tmp_path / "private" / "probe" / "horizon.json"
    horizon_value = json.loads(horizon_path.read_bytes())
    if mutation == "calendar_version":
        horizon_value["calendar_version"] = "coherently-substituted-calendar"
    elif mutation == "interior_session":
        session = horizon_value["sessions"][100]
        opened_at = datetime.fromisoformat(session["opens_at"].replace("Z", "+00:00"))
        session["opens_at"] = (opened_at + timedelta(minutes=1)).isoformat().replace("+00:00", "Z")
    else:
        raise AssertionError(f"unexpected horizon mutation: {mutation}")
    substituted = FrozenProbeHorizon.from_dict(horizon_value)
    horizon_path.write_bytes(substituted.canonical_bytes())

    checkpoint_path = tmp_path / "private" / "probe" / "provider-checkpoint.json"
    checkpoint = json.loads(checkpoint_path.read_bytes())
    checkpoint["bundle_id"] = client._probe_bundle_id(substituted.sessions)
    checkpoint["horizon_sha256"] = substituted.state_sha256
    resealed = client._seal_provider_checkpoint(checkpoint)
    checkpoint_path.write_bytes(
        json.dumps(resealed, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
            "ascii"
        )
    )


def _canonical_test_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
        "ascii"
    )


def _reseal_authority_control_for_current_targets(tmp_path: Path) -> None:
    """Model a coherent control-file reseal so semantic checks stand on their own."""
    private = tmp_path / "private"
    control_path = private / "state" / "authority-write-guard.json"
    control = json.loads(control_path.read_bytes())
    receipt_root = private / "state" / "authority-receipts"
    receipts = [json.loads(path.read_bytes()) for path in sorted(receipt_root.iterdir())]
    latest_for_target = {
        cast(str, receipt["target"]): index
        for index, receipt in enumerate(receipts)
        if receipt["target"] is not None
    }
    predecessor = sha256(b"m7-slice2-massive-probe-v1:authority-genesis").hexdigest()
    for index, receipt in enumerate(receipts):
        target = receipt["target"]
        receipt["control_sequence"] = index + 1
        receipt["predecessor_sha256"] = predecessor
        if target is not None and latest_for_target[cast(str, target)] == index:
            receipt["state_sha256"] = sha256((private / cast(str, target)).read_bytes()).hexdigest()
        payload = {key: item for key, item in receipt.items() if key != "receipt_sha256"}
        receipt["receipt_sha256"] = sha256(_canonical_test_json(payload)).hexdigest()
        predecessor = cast(str, receipt["receipt_sha256"])
    control["head_sha256"] = predecessor
    control["pending"] = None
    control["phase"] = "RECEIPT"
    control["receipt_count"] = len(receipts)
    control_path.write_bytes(_canonical_test_json(control))
    for path in receipt_root.iterdir():
        path.unlink()
    for receipt in receipts:
        receipt_path = receipt_root / (
            f"receipt-{cast(int, receipt['control_sequence']):08d}-{receipt['receipt_sha256']}.json"
        )
        receipt_path.write_bytes(_canonical_test_json(receipt))


def _coherently_mutate_latest_receipt(tmp_path: Path, *, target: str, field: str) -> None:
    receipt_root = tmp_path / "private" / "state" / "authority-receipts"
    receipts = [json.loads(path.read_bytes()) for path in sorted(receipt_root.iterdir())]
    receipt = next(item for item in reversed(receipts) if item["target"] == target)
    if field == "request_id":
        receipt[field] = sha256(b"coherently-false-request").hexdigest()
    elif field == "semantic_label":
        receipt[field] = "coherently_false_label"
    elif field == "sequence":
        receipt[field] = cast(int, receipt[field]) + 1
    else:
        raise AssertionError(f"unexpected receipt field: {field}")
    receipt_path = next(
        path
        for path in receipt_root.iterdir()
        if json.loads(path.read_bytes())["control_sequence"] == receipt["control_sequence"]
    )
    receipt_path.write_bytes(_canonical_test_json(receipt))
    _reseal_authority_control_for_current_targets(tmp_path)


def _coherently_mutate_manifest_and_checkpoint(
    client: MassiveHttpsClient,
    tmp_path: Path,
    *,
    mutation: str,
) -> AcquiredPayload:
    payload = _install_clean_canary_checkpoint(client)
    manifest_path = next((tmp_path / "private" / "manifests").rglob("*.json"))
    manifest = json.loads(manifest_path.read_bytes())
    artifact = cast(dict[str, object], manifest["artifact"])
    raw = cast(dict[str, object], artifact["raw_artifact"])
    source = cast(dict[str, object], raw["source"])
    quality = cast(dict[str, object], raw["quality"])
    if mutation == "provenance_id":
        raw["provenance_id"] = "coherently-resealed:wrong-provenance"
    elif mutation == "source_id":
        source["source_id"] = "not-massive"
    elif mutation == "source_reference":
        source["source_reference"] = "https://api.massive.com/v3/reference/tickers"
    elif mutation == "relative_path":
        artifact["relative_path"] = "raw/00/coherently-resealed/value.json"
    elif mutation == "status_code":
        artifact["status_code"] = 201
    elif mutation == "content_type":
        raw["content_type"] = "application/problem+json"
    elif mutation == "source_available_at":
        available = datetime.fromisoformat(
            cast(str, raw["source_available_at"]).replace("Z", "+00:00")
        )
        raw["source_available_at"] = (
            (available - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
        )
        raw["source_availability_quality"] = "known"
    elif mutation == "availability_quality":
        raw["source_availability_quality"] = "known"
    elif mutation == "recorded_at":
        recorded = datetime.fromisoformat(cast(str, raw["recorded_at"]).replace("Z", "+00:00"))
        raw["recorded_at"] = (recorded + timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
    elif mutation == "quality_status":
        quality["status"] = "accepted"
    elif mutation == "quality_finding":
        findings = cast(list[dict[str, object]], quality["findings"])
        findings[0]["detail"] = "Coherently resealed but not adapter-owned."
    else:
        raise AssertionError(f"unexpected manifest mutation: {mutation}")
    manifest_path.write_bytes(_canonical_test_json(manifest))

    checkpoint_path = tmp_path / "private" / "probe" / "provider-checkpoint.json"
    checkpoint = json.loads(checkpoint_path.read_bytes())
    checkpoint_artifacts = cast(dict[str, object], checkpoint["artifacts"])
    checkpoint_artifacts["grouped_daily_canary"] = artifact
    checkpoint_path.write_bytes(_canonical_test_json(client._seal_provider_checkpoint(checkpoint)))
    _reseal_authority_control_for_current_targets(tmp_path)
    return payload


def _seed_request_count(
    tmp_path: Path,
    request_count: int,
    *,
    network_bytes: int = 0,
    elapsed_seconds: float = 0,
) -> None:
    clock = ScriptedClock()
    existing_control = (tmp_path / "private" / "state" / "authority-write-guard.json").exists()
    origin = datetime(2026, 8, 19, 23, tzinfo=UTC) - timedelta(
        seconds=0 if existing_control else elapsed_seconds
    )
    seed = _client(
        tmp_path,
        FakeOpener([]),
        clock,
        now=lambda: origin + timedelta(seconds=clock.wall_value),
    )
    clock.advance(elapsed_seconds)
    seed._network_requests = request_count
    seed._network_bytes = network_bytes
    seed._persist_metrics()


def _prepare_duration_budget(client: MassiveHttpsClient, seconds: int) -> None:
    with client._metrics_lock():
        client._refresh_metrics_for_attempt(persist=False)
        client._prepare_duration_budget(AcquisitionBudget(maximum_duration_seconds=seconds))


def test_acquisition_uses_stable_headers_and_freezes_secret_free_evidence(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "never-persist-this-test-secret"
    first = HistoricalDataRequest(
        "/v2/aggs/grouped/locale/us/market/stocks/2026-08-28",
        (("include_otc", "false"), ("adjusted", "false")),
    )
    second = HistoricalDataRequest("/v3/reference/splits", (("limit", "1"),))
    opener = FakeOpener(
        [
            FakeResponse(MassiveHttpsClient._massive_url(first), b'{"results":[{"ticker":"A"}]}'),
            FakeResponse(MassiveHttpsClient._massive_url(second), b'{"results":[]}'),
        ]
    )
    clock = FakeClock()
    client = _client(tmp_path, opener, clock, api_key=secret)

    payload = client.acquire(first)
    client.acquire(second)

    outbound = opener.requests[0]
    assert outbound.get_method() == "GET"
    assert outbound.get_header("Authorization") == f"Bearer {secret}"
    assert outbound.get_header("User-agent") == _USER_AGENT == "ai-trading-lab/1"
    assert outbound.full_url == (
        "https://api.massive.com/v2/aggs/grouped/locale/us/market/stocks/2026-08-28"
        "?adjusted=false&include_otc=false"
    )
    assert first.query == (("adjusted", "false"), ("include_otc", "false"))
    assert (
        first.request_id
        == sha256(
            b'{"method":"GET","path":"/v2/aggs/grouped/locale/us/market/stocks/2026-08-28",'
            b'"query":[["adjusted","false"],["include_otc","false"]]}'
        ).hexdigest()
    )
    effective = outbound
    default_opener = MassiveHttpsClient._default_opener()
    for processor in cast(Any, default_opener).process_request["https"]:
        effective = cast(Request, processor.https_request(effective))
    effective_user_agent = effective.get_header("User-agent")
    assert effective_user_agent == "ai-trading-lab/1"
    assert type(effective_user_agent) is str
    assert "Python-urllib" not in effective_user_agent
    assert secret not in outbound.full_url
    assert secret not in first.request_id
    assert secret not in repr(client)
    assert secret not in caplog.text
    assert clock.sleeps == [12.5, 12.5]
    with pytest.raises(MassiveResponseDriftError, match="adoption rejected"):
        client.load(payload.artifact)
    retained = b"".join(
        path.read_bytes() for path in (tmp_path / "private").rglob("*") if path.is_file()
    )
    assert secret.encode() not in retained
    manifest_files = tuple(
        (client._private_root / "manifests" / first.request_id[:2] / first.request_id).rglob(
            "*.json"
        )
    )
    assert manifest_files
    manifest = json.loads(manifest_files[0].read_bytes())
    assert manifest["method"] == "GET"
    assert manifest["path"] == "/v2/aggs/grouped/locale/us/market/stocks/2026-08-28"


def test_default_tls_context_loads_system_bundle_when_default_trust_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class EmptyDefaultTrust:
        def __init__(self) -> None:
            self.loaded: str | None = None

        def get_ca_certs(self) -> list[dict[str, object]]:
            return [] if self.loaded is None else [{"subject": "system-root"}]

        def load_verify_locations(self, *, cafile: str) -> None:
            self.loaded = cafile

    context = EmptyDefaultTrust()
    monkeypatch.setattr(
        "ai_trading_lab.adapters.massive.ssl.create_default_context",
        lambda: cast(Any, context),
    )

    observed: Any = MassiveHttpsClient._default_tls_context()
    assert observed is context
    assert context.loaded == str(_SYSTEM_CA_BUNDLE) == "/etc/ssl/cert.pem"


def test_default_tls_context_falls_back_to_linux_bundle_when_primary_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class LinuxBundleTrust:
        def __init__(self) -> None:
            self.attempted: list[str] = []
            self.loaded: str | None = None

        def get_ca_certs(self) -> list[dict[str, object]]:
            return [] if self.loaded is None else [{"subject": "system-root"}]

        def load_verify_locations(self, *, cafile: str) -> None:
            self.attempted.append(cafile)
            if cafile == "/etc/ssl/cert.pem":
                raise FileNotFoundError
            if cafile == "/etc/ssl/certs/ca-certificates.crt":
                self.loaded = cafile
                return
            raise FileNotFoundError

    context = LinuxBundleTrust()
    monkeypatch.setattr(
        "ai_trading_lab.adapters.massive.ssl.create_default_context",
        lambda: cast(Any, context),
    )

    observed: Any = MassiveHttpsClient._default_tls_context()
    assert observed is context
    assert context.attempted == ["/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"]
    assert context.loaded == "/etc/ssl/certs/ca-certificates.crt"


def test_default_tls_context_fails_closed_when_no_trust_anchor_can_be_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class MissingTrust:
        @staticmethod
        def get_ca_certs() -> list[dict[str, object]]:
            return []

        @staticmethod
        def load_verify_locations(*, cafile: str) -> None:
            del cafile
            raise FileNotFoundError

    monkeypatch.setattr(
        "ai_trading_lab.adapters.massive.ssl.create_default_context",
        lambda: cast(Any, MissingTrust()),
    )

    with pytest.raises(MassiveAcquisitionError, match="system TLS trust anchors"):
        MassiveHttpsClient._default_tls_context()


@pytest.mark.parametrize("minimum_interval", (12.5, 12.500001, 13, 60.0))
def test_pacing_accepts_only_finite_values_at_or_above_boundary(
    tmp_path: Path, minimum_interval: float
) -> None:
    private = tmp_path / "private"
    repository = tmp_path / "repository"
    private.mkdir()
    repository.mkdir()
    client = MassiveHttpsClient(
        api_key="unit-test-secret",
        private_root=private,
        repository_root=repository,
        minimum_interval_seconds=minimum_interval,
        opener=FakeOpener([]),
    )
    assert client._minimum_interval_seconds == float(minimum_interval)


@pytest.mark.parametrize(
    "minimum_interval",
    (12.499999, 0, -1, float("nan"), float("inf"), float("-inf")),
)
def test_pacing_rejects_below_boundary_and_nonfinite_values(
    tmp_path: Path, minimum_interval: float
) -> None:
    private = tmp_path / "private"
    repository = tmp_path / "repository"
    private.mkdir()
    repository.mkdir()
    with pytest.raises(ValueError, match=r"12\.5|finite"):
        MassiveHttpsClient(
            api_key="unit-test-secret",
            private_root=private,
            repository_root=repository,
            minimum_interval_seconds=minimum_interval,
            opener=FakeOpener([]),
        )


@pytest.mark.parametrize("minimum_interval", (True, False, "12.5", None))
def test_pacing_rejects_boolean_and_nonnumeric_values(
    tmp_path: Path, minimum_interval: object
) -> None:
    private = tmp_path / "private"
    repository = tmp_path / "repository"
    private.mkdir()
    repository.mkdir()
    with pytest.raises(TypeError, match="numeric"):
        MassiveHttpsClient(
            api_key="unit-test-secret",
            private_root=private,
            repository_root=repository,
            minimum_interval_seconds=cast(float, minimum_interval),
            opener=FakeOpener([]),
        )


@pytest.mark.parametrize("schema_version", range(1, 8))
def test_metrics_rejects_every_legacy_schema_before_field_traversal(
    schema_version: int,
) -> None:
    legacy: dict[str, object] = {
        "deadline_effective_at": "2026-08-19T23:30:00Z",
        "deadline_lineage_head": "a" * 64,
        "duration_deadline_at": "2026-08-19T23:30:00Z",
        "duration_observed_at": "2026-08-19T23:00:01Z",
        "duration_started_at": "2026-08-19T23:00:00Z",
        "generation": "legacy-generation",
        "last_request_started_at": None,
        "network_bytes": 0,
        "network_requests": 0,
        "schema_version": schema_version,
        "sequence": 0,
    }

    with pytest.raises(ValueError, match=r"^metrics schema version is unsupported$"):
        _strict_metrics_state(legacy, expected_generation="current-generation")


@pytest.mark.parametrize("relative_path", ("probe/latest.json", f"probe/reports/{'a' * 64}.json"))
def test_obsolete_probe_report_targets_have_no_receipt_parser(
    tmp_path: Path, relative_path: str
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())

    with pytest.raises(MassiveResponseDriftError, match=r"obsolete probe-report"):
        client._typed_authority_receipt_context(relative_path, b'{"schema_version":3}')


@pytest.mark.parametrize("timeout", (0.001, 60.0, 120))
def test_timeout_accepts_only_finite_positive_values_at_or_below_boundary(
    tmp_path: Path, timeout: float
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    assert client._timeout_seconds == 60.0
    private = tmp_path / "other-private"
    repository = tmp_path / "other-repository"
    private.mkdir()
    repository.mkdir()
    configured = MassiveHttpsClient(
        api_key="unit-test-secret",
        private_root=private,
        repository_root=repository,
        timeout_seconds=timeout,
        opener=FakeOpener([]),
    )
    assert configured._timeout_seconds == float(timeout)


@pytest.mark.parametrize("timeout", (0, -1, 120.000001, float("nan"), float("inf"), float("-inf")))
def test_timeout_rejects_out_of_range_and_nonfinite_values(tmp_path: Path, timeout: float) -> None:
    private = tmp_path / "private"
    repository = tmp_path / "repository"
    private.mkdir()
    repository.mkdir()
    with pytest.raises(ValueError, match=r"between|finite"):
        MassiveHttpsClient(
            api_key="unit-test-secret",
            private_root=private,
            repository_root=repository,
            timeout_seconds=timeout,
            opener=FakeOpener([]),
        )


def test_401_fails_immediately_without_secret_in_error(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "synthetic-sentinel-auth-rejection-secret"
    request = HistoricalDataRequest("/v3/reference/tickers")
    headers = Message()
    error = HTTPError(MassiveHttpsClient._massive_url(request), 401, "Unauthorized", headers, None)
    opener = FakeOpener([error])
    clock = FakeClock()
    client = _client(tmp_path, opener, clock, api_key=secret)

    with pytest.raises(MassiveAuthorizationError) as caught:
        client.acquire(request)

    assert len(opener.requests) == 1
    assert opener.requests[0].get_header("Authorization") == f"Bearer {secret}"
    assert opener.requests[0].get_header("User-agent") == "ai-trading-lab/1"
    assert secret not in str(caught.value)
    assert secret not in caplog.text
    assert secret not in request.request_id
    retained = b"".join(
        path.read_bytes() for path in (tmp_path / "private").rglob("*") if path.is_file()
    )
    assert secret.encode() not in retained
    assert "401" in str(caught.value)


def test_401_fails_before_reading_a_broken_error_body_or_retrying(tmp_path: Path) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    headers = Message()
    unauthorized = HTTPError(
        MassiveHttpsClient._massive_url(request),
        401,
        "Unauthorized",
        headers,
        FailingErrorBody(),  # type: ignore[arg-type]
    )
    opener = FakeOpener([unauthorized, FakeResponse(MassiveHttpsClient._massive_url(request))])
    client = _client(tmp_path, opener, FakeClock())

    with pytest.raises(MassiveAuthorizationError, match="401"):
        client.acquire(request)

    assert len(opener.requests) == 1
    assert len(opener.responses) == 1


def test_incomplete_response_read_uses_bounded_sanitized_recovery(tmp_path: Path) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    opener = FakeOpener(
        [
            IncompleteResponse(MassiveHttpsClient._massive_url(request)),
            FakeResponse(MassiveHttpsClient._massive_url(request)),
        ]
    )
    client = _client(tmp_path, opener, FakeClock())

    client.acquire(request)

    assert len(opener.requests) == 2
    assert client.network_requests == 2
    persisted = json.loads(
        (client._private_root / "state" / "acquisition-metrics.json").read_bytes()
    )
    assert "attempt_in_progress" not in persisted


def test_429_uses_bounded_retry_and_global_rate_limit(tmp_path: Path) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    headers = Message()
    headers["Retry-After"] = "3"
    error = HTTPError(
        MassiveHttpsClient._massive_url(request),
        429,
        "Too Many Requests",
        headers,
        BytesIO(b"retry-body"),
    )
    opener = FakeOpener([error, FakeResponse(MassiveHttpsClient._massive_url(request))])
    clock = FakeClock()
    client = _client(tmp_path, opener, clock)

    client.acquire(request)

    assert len(opener.requests) == 2
    assert clock.sleeps == [12.5, 3.0, 9.5]
    assert clock.value == 25.0
    assert client.network_bytes == len(b"retry-body") + len(b'{"results":[]}')


@pytest.mark.parametrize("anomaly", (-1.0, 60.0, float("inf")))
def test_transient_monotonic_anomaly_cannot_skip_pacing_or_reach_transport(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    anomaly: float,
) -> None:
    clock = ScriptedClock()
    request = HistoricalDataRequest("/v3/reference/tickers")
    opener = FakeOpener(
        [
            FakeResponse(MassiveHttpsClient._massive_url(request)),
            FakeResponse(MassiveHttpsClient._massive_url(request)),
        ]
    )
    client = _client(tmp_path, opener, clock, now=clock.now)
    client.acquire(request)
    original_enforce = client._enforce_next_attempt_caps
    anomaly_pending = False
    armed = False

    def sampled_monotonic() -> float:
        nonlocal anomaly_pending
        if anomaly_pending:
            anomaly_pending = False
            return anomaly
        return clock.monotonic()

    def arm_after_cap_check(budget: AcquisitionBudget) -> None:
        nonlocal anomaly_pending, armed
        original_enforce(budget)
        if not armed:
            anomaly_pending = True
            armed = True

    monkeypatch.setattr(client, "_monotonic", sampled_monotonic)
    monkeypatch.setattr(client, "_enforce_next_attempt_caps", arm_after_cap_check)

    with pytest.raises(MassiveResponseDriftError, match=r"clock|duration"):
        client.acquire(request)

    assert len(opener.requests) == 1


def test_retry_cannot_use_transient_forward_monotonic_jump_to_evade_global_pacing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = ScriptedClock()
    request = HistoricalDataRequest("/v3/reference/tickers")
    headers = Message()
    headers["Retry-After"] = "3"
    rate_limited = HTTPError(
        MassiveHttpsClient._massive_url(request),
        429,
        "Too Many Requests",
        headers,
        BytesIO(b"retry-body"),
    )
    opener = FakeOpener([rate_limited, FakeResponse(MassiveHttpsClient._massive_url(request))])
    client = _client(tmp_path, opener, clock, now=clock.now)
    original_enforce = client._enforce_next_attempt_caps
    cap_checks = 0
    anomaly_pending = False

    def sampled_monotonic() -> float:
        nonlocal anomaly_pending
        if anomaly_pending:
            anomaly_pending = False
            return clock.monotonic() + 60.0
        return clock.monotonic()

    def arm_second_attempt(budget: AcquisitionBudget) -> None:
        nonlocal anomaly_pending, cap_checks
        original_enforce(budget)
        cap_checks += 1
        if cap_checks == 3:
            anomaly_pending = True

    monkeypatch.setattr(client, "_monotonic", sampled_monotonic)
    monkeypatch.setattr(client, "_enforce_next_attempt_caps", arm_second_attempt)

    with pytest.raises(MassiveResponseDriftError, match=r"clock|duration"):
        client.acquire(request)

    assert len(opener.requests) == 1


def test_preinitialized_concurrent_client_cannot_use_transient_forward_wall_jump(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = ScriptedClock()
    request = HistoricalDataRequest("/v3/reference/tickers")
    first_opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request))])
    second_opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request))])
    first = _client(tmp_path, first_opener, clock, now=clock.now)
    second = _client(tmp_path, second_opener, clock, now=clock.now)
    first.acquire(request)
    original_enforce = second._enforce_next_attempt_caps
    wall_anomaly_pending = False
    armed = False

    def sampled_wall() -> datetime:
        nonlocal wall_anomaly_pending
        if wall_anomaly_pending:
            wall_anomaly_pending = False
            return clock.now() + timedelta(seconds=60)
        return clock.now()

    def arm_after_refresh(budget: AcquisitionBudget) -> None:
        nonlocal armed, wall_anomaly_pending
        original_enforce(budget)
        if not armed:
            wall_anomaly_pending = True
            armed = True

    monkeypatch.setattr(second, "_now", sampled_wall)
    monkeypatch.setattr(second, "_enforce_next_attempt_caps", arm_after_refresh)

    with pytest.raises(MassiveResponseDriftError, match=r"clock|duration"):
        second.acquire(request)

    assert len(first_opener.requests) == 1
    assert second_opener.requests == []


def test_429_error_body_read_failure_uses_bounded_sanitized_recovery(tmp_path: Path) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    headers = Message()
    rate_limited = HTTPError(
        MassiveHttpsClient._massive_url(request),
        429,
        "Too Many Requests",
        headers,
        FailingErrorBody(),  # type: ignore[arg-type]
    )
    opener = FakeOpener([rate_limited, FakeResponse(MassiveHttpsClient._massive_url(request))])
    client = _client(tmp_path, opener, FakeClock())

    client.acquire(request)

    assert len(opener.requests) == 2
    assert client.network_requests == 2


def test_oversized_numeric_retry_after_falls_back_to_bounded_recovery(tmp_path: Path) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    headers = Message()
    headers["Retry-After"] = "9" * 400
    rate_limited = HTTPError(
        MassiveHttpsClient._massive_url(request),
        429,
        "Too Many Requests",
        headers,
        None,
    )
    opener = FakeOpener([rate_limited, FakeResponse(MassiveHttpsClient._massive_url(request))])
    clock = FakeClock()
    client = _client(tmp_path, opener, clock)

    client.acquire(request)

    assert len(opener.requests) == 2
    assert clock.sleeps == [12.5, 1.0, 11.5]


def test_request_cap_is_generation_local_and_blocks_before_transport(tmp_path: Path) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request))])
    client = _client(tmp_path, opener, FakeClock())
    budget = AcquisitionBudget(maximum_requests=1)

    client._acquire_bounded(request, budget)
    with pytest.raises(MassiveAcquisitionError, match="before transport"):
        client._acquire_bounded(request, budget)

    assert len(opener.requests) == 1


def test_fresh_generation_never_adopts_prior_metrics_or_artifacts(tmp_path: Path) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    first = _client(
        tmp_path,
        FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request))]),
        FakeClock(),
    )
    first_payload = first.acquire(request)
    prior_root = first._private_root
    prior_metrics = (prior_root / "state" / "acquisition-metrics.json").read_bytes()

    second_opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request))])
    second_clock = FakeClock()
    second = _client(tmp_path, second_opener, second_clock)

    assert second.generation_id != first.generation_id
    assert second._private_root != prior_root
    assert (prior_root / "state" / "acquisition-metrics.json").read_bytes() == prior_metrics
    assert second.network_requests == 0
    with pytest.raises((FileNotFoundError, MassiveResponseDriftError)):
        second.load(first_payload.artifact)
    third_opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request))])
    third_clock = FakeClock()
    third = _client(tmp_path, third_opener, third_clock)
    third.acquire(request)
    assert third_clock.sleeps == [12.5]


def test_every_typed_current_generation_state_binds_the_exact_client_uuid(
    tmp_path: Path,
) -> None:
    first = _client(tmp_path, FakeOpener([]), FakeClock())
    _install_clean_canary_checkpoint(first)
    generation = first.generation_id
    metrics = json.loads((first._private_root / "state" / "acquisition-metrics.json").read_bytes())
    genesis = json.loads(
        (first._private_root / "state" / "deadline-lineage" / "genesis.json").read_bytes()
    )
    head = json.loads(
        (first._private_root / "state" / "deadline-lineage" / "head.json").read_bytes()
    )
    control = json.loads(
        (first._private_root / "state" / "authority-write-guard.json").read_bytes()
    )
    horizon = json.loads((first._private_root / "probe" / "horizon.json").read_bytes())
    checkpoint = json.loads(
        (first._private_root / "probe" / "provider-checkpoint.json").read_bytes()
    )
    manifest = json.loads(next((first._private_root / "manifests").rglob("*.json")).read_bytes())

    assert metrics["generation"] == generation
    assert genesis["generation"] == generation
    assert head["generation"] == generation
    assert control["generation"] == generation
    authority_receipts = tuple(
        json.loads(path.read_bytes())
        for path in (first._private_root / "state" / "authority-receipts").iterdir()
    )
    assert control["receipt_count"] == len(authority_receipts)
    assert all(receipt["generation"] == generation for receipt in authority_receipts)
    assert horizon["generation_id"] == generation
    assert checkpoint["generation"] == generation
    assert manifest["generation_id"] == generation
    assert manifest["request_id"] == manifest["artifact"]["request_id"]
    assert manifest["content_sha256"] == manifest["artifact"]["content_sha256"]

    second = _client(tmp_path, FakeOpener([]), FakeClock())
    with pytest.raises(MassiveResponseDriftError, match="checkpoint is invalid"):
        second._validated_provider_checkpoint(
            checkpoint,
            expected_bundle_id=None,
            require_clean=True,
        )
    third = _client(tmp_path, FakeOpener([]), FakeClock())
    with pytest.raises(MassiveResponseDriftError, match="different generation"):
        third.persist_probe_horizon(FrozenProbeHorizon.from_dict(horizon))


def test_authority_control_is_compact_while_receipts_remain_create_once(tmp_path: Path) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    control_path = client._private_root / "state" / "authority-write-guard.json"

    for sequence in range(12):
        client.write_private_json(
            f"scratch/artifact-{sequence:03d}.json", {"sequence": sequence}, replace=False
        )

    control_content = control_path.read_bytes()
    control = json.loads(control_content)
    receipt_root = client._private_root / "state" / "authority-receipts"
    receipts = tuple(receipt_root.iterdir())
    assert set(control) == {
        "generation",
        "head_sha256",
        "pending",
        "phase",
        "receipt_count",
        "schema_version",
    }
    assert control["receipt_count"] == len(receipts)
    assert control["receipt_count"] > 12
    assert len(control_content) < 512
    assert all(path.is_file() for path in receipts)


def test_verified_process_does_no_hot_work_proportional_to_receipt_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    original = MassiveHttpsClient._read_private_bytes
    receipt_reads = 0
    receipt_root = client._private_root / "state" / "authority-receipts"
    original_iterdir = Path.iterdir
    original_listdir = os.listdir
    receipt_identity = (receipt_root.stat().st_dev, receipt_root.stat().st_ino)

    class NonIterableReceiptHistory(list[object]):
        def __iter__(self) -> Iterator[object]:
            raise AssertionError("hot authority path iterated historical receipts")

    def count_receipt_reads(self: MassiveHttpsClient, relative_path: str) -> bytes:
        nonlocal receipt_reads
        if relative_path.startswith("state/authority-receipts/"):
            receipt_reads += 1
        return original(self, relative_path)

    def reject_receipt_directory_enumeration(path: Path) -> Iterator[Path]:
        if path == receipt_root:
            raise AssertionError("hot authority path enumerated the receipt directory")
        return original_iterdir(path)

    def reject_descriptor_receipt_enumeration(
        path: int | str | os.PathLike[str],
    ) -> list[str]:
        if type(path) is int:
            status = os.fstat(path)
            if (status.st_dev, status.st_ino) == receipt_identity:
                raise AssertionError("hot authority path used descriptor receipt enumeration")
        return original_listdir(path)

    def reject_receipt_reconstruction(
        self: MassiveHttpsClient, *, expected_count: int, expected_head_sha256: str
    ) -> tuple[_AuthorityReceipt, ...]:
        del self, expected_count, expected_head_sha256
        raise AssertionError("hot authority path reconstructed historical receipts")

    monkeypatch.setattr(MassiveHttpsClient, "_read_private_bytes", count_receipt_reads)
    monkeypatch.setattr(Path, "iterdir", reject_receipt_directory_enumeration)
    monkeypatch.setattr(os, "listdir", reject_descriptor_receipt_enumeration)
    monkeypatch.setattr(
        MassiveHttpsClient,
        "_read_verified_authority_receipt_chain",
        reject_receipt_reconstruction,
    )
    client._verified_authority_receipts = cast(
        list[_AuthorityReceipt],
        NonIterableReceiptHistory(client._verified_authority_receipts),
    )
    for sequence in range(8):
        client.write_private_json(
            f"scratch/cached-{sequence:03d}.json", {"sequence": sequence}, replace=False
        )

    assert receipt_reads == 0


def test_final_boundary_lease_captures_twice_and_keeps_descriptors_through_action(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    retained: tuple[int, ...] = ()

    with client.exclusive_bundle():
        result = client._resolve_authority_guard_locked(install_cache=False)
        assert result is not None
        spec = client._authority_final_boundary_spec(result)

        def action(capture: Any) -> str:
            nonlocal retained
            retained = capture.descriptors
            assert retained
            assert all(os.fstat(descriptor).st_ino > 0 for descriptor in retained)
            return "installed"

        assert client._execute_after_converged_final_boundary_lease(spec, action) == "installed"

    assert retained
    for descriptor in retained:
        with pytest.raises(OSError):
            os.fstat(descriptor)


def test_final_boundary_lease_mismatch_has_no_retry_or_cache_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    cached_before = (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )
    original = MassiveHttpsClient._capture_final_boundary_lease
    captures = 0
    installed = False

    def mismatch_on_second_capture(self: MassiveHttpsClient, spec: Any) -> Any:
        nonlocal captures
        capture = original(self, spec)
        captures += 1
        if captures == 2:
            fingerprint, names = capture.binding.generation_state
            capture.binding = replace(
                capture.binding,
                generation_state=(
                    replace(fingerprint, modified_ns=fingerprint.modified_ns + 1),
                    names,
                ),
            )
        return capture

    monkeypatch.setattr(
        MassiveHttpsClient, "_capture_final_boundary_lease", mismatch_on_second_capture
    )
    with client.exclusive_bundle():
        result = client._resolve_authority_guard_locked(install_cache=False)
        assert result is not None
        spec = client._authority_final_boundary_spec(result)

        def install(_: Any) -> None:
            nonlocal installed
            installed = True

        with pytest.raises(MassiveResponseDriftError, match="did not converge"):
            client._execute_after_converged_final_boundary_lease(spec, install)

    assert captures == 2
    assert not installed
    assert cached_before == (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )


def test_final_boundary_lease_hot_operation_count_is_history_invariant_at_2184_receipts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    receipt_root = client._private_root / "state" / "authority-receipts"
    receipt_identity = (receipt_root.stat().st_dev, receipt_root.stat().st_ino)
    receipt_file_identities = {
        (path.stat().st_dev, path.stat().st_ino) for path in receipt_root.iterdir()
    }
    original_snapshot = MassiveHttpsClient._capture_final_authority_snapshot
    original_digest = MassiveHttpsClient._descriptor_sha256
    original_listdir = os.listdir
    original_open = os.open
    original_read = os.read
    original_reconstruct = MassiveHttpsClient._read_verified_authority_receipt_chain
    counts = [0, 0, 0, 0, 0, 0]

    def count_snapshot(self: MassiveHttpsClient) -> Any:
        counts[0] += 1
        return original_snapshot(self)

    def count_digest(descriptor: int) -> str:
        counts[1] += 1
        status = os.fstat(descriptor)
        if (status.st_dev, status.st_ino) in receipt_file_identities:
            raise AssertionError("final lease hashed historical receipt content")
        return original_digest(descriptor)

    def count_receipt_listdir(path: int | str | os.PathLike[str]) -> list[str]:
        if type(path) is int:
            status = os.fstat(path)
            if (status.st_dev, status.st_ino) == receipt_identity:
                counts[2] += 1
        return original_listdir(path)

    def count_open(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        if dir_fd is not None:
            status = os.fstat(dir_fd)
            if (status.st_dev, status.st_ino) == receipt_identity:
                counts[3] += 1
        return original_open(path, flags, mode, dir_fd=dir_fd)

    def count_read(descriptor: int, length: int) -> bytes:
        status = os.fstat(descriptor)
        if (status.st_dev, status.st_ino) in receipt_file_identities:
            counts[4] += 1
        return original_read(descriptor, length)

    def count_reconstruction(
        self: MassiveHttpsClient, *, expected_count: int, expected_head_sha256: str
    ) -> tuple[_AuthorityReceipt, ...]:
        counts[5] += 1
        return original_reconstruct(
            self,
            expected_count=expected_count,
            expected_head_sha256=expected_head_sha256,
        )

    monkeypatch.setattr(MassiveHttpsClient, "_capture_final_authority_snapshot", count_snapshot)
    monkeypatch.setattr(MassiveHttpsClient, "_descriptor_sha256", staticmethod(count_digest))
    monkeypatch.setattr(os, "listdir", count_receipt_listdir)
    monkeypatch.setattr(os, "open", count_open)
    monkeypatch.setattr(os, "read", count_read)
    monkeypatch.setattr(
        MassiveHttpsClient,
        "_read_verified_authority_receipt_chain",
        count_reconstruction,
    )

    with client.exclusive_bundle():
        result = client._resolve_authority_guard_locked(install_cache=False)
        assert result is not None
        spec = client._authority_final_boundary_spec(result)
        counts[:] = [0, 0, 0, 0, 0, 0]
        client._execute_after_converged_final_boundary_lease(spec, lambda _: None)
        small = tuple(counts)
        existing_count = len(tuple(receipt_root.iterdir()))
        for sequence in range(existing_count + 1, 2_185):
            digest = sha256(f"synthetic-receipt-{sequence}".encode()).hexdigest()
            (receipt_root / f"receipt-{sequence:08d}-{digest}.json").write_bytes(b"{}")
        durable_receipts = tuple(receipt_root.iterdir())
        assert len(durable_receipts) == 2_184
        receipt_file_identities.update(
            (path.stat().st_dev, path.stat().st_ino) for path in durable_receipts
        )
        large_snapshot = original_snapshot(client)
        large_result = replace(result, snapshot=large_snapshot)
        large_spec = client._authority_final_boundary_spec(large_result)
        counts[:] = [0, 0, 0, 0, 0, 0]
        client._execute_after_converged_final_boundary_lease(large_spec, lambda _: None)
        large = tuple(counts)

    assert small == large
    assert small[2:] == (0, 0, 0, 0)


def test_hot_guarded_writes_reread_only_changed_targets_and_cache_loss_reconstructs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    large_relative = "scratch/large.json"
    client.write_private_json(large_relative, {"payload": "x" * (2 * 1024**2)}, replace=False)
    original = MassiveHttpsClient._read_optional_private_file
    large_reads = 0

    def count_large_reads(self: MassiveHttpsClient, relative_path: str) -> _PrivateFileRead | None:
        nonlocal large_reads
        if relative_path == large_relative:
            large_reads += 1
        return original(self, relative_path)

    monkeypatch.setattr(MassiveHttpsClient, "_read_optional_private_file", count_large_reads)

    for sequence in range(4):
        client.write_private_json(
            f"scratch/incremental-{sequence:03d}.json", {"sequence": sequence}, replace=False
        )

    assert large_reads == 0

    client._verified_authority_targets.clear()
    client._ensure_authority_guard_resolved()

    assert large_reads == 1


def test_guarded_publication_reads_each_new_target_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    target = "scratch/single-verification.json"
    original = MassiveHttpsClient._read_optional_private_file
    target_reads = 0

    def count_target_reads(self: MassiveHttpsClient, relative_path: str) -> _PrivateFileRead | None:
        nonlocal target_reads
        if relative_path == target:
            target_reads += 1
        return original(self, relative_path)

    monkeypatch.setattr(MassiveHttpsClient, "_read_optional_private_file", count_target_reads)

    client.write_private_json(target, {"value": 1}, replace=False)

    assert target_reads == 1


def test_locked_metrics_boundary_appends_one_guarded_receipt(tmp_path: Path) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    control_path = client._private_root / "state" / "authority-write-guard.json"
    before = cast(int, json.loads(control_path.read_bytes())["receipt_count"])

    with client._metrics_lock():
        client._network_bytes += 1
        client._persist_metrics()

    after = cast(int, json.loads(control_path.read_bytes())["receipt_count"])
    receipt_root = client._private_root / "state" / "authority-receipts"
    appended = next(
        path
        for path in receipt_root.iterdir()
        if json.loads(path.read_bytes())["control_sequence"] == after
    )
    assert after == before + 1
    assert json.loads(appended.read_bytes())["semantic_label"] == "acquisition_metrics"


def test_every_transition_still_rejects_unrelated_target_tampering(tmp_path: Path) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    first = client.write_private_json("scratch/first.json", {"value": 1}, replace=False)
    client.write_private_json("scratch/second.json", {"value": 2}, replace=False)
    first.write_bytes(b'{"value":999}')

    with pytest.raises(MassiveResponseDriftError, match=r"incomplete or inconsistent"):
        client.write_private_json("scratch/third.json", {"value": 3}, replace=False)

    assert (client._private_root / "state" / "generation-tombstone.json").is_file()


def test_descriptor_anchored_target_scan_rejects_unrelated_file_after_root_replacement(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    private = tmp_path / "private"
    displaced = tmp_path / "private-displaced"

    with client.exclusive_bundle():
        control = client._read_authority_control_direct()
        assert control is not None
        private.replace(displaced)
        shutil.copytree(displaced, private)
        unreceipted = (
            displaced / "generations" / client.generation_id / "scratch" / "unreceipted.json"
        )
        unreceipted.parent.mkdir(exist_ok=True)
        unreceipted.write_bytes(b"{}")

        with pytest.raises(MassiveResponseDriftError, match=r"ancestry|root"):
            client._validate_authority_receipt_targets(control)


def test_descriptor_anchored_receipt_scan_rejects_hidden_extra_after_root_replacement(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    private = tmp_path / "private"
    displaced = tmp_path / "private-displaced"

    with client.exclusive_bundle():
        control = client._read_authority_control_direct()
        assert control is not None
        private.replace(displaced)
        shutil.copytree(displaced, private)
        receipt_root = (
            displaced / "generations" / client.generation_id / "state" / "authority-receipts"
        )
        (receipt_root / f"receipt-99999999-{'f' * 64}.json").write_bytes(b"{}")
        client._verified_authority_receipts.clear()
        client._verified_authority_latest.clear()
        client._verified_authority_targets.clear()
        client._verified_authority_control = None

        with pytest.raises(MassiveResponseDriftError, match=r"ancestry|root"):
            client._validate_authority_receipt_targets(control)


def test_receipt_reconstruction_rejects_journal_ancestor_rebinding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    state_root = client._private_root / "state"
    displaced_state = client._private_root / "state-displaced"
    original_listdir = os.listdir
    receipt_scans = 0

    def rebind_state_during_receipt_scan(path: int) -> list[str]:
        nonlocal receipt_scans
        entries = original_listdir(path)
        receipt_scans += 1
        if receipt_scans == 2:
            state_root.replace(displaced_state)
            shutil.copytree(displaced_state, state_root)
        return entries

    client._verified_authority_receipts.clear()
    client._verified_authority_latest.clear()
    client._verified_authority_targets.clear()
    client._verified_authority_control = None
    client._verified_authority_control_binding = None
    client._verified_authority_snapshot = None
    monkeypatch.setattr(os, "listdir", rebind_state_during_receipt_scan)

    with client.exclusive_bundle():
        control = client._read_authority_control_direct()
        assert control is not None
        with pytest.raises(MassiveResponseDriftError, match=r"ancestry|directory"):
            client._validate_authority_receipt_targets(control)


def test_receipt_reconstruction_rejects_same_name_substitution_at_final_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    receipt_root = client._private_root / "state" / "authority-receipts"
    victim = next(iter(receipt_root.iterdir()))
    original_listdir = os.listdir
    receipt_scans = 0

    def substitute_during_final_scan(path: int) -> list[str]:
        nonlocal receipt_scans
        entries = original_listdir(path)
        receipt_scans += 1
        if receipt_scans == 2:
            replacement = receipt_root / "replacement.json"
            replacement.write_bytes(b"{}")
            replacement.replace(victim)
        return entries

    monkeypatch.setattr(os, "listdir", substitute_during_final_scan)
    client._verified_authority_receipts.clear()
    client._verified_authority_latest.clear()
    client._verified_authority_targets.clear()
    client._verified_authority_control = None

    with client.exclusive_bundle():
        control = client._read_authority_control_direct()
        assert control is not None
        with pytest.raises(MassiveResponseDriftError, match="changed during validation"):
            client._validate_authority_receipt_targets(control)


def test_cached_target_same_name_substitution_is_rejected_before_reuse(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    target = client.write_private_json("scratch/cached-binding.json", {"value": 1}, replace=False)
    replacement = target.with_name("replacement.json")
    replacement.write_bytes(target.read_bytes())
    replacement.replace(target)

    with pytest.raises(MassiveResponseDriftError, match=r"incomplete or inconsistent"):
        client._ensure_authority_guard_resolved()

    assert (client._private_root / "state" / "generation-tombstone.json").is_file()


def test_byte_identical_control_inode_replacement_is_rejected(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    control = client._private_root / "state" / "authority-write-guard.json"
    replacement = control.with_name("replacement.json")
    replacement.write_bytes(control.read_bytes())
    replacement.replace(control)

    with pytest.raises(MassiveResponseDriftError, match=r"incomplete or inconsistent"):
        client.write_private_json("scratch/blocked.json", {"value": 1}, replace=False)

    assert (client._private_root / "state" / "generation-tombstone.json").is_file()


def test_final_commit_rejects_out_of_transaction_mutation_without_installing_cache(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    relative = "scratch/pending.json"
    content = client._canonical_json_bytes({"value": 1})
    request_id = sha256(f"{client.generation_id}:{relative}".encode()).hexdigest()
    cached_before = (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )

    with client.exclusive_bundle():
        control, pending = client._begin_authority_transaction(
            request_id=request_id,
            semantic_label="private_json",
            sequence=0,
            target=relative,
            state_sha256=sha256(content).hexdigest(),
        )
        target = client._private_path(relative)
        client._ensure_directory(target.parent)
        client._atomic_immutable(target, content)
        victim = client._private_root / "state" / "deadline-lineage" / "genesis.json"
        replacement = victim.with_name("replacement.json")
        replacement.write_bytes(victim.read_bytes())
        replacement.replace(victim)

        with pytest.raises(MassiveResponseDriftError, match="outside the transaction"):
            client._commit_authority_transaction(control, pending)

    assert cached_before == (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )


def test_commit_rejects_same_name_journal_replacement_before_descriptor_append(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    journal = client._private_root / "state" / "authority-receipts"
    displaced = client._private_root / "state" / "authority-receipts-displaced"
    original = MassiveHttpsClient._atomic_immutable_at
    replaced = False

    def replace_before_append(
        self: MassiveHttpsClient, parent_descriptor: int, name: str, content: bytes
    ) -> object:
        nonlocal replaced
        if not replaced:
            replaced = True
            journal.replace(displaced)
            shutil.copytree(displaced, journal)
        return original(self, parent_descriptor, name, content)

    monkeypatch.setattr(MassiveHttpsClient, "_atomic_immutable_at", replace_before_append)

    with pytest.raises(MassiveResponseDriftError, match=r"incomplete|ambiguous"):
        client.write_private_json("scratch/journal-rebind.json", {"value": 1}, replace=False)

    assert replaced
    assert (client._private_root / "state" / "generation-tombstone.json").is_file()


def test_commit_rejects_same_name_state_directory_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    state = client._private_root / "state"
    displaced = client._private_root / "state-displaced"
    original = MassiveHttpsClient._atomic_immutable
    replaced = False

    def replace_state_after_target(self: MassiveHttpsClient, target: Path, content: bytes) -> None:
        nonlocal replaced
        original(self, target, content)
        if not replaced and target.name == "state-rebind.json":
            replaced = True
            state.replace(displaced)
            shutil.copytree(displaced, state)

    monkeypatch.setattr(MassiveHttpsClient, "_atomic_immutable", replace_state_after_target)

    with pytest.raises(MassiveResponseDriftError, match=r"incomplete|ambiguous"):
        client.write_private_json("scratch/state-rebind.json", {"value": 1}, replace=False)

    assert replaced
    assert (client._private_root / "state" / "generation-tombstone.json").is_file()


def test_commit_rejects_deleted_new_receipt_before_cache_installation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    cached_before = (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )
    original = MassiveHttpsClient._read_bound_regular_at
    deleted = False

    def delete_after_receipt_read(
        self: MassiveHttpsClient, parent_descriptor: int, name: str
    ) -> _PrivateFileRead:
        nonlocal deleted
        result = original(self, parent_descriptor, name)
        if name.startswith("receipt-") and not deleted:
            deleted = True
            os.unlink(name, dir_fd=parent_descriptor)
            os.fsync(parent_descriptor)
        return result

    monkeypatch.setattr(MassiveHttpsClient, "_read_bound_regular_at", delete_after_receipt_read)

    with pytest.raises(MassiveResponseDriftError, match=r"incomplete|ambiguous"):
        client.write_private_json("scratch/missing-new-receipt.json", {"value": 1}, replace=False)

    assert deleted
    assert cached_before == (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )


def test_commit_rejects_same_inode_new_receipt_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    original = MassiveHttpsClient._read_bound_regular_at
    corrupted = False

    def corrupt_after_receipt_read(
        self: MassiveHttpsClient, parent_descriptor: int, name: str
    ) -> _PrivateFileRead:
        nonlocal corrupted
        result = original(self, parent_descriptor, name)
        if name.startswith("receipt-") and not corrupted:
            corrupted = True
            descriptor = os.open(name, os.O_WRONLY, dir_fd=parent_descriptor)
            try:
                os.ftruncate(descriptor, 0)
                os.write(descriptor, b"X" * len(result.content))
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        return result

    monkeypatch.setattr(MassiveHttpsClient, "_read_bound_regular_at", corrupt_after_receipt_read)

    with pytest.raises(MassiveResponseDriftError, match=r"incomplete|ambiguous"):
        client.write_private_json("scratch/corrupt-new-receipt.json", {"value": 1}, replace=False)

    assert corrupted
    assert (client._private_root / "state" / "generation-tombstone.json").is_file()


def test_commit_rejects_receipt_mutation_during_final_journal_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    journal = client._private_root / "state" / "authority-receipts"
    existing = {path.name for path in journal.iterdir()}
    cached_before = (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )
    original = MassiveHttpsClient._open_final_boundary_file
    corrupted = False

    def corrupt_during_final_journal_binding(
        self: MassiveHttpsClient,
        parent_descriptor: int,
        expected: Any,
    ) -> Any:
        nonlocal corrupted
        result = original(self, parent_descriptor, expected)
        if expected.label != "new private authority receipt" or corrupted:
            return result
        control = self._read_bound_authority_control_direct()
        new_receipts = sorted(path for path in journal.iterdir() if path.name not in existing)
        if control is not None and control[0].phase == "RECEIPT" and new_receipts:
            corrupted = True
            victim = new_receipts[0]
            victim.write_bytes(b"X" * victim.stat().st_size)
        return result

    monkeypatch.setattr(
        MassiveHttpsClient,
        "_open_final_boundary_file",
        corrupt_during_final_journal_binding,
    )

    with pytest.raises(MassiveResponseDriftError, match=r"incomplete|ambiguous"):
        client.write_private_json("scratch/final-receipt-race.json", {"value": 1}, replace=False)

    assert corrupted
    assert cached_before == (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )


def test_final_lease_rejects_journal_rebinding_after_suffix_content_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    journal = client._private_root / "state" / "authority-receipts"
    displaced = client._private_root / "state" / "authority-receipts-final-displaced"
    cached_before = (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )
    original = MassiveHttpsClient._open_final_boundary_file
    rebound = False

    def rebind_after_receipt_content(
        self: MassiveHttpsClient, parent_descriptor: int, expected: Any
    ) -> Any:
        nonlocal rebound
        result = original(self, parent_descriptor, expected)
        if expected.label == "new private authority receipt" and not rebound:
            rebound = True
            journal.replace(displaced)
            shutil.copytree(displaced, journal)
        return result

    monkeypatch.setattr(
        MassiveHttpsClient, "_open_final_boundary_file", rebind_after_receipt_content
    )

    with pytest.raises(MassiveResponseDriftError, match=r"incomplete|ambiguous"):
        client.write_private_json("scratch/final-journal-lease.json", {"value": 1}, replace=False)

    assert rebound
    assert cached_before == (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )


def test_final_lease_rejects_consumed_target_substitution_without_cache_advance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    relative = "scratch/final-consumed-target.json"
    target = client.write_private_json(relative, {"value": 1}, replace=False)
    cached_before = (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )
    original = MassiveHttpsClient._open_final_boundary_file
    substituted = False

    def substitute_after_consumed_content(
        self: MassiveHttpsClient, parent_descriptor: int, expected: Any
    ) -> Any:
        nonlocal substituted
        result = original(self, parent_descriptor, expected)
        if expected.label == "consumed private authority target" and not substituted:
            substituted = True
            replacement = target.with_name("final-consumed-target-replacement.json")
            replacement.write_bytes(target.read_bytes())
            replacement.replace(target)
        return result

    monkeypatch.setattr(
        MassiveHttpsClient, "_open_final_boundary_file", substitute_after_consumed_content
    )

    with pytest.raises(MassiveResponseDriftError, match=r"canonical|binding|filesystem|snapshot"):
        client.read_private_json(relative)

    assert substituted
    assert cached_before == (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )


def test_atomic_immutable_rejects_same_name_substitution_at_return_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    original = MassiveHttpsClient._read_bound_regular_at
    substituted = False

    def substitute_after_target_read(
        self: MassiveHttpsClient, parent_descriptor: int, name: str
    ) -> _PrivateFileRead:
        nonlocal substituted
        result = original(self, parent_descriptor, name)
        if name == "final-binding.json" and not substituted:
            substituted = True
            replacement = ".final-binding-replacement.tmp"
            descriptor = os.open(
                replacement,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                0o600,
                dir_fd=parent_descriptor,
            )
            try:
                os.write(descriptor, result.content)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            os.replace(
                replacement, name, src_dir_fd=parent_descriptor, dst_dir_fd=parent_descriptor
            )
            os.fsync(parent_descriptor)
        return result

    monkeypatch.setattr(MassiveHttpsClient, "_read_bound_regular_at", substitute_after_target_read)

    with client.exclusive_bundle():
        target = client._private_path("scratch/final-binding.json")
        client._ensure_directory(target.parent)
        with pytest.raises(MassiveResponseDriftError, match="durable binding"):
            client._atomic_immutable(target, b'{"value":1}')

    assert substituted


def test_atomic_immutable_rejects_parent_rebind_preserving_target_inode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    target = client._private_path("scratch/parent-binding.json")
    with client.exclusive_bundle():
        client._ensure_directory(target.parent)
    displaced = target.parent.with_name("scratch-displaced")
    original = MassiveHttpsClient._bundle_ancestry_binding
    rebound = False

    def rebind_parent_during_final_ancestry(self: MassiveHttpsClient) -> object:
        nonlocal rebound
        result = original(self)
        if target.exists() and not rebound:
            rebound = True
            target.parent.replace(displaced)
            target.parent.mkdir(mode=0o700)
            os.link(displaced / target.name, target)
        return result

    monkeypatch.setattr(
        MassiveHttpsClient,
        "_bundle_ancestry_binding",
        rebind_parent_during_final_ancestry,
    )

    with client.exclusive_bundle():
        with pytest.raises(MassiveResponseDriftError, match=r"parent|canonical|ancestry"):
            client._atomic_immutable(target, b'{"value":1}')

    assert rebound
    assert target.stat().st_ino == (displaced / target.name).stat().st_ino


def test_authority_use_rejects_target_replacement_after_validation_without_cache_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    relative = "scratch/read-binding.json"
    target = client.write_private_json(relative, {"value": 1}, replace=False)
    cached_before = (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )
    original = MassiveHttpsClient._read_authority_bound_optional_private_file
    replaced = False

    def replace_before_read(self: MassiveHttpsClient, relative_path: str) -> object:
        nonlocal replaced
        if relative_path == relative and not replaced:
            replaced = True
            replacement = target.with_name("read-binding-replacement.json")
            replacement.write_bytes(target.read_bytes())
            replacement.replace(target)
        return original(self, relative_path)

    monkeypatch.setattr(
        MassiveHttpsClient,
        "_read_authority_bound_optional_private_file",
        replace_before_read,
    )

    with pytest.raises(MassiveResponseDriftError, match="descriptor read"):
        client.read_private_json(relative)

    assert cached_before == (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )


def test_final_snapshot_rejects_stale_control_binding_without_cache_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    control = client._private_root / "state" / "authority-write-guard.json"
    cached_before = (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )
    original = MassiveHttpsClient._capture_final_authority_snapshot
    replaced = False

    def replace_control_before_final_snapshot(
        self: MassiveHttpsClient,
    ) -> object:
        nonlocal replaced
        if not replaced:
            replaced = True
            replacement = control.with_name("control-replacement.json")
            replacement.write_bytes(control.read_bytes())
            replacement.replace(control)
        return original(self)

    monkeypatch.setattr(
        MassiveHttpsClient,
        "_capture_final_authority_snapshot",
        replace_control_before_final_snapshot,
    )

    with pytest.raises(MassiveResponseDriftError, match=r"incomplete or inconsistent"):
        client._ensure_authority_guard_resolved()

    assert cached_before == (
        tuple(client._verified_authority_receipts),
        dict(client._verified_authority_latest),
        dict(client._verified_authority_targets),
        client._verified_authority_control,
        client._verified_authority_control_binding,
        client._verified_authority_snapshot,
    )


def test_descriptor_bound_tombstone_cannot_be_concealed_by_root_rebinding(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    private = tmp_path / "private"
    displaced = tmp_path / "private-displaced"

    with client.exclusive_bundle():
        private.replace(displaced)
        shutil.copytree(displaced, private)
        tombstone = (
            private / "generations" / client.generation_id / "state" / "generation-tombstone.json"
        )
        tombstone.write_bytes(b"{}")

        with pytest.raises(MassiveResponseDriftError, match=r"ancestry|root"):
            client._require_generation_open()


def test_cache_loss_reconstruction_rejects_a_missing_receipt(tmp_path: Path) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    receipt_root = client._private_root / "state" / "authority-receipts"
    next(iter(receipt_root.iterdir())).unlink()
    client._verified_authority_receipts.clear()
    client._verified_authority_latest.clear()
    client._verified_authority_targets.clear()
    client._verified_authority_control = None
    client._verified_authority_control_binding = None
    client._verified_authority_snapshot = None

    with pytest.raises(MassiveResponseDriftError, match=r"incomplete or inconsistent"):
        client._ensure_authority_guard_resolved()

    assert (client._private_root / "state" / "generation-tombstone.json").is_file()


def test_cached_journal_binding_rejects_an_injected_extra_receipt(tmp_path: Path) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    receipt_root = client._private_root / "state" / "authority-receipts"
    (receipt_root / f"receipt-99999999-{'f' * 64}.json").write_bytes(b"{}")

    with pytest.raises(MassiveResponseDriftError, match=r"incomplete or inconsistent"):
        client.write_private_json("scratch/blocked-extra.json", {"value": 1}, replace=False)

    assert (client._private_root / "state" / "generation-tombstone.json").is_file()


def test_compact_head_reconstructs_and_rejects_a_tampered_immutable_chain(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    client.write_private_json("scratch/evidence.json", {"value": 1}, replace=False)
    receipt_root = client._private_root / "state" / "authority-receipts"
    next(iter(receipt_root.iterdir())).write_bytes(b"{}")
    client._verified_authority_receipts.clear()
    client._verified_authority_latest.clear()
    client._verified_authority_control = None

    with pytest.raises(MassiveResponseDriftError, match=r"incomplete or inconsistent"):
        client._ensure_authority_guard_resolved()

    assert (client._private_root / "state" / "generation-tombstone.json").is_file()


def test_equal_wall_time_never_waives_monotonic_request_interval(tmp_path: Path) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    opener = FakeOpener(
        [
            FakeResponse(MassiveHttpsClient._massive_url(request)),
            FakeResponse(MassiveHttpsClient._massive_url(request)),
        ]
    )
    clock = FakeClock()
    client = _client(tmp_path, opener, clock)

    client.acquire(request)
    client.acquire(request)

    assert clock.sleeps == [12.5, 12.5]


def test_preinitialized_clients_share_root_monotonic_pacing_state(tmp_path: Path) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    clock = FakeClock()
    first_opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request))])
    second_opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request))])
    first = _client(tmp_path, first_opener, clock)
    second = _client(tmp_path, second_opener, clock)

    first.acquire(request)
    second.acquire(request)

    assert clock.sleeps == [12.5, 12.5]
    assert len(first_opener.requests) == 1
    assert len(second_opener.requests) == 1


def test_blocked_process_owes_full_cooldown_after_acquiring_its_lease(tmp_path: Path) -> None:
    context = get_context("fork")
    private = tmp_path / "private"
    repository = tmp_path / "repository"
    private.mkdir()
    repository.mkdir()
    parent_clock = FakeClock()
    first = MassiveHttpsClient(
        api_key="unit-test-secret",
        private_root=private,
        repository_root=repository,
        opener=FakeOpener([]),
        monotonic=parent_clock.monotonic,
        sleep=parent_clock.sleep,
        now=lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
    )
    shared_clock = context.Value("d", 0.0)
    requested_sleep = context.Value("d", 0.0)
    started = context.Event()
    first_sampled = context.Event()
    acquired = context.Event()

    def acquire_in_second_process() -> None:
        sample_count = 0

        def monotonic() -> float:
            nonlocal sample_count
            sample_count += 1
            with shared_clock.get_lock():
                value = float(shared_clock.value)
            if sample_count == 1:
                first_sampled.set()
            return value

        def sleep(seconds: float) -> None:
            with requested_sleep.get_lock():
                requested_sleep.value = max(float(requested_sleep.value), seconds)
            with shared_clock.get_lock():
                shared_clock.value = float(shared_clock.value) + seconds

        request = HistoricalDataRequest("/v3/reference/tickers")
        started.set()
        client = MassiveHttpsClient(
            api_key="unit-test-secret",
            private_root=private,
            repository_root=repository,
            opener=FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request))]),
            monotonic=monotonic,
            sleep=sleep,
            now=lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
        )
        client.acquire(request)
        acquired.set()

    process = context.Process(target=acquire_in_second_process)
    with first.exclusive_bundle():
        process.start()
        assert started.wait(timeout=5)
        assert first_sampled.wait(timeout=5)
        with shared_clock.get_lock():
            shared_clock.value = 20.0
        assert not acquired.wait(timeout=0.1)
    process.join(timeout=10)

    assert process.exitcode == 0
    assert acquired.is_set()
    assert float(requested_sleep.value) >= 12.5


def test_root_lock_serializes_distinct_generation_leases(tmp_path: Path) -> None:
    first = _client(tmp_path, FakeOpener([]), FakeClock())
    second = _client(tmp_path, FakeOpener([]), FakeClock())
    first_entered = Event()
    release_first = Event()
    second_entered = Event()

    def hold_first() -> None:
        with first.exclusive_bundle():
            first_entered.set()
            assert release_first.wait(timeout=5)

    def enter_second() -> None:
        with second.exclusive_bundle():
            second_entered.set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        first_future = executor.submit(hold_first)
        assert first_entered.wait(timeout=5)
        second_future = executor.submit(enter_second)
        assert not second_entered.wait(timeout=0.05)
        release_first.set()
        first_future.result(timeout=5)
        second_future.result(timeout=5)

    assert second_entered.is_set()
    assert (tmp_path / "private" / ".massive-exclusive-bundle.lock").is_file()


def test_nested_sibling_roots_reenter_one_parent_lease_without_deadlock(
    tmp_path: Path,
) -> None:
    context = get_context("fork")
    first_private = tmp_path / "first-private"
    second_private = tmp_path / "second-private"
    repository = tmp_path / "repository"
    first_private.mkdir()
    second_private.mkdir()
    repository.mkdir()
    entered = context.Event()

    def enter_nested_sibling_leases() -> None:
        first = MassiveHttpsClient(
            api_key="unit-test-secret",
            private_root=first_private,
            repository_root=repository,
            opener=FakeOpener([]),
            monotonic=FakeClock().monotonic,
            sleep=FakeClock().sleep,
            now=lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
        )
        second = MassiveHttpsClient(
            api_key="unit-test-secret",
            private_root=second_private,
            repository_root=repository,
            opener=FakeOpener([]),
            monotonic=FakeClock().monotonic,
            sleep=FakeClock().sleep,
            now=lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
        )
        with first.exclusive_bundle():
            with second.exclusive_bundle():
                assert first._authority_lock_held()
                assert second._authority_lock_held()
                entered.set()

    process = context.Process(target=enter_nested_sibling_leases)
    process.start()
    process.join(timeout=10)
    if process.is_alive():
        process.terminate()
        process.join(timeout=5)

    assert not process.is_alive()
    assert process.exitcode == 0
    assert entered.is_set()
    assert (first_private / ".massive-exclusive-bundle.lock").is_file()
    assert (second_private / ".massive-exclusive-bundle.lock").is_file()


def test_nested_sibling_roots_share_parent_monotonic_pacing_authority(
    tmp_path: Path,
) -> None:
    first_private = tmp_path / "first-private"
    second_private = tmp_path / "second-private"
    repository = tmp_path / "repository"
    first_private.mkdir()
    second_private.mkdir()
    repository.mkdir()
    request = HistoricalDataRequest("/v3/reference/tickers")
    clock = FakeClock()
    first_opener = FakeOpener(
        [
            FakeResponse(MassiveHttpsClient._massive_url(request)),
            FakeResponse(MassiveHttpsClient._massive_url(request)),
        ]
    )
    second_opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request))])
    first = MassiveHttpsClient(
        api_key="unit-test-secret",
        private_root=first_private,
        repository_root=repository,
        opener=first_opener,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
    )
    second = MassiveHttpsClient(
        api_key="unit-test-secret",
        private_root=second_private,
        repository_root=repository,
        opener=second_opener,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
    )

    with first.exclusive_bundle():
        first.acquire(request)
        second.acquire(request)
        first.acquire(request)

    assert clock.sleeps == [12.5, 12.5, 12.5]
    assert clock.value == 37.5
    assert len(first_opener.requests) == 2
    assert len(second_opener.requests) == 1


@pytest.mark.parametrize("target_name", ("first-private", "second-private"))
def test_parent_lease_blocks_competing_process_from_either_sibling_root(
    tmp_path: Path, target_name: str
) -> None:
    context = get_context("fork")
    first_private = tmp_path / "first-private"
    second_private = tmp_path / "second-private"
    repository = tmp_path / "repository"
    first_private.mkdir()
    second_private.mkdir()
    repository.mkdir()
    first = MassiveHttpsClient(
        api_key="unit-test-secret",
        private_root=first_private,
        repository_root=repository,
        opener=FakeOpener([]),
        monotonic=FakeClock().monotonic,
        sleep=FakeClock().sleep,
        now=lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
    )
    MassiveHttpsClient(
        api_key="unit-test-secret",
        private_root=second_private,
        repository_root=repository,
        opener=FakeOpener([]),
        monotonic=FakeClock().monotonic,
        sleep=FakeClock().sleep,
        now=lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
    )
    started = context.Event()
    entered = context.Event()

    def enter_competing_root() -> None:
        started.set()
        MassiveHttpsClient(
            api_key="unit-test-secret",
            private_root=tmp_path / target_name,
            repository_root=repository,
            opener=FakeOpener([]),
            monotonic=FakeClock().monotonic,
            sleep=FakeClock().sleep,
            now=lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
        )
        entered.set()

    process = context.Process(target=enter_competing_root)
    with first.exclusive_bundle():
        process.start()
        assert started.wait(timeout=5)
        assert not entered.wait(timeout=0.2)
    process.join(timeout=10)

    assert process.exitcode == 0
    assert entered.is_set()


def test_parent_anchor_serializes_root_rename_and_recreation_across_processes(
    tmp_path: Path,
) -> None:
    context = get_context("fork")
    private = tmp_path / "private"
    repository = tmp_path / "repository"
    private.mkdir()
    repository.mkdir()
    parent_clock = FakeClock()
    first = MassiveHttpsClient(
        api_key="unit-test-secret",
        private_root=private,
        repository_root=repository,
        opener=FakeOpener([]),
        monotonic=parent_clock.monotonic,
        sleep=parent_clock.sleep,
        now=lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
    )
    started = context.Event()
    entered = context.Event()

    def construct_against_recreated_root() -> None:
        started.set()
        child_clock = FakeClock()
        MassiveHttpsClient(
            api_key="unit-test-secret",
            private_root=private,
            repository_root=repository,
            opener=FakeOpener([]),
            monotonic=child_clock.monotonic,
            sleep=child_clock.sleep,
            now=lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
        )
        entered.set()

    process = context.Process(target=construct_against_recreated_root)
    displaced = tmp_path / "private-displaced"
    with first.exclusive_bundle():
        private.replace(displaced)
        private.mkdir()
        process.start()
        assert started.wait(timeout=5)
        assert not entered.wait(timeout=0.2)
    process.join(timeout=10)

    assert process.exitcode == 0
    assert entered.is_set()
    assert (displaced / "generations" / first.generation_id).is_dir()
    assert len(tuple((private / "generations").iterdir())) == 1


def test_replacing_lock_marker_cannot_create_a_second_lock_domain(tmp_path: Path) -> None:
    first = _client(tmp_path, FakeOpener([]), FakeClock())
    second = _client(tmp_path, FakeOpener([]), FakeClock())
    first_entered = Event()
    release_first = Event()
    second_entered = Event()
    marker = tmp_path / "private" / ".massive-exclusive-bundle.lock"

    def hold_first() -> None:
        with first.exclusive_bundle():
            first_entered.set()
            assert release_first.wait(timeout=5)

    def enter_second() -> None:
        with second.exclusive_bundle():
            second_entered.set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        first_future = executor.submit(hold_first)
        assert first_entered.wait(timeout=5)
        displaced = marker.with_name("displaced-lock-marker")
        marker.replace(displaced)
        marker.write_bytes(b"")
        second_future = executor.submit(enter_second)
        assert not second_entered.wait(timeout=0.05)
        release_first.set()
        first_future.result(timeout=5)
        second_future.result(timeout=5)

    assert second_entered.is_set()


def test_swapped_publication_parent_cannot_redirect_atomic_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    horizon = FrozenProbeHorizon(
        client.generation_id,
        CALENDAR_VERSION,
        UtcTimestamp(datetime(2026, 8, 19, 23, tzinfo=UTC)),
        sessions,
    )
    probe = client._private_root / "probe"
    probe.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    original = MassiveHttpsClient._write_temp
    swapped = False

    def swap_after_temp(parent_descriptor: int, content: bytes) -> str:
        nonlocal swapped
        temporary = original(parent_descriptor, content)
        if not swapped:
            swapped = True
            probe.replace(client._private_root / "displaced-probe")
            probe.symlink_to(outside, target_is_directory=True)
        return temporary

    monkeypatch.setattr(MassiveHttpsClient, "_write_temp", staticmethod(swap_after_temp))
    with pytest.raises((OSError, ValueError, MassiveResponseDriftError)):
        client.persist_probe_horizon(horizon)

    assert list(outside.iterdir()) == []
    with pytest.raises(MassiveResponseDriftError, match="permanently invalid"):
        client.acquire(HistoricalDataRequest("/v3/reference/tickers"))


def test_post_link_publication_ambiguity_leaves_generation_inert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    horizon = FrozenProbeHorizon(
        client.generation_id,
        CALENDAR_VERSION,
        UtcTimestamp(datetime(2026, 8, 19, 23, tzinfo=UTC)),
        sessions,
    )
    original = MassiveHttpsClient._atomic_immutable

    def fail_after_link(current: MassiveHttpsClient, target: Path, content: bytes) -> None:
        original(current, target, content)
        if target.name == "horizon.json":
            raise OSError("synthetic post-link fsync ambiguity")

    monkeypatch.setattr(MassiveHttpsClient, "_atomic_immutable", fail_after_link)
    with pytest.raises(MassiveResponseDriftError, match="ambiguous"):
        client.persist_probe_horizon(horizon)

    assert (client._private_root / "probe" / "horizon.json").is_file()
    assert not (client._private_root / "final-summary.json").exists()
    with pytest.raises(MassiveResponseDriftError, match="permanently invalid"):
        client.acquire(HistoricalDataRequest("/v3/reference/tickers"))


def test_startup_control_write_failure_aborts_and_retains_inert_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    private_root = tmp_path / "private"
    repository_root = tmp_path / "repository"
    private_root.mkdir()
    repository_root.mkdir()
    original = MassiveHttpsClient._atomic_replace
    failed = False

    def fail_first_control_write(client: MassiveHttpsClient, target: Path, content: bytes) -> None:
        nonlocal failed
        if not failed and target.name == "authority-write-guard.json":
            failed = True
            raise OSError("synthetic startup control failure")
        original(client, target, content)

    monkeypatch.setattr(MassiveHttpsClient, "_atomic_replace", fail_first_control_write)
    with pytest.raises(MassiveAcquisitionError, match=r"startup|authority BEGIN"):
        MassiveHttpsClient(
            api_key="unit-test-secret",
            private_root=private_root,
            repository_root=repository_root,
            opener=FakeOpener([]),
            monotonic=FakeClock().monotonic,
            sleep=FakeClock().sleep,
            now=lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
        )

    generations = tuple((private_root / "generations").iterdir())
    assert len(generations) == 1
    assert generations[0].is_dir()


def test_only_proven_completed_generation_publishes_one_typed_final_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    horizon = FrozenProbeHorizon(
        client.generation_id,
        CALENDAR_VERSION,
        UtcTimestamp(datetime(2026, 8, 19, 23, tzinfo=UTC)),
        sessions,
    )
    client.persist_probe_horizon(horizon)
    evidence = ProviderProbeEvidence(
        tuple(
            ProviderProbeCheck(category, True, f"{category.value} exact synthetic evidence")
            for category in PROVIDER_PROBE_CATEGORIES
        ),
        16,
        "a" * 64,
        290,
        128 * 1024**2,
        16,
        999,
        25.0,
    )
    bundle_id = client._probe_bundle_id(sessions)
    checkpoint_sha256 = "b" * 64
    client._completed_probe = _CompletedProbe(
        client.generation_id,
        bundle_id,
        horizon.state_sha256,
        checkpoint_sha256,
        evidence,
        AcquisitionBudget(),
    )
    monkeypatch.setattr(client, "_exact_frozen_probe_horizon", lambda: horizon)
    monkeypatch.setattr(
        client,
        "_provider_checkpoint",
        lambda _: {
            "artifacts": {label: {} for label in _probe_artifact_order(1)},
            "pending_requests": {},
            "state_sha256": checkpoint_sha256,
        },
    )
    monkeypatch.setattr(
        client,
        "_verify_checkpoint_artifact_bindings",
        lambda *_args, **_kwargs: (tuple(range(16)), {}, {}),
    )
    summary = {
        "artifact_count": 16,
        "artifact_manifest_sha256": "a" * 64,
        "blocker": None,
        "calendar": {
            "first_session": sessions[0].session_date.isoformat(),
            "last_session": sessions[-1].session_date.isoformat(),
            "session_count": 500,
            "version": CALENDAR_VERSION,
        },
        "checks": [
            *(item.as_dict() for item in evidence.checks),
            {
                "evidence": (
                    "current plus bulk projects 306 requests, 134218727 bytes, "
                    "5744 seconds; free 1000000000000, required 2415919104"
                ),
                "name": "request_byte_time_disk_estimates",
                "passed": True,
            },
        ],
        "cheapest_paid_tier_fix": (
            "not applicable; the Basic probe passed and no purchase is authorized"
        ),
        "completed_at": "2026-08-19T23:01:00Z",
        "elapsed_seconds": 25,
        "estimated_bulk": {
            "duration_seconds": 5719,
            "raw_bytes": 128 * 1024**2,
            "requests": 290,
        },
        "free_disk_bytes": 10**12,
        "minimum_request_interval_seconds": 12.5,
        "outcome": "PASS",
        "passed": True,
        "progress_snapshot_available": True,
        "request_count": 16,
        "required_free_disk_bytes": 2_415_919_104,
        "response_bytes": 999,
        "schema_version": 4,
        "started_at": "2026-08-19T23:00:00Z",
    }
    passing = PrivateProbeReport.from_value(summary)
    client._network_requests = evidence.request_count
    client._network_bytes = evidence.response_bytes
    client._persist_metrics()

    client.persist_probe_report(passing)
    binding = client._verified_empirical_probe_binding()

    final_path = client._private_root / "final-summary.json"
    envelope = json.loads(final_path.read_bytes())
    assert envelope == {
        "generation_id": client.generation_id,
        "request_id": passing.report_sha256,
        "schema_version": 1,
        "semantic_label": "final_probe_summary",
        "sequence": 16,
        "summary": summary,
        "summary_sha256": passing.report_sha256,
        "target_path": "final-summary.json",
    }
    assert binding.horizon == horizon
    assert binding.summary_digest == passing.report_sha256

    original_refresh = client._require_fresh_durable_duration
    original_read = client._read_private_bytes
    serve_hostile_envelope = False

    def refresh_then_substitute(context: str) -> tuple[datetime, float]:
        nonlocal serve_hostile_envelope
        result = original_refresh(context)
        serve_hostile_envelope = True
        return result

    def substitute_schema_and_sequence(relative_path: str) -> bytes:
        content = original_read(relative_path)
        if relative_path != "final-summary.json" or not serve_hostile_envelope:
            return content
        hostile = json.loads(content)
        hostile["schema_version"] = 2
        hostile["sequence"] = 15
        return client._canonical_json_bytes(hostile)

    monkeypatch.setattr(client, "_require_fresh_durable_duration", refresh_then_substitute)
    monkeypatch.setattr(client, "_read_private_bytes", substitute_schema_and_sequence)
    with pytest.raises(MassiveResponseDriftError, match="altered persisted probe evidence"):
        client._verified_empirical_probe_binding()

    blocked_client = _client(tmp_path, FakeOpener([]), FakeClock())
    blocked = PrivateProbeReport.from_value(
        {
            "blocker": "synthetic blocker",
            "outcome": "BLOCKER",
            "passed": False,
            "request_count": 0,
            "schema_version": 4,
        }
    )
    with pytest.raises(MassiveResponseDriftError, match="fully completed passing"):
        blocked_client.persist_probe_report(blocked)
    assert not (blocked_client._private_root / "final-summary.json").exists()


def test_fabricated_passing_report_without_completed_probe_is_rejected(tmp_path: Path) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    fabricated = PrivateProbeReport.from_value(
        {
            "blocker": None,
            "outcome": "PASS",
            "passed": True,
            "request_count": 0,
            "schema_version": 4,
        }
    )

    with pytest.raises(MassiveResponseDriftError, match="fully completed passing"):
        client.persist_probe_report(fabricated)
    assert not (client._private_root / "final-summary.json").exists()


def test_legacy_probe_report_schema_fails_closed() -> None:
    with pytest.raises(ValueError, match="schema"):
        PrivateProbeReport.from_value(
            {"blocker": None, "outcome": "PASS", "passed": True, "schema_version": 3}
        )


@pytest.mark.parametrize(
    "path",
    ("final-summary.json", "./final-summary.json", "FINAL-SUMMARY.JSON"),
)
def test_generic_json_writer_rejects_final_summary_and_aliases(tmp_path: Path, path: str) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())

    with pytest.raises(MassiveAcquisitionError, match="reserved"):
        client.write_private_json(path, {"passed": True}, replace=False)


def test_failed_probe_abort_makes_current_generation_inert(tmp_path: Path) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request))])
    client = _client(tmp_path, opener, FakeClock())

    client.abort_generation()

    with pytest.raises(MassiveResponseDriftError, match="permanently invalid"):
        client.acquire(request)
    assert opener.requests == []
    assert not (client._private_root / "final-summary.json").exists()


def test_four_transport_failures_report_verified_progress_without_restart_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opener = FakeOpener([URLError("synthetic transport failure") for _ in range(4)])
    clock = FakeClock()
    client = _client(tmp_path, opener, clock)
    monkeypatch.setattr(
        "ai_trading_lab.application.real_data_validation.shutil.disk_usage",
        lambda _: SimpleNamespace(free=20 * 1024**3),
    )

    report = MassiveAvailabilityProbe(
        client,
        private_root=tmp_path / "private",
        now=lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
    ).run()

    empty_manifest_sha256 = sha256(b"[]").hexdigest()
    failed_root = client._private_root
    checkpoint = json.loads((failed_root / "probe/provider-checkpoint.json").read_bytes())
    assert report.outcome is AvailabilityProbeStatus.BLOCKER
    assert report.progress_snapshot_available is True
    assert report.request_count == 4
    assert report.response_bytes == 0
    assert report.elapsed_seconds == 50
    assert report.artifact_count == 0
    assert report.artifact_manifest_sha256 == empty_manifest_sha256
    assert report.blocker == "mandatory same-generation probe failed closed"
    assert report.failure_diagnostic == ProbeFailureDiagnostic(ProbeFailureClass.TRANSPORT_FAILURE)
    assert set(checkpoint["pending_requests"]) == {"grouped_daily_canary"}
    assert checkpoint["artifacts"] == {}
    assert (failed_root / "state/generation-tombstone.json").is_file()
    assert not (failed_root / "final-summary.json").exists()
    with pytest.raises(MassiveResponseDriftError, match="permanently invalid"):
        client.acquire(HistoricalDataRequest("/v3/reference/tickers"))
    assert len(opener.requests) == 4

    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    context = get_context("fork")
    inherited_result = context.Queue()

    def read_inherited_progress() -> None:
        try:
            client.probe_progress(sessions)
        except Exception as error:
            inherited_result.put((type(error).__name__, str(error)))
        else:
            inherited_result.put(("UNEXPECTED_SUCCESS", ""))

    process = context.Process(target=read_inherited_progress)
    process.start()
    process.join(timeout=10)
    assert process.exitcode == 0
    assert inherited_result.get(timeout=1) == (
        "MassiveAcquisitionError",
        "inherited Massive HTTPS client has no child-process authority; create a fresh client",
    )

    restarted = _client(tmp_path, FakeOpener([]), FakeClock())
    assert restarted.generation_id != client.generation_id
    assert restarted._private_root != failed_root
    assert set(checkpoint["pending_requests"]) == {"grouped_daily_canary"}
    assert (failed_root / "state/generation-tombstone.json").is_file()

    captured = cast(_FailedProbeProgress, client._failed_probe_progress)
    monkeypatch.setattr(
        client,
        "_failed_probe_progress",
        replace(captured, checkpoint_sha256="0" * 64),
    )
    with pytest.raises(MassiveResponseDriftError, match=r"progress .* invalid"):
        client.probe_progress(sessions)
    monkeypatch.setattr(
        client,
        "_failed_probe_progress",
        replace(captured, metrics_sha256="0" * 64),
    )
    with pytest.raises(MassiveResponseDriftError, match=r"progress .* invalid"):
        client.probe_progress(sessions)
    assert len(opener.requests) == 4


def test_spy_clean_checkpoint_failure_preserves_diagnostic_without_progress_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = FakeClock()
    client = _client(tmp_path, FakeOpener([]), clock)
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    spy_request = dated_spy_benchmark_request(sessions[0].session_date)
    spy_body = json.dumps(
        {"results": _spy_benchmark_detail(), "status": "OK"}, separators=(",", ":")
    ).encode("ascii")
    opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(spy_request), spy_body)])
    client._opener = opener
    original_write = client._write_provider_checkpoint

    def fail_final_spy_checkpoint(checkpoint: dict[str, object]) -> dict[str, object]:
        artifacts = cast(dict[str, object], checkpoint["artifacts"])
        pending = cast(dict[str, object], checkpoint["pending_requests"])
        if _SPY_BENCHMARK_DETAIL_LABEL in artifacts and not pending:
            raise OSError("private path headers query request-id payload")
        return original_write(checkpoint)

    monkeypatch.setattr(client, "_write_provider_checkpoint", fail_final_spy_checkpoint)

    def fail_after_spy_publication(
        exact_sessions: tuple[XnysSession, ...], budget: AcquisitionBudget
    ) -> ProviderProbeEvidence:
        assert exact_sessions == sessions
        checkpoint = client._provider_checkpoint(client._probe_bundle_id(exact_sessions))
        prerequisites = (
            (
                "grouped_daily_canary",
                HistoricalDataRequest(
                    f"/v2/aggs/grouped/locale/us/market/stocks/{sessions[-1].session_date}",
                    (("adjusted", "false"), ("include_otc", "false")),
                ),
                b'{"results":[]}',
            ),
            (
                "dated_xnys_membership_page_1",
                dated_xnys_common_stock_membership_request(sessions[0].session_date),
                json.dumps(
                    {"count": 50, "results": _active_membership_rows(), "status": "OK"},
                    separators=(",", ":"),
                ).encode("ascii"),
            ),
        )
        artifacts = cast(dict[str, object], checkpoint["artifacts"])
        for label, request, body in prerequisites:
            artifacts[label] = client._freeze(request, body, 200).artifact.as_dict()
        checkpoint = client._write_provider_checkpoint(checkpoint)
        client._fetch_probe_artifact(_SPY_BENCHMARK_DETAIL_LABEL, spy_request, budget, checkpoint)
        raise AssertionError("failed SPY checkpoint adoption unexpectedly returned")

    monkeypatch.setattr(client, "probe_availability", fail_after_spy_publication)
    monkeypatch.setattr(
        "ai_trading_lab.application.real_data_validation.shutil.disk_usage",
        lambda _: SimpleNamespace(free=20 * 1024**3),
    )

    report = MassiveAvailabilityProbe(
        client,
        private_root=tmp_path / "private",
        now=lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
    ).run()

    diagnostic = ProbeFailureDiagnostic(ProbeFailureClass.LOCAL_ARTIFACT_PERSISTENCE_OR_INTEGRITY)
    assert report.outcome is AvailabilityProbeStatus.BLOCKER
    assert report.failure_diagnostic == diagnostic
    assert report.progress_snapshot_available is False
    assert report.request_count is None
    assert report.response_bytes is None
    assert report.elapsed_seconds is None
    assert report.artifact_count is None
    assert report.artifact_manifest_sha256 is None
    assert client._failed_probe_progress is None
    assert len(opener.requests) == 1
    assert any(
        path.parent.name == spy_request.request_id
        for path in (client._private_root / "manifests").rglob("*.json")
    )
    assert any(
        path.parent.name == spy_request.request_id
        for path in (client._private_root / "raw").rglob("*.json")
    )
    assert (client._private_root / "state/probe-failure-diagnostic.json").is_file()
    assert not (client._private_root / "final-summary.json").exists()
    assert not (client._private_root / "empirical").exists()
    assert client.probe_failure_diagnostic() == diagnostic
    with pytest.raises(MassiveResponseDriftError, match="permanently invalid"):
        client.acquire(HistoricalDataRequest("/v3/reference/tickers"))
    assert len(opener.requests) == 1


def test_clock_rollback_and_forward_jump_cannot_extend_duration(tmp_path: Path) -> None:
    rollback_clock = ScriptedClock()
    rollback_request = HistoricalDataRequest("/v3/reference/tickers")
    rollback_opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(rollback_request))])
    rollback_client = _client(
        tmp_path / "rollback", rollback_opener, rollback_clock, now=rollback_clock.now
    )
    _prepare_duration_budget(rollback_client, 10)
    rollback_clock.advance(5)
    rollback_client._persist_metrics()
    rollback_clock.advance(-1, wall=True, monotonic=False)

    with pytest.raises(MassiveResponseDriftError, match="backward wall clock"):
        rollback_client.acquire(rollback_request)
    assert rollback_opener.requests == []

    forward_clock = ScriptedClock()
    forward_request = HistoricalDataRequest("/v3/reference/tickers")
    forward_opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(forward_request))])
    forward_client = _client(
        tmp_path / "forward", forward_opener, forward_clock, now=forward_clock.now
    )
    _prepare_duration_budget(forward_client, 10)
    forward_clock.advance(10, monotonic=False)

    with pytest.raises(MassiveAcquisitionError, match="duration"):
        forward_client.acquire(forward_request)
    assert forward_opener.requests == []


def test_unchanged_duration_budget_does_not_rewrite_probe_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    checkpoint = _new_probe_checkpoint(client)
    with client.exclusive_bundle():
        client._write_provider_checkpoint(checkpoint)

    writes = 0
    original_write = MassiveHttpsClient._write_provider_checkpoint

    def counted_write(instance: MassiveHttpsClient, value: dict[str, object]) -> dict[str, object]:
        nonlocal writes
        writes += 1
        return original_write(instance, value)

    monkeypatch.setattr(MassiveHttpsClient, "_write_provider_checkpoint", counted_write)
    with client.exclusive_bundle():
        with client._metrics_lock():
            client._refresh_metrics_for_attempt(persist=False)
            client._prepare_duration_budget(AcquisitionBudget())

    assert writes == 0


def test_fixed_wall_reports_advancing_monotonic_request_duration(tmp_path: Path) -> None:
    class FixedWallClock(ScriptedClock):
        def sleep(self, seconds: float) -> None:
            FakeClock.sleep(self, seconds)

    clock = FixedWallClock()
    first = HistoricalDataRequest("/v3/reference/tickers", (("limit", "1"),))
    second = HistoricalDataRequest("/v3/reference/splits", (("limit", "1"),))
    opener = FakeOpener(
        [
            FakeResponse(MassiveHttpsClient._massive_url(first)),
            FakeResponse(MassiveHttpsClient._massive_url(second)),
        ]
    )
    client = _client(tmp_path, opener, clock, now=clock.now)

    client.acquire(first)
    client.acquire(second)

    assert clock.wall_value == 0.0
    assert clock.value == 25.0
    assert client.elapsed_seconds >= clock.value
    metrics = cast(dict[str, object], client.read_private_json("state/acquisition-metrics.json"))
    duration_floor = metrics["duration_elapsed_floor_microseconds"]
    assert type(duration_floor) is int
    assert duration_floor >= 25_000_000


@pytest.mark.parametrize(
    "historical_request",
    (
        HistoricalDataRequest("/v3/reference/unit-test-secret"),
        HistoricalDataRequest("/v3/reference/%75nit-test-secret"),
        HistoricalDataRequest("/v3/reference/tickers", (("opaque", "unit-test-secret"),)),
        HistoricalDataRequest("/v3/reference/tickers", (("opaque", "%2575nit-test-secret"),)),
    ),
)
def test_request_rejects_api_key_in_path_or_query_value_before_url_or_persistence(
    tmp_path: Path, historical_request: HistoricalDataRequest
) -> None:
    secret = "unit-test-secret"
    opener = FakeOpener([FakeResponse("https://api.massive.com/v3/reference/tickers")])
    client = _client(tmp_path, opener, FakeClock(), api_key=secret)

    with pytest.raises(MassiveAuthorizationError, match="credential material"):
        client.acquire(historical_request)

    assert opener.requests == []
    retained = b"".join(
        path.read_bytes() for path in (tmp_path / "private").rglob("*") if path.is_file()
    )
    assert secret.encode("ascii") not in retained


@pytest.mark.parametrize(
    "name",
    ("apiKey", "authorization", "%61pi_key", "%2561pi_key", "%41uthorization"),
)
def test_request_rejects_plain_and_encoded_secret_query_names(name: str) -> None:
    with pytest.raises(ValueError, match="credentials"):
        HistoricalDataRequest("/v3/reference/tickers", ((name, "prohibited"),))


@pytest.mark.parametrize(
    "value",
    (
        "https://example.com/v3/reference/tickers",
        "http://api.massive.com/v3/reference/tickers",
    ),
)
def test_pagination_rejects_non_allowlisted_absolute_destinations(
    tmp_path: Path, value: str
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    with pytest.raises(MassiveAcquisitionError, match="allowlisted HTTPS host"):
        client._request_from_url(value)


@pytest.mark.parametrize(
    "value",
    (
        "https://user:password@api.massive.com/v3/reference/tickers",
        "https://api.massive.com/v3/reference/tickers#fragment",
        "https://api.massive.com/v3/reference/tickers#",
    ),
)
def test_pagination_rejects_userinfo_and_fragments(tmp_path: Path, value: str) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    with pytest.raises(MassiveAcquisitionError, match=r"unsafe authority|authorization material"):
        client._request_from_url(value)


@pytest.mark.parametrize(
    "historical_request",
    (
        HistoricalDataRequest("/v3/reference/tickers", (("cursor", "Basic dXNlcjpwYXNz"),)),
        HistoricalDataRequest("/v3/reference/tickers", (("cursor", "Bearer opaque-token"),)),
        HistoricalDataRequest("/v3/reference/tickers", (("cursor", "dXNlcjpwYXNz"),)),
        HistoricalDataRequest("/v3/reference/tickers", (("cursor", "WkhObGNqcHdZWE56"),)),
        HistoricalDataRequest("/v3/reference/tickers", (("cursor", "dTpw"),)),
        HistoricalDataRequest(
            "/v3/reference/tickers",
            (("cursor", b64encode(b'{"Authorization":"Basic dTpw"}').decode("ascii")),),
        ),
        HistoricalDataRequest("/v3/reference/tickers", (("cursor", "api_key=synthetic-leak"),)),
        HistoricalDataRequest(
            "/v3/reference/tickers",
            (("cursor", "https://user:password@example.invalid/next"),),
        ),
    ),
)
def test_url_construction_rejects_authorization_and_base64_userinfo(
    historical_request: HistoricalDataRequest,
) -> None:
    with pytest.raises(MassiveAuthorizationError, match="authorization material"):
        MassiveHttpsClient._massive_url(historical_request)


@pytest.mark.parametrize(
    "value",
    (
        "https://api.massive.com/v3/reference/tickers?cursor=dXNlcjpwYXNz",
        "https://api.massive.com/v3/reference/tickers?cursor=Basic%20dXNlcjpwYXNz",
        "https://api.massive.com/v3/reference/tickers?cursor=dTpw",
        "https://api.massive.com/v3/reference/tickers?%252561pi_key=opaque",
    ),
)
def test_pagination_url_rejects_base64_and_encoded_query_name_bypasses(
    tmp_path: Path, value: str
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    with pytest.raises((MassiveAuthorizationError, MassiveAcquisitionError, ValueError)):
        client._request_from_url(value)


@pytest.mark.parametrize("encoding_layers", (1, 2))
def test_adapter_rejects_base64_encoded_configured_key_before_transport(
    tmp_path: Path, encoding_layers: int
) -> None:
    secret = "unit-test-secret"
    encoded_secret_bytes = secret.encode("ascii")
    for _ in range(encoding_layers):
        encoded_secret_bytes = b64encode(encoded_secret_bytes)
    encoded_secret = encoded_secret_bytes.decode("ascii")
    request = HistoricalDataRequest("/v3/reference/tickers", (("cursor", encoded_secret),))
    opener = FakeOpener([FakeResponse("https://api.massive.com/v3/reference/tickers")])
    client = _client(tmp_path, opener, FakeClock(), api_key=secret)

    with pytest.raises(MassiveAuthorizationError, match="credential material") as caught:
        client.acquire(request)

    assert secret not in str(caught.value)
    assert opener.requests == []


def test_pagination_rejects_configured_key_before_request_identity(tmp_path: Path) -> None:
    secret = "unit-test-secret"
    client = _client(tmp_path, FakeOpener([]), FakeClock(), api_key=secret)

    with pytest.raises(MassiveAuthorizationError, match="credential material") as caught:
        client._request_from_url(f"https://api.massive.com/v3/reference/tickers?cursor={secret}")

    assert secret not in str(caught.value)


def test_probe_rejects_configured_key_before_pending_checkpoint(tmp_path: Path) -> None:
    secret = "unit-test-secret"
    client = _client(tmp_path, FakeOpener([]), FakeClock(), api_key=secret)
    request = HistoricalDataRequest("/v3/reference/tickers", (("cursor", secret),))
    checkpoint = _new_probe_checkpoint(client)

    with pytest.raises(MassiveAuthorizationError, match="credential material"):
        client._fetch_probe_artifact(
            "dated_xnys_membership_page_1", request, AcquisitionBudget(), checkpoint
        )

    assert client.read_private_json("probe/provider-checkpoint.json") is None


def test_pending_probe_control_uses_prepared_budget_and_commits_synthetic_response(
    tmp_path: Path,
) -> None:
    request = HistoricalDataRequest(
        "/v2/aggs/grouped/locale/us/market/stocks/2026-08-19",
        (("adjusted", "false"), ("include_otc", "false")),
    )
    body = b'{"results":[]}'
    opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request), body)])
    client = _client(tmp_path, opener, FakeClock())
    checkpoint = _new_probe_checkpoint(client)

    with client.exclusive_bundle():
        payload, checkpoint = client._fetch_probe_artifact(
            "grouped_daily_canary", request, AcquisitionBudget(), checkpoint
        )
        persisted = client._validated_provider_checkpoint(
            client.read_private_json("probe/provider-checkpoint.json"),
            expected_bundle_id=_bundle_id(client),
            require_clean=True,
        )

    assert payload.body == body
    assert len(opener.requests) == 1
    assert client.network_requests == 1
    assert client.network_bytes == len(body)
    assert persisted["pending_requests"] == {}
    assert cast(dict[str, object], persisted["artifacts"])["grouped_daily_canary"] == (
        payload.artifact.as_dict()
    )
    assert not (client._private_root / "state" / "generation-tombstone.json").exists()


def test_single_read_streaming_stops_trickle_at_cumulative_monotonic_deadline(
    tmp_path: Path,
) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    body = b"abcdefghijkl"

    # This deterministic model reproduces the rejected repair: one outer ``read`` drains twelve
    # transport fragments and advances past the deadline before its caller can sample the clock.
    rejected_clock = ScriptedClock()
    rejected = TrickleFragmentResponse(
        MassiveHttpsClient._massive_url(request),
        body,
        clock=rejected_clock,
        fragment_bytes=1,
        seconds_per_fragment=1.0,
    )
    assert rejected.read(1024 * 1024) == body
    assert rejected.transport_fragments == len(body)
    assert rejected_clock.value == float(len(body))

    # The adapter instead observes each single-read fragment. After the mandatory 12.5-second
    # cooldown, the third one-second fragment crosses a 15-second generation deadline.
    clock = ScriptedClock()
    response = TrickleFragmentResponse(
        MassiveHttpsClient._massive_url(request),
        body,
        clock=clock,
        fragment_bytes=1,
        seconds_per_fragment=1.0,
    )
    client = _client(tmp_path, FakeOpener([response]), clock, now=clock.now)

    with pytest.raises(MassiveAcquisitionError, match="cumulative duration cap"):
        client._acquire_bounded(request, AcquisitionBudget(maximum_duration_seconds=15))

    assert response.read_amounts == []
    assert len(response.read1_amounts) == 3
    assert response.transport_fragments == 3
    assert response._position == 3
    assert client.network_bytes == 16 * 1024 * 1024
    persisted = cast(
        dict[str, object],
        json.loads((client._private_root / "state" / "acquisition-metrics.json").read_bytes()),
    )
    assert persisted["network_bytes"] == 16 * 1024 * 1024
    assert (client._private_root / "state" / "generation-tombstone.json").is_file()


def test_interrupted_fragment_read_keeps_conservative_durable_reservation(
    tmp_path: Path,
) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    response = InterruptingRead1Response(
        MassiveHttpsClient._massive_url(request), b"x" * 100, interrupt_after_bytes=7
    )
    client = _client(tmp_path, FakeOpener([response]), FakeClock())

    with pytest.raises(KeyboardInterrupt, match="interrupted response read"):
        client.acquire(request)

    assert response.read1_calls == 2
    assert response._position == 7
    assert client.network_bytes == 16 * 1024 * 1024
    persisted = cast(dict[str, object], client.read_private_json("state/acquisition-metrics.json"))
    assert persisted["network_bytes"] == 16 * 1024 * 1024


def test_failed_fragment_read_keeps_conservative_durable_reservation(
    tmp_path: Path,
) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    response = FailingRead1Response(MassiveHttpsClient._massive_url(request), b"unread")
    client = _client(tmp_path, FakeOpener([response]), FakeClock(), maximum_attempts=1)

    with pytest.raises(MassiveAcquisitionError, match=r"HTTPS boundary \(OSError\)"):
        client.acquire(request)

    assert response._position == 0
    assert client.network_bytes == 16 * 1024 * 1024
    persisted = cast(dict[str, object], client.read_private_json("state/acquisition-metrics.json"))
    assert persisted["network_bytes"] == 16 * 1024 * 1024


def test_fragment_stream_never_reads_beyond_raw_byte_cap(tmp_path: Path) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    response = FragmentingRead1Response(
        MassiveHttpsClient._massive_url(request), b"x" * 51, fragment_bytes=7
    )
    client = _client(tmp_path, FakeOpener([response]), FakeClock())

    with pytest.raises(MassiveAcquisitionError, match="cumulative raw-byte cap"):
        client._acquire_bounded(request, AcquisitionBudget(maximum_raw_bytes=50))

    assert response.read_amounts == []
    assert response._position == 50
    assert client.network_bytes == 50
    persisted = cast(dict[str, object], client.read_private_json("state/acquisition-metrics.json"))
    assert persisted["network_bytes"] == 50


def test_realistic_grouped_daily_response_uses_bounded_application_chunks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = HistoricalDataRequest(
        "/v2/aggs/grouped/locale/us/market/stocks/2026-08-19",
        (("adjusted", "false"), ("include_otc", "false")),
    )
    rows = [
        {
            "T": f"S{index:05d}",
            "c": 101.25,
            "h": 102.0,
            "l": 99.75,
            "n": 100 + index,
            "o": 100.0,
            "t": 1_754_435_600_000 + index,
            "v": 1_000_000 + index,
            "vw": 101.125,
        }
        for index in range(12_000)
    ]
    body = json.dumps(
        {
            "adjusted": False,
            "queryCount": len(rows),
            "request_id": "synthetic-grouped-daily",
            "results": rows,
            "resultsCount": len(rows),
            "status": "OK",
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("ascii")
    response = FragmentingRead1Response(
        MassiveHttpsClient._massive_url(request), body, fragment_bytes=16 * 1024
    )
    client = _client(tmp_path, FakeOpener([response]), FakeClock())
    control_path = client._private_root / "state" / "authority-write-guard.json"
    receipts_before = cast(int, json.loads(control_path.read_bytes())["receipt_count"])
    original_persist_metrics = MassiveHttpsClient._persist_metrics
    persist_calls = 0

    def count_persist_metrics(self: MassiveHttpsClient) -> float:
        nonlocal persist_calls
        if self is client:
            persist_calls += 1
        return original_persist_metrics(self)

    monkeypatch.setattr(MassiveHttpsClient, "_persist_metrics", count_persist_metrics)

    payload = client.acquire(request)

    receipts_after = cast(int, json.loads(control_path.read_bytes())["receipt_count"])
    assert len(rows) == 12_000
    assert 1024 * 1024 < len(body) < 2 * 1024 * 1024
    assert payload.body == body
    assert client.network_bytes == len(body)
    persisted = cast(dict[str, object], client.read_private_json("state/acquisition-metrics.json"))
    assert persisted["network_bytes"] == len(body)
    assert response.read_amounts == []
    # One EOF finishes the single application chunk and another closes the next
    # conservatively reserved application reservation.
    assert len(response.read1_amounts) == math.ceil(len(body) / (16 * 1024)) + 2
    assert persist_calls == 5
    assert receipts_after - receipts_before <= 128


def test_encoded_configured_key_in_response_is_not_frozen(tmp_path: Path) -> None:
    secret = "unit-test-secret"
    encoded = b64encode(secret.encode("ascii")).decode("ascii")
    request = HistoricalDataRequest("/v3/reference/tickers")
    body = json.dumps({"results": [], "synthetic_echo": encoded}).encode("ascii")
    opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request), body)])
    client = _client(tmp_path, opener, FakeClock(), api_key=secret)

    with pytest.raises(MassiveAcquisitionError, match="credential material"):
        client.acquire(request)

    assert not (tmp_path / "private" / "raw").exists()


@pytest.mark.parametrize(
    "encoded",
    (
        "%75nit-test-secret",
        "%2575nit-test-secret",
        "unit%2Dtest%2Dsecret",
        b64encode("☃unit-test-secret".encode()).decode("ascii"),
    ),
)
def test_percent_or_nonascii_wrapped_configured_key_in_response_is_not_frozen(
    tmp_path: Path, encoded: str
) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    body = json.dumps({"results": [], "synthetic_echo": encoded}).encode("utf-8")
    opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request), body)])
    client = _client(tmp_path, opener, FakeClock(), api_key="unit-test-secret")

    with pytest.raises(MassiveAcquisitionError, match="credential material"):
        client.acquire(request)

    assert not (tmp_path / "private" / "raw").exists()


def test_json_escaped_configured_key_is_rejected_from_response_and_private_json(
    tmp_path: Path,
) -> None:
    secret = 'unit"test'
    request = HistoricalDataRequest("/v3/reference/tickers")
    body = json.dumps({"results": [], "synthetic_echo": secret}).encode("ascii")
    opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request), body)])
    client = _client(tmp_path, opener, FakeClock(), api_key=secret)

    with pytest.raises(MassiveAcquisitionError, match="credential material"):
        client.acquire(request)
    with pytest.raises(MassiveAcquisitionError, match="credential material"):
        client.write_private_json("probe/synthetic.json", {"echo": secret}, replace=False)
    with pytest.raises(MassiveAcquisitionError, match="credential material"):
        client.write_private_json("probe/synthetic.json", {"echo": "unit%22test"}, replace=False)

    assert not (tmp_path / "private" / "raw").exists()
    assert not (tmp_path / "private" / "probe" / "synthetic.json").exists()


def test_composed_json_escaped_base64_key_is_rejected_everywhere(tmp_path: Path) -> None:
    secret = 'unit"test'
    encoded = b64encode(json.dumps(secret).encode("ascii")).decode("ascii")
    request = HistoricalDataRequest("/v3/reference/tickers")
    body = json.dumps({"results": [], "synthetic_echo": encoded}).encode("ascii")
    client = _client(
        tmp_path,
        FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request), body)]),
        FakeClock(),
        api_key=secret,
    )

    with pytest.raises(MassiveAcquisitionError, match="credential material"):
        client.acquire(request)
    with pytest.raises(MassiveAuthorizationError, match="credential material"):
        client._request_from_url(f"https://api.massive.com/v3/reference/tickers?cursor={encoded}")
    with pytest.raises(MassiveAcquisitionError, match="credential material"):
        client.write_private_json("probe/synthetic.json", {"echo": encoded}, replace=False)

    assert not (tmp_path / "private" / "raw").exists()
    assert not (tmp_path / "private" / "probe" / "synthetic.json").exists()


def test_base64_of_json_escaped_string_contents_is_rejected_everywhere(tmp_path: Path) -> None:
    secret = 'unit"test'
    encoded = b64encode(json.dumps(secret)[1:-1].encode("ascii")).decode("ascii")
    client = _client(tmp_path, FakeOpener([]), FakeClock(), api_key=secret)

    assert client._contains_configured_credential(encoded)
    assert client._body_contains_configured_credential(
        json.dumps({"echo": encoded}).encode("ascii")
    )
    assert client._object_contains_configured_credential({"echo": encoded})
    with pytest.raises(MassiveAuthorizationError, match="credential material"):
        client._request_from_url(f"https://api.massive.com/v3/reference/tickers?cursor={encoded}")
    with pytest.raises(MassiveAcquisitionError, match="credential material"):
        client.write_private_json("probe/synthetic.json", {"echo": encoded}, replace=False)


@pytest.mark.parametrize("encoded", ("unit%2541test", "unit%252541test"))
def test_every_percent_layer_is_checked_for_the_configured_key(
    tmp_path: Path, encoded: str
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock(), api_key="unit%41test")

    assert client._contains_configured_credential(encoded)
    assert client._body_contains_configured_credential(encoded.encode("ascii"))
    with pytest.raises(MassiveAcquisitionError, match="credential material"):
        client.write_private_json("probe/synthetic.json", {"echo": encoded}, replace=False)


@pytest.mark.parametrize("separator", ("\n", "\u00a0", "\u2003"))
def test_line_folded_base64_key_is_rejected_everywhere(tmp_path: Path, separator: str) -> None:
    encoded = f"dW5pdC10ZXN0{separator}LXNlY3JldA=="
    client = _client(tmp_path, FakeOpener([]), FakeClock(), api_key="unit-test-secret")

    assert client._contains_configured_credential(encoded)
    assert client._body_contains_configured_credential(encoded.encode("utf-8"))
    with pytest.raises(MassiveAcquisitionError, match="credential material"):
        client.write_private_json("probe/synthetic.json", {"echo": encoded}, replace=False)


def test_full_valid_minute_payload_does_not_exhaust_credential_scanning(tmp_path: Path) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock(), api_key="unit-test-secret")
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    sample = minute_sample_xnys_sessions(sessions)
    bars: list[dict[str, object]] = []
    for session in sample:
        current = session.opens_at.value
        while current < session.closes_at.value:
            bars.append(
                {
                    "c": 100.25,
                    "h": 100.5,
                    "l": 99.75,
                    "n": 42,
                    "o": 100.0,
                    "t": int(current.timestamp() * 1000),
                    "v": 1000,
                    "vw": 100.125,
                }
            )
            current += timedelta(minutes=1)

    statistics = MassiveHttpsClient._validate_sparse_session_minutes(bars, sample)
    body = json.dumps({"adjusted": False, "results": bars}).encode("ascii")

    assert len(bars) == 1770
    assert statistics.regular_bars == statistics.regular_capacity == 1770
    assert not client._body_contains_configured_credential(body)


@pytest.mark.parametrize(
    "credential_value",
    ("unit-test-secret", "dW5pdC10ZXN0LXNlY3JldA=="),
)
def test_duplicate_json_key_cannot_hide_credential_before_raw_freeze(
    tmp_path: Path, credential_value: str
) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    body = b'{"results":[],"echo":"' + credential_value.encode("ascii") + b'","echo":"safe"}'
    client = _client(
        tmp_path,
        FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request), body)]),
        FakeClock(),
    )

    with pytest.raises(MassiveResponseDriftError, match="duplicate object key"):
        client.acquire(request)

    assert not (tmp_path / "private" / "raw").exists()


def test_nonascii_wrapped_base64_credentials_fail_before_url_construction(
    tmp_path: Path,
) -> None:
    configured_wrapper = b64encode("☃unit-test-secret".encode()).decode("ascii")
    generic_wrapper = b64encode("☃Authorization: Basic dTpw".encode()).decode("ascii")
    client = _client(tmp_path, FakeOpener([]), FakeClock(), api_key="unit-test-secret")

    with pytest.raises(MassiveAuthorizationError, match="credential material"):
        client.acquire(
            HistoricalDataRequest("/v3/reference/tickers", (("cursor", configured_wrapper),))
        )
    with pytest.raises(MassiveAuthorizationError, match="authorization material"):
        MassiveHttpsClient._massive_url(
            HistoricalDataRequest("/v3/reference/tickers", (("cursor", generic_wrapper),))
        )


def test_malformed_pagination_rejects_key_before_parser_exception_chain(
    tmp_path: Path,
) -> None:
    secret = "unit-test-secret"
    client = _client(tmp_path, FakeOpener([]), FakeClock(), api_key=secret)

    with pytest.raises(MassiveAuthorizationError, match="credential material") as caught:
        client._request_from_url(f"https://api.massive.com/v3/reference/tickers?cursor=ok&{secret}")

    assert secret not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_malformed_pagination_port_does_not_expose_supplied_text(tmp_path: Path) -> None:
    supplied = "unit-test-secret"
    value = f"https://api.massive.com:{supplied}/v3/reference/tickers"
    client = _client(tmp_path, FakeOpener([]), FakeClock())

    with pytest.raises(
        MassiveAcquisitionError, match=r"pagination URL is invalid|credential material"
    ) as caught:
        client._request_from_url(value)

    assert supplied not in str(caught.value)
    assert caught.value.__cause__ is None


@pytest.mark.parametrize(
    "path",
    (
        "https://api.massive.com/v3/reference/tickers",
        "//api.massive.com/v3/reference/tickers",
        "/v3/reference/tickers#fragment",
        "/v3/reference/dXNlcjpwYXNz",
    ),
)
def test_caller_paths_reject_absolute_fragment_and_base64_credential_forms(path: str) -> None:
    try:
        request = HistoricalDataRequest(path)
    except ValueError:
        return
    with pytest.raises(MassiveAcquisitionError, match="path is not allowlisted"):
        MassiveHttpsClient._massive_url(request)


def test_safe_relative_paths_and_ordinary_query_parameters_are_accepted() -> None:
    request = HistoricalDataRequest(
        "/v3/reference/tickers",
        (
            ("active", "true"),
            ("date", "2025-12-24"),
            ("exchange", "XNYS"),
            ("limit", "2"),
            ("market", "stocks"),
            ("order", "asc"),
            ("sort", "ticker"),
            ("type", "CS"),
        ),
    )
    assert MassiveHttpsClient._massive_url(request).startswith(
        "https://api.massive.com/v3/reference/tickers?"
    )


def test_redirected_response_is_rejected_without_exposing_bearer_key(tmp_path: Path) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    opener = FakeOpener([FakeResponse("https://example.com/v3/reference/tickers")])
    client = _client(tmp_path, opener, FakeClock())

    with pytest.raises(MassiveAcquisitionError, match="final destination") as caught:
        client.acquire(request)

    assert "unit-test-secret" not in str(caught.value)


def test_literal_percent_characters_in_key_are_also_rejected_from_paths(tmp_path: Path) -> None:
    request = HistoricalDataRequest("/v3/reference/%41")
    opener = FakeOpener([FakeResponse("https://api.massive.com/v3/reference/A")])
    client = _client(tmp_path, opener, FakeClock(), api_key="%41")

    with pytest.raises(MassiveAuthorizationError, match="credential material"):
        client.acquire(request)

    assert opener.requests == []


def test_private_root_must_be_external_and_nonsymlinked(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    private_inside = repository / "private"
    private_inside.mkdir()
    clock = FakeClock()
    opener = FakeOpener([])
    with pytest.raises(ValueError, match="outside"):
        MassiveHttpsClient(
            api_key="test",
            private_root=private_inside,
            repository_root=repository,
            opener=opener,
            monotonic=clock.monotonic,
            sleep=clock.sleep,
        )

    actual = tmp_path / "actual"
    actual.mkdir()
    linked = tmp_path / "linked"
    linked.symlink_to(actual, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        MassiveHttpsClient(
            api_key="test",
            private_root=linked,
            repository_root=repository,
            opener=opener,
            monotonic=clock.monotonic,
            sleep=clock.sleep,
        )


def test_private_storage_failure_is_not_retried_as_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    opener = FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request))])
    clock = FakeClock()
    client = _client(tmp_path, opener, clock)

    def fail_storage(*args: object, **kwargs: object) -> AcquiredPayload:
        raise OSError("synthetic private storage failure")

    monkeypatch.setattr(client, "_freeze", fail_storage)
    with pytest.raises(OSError, match="synthetic private storage failure"):
        client.acquire(request)
    assert len(opener.requests) == 1


def test_accounting_persistence_failure_is_not_retried_as_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    opener = FakeOpener(
        [
            FakeResponse(MassiveHttpsClient._massive_url(request)),
            FakeResponse(MassiveHttpsClient._massive_url(request)),
        ]
    )
    client = _client(tmp_path, opener, FakeClock())
    original = MassiveHttpsClient._persist_metrics
    persist_calls = 0

    def fail_pre_read_debit(self: MassiveHttpsClient) -> float:
        nonlocal persist_calls
        persist_calls += 1
        if persist_calls == 2:
            raise OSError("synthetic accounting persistence failure")
        return original(self)

    monkeypatch.setattr(MassiveHttpsClient, "_persist_metrics", fail_pre_read_debit)

    with pytest.raises(MassiveAcquisitionError, match="accounting could not be persisted"):
        client.acquire(request)

    assert len(opener.requests) == 1
    assert len(opener.responses) == 1
    persisted = json.loads(
        (client._private_root / "state" / "acquisition-metrics.json").read_bytes()
    )
    assert persisted["network_requests"] == 1
    assert persisted["network_bytes"] == 0


def test_credential_must_be_header_safe_and_is_never_persisted_from_response(
    tmp_path: Path,
) -> None:
    opener = FakeOpener([])
    clock = FakeClock()
    with pytest.raises(MassiveAuthorizationError, match="unsafe") as caught:
        _client(tmp_path, opener, clock, api_key="secret\r\nInjected: value")
    assert "Injected" not in str(caught.value)

    secret = "response-echo-test-secret"
    request = HistoricalDataRequest("/v3/reference/tickers")
    echoing = FakeOpener(
        [FakeResponse(MassiveHttpsClient._massive_url(request), secret.encode("ascii"))]
    )
    client = _client(tmp_path, echoing, clock, api_key=secret)
    with pytest.raises(MassiveAcquisitionError, match="credential material"):
        client.acquire(request)
    retained = b"".join(
        path.read_bytes() for path in (tmp_path / "private").rglob("*") if path.is_file()
    )
    assert secret.encode("ascii") not in retained


@pytest.mark.parametrize(
    "mutation",
    (
        "top_unknown",
        "coerced_status",
        "raw_unknown",
        "coerced_finding",
    ),
)
def test_artifact_checkpoint_rejects_unknown_or_coerced_fields(
    tmp_path: Path, mutation: str
) -> None:
    request = HistoricalDataRequest("/v3/reference/tickers")
    client = _client(
        tmp_path,
        FakeOpener([FakeResponse(MassiveHttpsClient._massive_url(request))]),
        FakeClock(),
    )
    value = client.acquire(request).artifact.as_dict()
    if mutation == "top_unknown":
        value["unknown"] = "field"
    elif mutation == "coerced_status":
        value["status_code"] = 200.0
    else:
        raw = cast(dict[str, object], value["raw_artifact"])
        if mutation == "raw_unknown":
            raw["unknown"] = "field"
        else:
            quality = cast(dict[str, object], raw["quality"])
            findings = cast(list[dict[str, object]], quality["findings"])
            findings[0]["severity"] = 1

    with pytest.raises(ValueError, match="artifact checkpoint is invalid"):
        AcquiredArtifact.from_dict(value)


def test_interrupted_generation_is_inert_and_never_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _client(tmp_path, FakeOpener([]), FakeClock())
    prior_root = first._private_root
    marker = prior_root / "synthetic-partial.json"
    marker.write_bytes(b'{"partial":true}')

    second = _client(tmp_path, FakeOpener([]), FakeClock())

    assert second._private_root != prior_root
    assert marker.read_bytes() == b'{"partial":true}'
    assert not (second._private_root / "synthetic-partial.json").exists()


def test_bulk_estimate_uses_sparse_safe_dense_floor_and_extended_hours_projection() -> None:
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    sample = minute_sample_xnys_sessions(sessions)
    lengths = [1000, *([1] * 8), 950_000, 900_000, 850_000, 1, 1, 1, 1]
    artifacts = cast(
        tuple[AcquiredArtifact, ...],
        tuple(SimpleNamespace(byte_length=value) for value in lengths),
    )
    exact_extended = MassiveHttpsClient._validate_sparse_session_minutes(
        _sample_minute_bars(
            sample,
            dense_regular=True,
            premarket_counts=(29, 16, 27, 10, 4),
            after_hours_counts=(25, 17, 15, 16, 2),
        ),
        sample,
    )
    sparse = MassiveHttpsClient._validate_sparse_session_minutes(
        _sample_minute_bars(
            sample,
            dense_regular=False,
            premarket_counts=(1, 0, 0, 0, 0),
            after_hours_counts=(0, 0, 0, 0, 1),
        ),
        sample,
    )
    dense = MassiveHttpsClient._validate_sparse_session_minutes(
        _sample_minute_bars(sample, dense_regular=True), sample
    )

    requests, estimated_bytes = MassiveHttpsClient._estimate_bulk(
        artifacts, sessions, sample, (exact_extended, sparse, dense)
    )

    horizon_minutes = sum(
        int((value.closes_at.value - value.opens_at.value).total_seconds() // 60)
        for value in sessions
    )
    sample_minutes = sum(
        int((value.closes_at.value - value.opens_at.value).total_seconds() // 60)
        for value in sample
    )
    projected_bars = tuple(
        ((sample_minutes + stats.extended_hours_bars) * horizon_minutes + sample_minutes - 1)
        // sample_minutes
        for stats in (exact_extended, sparse, dense)
    )
    projected_bytes = tuple(
        (length * bars + stats.returned_bars - 1) // stats.returned_bars
        for length, bars, stats in zip(
            lengths[9:12], projected_bars, (exact_extended, sparse, dense), strict=True
        )
    )
    assert horizon_minutes == 194_100
    assert sample_minutes == 1_770
    assert exact_extended.returned_bars == 1_931
    assert exact_extended.extended_hours_bars == 161
    assert sparse.regular_bars == 10
    assert max(projected_bars) > horizon_minutes
    assert requests == 393
    assert estimated_bytes == max(projected_bytes) * 51 + 20_000 + 64 * 1024**2
    assert estimated_bytes > lengths[9] * horizon_minutes * 51 // sample_minutes
    with pytest.raises(MassiveResponseDriftError, match="minute statistics"):
        MassiveHttpsClient._estimate_bulk(artifacts, sessions, sample, (exact_extended, sparse))
    with pytest.raises(MassiveResponseDriftError, match="minute statistics"):
        MassiveHttpsClient._estimate_bulk(
            artifacts,
            sessions,
            sample,
            (replace(exact_extended, returned_bars=0), sparse, dense),
        )


def test_cursor_only_pagination_preserves_original_request_lineage(tmp_path: Path) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    original = HistoricalDataRequest(
        "/v3/reference/tickers",
        (("active", "true"), ("date", "2024-08-21"), ("exchange", "XNYS")),
    )
    original_request_id = original.request_id
    next_url = "https://api.massive.com/v3/reference/tickers?cursor=opaque%2F%2B%3D%3D"

    page_2 = client._scoped_pagination_request(next_url, original)

    assert page_2 == HistoricalDataRequest("/v3/reference/tickers", (("cursor", "opaque/+=="),))
    assert client._massive_url(page_2) == next_url
    assert original.request_id == original_request_id
    assert original.query == (
        ("active", "true"),
        ("date", "2024-08-21"),
        ("exchange", "XNYS"),
    )


def test_cursor_only_progress_validation_keeps_page_1_scope_and_page_2_binding(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    page_1 = dated_xnys_common_stock_membership_request(sessions[0].session_date)
    next_url = "https://api.massive.com/v3/reference/tickers?cursor=opaque-next-page"
    page_2 = client._scoped_pagination_request(next_url, page_1)

    client._validate_probe_progress_request("dated_xnys_membership_page_1", page_1, sessions)
    client._validate_probe_progress_request("dated_xnys_membership_page_2", page_2, sessions)
    assert page_2 == client._scoped_pagination_request(next_url, page_1)
    assert page_2 != client._scoped_pagination_request(
        "https://api.massive.com/v3/reference/tickers?cursor=different-page", page_1
    )

    changed_page_1 = HistoricalDataRequest(
        page_1.path,
        tuple((name, "false" if name == "active" else value) for name, value in page_1.query),
    )
    with pytest.raises(MassiveResponseDriftError, match="checkpoint label"):
        client._validate_probe_progress_request(
            "dated_xnys_membership_page_1", changed_page_1, sessions
        )
    repeated_filters = HistoricalDataRequest(
        page_1.path, (*page_1.query, ("cursor", "opaque-next-page"))
    )
    with pytest.raises(MassiveResponseDriftError, match="checkpoint label"):
        client._validate_probe_progress_request(
            "dated_xnys_membership_page_2", repeated_filters, sessions
        )


def test_cursor_only_checkpoint_cross_binds_frozen_page_1_next_url(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    checkpoint = _new_probe_checkpoint(client)
    page_1 = dated_xnys_common_stock_membership_request(sessions[0].session_date)
    next_url = "https://api.massive.com/v3/reference/tickers?cursor=opaque-next-page"
    page_2 = client._scoped_pagination_request(next_url, page_1)
    requests_and_bodies: tuple[tuple[str, HistoricalDataRequest, bytes], ...] = (
        (
            "grouped_daily_canary",
            HistoricalDataRequest(
                "/v2/aggs/grouped/locale/us/market/stocks/2026-08-19",
                (("adjusted", "false"), ("include_otc", "false")),
            ),
            b'{"results":[]}',
        ),
        (
            "dated_xnys_membership_page_1",
            page_1,
            json.dumps(
                {
                    "count": 25,
                    "next_url": next_url,
                    "results": _active_membership_rows()[:25],
                    "status": "OK",
                },
                separators=(",", ":"),
            ).encode("ascii"),
        ),
        (
            "dated_xnys_membership_page_2",
            page_2,
            json.dumps(
                {
                    "count": 25,
                    "results": _active_membership_rows()[25:],
                    "status": "OK",
                },
                separators=(",", ":"),
            ).encode("ascii"),
        ),
    )

    with client.exclusive_bundle():
        checkpoint_artifacts = cast(dict[str, object], checkpoint["artifacts"])
        for label, request, body in requests_and_bodies:
            checkpoint_artifacts[label] = client._freeze(request, body, 200).artifact.as_dict()
        checkpoint = client._write_provider_checkpoint(checkpoint)
        verified = client._validated_provider_checkpoint(
            client.read_private_json("probe/provider-checkpoint.json"),
            expected_bundle_id=client._probe_bundle_id(sessions),
            require_clean=True,
        )
        _, requests, _ = client._verify_checkpoint_artifact_bindings(
            verified, expected_sessions=sessions
        )

    assert requests["dated_xnys_membership_page_1"] == page_1
    assert requests["dated_xnys_membership_page_2"] == page_2


@pytest.mark.parametrize("invalid_evidence", ("membership", "benchmark"))
def test_probe_checkpoint_cannot_advance_past_repaired_identity_validation(
    tmp_path: Path,
    invalid_evidence: str,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    checkpoint = _new_probe_checkpoint(client)
    membership_rows = _active_membership_rows()
    benchmark = _spy_benchmark_detail()
    if invalid_evidence == "membership":
        membership_rows[0]["composite_figi"] = "malformed"
    else:
        benchmark["type"] = "CS"
    requests_and_bodies: tuple[tuple[str, HistoricalDataRequest, dict[str, object]], ...] = (
        (
            "grouped_daily_canary",
            HistoricalDataRequest(
                f"/v2/aggs/grouped/locale/us/market/stocks/{sessions[-1].session_date}",
                (("adjusted", "false"), ("include_otc", "false")),
            ),
            {"results": []},
        ),
        (
            "dated_xnys_membership_page_1",
            dated_xnys_common_stock_membership_request(sessions[0].session_date),
            {"count": 50, "results": membership_rows, "status": "OK"},
        ),
        (
            _SPY_BENCHMARK_DETAIL_LABEL,
            dated_spy_benchmark_request(sessions[0].session_date),
            {"results": benchmark, "status": "OK"},
        ),
    )

    with client.exclusive_bundle():
        artifacts = cast(dict[str, object], checkpoint["artifacts"])
        for label, request, body in requests_and_bodies:
            artifacts[label] = client._freeze(
                request,
                json.dumps(body, separators=(",", ":")).encode("ascii"),
                200,
            ).artifact.as_dict()
        with pytest.raises(MassiveResponseDriftError, match="semantic binding validation"):
            client._write_provider_checkpoint(checkpoint)


@pytest.mark.parametrize(
    ("next_url_mode", "accepted"),
    (("absent", True), ("null", True), ("non-null", False)),
)
def test_probe_spy_detail_enforces_shared_single_response_semantics(
    tmp_path: Path,
    next_url_mode: str,
    accepted: bool,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    checkpoint = _new_probe_checkpoint(client)
    benchmark_payload: dict[str, object] = {
        "results": _spy_benchmark_detail(),
        "status": "OK",
    }
    if next_url_mode == "null":
        benchmark_payload["next_url"] = None
    elif next_url_mode == "non-null":
        benchmark_payload["next_url"] = (
            "https://api.massive.com/v3/reference/tickers/SPY?cursor=unexpected"
        )
    requests_and_bodies: tuple[tuple[str, HistoricalDataRequest, dict[str, object]], ...] = (
        (
            "grouped_daily_canary",
            HistoricalDataRequest(
                f"/v2/aggs/grouped/locale/us/market/stocks/{sessions[-1].session_date}",
                (("adjusted", "false"), ("include_otc", "false")),
            ),
            {"results": []},
        ),
        (
            "dated_xnys_membership_page_1",
            dated_xnys_common_stock_membership_request(sessions[0].session_date),
            {"count": 50, "results": _active_membership_rows(), "status": "OK"},
        ),
        (
            _SPY_BENCHMARK_DETAIL_LABEL,
            dated_spy_benchmark_request(sessions[0].session_date),
            benchmark_payload,
        ),
    )

    with client.exclusive_bundle():
        artifacts = cast(dict[str, object], checkpoint["artifacts"])
        for label, request, body in requests_and_bodies:
            artifacts[label] = client._freeze(
                request,
                json.dumps(body, separators=(",", ":")).encode("ascii"),
                200,
            ).artifact.as_dict()
        if accepted:
            client._write_provider_checkpoint(checkpoint)
        else:
            with pytest.raises(MassiveResponseDriftError, match="semantic binding validation"):
                client._write_provider_checkpoint(checkpoint)


@pytest.mark.parametrize(
    ("value", "message"),
    (
        ("https://example.com/v3/reference/tickers?cursor=next", "HTTPS host"),
        ("http://api.massive.com/v3/reference/tickers?cursor=next", "HTTPS host"),
        ("https://api.massive.com:444/v3/reference/tickers?cursor=next", "unsafe authority"),
        (
            "https://user:password@api.massive.com/v3/reference/tickers?cursor=next",
            r"unsafe authority|authorization material",
        ),
        (
            "https://api.massive.com/v3/reference/tickers?cursor=next#fragment",
            "unsafe authority",
        ),
        ("https://api.massive.com/v3/reference/splits?cursor=next", "allowlisted"),
        ("https://api.massive.com/v3/reference/tickers?cursor=", "unsafe query"),
        (
            "https://api.massive.com/v3/reference/tickers?cursor=one&cursor=two",
            "unsafe query",
        ),
        (
            "https://api.massive.com/v3/reference/tickers?cursor=next&active=true",
            "query scope",
        ),
        (
            "https://api.massive.com/v3/reference/tickers?cursor=next&unexpected=value",
            "allowlisted",
        ),
        (
            "https://api.massive.com/v3/reference/tickers?cursor=next&apiKey=leak",
            r"authorization material|unsafe query",
        ),
        (
            "https://api.massive.com/v3/reference/tickers?cursor=next&authorization=Bearer",
            r"authorization material|unsafe query",
        ),
    ),
)
def test_cursor_only_pagination_rejects_destination_and_query_substitution(
    tmp_path: Path, value: str, message: str
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    original = HistoricalDataRequest(
        "/v3/reference/tickers", (("active", "true"), ("exchange", "XNYS"))
    )

    with pytest.raises(
        (MassiveAcquisitionError, MassiveAuthorizationError, MassiveResponseDriftError),
        match=message,
    ):
        client._scoped_pagination_request(value, original)


def test_calendar_validation_accepts_sparse_regular_minutes_without_fabrication() -> None:
    sessions = minute_sample_xnys_sessions(
        completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    )
    bars = _sample_minute_bars(sessions, dense_regular=False)
    statistics = MassiveHttpsClient._validate_sparse_session_minutes(bars, sessions)

    assert statistics.regular_bars_by_session == (2, 2, 2, 2, 2)
    assert statistics.regular_bars == 10
    assert statistics.regular_capacity == 1770
    assert statistics.returned_bars == 10
    missing_ohlcv = [dict(value) for value in bars]
    missing_ohlcv[0].pop("v")
    with pytest.raises(RuntimeError, match="minute volume"):
        MassiveHttpsClient._validate_sparse_session_minutes(missing_ohlcv, sessions)


def test_calendar_validation_classifies_exact_extended_shape_and_early_close_boundary() -> None:
    sessions = minute_sample_xnys_sessions(
        completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    )
    bars = _sample_minute_bars(
        sessions,
        dense_regular=True,
        premarket_counts=(29, 16, 27, 10, 4),
        after_hours_counts=(25, 17, 15, 16, 2),
    )
    payload = cast(
        dict[str, object],
        json.loads(_canonical_test_json(_minute_payload("IBM", bars))),
    )
    decoded_bars = MassiveHttpsClient._validated_minute_payload_results(
        payload, expected_ticker="IBM"
    )

    statistics = MassiveHttpsClient._validate_sparse_session_minutes(decoded_bars, sessions)

    assert statistics.returned_bars == 1_931
    assert statistics.regular_bars_by_session == (390, 390, 390, 390, 210)
    assert statistics.premarket_bars == 86
    assert statistics.after_hours_bars == 75
    early_close_timestamp = int(datetime(2025, 12, 24, 18, tzinfo=UTC).timestamp() * 1000)
    assert any(value["t"] == early_close_timestamp for value in bars)


def test_minute_payload_requires_complete_unpaginated_exact_scope_counts() -> None:
    sessions = minute_sample_xnys_sessions(
        completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    )
    bars = _sample_minute_bars(sessions, dense_regular=False)
    payload = _minute_payload("IBM", bars)

    assert MassiveHttpsClient._validated_minute_payload_results(
        payload, expected_ticker="IBM"
    ) == tuple(bars)
    for mutation in ("queryCount", "resultsCount", "count"):
        malformed = dict(payload)
        malformed[mutation] = len(bars) - 1
        with pytest.raises(MassiveResponseDriftError, match="count-inconsistent"):
            MassiveHttpsClient._validated_minute_payload_results(malformed, expected_ticker="IBM")
    incomplete = dict(payload)
    incomplete.pop("resultsCount")
    with pytest.raises(MassiveResponseDriftError, match="missing"):
        MassiveHttpsClient._validated_minute_payload_results(incomplete, expected_ticker="IBM")
    paginated = dict(payload, next_url="https://api.massive.com/v2/aggs/ticker/IBM")
    with pytest.raises(MassiveResponseDriftError, match="pagination"):
        MassiveHttpsClient._validated_minute_payload_results(paginated, expected_ticker="IBM")
    with pytest.raises(MassiveResponseDriftError, match="scope"):
        MassiveHttpsClient._validated_minute_payload_results(payload, expected_ticker="JPM")


def test_sparse_minute_validation_requires_regular_evidence_for_every_sampled_session() -> None:
    sessions = minute_sample_xnys_sessions(
        completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    )
    bars = _sample_minute_bars(sessions, dense_regular=False)
    missing_open = int(sessions[2].opens_at.value.timestamp() * 1000)
    missing_close = int(sessions[2].closes_at.value.timestamp() * 1000)
    bars = [value for value in bars if not missing_open <= cast(int, value["t"]) < missing_close]

    with pytest.raises(MassiveResponseDriftError, match="no regular-session evidence"):
        MassiveHttpsClient._validate_sparse_session_minutes(bars, sessions)


@pytest.mark.parametrize(
    ("mutation", "message"),
    (
        ("duplicate", "duplicated"),
        ("out_of_order", "out of order"),
        ("unaligned", "minute-aligned"),
        ("wrong_date", "wrong or non-session"),
        ("non_integer", "invalid timestamp"),
        ("bad_high", "inconsistent OHLC"),
        ("negative_volume", "minute volume"),
    ),
)
def test_sparse_minute_validation_rejects_adversarial_bars(mutation: str, message: str) -> None:
    sessions = minute_sample_xnys_sessions(
        completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    )
    bars = _sample_minute_bars(sessions, dense_regular=False)
    if mutation == "duplicate":
        bars.insert(1, dict(bars[0]))
    elif mutation == "out_of_order":
        bars[0], bars[1] = bars[1], bars[0]
    elif mutation == "unaligned":
        bars[0]["t"] = cast(int, bars[0]["t"]) + 1
    elif mutation == "wrong_date":
        bars[4]["t"] = int((sessions[1].closes_at.value + timedelta(days=1)).timestamp() * 1000)
    elif mutation == "non_integer":
        bars[0]["t"] = float(cast(int, bars[0]["t"]))
    elif mutation == "bad_high":
        bars[0]["h"] = 9.0
    elif mutation == "negative_volume":
        bars[0]["v"] = -1
    else:
        raise AssertionError(f"unknown mutation: {mutation}")

    with pytest.raises(MassiveResponseDriftError, match=message):
        MassiveHttpsClient._validate_sparse_session_minutes(bars, sessions)


def test_provider_json_rejects_nonfinite_numbers() -> None:
    from ai_trading_lab.adapters.massive import _json_payload

    with pytest.raises(MassiveAcquisitionError, match="non-finite"):
        _json_payload(b'{"results":[],"poison":NaN}')


def test_corporate_action_and_ticker_event_evidence_is_semantically_validated() -> None:
    first_session = date(2024, 8, 21)
    last_session = date(2026, 8, 19)
    MassiveHttpsClient._validate_splits(
        [
            {
                "execution_date": "2025-01-02",
                "split_from": 1,
                "split_to": 2,
                "ticker": "ABC",
            }
        ],
        first_session,
        last_session,
    )
    MassiveHttpsClient._validate_dividends(
        [
            {
                "cash_amount": 0.25,
                "ex_dividend_date": "2025-01-03",
                "ticker": "ABC",
            }
        ],
        first_session,
        last_session,
    )
    MassiveHttpsClient._validate_ticker_events(
        _ticker_event_envelope(
            [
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
            ]
        ),
        first_session,
        last_session,
        "BBG000000016",
    )

    with pytest.raises(MassiveAcquisitionError, match="split"):
        MassiveHttpsClient._validate_splits([{}], first_session, last_session)
    with pytest.raises(MassiveAcquisitionError, match="dividend"):
        MassiveHttpsClient._validate_dividends([{}], first_session, last_session)
    with pytest.raises(MassiveAcquisitionError, match="result envelope"):
        MassiveHttpsClient._validate_ticker_events(
            {"results": [{}]}, first_session, last_session, "BBG000000016"
        )
    with pytest.raises(MassiveAcquisitionError, match="no-op"):
        MassiveHttpsClient._validate_splits(
            [
                {
                    "execution_date": "2025-01-02",
                    "split_from": 1,
                    "split_to": 1,
                    "ticker": "ABC",
                }
            ],
            first_session,
            last_session,
        )
    with pytest.raises(MassiveAcquisitionError, match="distinct historical"):
        MassiveHttpsClient._validate_ticker_events(
            _ticker_event_envelope(
                [
                    {
                        "date": "2025-01-21",
                        "ticker_change": {"ticker": "XYZ"},
                        "type": "ticker_change",
                    }
                ]
            ),
            first_session,
            last_session,
            "BBG000000016",
        )


@pytest.mark.parametrize(
    "payload",
    [
        {
            "request_id": "synthetic-response",
            "results": {
                "cik": "0001512673",
                "events": [],
                "name": "Synthetic issuer",
            },
            "status": "OK",
        },
        {
            "request_id": "synthetic-response",
            "results": {
                "cik": "0001512673",
                "composite_figi": "BBG000000061",
                "events": [],
                "name": "Synthetic issuer",
            },
            "status": "OK",
        },
        {
            "request_id": "synthetic-response",
            "results": {
                "cik": "0001512673",
                "composite_figi": "BBG000000016",
                "events": [],
                "name": "Synthetic issuer",
            },
            "status": "NOT_FOUND",
        },
    ],
)
def test_ticker_event_response_contract_fails_before_raw_or_manifest_admission(
    tmp_path: Path,
    payload: dict[str, object],
) -> None:
    request = HistoricalDataRequest(
        "/vX/reference/tickers/XYZ/events", (("types", "ticker_change"),)
    )
    response = FakeResponse(
        MassiveHttpsClient._massive_url(request),
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii"),
    )
    client = _client(tmp_path, FakeOpener([response]), FakeClock(), maximum_attempts=1)

    with client.exclusive_bundle(), pytest.raises(_MassiveResponseContractError):
        client._acquire_empirical_ticker_events_bounded(
            request,
            AcquisitionBudget(),
            expected_composite_figi="BBG000000016",
        )

    private_json = tuple((tmp_path / "private").rglob("*.json"))
    assert not any("raw" in path.parts or "manifests" in path.parts for path in private_json)


def test_matching_empty_ticker_event_history_is_admitted_as_valid_no_change(
    tmp_path: Path,
) -> None:
    request = HistoricalDataRequest(
        "/vX/reference/tickers/XYZ/events", (("types", "ticker_change"),)
    )
    payload = {
        "request_id": "synthetic-response",
        "results": {
            "cik": "0001512673",
            "composite_figi": "BBG000000016",
            "events": [],
            "name": "Synthetic issuer",
        },
        "status": "OK",
    }
    response = FakeResponse(
        MassiveHttpsClient._massive_url(request),
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii"),
    )
    client = _client(tmp_path, FakeOpener([response]), FakeClock(), maximum_attempts=1)

    with client.exclusive_bundle():
        acquired = client._acquire_empirical_ticker_events_bounded(
            request,
            AcquisitionBudget(),
            expected_composite_figi="BBG000000016",
        )

    assert acquired.body == response._body
    assert acquired.artifact.status_code == 200
    assert any("raw" in path.parts for path in (tmp_path / "private").rglob("*.json"))


def _ticker_event_non_success(
    channel: str,
    *,
    url: str,
    status: int,
    unavailable: bool = False,
) -> FakeResponse | HTTPError:
    if channel == "ordinary":
        response_type = UnavailableFinalUrlResponse if unavailable else FakeResponse
        response = response_type(url, b"synthetic missing ticker events")
        response.status = status
        return response
    error_type = UnavailableFinalUrlHTTPError if unavailable else HTTPError
    return error_type(
        url,
        status,
        "synthetic private provider detail",
        Message(),
        BytesIO(b"synthetic missing ticker events"),
    )


@pytest.mark.parametrize("channel", ["ordinary", "http_error"])
def test_exact_primary_ticker_event_404_destination_is_fallback_eligible(
    tmp_path: Path,
    channel: str,
) -> None:
    request = HistoricalDataRequest(
        "/vX/reference/tickers/BBG000000016/events", (("types", "ticker_change"),)
    )
    response = _ticker_event_non_success(
        channel,
        url=MassiveHttpsClient._massive_url(request),
        status=404,
    )
    opener = FakeOpener([response])
    client = _client(tmp_path, opener, FakeClock(), maximum_attempts=1)

    with (
        client.exclusive_bundle(),
        pytest.raises(_MassiveProviderStatusError) as caught,
    ):
        client._acquire_empirical_ticker_events_bounded(
            request,
            AcquisitionBudget(),
            expected_composite_figi="BBG000000016",
        )

    assert client._is_exact_http_not_found(caught.value, expected_request=request)
    assert len(opener.requests) == 1


@pytest.mark.parametrize("channel", ["ordinary", "http_error"])
@pytest.mark.parametrize("destination_case", ["redirected", "mismatched", "unavailable"])
def test_primary_ticker_event_404_requires_exact_transport_destination(
    tmp_path: Path,
    channel: str,
    destination_case: str,
) -> None:
    request = HistoricalDataRequest(
        "/vX/reference/tickers/BBG000000016/events", (("types", "ticker_change"),)
    )
    canonical = MassiveHttpsClient._massive_url(request)
    if destination_case == "redirected":
        final_url = "https://untrusted.invalid/vX/reference/tickers/BBG000000016/events"
    elif destination_case == "mismatched":
        final_url = (
            "https://api.massive.com/vX/reference/tickers/DIFFERENT/events?types=ticker_change"
        )
    else:
        final_url = canonical
    response = _ticker_event_non_success(
        channel,
        url=final_url,
        status=404,
        unavailable=destination_case == "unavailable",
    )
    opener = FakeOpener([response])
    client = _client(tmp_path, opener, FakeClock(), maximum_attempts=1)

    with client.exclusive_bundle(), pytest.raises(_MassiveResponseContractError) as caught:
        client._acquire_empirical_ticker_events_bounded(
            request,
            AcquisitionBudget(),
            expected_composite_figi="BBG000000016",
        )

    assert not client._is_exact_http_not_found(caught.value, expected_request=request)
    assert len(opener.requests) == 1
    body_size = len(b"synthetic missing ticker events")
    assert client.network_bytes == body_size
    metrics = cast(
        dict[str, object],
        json.loads((client._private_root / "state/acquisition-metrics.json").read_bytes()),
    )
    assert metrics["network_bytes"] == body_size
    assert "attempt_in_progress" not in metrics
    private_json = tuple((tmp_path / "private").rglob("*.json"))
    assert not any("raw" in path.parts or "manifests" in path.parts for path in private_json)


@pytest.mark.parametrize("channel", ["ordinary", "http_error"])
@pytest.mark.parametrize("destination_case", ["exact", "mismatched", "unavailable"])
def test_primary_ticker_event_non_404_is_never_fallback_eligible(
    tmp_path: Path,
    channel: str,
    destination_case: str,
) -> None:
    request = HistoricalDataRequest(
        "/vX/reference/tickers/BBG000000016/events", (("types", "ticker_change"),)
    )
    canonical = MassiveHttpsClient._massive_url(request)
    final_url = (
        canonical
        if destination_case != "mismatched"
        else "https://api.massive.com/vX/reference/tickers/DIFFERENT/events?types=ticker_change"
    )
    response = _ticker_event_non_success(
        channel,
        url=final_url,
        status=418,
        unavailable=destination_case == "unavailable",
    )
    opener = FakeOpener([response])
    client = _client(tmp_path, opener, FakeClock(), maximum_attempts=1)

    with client.exclusive_bundle(), pytest.raises(MassiveAcquisitionError) as caught:
        client._acquire_empirical_ticker_events_bounded(
            request,
            AcquisitionBudget(),
            expected_composite_figi="BBG000000016",
        )

    assert not client._is_exact_http_not_found(caught.value, expected_request=request)
    assert len(opener.requests) == 1


@pytest.mark.parametrize("prior_failure", ["retryable_http", "transport"])
def test_ticker_event_terminal_404_after_prior_failure_is_not_fallback_eligible(
    tmp_path: Path,
    prior_failure: str,
) -> None:
    request = HistoricalDataRequest(
        "/vX/reference/tickers/BBG000000016/events", (("types", "ticker_change"),)
    )
    url = MassiveHttpsClient._massive_url(request)
    if prior_failure == "retryable_http":
        first_failure: HTTPError | URLError = HTTPError(
            url, 500, "private-retry-detail", Message(), BytesIO(b"retry")
        )
    else:
        first_failure = URLError(TimeoutError("private-transport-detail"))
    terminal_404 = HTTPError(url, 404, "private-not-found-detail", Message(), BytesIO(b"missing"))
    opener = FakeOpener([first_failure, terminal_404])
    client = _client(tmp_path, opener, FakeClock(), maximum_attempts=3)

    with (
        client.exclusive_bundle(),
        pytest.raises(MassiveAcquisitionError) as caught,
    ):
        client._acquire_empirical_ticker_events_bounded(
            request,
            AcquisitionBudget(),
            expected_composite_figi="BBG000000016",
        )

    assert type(caught.value).__name__ == "_MassiveProviderStatusError"
    assert not client._is_exact_http_not_found(caught.value, expected_request=request)
    assert len(opener.requests) == 2
    private_json = tuple((tmp_path / "private").rglob("*.json"))
    assert not any("raw" in path.parts or "manifests" in path.parts for path in private_json)


def _inactive_identity_fixture() -> tuple[
    dict[str, object], dict[str, object], HistoricalDataRequest, date, date
]:
    session0 = date(2024, 8, 21)
    last_session = date(2026, 8, 19)
    inactive: dict[str, object] = {
        "active": False,
        "composite_figi": "BBG000000016",
        "delisted_utc": "2025-01-15T00:00:00Z",
        "primary_exchange": "XNYS",
        "share_class_figi": "BBG001IGNORED",
        "ticker": "OLD",
        "type": "CS",
    }
    detail: dict[str, object] = {
        "active": True,
        "composite_figi": "BBG000000016",
        "primary_exchange": "XNYS",
        "share_class_figi": "BBG002IGNORED",
        "ticker": "OLD",
        "type": "CS",
    }
    request = HistoricalDataRequest("/v3/reference/tickers/OLD", (("date", session0.isoformat()),))
    return inactive, detail, request, session0, last_session


def _bounded_inactive_identity_fixture() -> tuple[
    tuple[Mapping[str, object], ...],
    list[dict[str, object]],
    list[HistoricalDataRequest],
    date,
    date,
]:
    session0 = date(2024, 8, 21)
    last_session = date(2026, 8, 19)
    records = [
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
        for index in range(_INACTIVE_IDENTITY_CANDIDATE_LIMIT, 0, -1)
    ]
    synthetic_json = json.dumps(list(reversed(records)), separators=(",", ":"))
    candidates = MassiveHttpsClient._inactive_candidates(
        cast(list[Mapping[str, object]], json.loads(synthetic_json)), session0, last_session
    )
    details = [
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
        for candidate in candidates
    ]
    requests = [
        HistoricalDataRequest(
            f"/v3/reference/tickers/{candidate['ticker']}",
            (("date", session0.isoformat()),),
        )
        for candidate in candidates
    ]
    return candidates, details, requests, session0, last_session


def _ticker_event_witness_detail() -> dict[str, object]:
    return {
        "active": True,
        "composite_figi": "BBG000000016",
        "primary_exchange": "XNYS",
        "ticker": _TICKER_EVENT_WITNESS_CURRENT_TICKER,
        "type": "CS",
    }


def _ticker_event_envelope(
    events: list[dict[str, object]],
    *,
    composite_figi: str = "BBG000000016",
) -> dict[str, object]:
    return {
        "results": {
            "cik": "0001512673",
            "composite_figi": composite_figi,
            "events": events,
            "name": "Synthetic issuer",
        }
    }


def _ticker_event_timeline_body() -> bytes:
    return json.dumps(
        _ticker_event_envelope(
            [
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
            ]
        ),
        separators=(",", ":"),
    ).encode("ascii")


def _checkpoint_before_ticker_events(
    tmp_path: Path,
    *,
    clock: FakeClock | None = None,
    include_event_detail: bool = True,
) -> tuple[
    MassiveHttpsClient,
    tuple[XnysSession, ...],
    dict[str, object],
    Mapping[str, object],
]:
    active_clock = FakeClock() if clock is None else clock
    client = _client(
        tmp_path,
        FakeOpener([]),
        active_clock,
        now=active_clock.now if isinstance(active_clock, ScriptedClock) else None,
    )
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    sample_sessions = minute_sample_xnys_sessions(sessions)
    checkpoint = _new_probe_checkpoint(client)
    candidates, details, _, _, _ = _bounded_inactive_identity_fixture()
    details[0]["composite_figi"] = "BBG000000061"
    winner = candidates[1]
    witness = _ticker_event_witness_detail()
    session0 = sessions[0].session_date.isoformat()
    last_date = sessions[-1].session_date.isoformat()
    membership_request = dated_xnys_common_stock_membership_request(sessions[0].session_date)
    requests_and_bodies: list[tuple[str, HistoricalDataRequest, bytes]] = [
        (
            "grouped_daily_canary",
            HistoricalDataRequest(
                f"/v2/aggs/grouped/locale/us/market/stocks/{last_date}",
                (("adjusted", "false"), ("include_otc", "false")),
            ),
            b'{"results":[]}',
        ),
        (
            "dated_xnys_membership_page_1",
            membership_request,
            json.dumps(
                {
                    "count": 50,
                    "results": _active_membership_rows(),
                    "status": "OK",
                },
                separators=(",", ":"),
            ).encode("ascii"),
        ),
        (
            _SPY_BENCHMARK_DETAIL_LABEL,
            dated_spy_benchmark_request(sessions[0].session_date),
            json.dumps(
                {"results": _spy_benchmark_detail(), "status": "OK"},
                separators=(",", ":"),
            ).encode("ascii"),
        ),
        (
            "inactive_xnys_common_stocks",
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
            json.dumps({"results": candidates}, separators=(",", ":")).encode("ascii"),
        ),
    ]
    requests_and_bodies.extend(
        (
            label,
            HistoricalDataRequest(
                f"/v3/reference/tickers/{candidate['ticker']}", (("date", session0),)
            ),
            json.dumps({"results": detail}, separators=(",", ":")).encode("ascii"),
        )
        for label, candidate, detail in zip(
            _INACTIVE_DETAIL_LABELS, candidates, details, strict=True
        )
    )
    requests_and_bodies.extend(
        (
            f"minute_sample_{ticker}",
            HistoricalDataRequest(
                (
                    f"/v2/aggs/ticker/{ticker}/range/1/minute/"
                    f"{sample_sessions[0].session_date}/{sample_sessions[-1].session_date}"
                ),
                (("adjusted", "false"), ("limit", "50000"), ("sort", "asc")),
            ),
            b'{"results":[]}',
        )
        for ticker in _SAMPLE_TICKERS
    )
    requests_and_bodies.extend(
        (
            (
                "splits_sample",
                HistoricalDataRequest(
                    "/v3/reference/splits",
                    (
                        ("execution_date.gte", session0),
                        ("execution_date.lte", last_date),
                        ("limit", "10"),
                        ("order", "asc"),
                        ("sort", "execution_date"),
                    ),
                ),
                b'{"results":[]}',
            ),
            (
                "dividends_sample",
                HistoricalDataRequest(
                    "/v3/reference/dividends",
                    (
                        ("ex_dividend_date.gte", session0),
                        ("ex_dividend_date.lte", last_date),
                        ("limit", "10"),
                        ("order", "asc"),
                        ("sort", "ex_dividend_date"),
                    ),
                ),
                b'{"results":[]}',
            ),
        )
    )
    ticker_event_detail_request = client._ticker_event_witness_detail_request(sessions)
    if include_event_detail:
        requests_and_bodies.append(
            (
                _TICKER_EVENT_WITNESS_DETAIL_LABEL,
                ticker_event_detail_request,
                json.dumps({"results": witness}, separators=(",", ":")).encode("ascii"),
            )
        )
    with client.exclusive_bundle():
        artifacts = cast(dict[str, object], checkpoint["artifacts"])
        for label, request, body in requests_and_bodies:
            artifacts[label] = client._freeze(request, body, 200).artifact.as_dict()
        checkpoint = client._write_provider_checkpoint(checkpoint)
    assert winner is candidates[1]
    return client, sessions, checkpoint, witness


def _run_failed_ticker_events_transaction(
    client: MassiveHttpsClient,
    sessions: tuple[XnysSession, ...],
    checkpoint: dict[str, object],
    winner: Mapping[str, object],
) -> tuple[
    str,
    ProviderProbeProgress,
    dict[str, object],
    dict[str, object],
    HistoricalDataRequest,
]:
    request = client._ticker_events_request(winner)
    with client.exclusive_bundle():
        with pytest.raises(MassiveResponseDriftError) as caught:
            client._fetch_probe_artifact(
                "ticker_events_sample", request, AcquisitionBudget(), checkpoint
            )
    _assert_detached_pending_failure(caught.value)
    progress = client.probe_progress(sessions)
    persisted = cast(
        dict[str, object],
        json.loads((client._private_root / "probe/provider-checkpoint.json").read_bytes()),
    )
    tombstone = cast(
        dict[str, object],
        json.loads((client._private_root / "state/generation-tombstone.json").read_bytes()),
    )
    return str(caught.value), progress, persisted, tombstone, request


def _assert_detached_pending_failure(error: MassiveResponseDriftError) -> None:
    assert error.__cause__ is None
    assert error.__context__ is None
    rendered = "".join(traceback.format_exception(error))
    assert "The above exception was the direct cause" not in rendered
    assert "During handling of the above exception" not in rendered
    assert "_acquire_with_metrics_lock" not in {
        frame.name for frame in traceback.extract_tb(error.__traceback__)
    }


def _run_nested_invalidation_ticker_events_transaction(
    client: MassiveHttpsClient,
    checkpoint: dict[str, object],
    winner: Mapping[str, object],
) -> tuple[str, dict[str, object], dict[str, object], HistoricalDataRequest]:
    """Inspect a failure whose inner production layer already made the generation inert."""
    request = client._ticker_events_request(winner)
    with client.exclusive_bundle():
        with pytest.raises(MassiveResponseDriftError) as caught:
            client._fetch_probe_artifact(
                "ticker_events_sample", request, AcquisitionBudget(), checkpoint
            )
    _assert_detached_pending_failure(caught.value)
    metrics = cast(
        dict[str, object],
        json.loads((client._private_root / "state/acquisition-metrics.json").read_bytes()),
    )
    tombstone = cast(
        dict[str, object],
        json.loads((client._private_root / "state/generation-tombstone.json").read_bytes()),
    )
    assert client._failed_probe_progress is None
    return str(caught.value), metrics, tombstone, request


def test_bounded_continuity_skips_auxiliary_match_with_different_stable_identity() -> None:
    candidates, details, requests, session0, last_session = _bounded_inactive_identity_fixture()
    first = candidates[0]
    details[0]["composite_figi"] = "BBG000000061"

    for field in ("ticker", "name", "cik", "share_class_figi"):
        assert details[0][field] == first[field]
    winner = MassiveHttpsClient._select_inactive_witness(
        candidates, details, requests, session0, last_session
    )

    assert winner is candidates[1]
    assert winner["composite_figi"] == details[1]["composite_figi"]


def test_bounded_continuity_fails_closed_for_missing_stable_identities() -> None:
    candidates, details, requests, session0, last_session = _bounded_inactive_identity_fixture()
    for index, detail in enumerate(details):
        if index % 2:
            detail.pop("composite_figi")
        else:
            detail["composite_figi"] = ""

    with pytest.raises(MassiveResponseDriftError, match="bounded inactive/session-0"):
        MassiveHttpsClient._select_inactive_witness(
            candidates, details, requests, session0, last_session
        )


def test_inactive_candidate_set_is_deterministic_and_skips_malformed_or_ambiguous_records() -> None:
    candidates, _, _, session0, last_session = _bounded_inactive_identity_fixture()
    values = [dict(candidate) for candidate in reversed(candidates)]
    malformed = dict(candidates[0], ticker="ZZZ", delisted_utc="2025-NOT-A-DATE")
    ambiguous_one = dict(candidates[0], ticker="ZZY", composite_figi="BBG000000061")
    ambiguous_two = dict(candidates[0], ticker="ZZY", composite_figi="BBG000000070")
    missing_identity = dict(candidates[0], ticker="ZZX", composite_figi="")

    selected = MassiveHttpsClient._inactive_candidates(
        [malformed, ambiguous_one, *values, missing_identity, ambiguous_two],
        session0,
        last_session,
    )

    assert tuple(candidate["ticker"] for candidate in selected) == (
        "SYN5",
        "SYN4",
        "SYN3",
        "SYN2",
        "SYN1",
    )


@pytest.mark.parametrize(
    "substitution",
    (
        "REUSED",
        "BBG00000016",
        "BBG0000000160",
        "BBG000000A16",
        "bbg000000016",
        "BBG00000001X",
        "BBG000000015",
    ),
)
def test_inactive_candidate_set_rejects_non_provider_stable_identity(
    substitution: str,
) -> None:
    candidates, _, _, session0, last_session = _bounded_inactive_identity_fixture()
    values = [dict(candidate) for candidate in candidates]
    values[0]["composite_figi"] = substitution

    with pytest.raises(MassiveResponseDriftError, match="fixed bounded set"):
        MassiveHttpsClient._inactive_candidates(values, session0, last_session)


def test_continuity_candidate_and_label_bounds_are_exact() -> None:
    candidates, details, requests, session0, last_session = _bounded_inactive_identity_fixture()

    assert len(_INACTIVE_DETAIL_LABELS) == _INACTIVE_IDENTITY_CANDIDATE_LIMIT == 5
    detail_start = _PROBE_ARTIFACT_ORDER.index(_INACTIVE_DETAIL_LABELS[0])
    assert _PROBE_ARTIFACT_ORDER[detail_start : detail_start + 5] == _INACTIVE_DETAIL_LABELS
    assert _PROBE_ARTIFACT_ORDER[-2:] == (
        _TICKER_EVENT_WITNESS_DETAIL_LABEL,
        "ticker_events_sample",
    )
    assert len(_PROBE_ARTIFACT_ORDER) == 20
    assert len(_probe_artifact_order(1)) == 16
    assert _probe_artifact_order(1)[2] == _SPY_BENCHMARK_DETAIL_LABEL
    with pytest.raises(MassiveResponseDriftError, match="exact bounded candidate set"):
        MassiveHttpsClient._select_inactive_witness(
            candidates[:-1], details[:-1], requests[:-1], session0, last_session
        )


def test_bounded_detail_progress_labels_are_fixed_and_session0_scoped(tmp_path: Path) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    candidates, _, _, _, _ = _bounded_inactive_identity_fixture()
    for label, candidate in zip(_INACTIVE_DETAIL_LABELS, candidates, strict=True):
        request = HistoricalDataRequest(
            f"/v3/reference/tickers/{candidate['ticker']}",
            (("date", sessions[0].session_date.isoformat()),),
        )
        client._validate_probe_progress_request(label, request, sessions)

    out_of_bound_label = "inactive_ticker_session0_detail_06"
    with pytest.raises(MassiveResponseDriftError, match="checkpoint label"):
        client._validate_probe_progress_request(
            out_of_bound_label,
            HistoricalDataRequest(
                "/v3/reference/tickers/SYN0",
                (("date", sessions[0].session_date.isoformat()),),
            ),
            sessions,
        )


def test_pending_detail_checkpoint_rejects_candidate_predecessor_substitution(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    candidates, _, _, _, _ = _bounded_inactive_identity_fixture()
    checkpoint = _new_probe_checkpoint(client)
    membership_request = dated_xnys_common_stock_membership_request(sessions[0].session_date)
    prerequisite_requests = (
        (
            "grouped_daily_canary",
            HistoricalDataRequest(
                f"/v2/aggs/grouped/locale/us/market/stocks/{sessions[-1].session_date}",
                (("adjusted", "false"), ("include_otc", "false")),
            ),
            b'{"results":[]}',
        ),
        (
            "dated_xnys_membership_page_1",
            membership_request,
            json.dumps(
                {
                    "count": 50,
                    "results": _active_membership_rows(),
                    "status": "OK",
                },
                separators=(",", ":"),
            ).encode("ascii"),
        ),
        (
            _SPY_BENCHMARK_DETAIL_LABEL,
            dated_spy_benchmark_request(sessions[0].session_date),
            json.dumps(
                {"results": _spy_benchmark_detail(), "status": "OK"},
                separators=(",", ":"),
            ).encode("ascii"),
        ),
        (
            "inactive_xnys_common_stocks",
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
            json.dumps({"results": candidates}, separators=(",", ":")).encode("ascii"),
        ),
    )

    with client.exclusive_bundle():
        artifacts = cast(dict[str, object], checkpoint["artifacts"])
        for label, request, body in prerequisite_requests:
            artifacts[label] = client._freeze(request, body, 200).artifact.as_dict()
        checkpoint = client._write_provider_checkpoint(checkpoint)
        wrong_candidate_request = HistoricalDataRequest(
            f"/v3/reference/tickers/{candidates[1]['ticker']}",
            (("date", sessions[0].session_date.isoformat()),),
        )
        pending = cast(dict[str, object], checkpoint["pending_requests"])
        pending[_INACTIVE_DETAIL_LABELS[0]] = client._pending_request_binding(
            _INACTIVE_DETAIL_LABELS[0], wrong_candidate_request, checkpoint
        )
        with pytest.raises(MassiveResponseDriftError, match="semantic binding validation"):
            client._write_provider_checkpoint(checkpoint)


def test_ticker_event_witness_is_date_scoped_then_stable_identity_addressed() -> None:
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    detail_request = MassiveHttpsClient._ticker_event_witness_detail_request(sessions)
    witness = _ticker_event_witness_detail()
    validated = MassiveHttpsClient._validate_ticker_event_witness_detail(
        witness,
        detail_request,
        sessions[0].session_date,
        sessions[-1].session_date,
    )
    ticker_events_request = MassiveHttpsClient._ticker_events_request(validated)
    assert ticker_events_request == HistoricalDataRequest(
        f"/vX/reference/tickers/{witness['composite_figi']}/events",
        (("types", "ticker_change"),),
    )
    assert ticker_events_request != HistoricalDataRequest(
        f"/vX/reference/tickers/{_TICKER_EVENT_WITNESS_CURRENT_TICKER}/events",
        (("types", "ticker_change"),),
    )


def test_ticker_event_timeline_accepts_current_historical_and_prehorizon_events() -> None:
    session0 = date(2024, 8, 21)
    last_session = date(2026, 8, 19)
    MassiveHttpsClient._validate_ticker_events(
        _ticker_event_envelope(
            [
                {
                    "date": "2015-11-19",
                    "ticker_change": {"ticker": _TICKER_EVENT_WITNESS_HISTORICAL_TICKER},
                    "type": "ticker_change",
                },
                {
                    "date": _TICKER_EVENT_WITNESS_EFFECTIVE_DATE.isoformat(),
                    "ticker_change": {"ticker": _TICKER_EVENT_WITNESS_CURRENT_TICKER},
                    "type": "ticker_change",
                },
            ]
        ),
        session0,
        last_session,
        "BBG000000016",
    )


@pytest.mark.parametrize(
    ("mutation", "detail_request_override", "message"),
    (
        ({"composite_figi": "BBG000000015"}, None, "stable-identity authority"),
        ({"composite_figi": ""}, None, "stable-identity authority"),
        ({"primary_exchange": "XNAS"}, None, "stable-identity authority"),
        ({"type": "PFD"}, None, "stable-identity authority"),
        ({"ticker": "SQ"}, None, "stable-identity authority"),
        (
            {},
            HistoricalDataRequest("/v3/reference/tickers/XYZ", (("date", "2025-01-20"),)),
            "exact effective date",
        ),
    ),
)
def test_ticker_event_detail_rejects_wrong_identity_scope_or_security_contract(
    mutation: dict[str, object],
    detail_request_override: HistoricalDataRequest | None,
    message: str,
) -> None:
    witness = dict(_ticker_event_witness_detail(), **mutation)
    exact_request = HistoricalDataRequest("/v3/reference/tickers/XYZ", (("date", "2025-01-21"),))
    with pytest.raises(MassiveResponseDriftError, match=message):
        MassiveHttpsClient._validate_ticker_event_witness_detail(
            witness,
            exact_request if detail_request_override is None else detail_request_override,
            date(2024, 8, 21),
            date(2026, 8, 19),
        )


@pytest.mark.parametrize(
    ("events", "message"),
    (
        (
            [
                {
                    "date": "malformed-history-date",
                    "ticker_change": {"ticker": "SQ"},
                    "type": "ticker_change",
                }
            ],
            "ISO date",
        ),
        (
            [
                {
                    "date": "2025-01-21",
                    "ticker_change": {"ticker": "XYZ"},
                    "type": "ticker_change",
                },
                {
                    "date": "2025-01-21",
                    "ticker_change": {"ticker": "SQ"},
                    "type": "ticker_change",
                },
            ],
            "duplicate or conflicting",
        ),
        (
            [
                {
                    "date": "2015-11-19",
                    "ticker_change": {"ticker": "SQ"},
                    "type": "other",
                },
                {
                    "date": "2025-01-21",
                    "ticker_change": {"ticker": "XYZ"},
                    "type": "ticker_change",
                },
            ],
            "not a ticker change",
        ),
        (
            [
                {
                    "date": "2015-11-19",
                    "ticker_change": {"ticker": "unsafe ticker"},
                    "type": "ticker_change",
                },
                {
                    "date": "2025-01-21",
                    "ticker_change": {"ticker": "XYZ"},
                    "type": "ticker_change",
                },
            ],
            "unsafe or missing ticker",
        ),
        (
            [
                {
                    "date": "2015-11-19",
                    "ticker_change": {"ticker": "SQ"},
                    "type": "ticker_change",
                },
                {
                    "date": "2026-08-20",
                    "ticker_change": {"ticker": "XYZ"},
                    "type": "ticker_change",
                },
            ],
            "exceeds frozen point-in-time authority",
        ),
        (
            [
                {
                    "date": "2025-01-21",
                    "ticker_change": {"ticker": "XYZ"},
                    "type": "ticker_change",
                },
                {
                    "date": "2025-01-22",
                    "ticker_change": {"ticker": "SQ"},
                    "type": "ticker_change",
                },
            ],
            "consistent distinct historical",
        ),
        (
            [
                {
                    "date": "2025-01-21",
                    "ticker_change": {"ticker": "XYZ"},
                    "type": "ticker_change",
                },
                {
                    "date": "2015-11-19",
                    "ticker_change": {"ticker": "SQ"},
                    "type": "ticker_change",
                },
                {
                    "date": "2016-01-01",
                    "ticker_change": {"ticker": "SQ"},
                    "type": "ticker_change",
                },
            ],
            "duplicate or conflicting",
        ),
    ),
)
def test_ticker_event_timeline_rejects_malformed_duplicate_or_inconsistent_transitions(
    events: list[dict[str, object]], message: str
) -> None:
    with pytest.raises(MassiveResponseDriftError, match=message):
        MassiveHttpsClient._validate_ticker_events(
            _ticker_event_envelope(events),
            date(2024, 8, 21),
            date(2026, 8, 19),
            "BBG000000016",
        )


@pytest.mark.parametrize(
    "identity",
    (
        None,
        "",
        "REUSED",
        "BBG00000016",
        "BBG0000000160",
        "BBG000000A16",
        "bbg000000016",
        "BBG00000001X",
        "BBG000000015",
    ),
)
def test_ticker_events_request_rejects_missing_or_malformed_stable_identity(
    identity: object,
) -> None:
    witness = _ticker_event_witness_detail()
    if identity is None:
        witness.pop("composite_figi")
    else:
        witness["composite_figi"] = identity

    with pytest.raises(
        MassiveResponseDriftError, match="provenance-bound stable security identity"
    ):
        MassiveHttpsClient._ticker_events_request(witness)


def test_composite_identity_requires_exact_provider_shape_and_check_digit() -> None:
    assert MassiveHttpsClient._valid_composite_figi("BBG000000016")
    assert MassiveHttpsClient._valid_composite_figi("BBGZZZZZZZZ7")
    for substitution in (
        "REUSED",
        "BBG00000016",
        "BBG0000000160",
        "BBG000000A16",
        "bbg000000016",
        "BBG00000001X",
        "BBG000000015",
    ):
        assert not MassiveHttpsClient._valid_composite_figi(substitution)


def test_reported_ticker_shaped_equal_identity_has_no_request_authority() -> None:
    witness = dict(_ticker_event_witness_detail(), composite_figi="XYZ")

    with pytest.raises(
        MassiveResponseDriftError, match="provenance-bound stable security identity"
    ):
        MassiveHttpsClient._ticker_events_request(witness)


def test_valid_composite_identity_equal_to_ticker_has_no_request_authority() -> None:
    witness = dict(
        _ticker_event_witness_detail(),
        ticker="BBG000000016",
        composite_figi="BBG000000016",
    )

    with pytest.raises(
        MassiveResponseDriftError, match="provenance-bound stable security identity"
    ):
        MassiveHttpsClient._ticker_events_request(witness)


def test_pending_ticker_events_checkpoint_is_bound_to_capability_witness_stable_identity(
    tmp_path: Path,
) -> None:
    client, sessions, checkpoint, winner = _checkpoint_before_ticker_events(tmp_path)
    stable_request = client._ticker_events_request(winner)
    ticker_request = HistoricalDataRequest(
        f"/vX/reference/tickers/{winner['ticker']}/events", (("types", "ticker_change"),)
    )
    assert stable_request.request_id != ticker_request.request_id

    with client.exclusive_bundle():
        pending = cast(dict[str, object], checkpoint["pending_requests"])
        pending["ticker_events_sample"] = client._pending_request_binding(
            "ticker_events_sample", stable_request, checkpoint
        )
        checkpoint = client._write_provider_checkpoint(checkpoint)
        validated = client._validated_provider_checkpoint(
            client.read_private_json("probe/provider-checkpoint.json"),
            expected_bundle_id=client._probe_bundle_id(sessions),
            require_clean=False,
        )
        artifacts, _, _ = client._verify_checkpoint_artifact_bindings(
            validated, expected_sessions=sessions
        )

    binding = cast(
        dict[str, object],
        cast(dict[str, object], validated["pending_requests"])["ticker_events_sample"],
    )
    assert len(artifacts) == 15
    assert binding["request_id"] == stable_request.request_id


def test_completed_ticker_events_checkpoint_is_bound_to_capability_witness_stable_identity(
    tmp_path: Path,
) -> None:
    client, sessions, checkpoint, winner = _checkpoint_before_ticker_events(tmp_path)
    request = client._ticker_events_request(winner)
    body = json.dumps(
        _ticker_event_envelope(
            [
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
            composite_figi=cast(str, winner["composite_figi"]),
        ),
        separators=(",", ":"),
    ).encode("ascii")
    with client.exclusive_bundle():
        artifacts = cast(dict[str, object], checkpoint["artifacts"])
        artifacts["ticker_events_sample"] = client._freeze(request, body, 200).artifact.as_dict()
        checkpoint = client._write_provider_checkpoint(checkpoint)
        validated = client._validated_provider_checkpoint(
            client.read_private_json("probe/provider-checkpoint.json"),
            expected_bundle_id=client._probe_bundle_id(sessions),
            require_clean=True,
        )
        complete, requests, _ = client._verify_checkpoint_artifact_bindings(
            validated, expected_sessions=sessions
        )

    assert len(complete) == 16
    assert requests["ticker_events_sample"] == request


@pytest.mark.parametrize("substitution", ("wrong_date", "inactive_candidate"))
def test_completed_ticker_event_detail_checkpoint_rejects_scope_substitution(
    tmp_path: Path, substitution: str
) -> None:
    client, sessions, checkpoint, _ = _checkpoint_before_ticker_events(
        tmp_path, include_event_detail=False
    )
    exact_request = client._ticker_event_witness_detail_request(sessions)
    if substitution == "wrong_date":
        wrong_request = HistoricalDataRequest(
            exact_request.path, (("date", sessions[0].session_date.isoformat()),)
        )
    else:
        candidates, _, _, _, _ = _bounded_inactive_identity_fixture()
        wrong_request = HistoricalDataRequest(
            f"/v3/reference/tickers/{candidates[1]['ticker']}", exact_request.query
        )
    assert wrong_request != exact_request

    with client.exclusive_bundle():
        artifacts = cast(dict[str, object], checkpoint["artifacts"])
        artifacts[_TICKER_EVENT_WITNESS_DETAIL_LABEL] = client._freeze(
            wrong_request,
            json.dumps({"results": _ticker_event_witness_detail()}, separators=(",", ":")).encode(
                "ascii"
            ),
            200,
        ).artifact.as_dict()
        with pytest.raises(MassiveResponseDriftError, match="semantic binding validation"):
            client._write_provider_checkpoint(checkpoint)


@pytest.mark.parametrize(
    "substitution",
    ("current_ticker", "other_identity", "inactive_continuity_identity"),
)
def test_completed_ticker_events_checkpoint_rejects_wrong_witness_predecessor(
    tmp_path: Path, substitution: str
) -> None:
    client, _, checkpoint, witness = _checkpoint_before_ticker_events(tmp_path)
    candidates, _, _, _, _ = _bounded_inactive_identity_fixture()
    identifiers = {
        "current_ticker": cast(str, witness["ticker"]),
        "other_identity": "BBG000000061",
        "inactive_continuity_identity": cast(str, candidates[1]["composite_figi"]),
    }
    identifier = identifiers[substitution]
    assert identifier != witness["composite_figi"]
    wrong_request = HistoricalDataRequest(
        f"/vX/reference/tickers/{identifier}/events", (("types", "ticker_change"),)
    )

    with client.exclusive_bundle():
        artifacts = cast(dict[str, object], checkpoint["artifacts"])
        artifacts["ticker_events_sample"] = client._freeze(
            wrong_request, _ticker_event_timeline_body(), 200
        ).artifact.as_dict()
        with pytest.raises(MassiveResponseDriftError, match="semantic binding validation"):
            client._write_provider_checkpoint(checkpoint)


@pytest.mark.parametrize("substitution", ("terminal_sequence", "final_label_order"))
def test_resealed_completed_ticker_events_checkpoint_has_no_substitution_authority(
    tmp_path: Path, substitution: str
) -> None:
    client, sessions, checkpoint, witness = _checkpoint_before_ticker_events(tmp_path)
    exact_request = client._ticker_events_request(witness)
    with client.exclusive_bundle():
        artifacts = cast(dict[str, object], checkpoint["artifacts"])
        artifacts["ticker_events_sample"] = client._freeze(
            exact_request, _ticker_event_timeline_body(), 200
        ).artifact.as_dict()
        checkpoint = client._write_provider_checkpoint(checkpoint)
        assert checkpoint["sequence"] == 32

        substituted = dict(checkpoint)
        substituted_artifacts = dict(cast(dict[str, object], checkpoint["artifacts"]))
        substituted["artifacts"] = substituted_artifacts
        if substitution == "terminal_sequence":
            substituted["sequence"] = 30
        else:
            detail = substituted_artifacts[_TICKER_EVENT_WITNESS_DETAIL_LABEL]
            events = substituted_artifacts["ticker_events_sample"]
            substituted_artifacts[_TICKER_EVENT_WITNESS_DETAIL_LABEL] = events
            substituted_artifacts["ticker_events_sample"] = detail
        resealed = client._seal_provider_checkpoint(substituted)

        if substitution == "terminal_sequence":
            with pytest.raises(MassiveResponseDriftError, match="control sequence"):
                client._validated_provider_checkpoint(
                    resealed,
                    expected_bundle_id=client._probe_bundle_id(sessions),
                    require_clean=True,
                )
        else:
            validated = client._validated_provider_checkpoint(
                resealed,
                expected_bundle_id=client._probe_bundle_id(sessions),
                require_clean=True,
            )
            with pytest.raises(MassiveResponseDriftError, match="checkpoint label"):
                client._verify_checkpoint_artifact_bindings(validated, expected_sessions=sessions)


@pytest.mark.parametrize("substitution", ("ticker", "other_identity"))
def test_pending_ticker_events_checkpoint_rejects_wrong_witness_predecessor(
    tmp_path: Path, substitution: str
) -> None:
    client, _, checkpoint, winner = _checkpoint_before_ticker_events(tmp_path)
    identifier = cast(str, winner["ticker"]) if substitution == "ticker" else "BBG000000061"
    wrong_request = HistoricalDataRequest(
        f"/vX/reference/tickers/{identifier}/events", (("types", "ticker_change"),)
    )

    with client.exclusive_bundle():
        pending = cast(dict[str, object], checkpoint["pending_requests"])
        pending["ticker_events_sample"] = client._pending_request_binding(
            "ticker_events_sample", wrong_request, checkpoint
        )
        with pytest.raises(MassiveResponseDriftError, match="semantic binding validation"):
            client._write_provider_checkpoint(checkpoint)


def test_pending_ticker_event_detail_checkpoint_rejects_scope_substitution(tmp_path: Path) -> None:
    client, sessions, checkpoint, _ = _checkpoint_before_ticker_events(
        tmp_path, include_event_detail=False
    )
    wrong_request = HistoricalDataRequest(
        "/v3/reference/tickers/XYZ", (("date", sessions[0].session_date.isoformat()),)
    )

    with client.exclusive_bundle():
        pending = cast(dict[str, object], checkpoint["pending_requests"])
        pending[_TICKER_EVENT_WITNESS_DETAIL_LABEL] = client._pending_request_binding(
            _TICKER_EVENT_WITNESS_DETAIL_LABEL, wrong_request, checkpoint
        )
        with pytest.raises(MassiveResponseDriftError, match="semantic binding validation"):
            client._write_provider_checkpoint(checkpoint)


def test_pending_ticker_event_detail_checkpoint_binds_exact_fixed_predecessor(
    tmp_path: Path,
) -> None:
    client, sessions, checkpoint, _ = _checkpoint_before_ticker_events(
        tmp_path, include_event_detail=False
    )
    exact_request = client._ticker_event_witness_detail_request(sessions)

    with client.exclusive_bundle():
        pending = cast(dict[str, object], checkpoint["pending_requests"])
        pending[_TICKER_EVENT_WITNESS_DETAIL_LABEL] = client._pending_request_binding(
            _TICKER_EVENT_WITNESS_DETAIL_LABEL, exact_request, checkpoint
        )
        checkpoint = client._write_provider_checkpoint(checkpoint)
        validated = client._validated_provider_checkpoint(
            client.read_private_json("probe/provider-checkpoint.json"),
            expected_bundle_id=client._probe_bundle_id(sessions),
            require_clean=False,
        )
        artifacts, _, _ = client._verify_checkpoint_artifact_bindings(
            validated, expected_sessions=sessions
        )

    binding = cast(
        dict[str, object],
        cast(dict[str, object], validated["pending_requests"])[_TICKER_EVENT_WITNESS_DETAIL_LABEL],
    )
    assert len(artifacts) == 14
    assert binding["request_id"] == exact_request.request_id


def test_arbitrary_inactive_identity_cannot_substitute_for_ticker_event_capability() -> None:
    candidates, _, _, session0, last_session = _bounded_inactive_identity_fixture()
    with pytest.raises(
        MassiveResponseDriftError, match="provenance-bound stable security identity"
    ):
        MassiveHttpsClient._ticker_events_request(candidates[0])
    with pytest.raises(MassiveResponseDriftError, match="no symbol evidence"):
        MassiveHttpsClient._validate_ticker_events(
            _ticker_event_envelope([]), session0, last_session, "BBG000000016"
        )


def test_stable_identity_pending_checkpoint_recovery_fails_closed_without_retry(
    tmp_path: Path,
) -> None:
    client, _, checkpoint, winner = _checkpoint_before_ticker_events(tmp_path)
    request = client._ticker_events_request(winner)
    with client.exclusive_bundle():
        pending = cast(dict[str, object], checkpoint["pending_requests"])
        pending["ticker_events_sample"] = client._pending_request_binding(
            "ticker_events_sample", request, checkpoint
        )
        checkpoint = client._write_provider_checkpoint(checkpoint)
        with pytest.raises(
            MassiveResponseDriftError,
            match="provider checkpoint recovery binding changed for ticker_events_sample",
        ):
            client._fetch_probe_artifact(
                "ticker_events_sample", request, AcquisitionBudget(), checkpoint
            )

    assert not cast(FakeOpener, client._opener).requests
    assert (client._private_root / "state/generation-tombstone.json").is_file()


@pytest.mark.parametrize(
    ("failure_case", "expected_class"),
    (
        ("http_status", "provider-http-status-rejection; http_status=404"),
        ("response_contract", "response-contract-validation"),
        ("artifact_persistence", "local-artifact-persistence-or-integrity"),
    ),
)
def test_final_ticker_events_indistinguishable_byte_failures_gain_safe_classes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure_case: str,
    expected_class: str,
) -> None:
    case_root = tmp_path / failure_case
    client, sessions, checkpoint, winner = _checkpoint_before_ticker_events(case_root)
    request = client._ticker_events_request(winner)
    private_detail = f"private-{failure_case}-detail"
    if failure_case == "http_status":
        headers = Message()
        client._opener = FakeOpener(
            [
                HTTPError(
                    MassiveHttpsClient._massive_url(request),
                    404,
                    private_detail,
                    headers,
                    BytesIO(b"x" * 111),
                )
            ]
        )
    else:
        response = FakeResponse(MassiveHttpsClient._massive_url(request), b"x" * 111)
        client._opener = FakeOpener([response])
        if failure_case == "response_contract":
            response.headers = {"Content-Type": "text/plain"}
        else:

            def fail_artifact_persistence(
                request: HistoricalDataRequest, body: bytes, status_code: int
            ) -> AcquiredPayload:
                del request, body, status_code
                raise OSError(private_detail)

            monkeypatch.setattr(client, "_freeze", fail_artifact_persistence)

    blocker, progress, persisted, tombstone, failed_request = _run_failed_ticker_events_transaction(
        client, sessions, checkpoint, winner
    )

    assert blocker == (f"{_FAILED_PROBE_TRANSACTION_REASON}; failure_class={expected_class}")
    assert private_detail not in blocker
    assert failed_request.request_id not in blocker
    assert cast(str, winner["ticker"]) not in blocker
    assert cast(str, winner["composite_figi"]) not in blocker
    assert progress.artifact_count == 15
    assert progress.request_count == 1
    assert progress.response_bytes == 111
    assert progress.failure_diagnostic.failure_class.value == expected_class.split(";", 1)[0]
    assert progress.failure_diagnostic.http_status == (
        404 if failure_case == "http_status" else None
    )
    assert set(cast(dict[str, object], persisted["pending_requests"])) == {"ticker_events_sample"}
    assert len(cast(dict[str, object], persisted["artifacts"])) == 15
    assert (
        tombstone["reason_sha256"]
        == sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
    )
    assert set(tombstone) == {"generation", "invalidated_at", "reason_sha256", "schema_version"}
    request_root = client._private_root / "raw" / failed_request.request_id[:2]
    assert not (request_root / failed_request.request_id).exists()


def test_final_ticker_events_transport_retry_and_auth_classes_preserve_behavior(
    tmp_path: Path,
) -> None:
    transport_client, transport_sessions, transport_checkpoint, transport_winner = (
        _checkpoint_before_ticker_events(tmp_path / "transport")
    )
    transport_client._opener = FakeOpener([URLError("private-transport-detail") for _ in range(4)])
    transport_blocker, transport_progress, _, transport_tombstone, _ = (
        _run_failed_ticker_events_transaction(
            transport_client, transport_sessions, transport_checkpoint, transport_winner
        )
    )
    assert transport_blocker == (
        f"{_FAILED_PROBE_TRANSACTION_REASON}; failure_class=transport-failure"
    )
    assert "private-transport-detail" not in transport_blocker
    assert transport_progress.request_count == 4
    assert transport_progress.response_bytes == 0
    assert transport_progress.failure_diagnostic == ProbeFailureDiagnostic(
        ProbeFailureClass.TRANSPORT_FAILURE
    )

    retry_client, retry_sessions, retry_checkpoint, retry_winner = _checkpoint_before_ticker_events(
        tmp_path / "retry"
    )
    retry_request = retry_client._ticker_events_request(retry_winner)
    retry_headers = Message()
    retry_client._opener = FakeOpener(
        [
            HTTPError(
                MassiveHttpsClient._massive_url(retry_request),
                429,
                "private-retry-detail",
                retry_headers,
                BytesIO(b"r"),
            )
            for _ in range(4)
        ]
    )
    retry_blocker, retry_progress, _, retry_tombstone, _ = _run_failed_ticker_events_transaction(
        retry_client, retry_sessions, retry_checkpoint, retry_winner
    )
    assert retry_blocker == (
        f"{_FAILED_PROBE_TRANSACTION_REASON}; "
        "failure_class=retryable-provider-http-status-exhausted; http_status=429"
    )
    assert "private-retry-detail" not in retry_blocker
    assert retry_progress.request_count == 4
    assert retry_progress.response_bytes == 4
    assert retry_progress.failure_diagnostic == ProbeFailureDiagnostic(
        ProbeFailureClass.RETRYABLE_PROVIDER_HTTP_STATUS_EXHAUSTED, 429
    )

    auth_client, auth_sessions, auth_checkpoint, auth_winner = _checkpoint_before_ticker_events(
        tmp_path / "auth"
    )
    auth_request = auth_client._ticker_events_request(auth_winner)
    auth_client._opener = FakeOpener(
        [
            HTTPError(
                MassiveHttpsClient._massive_url(auth_request),
                403,
                "private-auth-detail",
                Message(),
                None,
            )
        ]
    )
    auth_blocker, auth_progress, _, auth_tombstone, _ = _run_failed_ticker_events_transaction(
        auth_client, auth_sessions, auth_checkpoint, auth_winner
    )
    assert auth_blocker == (
        f"{_FAILED_PROBE_TRANSACTION_REASON}; "
        "failure_class=credential-response-rejection; http_status=403"
    )
    assert "private-auth-detail" not in auth_blocker
    assert auth_progress.request_count == 1
    assert auth_progress.response_bytes == 0
    assert auth_progress.failure_diagnostic == ProbeFailureDiagnostic(
        ProbeFailureClass.CREDENTIAL_RESPONSE_REJECTION, 403
    )

    expected_reason = sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
    assert {
        transport_tombstone["reason_sha256"],
        retry_tombstone["reason_sha256"],
        auth_tombstone["reason_sha256"],
    } == {expected_reason}


def test_pending_failure_diagnostic_is_total_for_hostile_classes_and_statuses() -> None:
    invalid = ProbeFailureDiagnostic(cast(ProbeFailureClass, object()), cast(int, 500.5))
    assert invalid.failure_class is ProbeFailureClass.UNEXPECTED_INTERNAL_FAILURE
    assert invalid.http_status is None

    malformed_retry = _MassiveRetryableProviderStatusError(
        "private-status-detail", cast(int, 500.5)
    )
    diagnostic = MassiveHttpsClient._pending_failure_diagnostic(malformed_retry)
    assert diagnostic == ProbeFailureDiagnostic(ProbeFailureClass.RESPONSE_CONTRACT_VALIDATION)

    class HostileStatusError(BaseException):
        @property
        def status(self) -> object:
            raise RuntimeError("private-hostile-status")

    diagnostic = MassiveHttpsClient._pending_failure_diagnostic(HostileStatusError())
    assert diagnostic == ProbeFailureDiagnostic(ProbeFailureClass.UNEXPECTED_INTERNAL_FAILURE)


@pytest.mark.parametrize(
    "failure_class",
    tuple(value for value in ProbeFailureClass if value is not ProbeFailureClass.UNKNOWN),
)
def test_every_allowlisted_failure_class_survives_immutable_tombstone_evidence(
    tmp_path: Path, failure_class: ProbeFailureClass
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    status = 418 if failure_class is ProbeFailureClass.PROVIDER_HTTP_STATUS_REJECTION else None
    diagnostic = ProbeFailureDiagnostic(failure_class, status)

    tombstone_path = client._private_root / "state/generation-tombstone.json"
    diagnostic_path = client._private_root / "state/probe-failure-diagnostic.json"
    with client.exclusive_bundle():
        sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
        client.persist_probe_horizon(
            FrozenProbeHorizon(
                client.generation_id,
                CALENDAR_VERSION,
                UtcTimestamp(datetime(2026, 8, 19, 23, tzinfo=UTC)),
                sessions,
            )
        )
        client._persist_generation_tombstone(_FAILED_PROBE_TRANSACTION_REASON)
        client._persist_probe_failure_diagnostic(diagnostic)
        tombstone_content = tombstone_path.read_bytes()
        durable = client._durable_probe_failure_diagnostic(tombstone_content)
        current_process = client.probe_failure_diagnostic()
        with pytest.raises(MassiveResponseDriftError):
            client._require_generation_open()
    sidecar = cast(dict[str, object], json.loads(diagnostic_path.read_bytes()))
    assert durable == diagnostic
    assert current_process == diagnostic
    tombstone = cast(dict[str, object], json.loads(tombstone_content))
    assert type(tombstone["schema_version"]) is int
    assert tombstone["schema_version"] == 1
    assert sidecar["failure_class"] == failure_class.value
    assert sidecar["http_status"] == status
    assert type(sidecar["schema_version"]) is int
    assert sidecar["schema_version"] == 2
    assert sidecar["phase"] is None
    assert (
        sidecar["reason_sha256"]
        == sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
    )
    assert sidecar["tombstone_sha256"] == sha256(tombstone_content).hexdigest()
    assert set(sidecar) == {
        "failure_class",
        "generation",
        "http_status",
        "phase",
        "reason_sha256",
        "schema_version",
        "tombstone_sha256",
    }
    assert not (client._private_root / "final-summary.json").exists()
    assert not (client._private_root / "empirical").exists()


def test_legacy_generic_tombstone_without_diagnostic_is_inert_and_unknown(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    with client.exclusive_bundle():
        client.persist_probe_horizon(
            FrozenProbeHorizon(
                client.generation_id,
                CALENDAR_VERSION,
                UtcTimestamp(datetime(2026, 8, 19, 23, tzinfo=UTC)),
                sessions,
            )
        )
        client._persist_generation_tombstone(_FAILED_PROBE_TRANSACTION_REASON)
        tombstone_content = (client._private_root / "state/generation-tombstone.json").read_bytes()
        assert client._durable_probe_failure_diagnostic(tombstone_content) == (
            ProbeFailureDiagnostic.unknown()
        )
        assert client.probe_failure_diagnostic() == ProbeFailureDiagnostic.unknown()
        with pytest.raises(MassiveResponseDriftError):
            client._require_generation_open()
    assert not (client._private_root / "state/probe-failure-diagnostic.json").exists()


def test_diagnostic_publication_failure_cannot_prevent_permanent_invalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    original = client._atomic_immutable

    def fail_only_diagnostic(target: Path, content: bytes) -> None:
        if target.name == "probe-failure-diagnostic.json":
            raise OSError("hostile private path query headers request-id payload")
        original(target, content)

    monkeypatch.setattr(client, "_atomic_immutable", fail_only_diagnostic)
    with client.exclusive_bundle():
        error = client._failed_probe_transaction_error(
            ProbeFailureDiagnostic(ProbeFailureClass.TRANSPORT_FAILURE)
        )
        with pytest.raises(MassiveResponseDriftError):
            client._require_generation_open()

    tombstone = cast(
        dict[str, object],
        json.loads((client._private_root / "state/generation-tombstone.json").read_bytes()),
    )
    assert (
        tombstone["reason_sha256"]
        == sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
    )
    assert not (client._private_root / "state/probe-failure-diagnostic.json").exists()
    assert "hostile" not in str(error)


def test_hostile_diagnostic_values_cannot_enter_durable_failure_evidence(tmp_path: Path) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    unsafe = (
        "https://private-provider.invalid/path?api_key=secret headers request-id payload "
        "provider-identity filesystem-secret"
    )
    diagnostic = ProbeFailureDiagnostic.from_values(unsafe, "500")

    with client.exclusive_bundle():
        client._persist_generation_tombstone(_FAILED_PROBE_TRANSACTION_REASON)
        client._persist_probe_failure_diagnostic(diagnostic)

    rendered = (client._private_root / "state/probe-failure-diagnostic.json").read_text()
    assert diagnostic == ProbeFailureDiagnostic(ProbeFailureClass.UNEXPECTED_INTERNAL_FAILURE)
    assert unsafe not in rendered
    assert not any(
        marker in rendered
        for marker in (
            "api_key",
            "headers",
            "request-id",
            "payload",
            "provider-identity",
            "filesystem-secret",
        )
    )


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("failure_class", "https://unsafe.invalid/?api_key=secret request-id payload"),
        ("failure_class", ProbeFailureClass.UNKNOWN.value),
        ("http_status", 600),
        ("http_status", "500 private headers query"),
        ("phase", "private-path-request-payload"),
        ("generation", "f" * 32),
        ("reason_sha256", "0" * 64),
        ("schema_version", True),
        ("schema_version", 1.0),
        ("schema_version", 1),
        ("schema_version", "1 private headers query"),
        ("schema_version", None),
        ("tombstone_sha256", "1" * 64),
    ),
)
def test_malformed_durable_diagnostic_fails_closed_without_disclosure(
    tmp_path: Path, field: str, value: object
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    with client.exclusive_bundle():
        client.persist_probe_horizon(
            FrozenProbeHorizon(
                client.generation_id,
                CALENDAR_VERSION,
                UtcTimestamp(datetime(2026, 8, 19, 23, tzinfo=UTC)),
                sessions,
            )
        )
        client._persist_generation_tombstone(_FAILED_PROBE_TRANSACTION_REASON)
        client._persist_probe_failure_diagnostic(
            ProbeFailureDiagnostic(ProbeFailureClass.TRANSPORT_FAILURE)
        )
        diagnostic_path = client._private_root / "state/probe-failure-diagnostic.json"
        sidecar = cast(dict[str, object], json.loads(diagnostic_path.read_bytes()))
        sidecar[field] = value
        diagnostic_path.write_bytes(client._canonical_json_bytes(sidecar))
        diagnostic = client.probe_failure_diagnostic()

    rendered = json.dumps(diagnostic.as_dict(), sort_keys=True)
    assert diagnostic == ProbeFailureDiagnostic(ProbeFailureClass.UNEXPECTED_INTERNAL_FAILURE)
    assert str(value) not in rendered
    assert not (client._private_root / "final-summary.json").exists()
    with pytest.raises(MassiveResponseDriftError, match="permanently invalid"):
        client.acquire(HistoricalDataRequest("/v3/reference/tickers"))


@pytest.mark.parametrize("operation", ("publish-sidecar", "retrieve-sidecar"))
@pytest.mark.parametrize("schema_version", (True, 1.0, 2, "1 private headers query", None))
def test_non_exact_tombstone_schema_fails_closed_without_authority(
    tmp_path: Path, operation: str, schema_version: object
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
    with client.exclusive_bundle():
        client.persist_probe_horizon(
            FrozenProbeHorizon(
                client.generation_id,
                CALENDAR_VERSION,
                UtcTimestamp(datetime(2026, 8, 19, 23, tzinfo=UTC)),
                sessions,
            )
        )
        client._persist_generation_tombstone(_FAILED_PROBE_TRANSACTION_REASON)
        if operation == "retrieve-sidecar":
            client._persist_probe_failure_diagnostic(
                ProbeFailureDiagnostic(ProbeFailureClass.TRANSPORT_FAILURE)
            )
        tombstone_path = client._private_root / "state/generation-tombstone.json"
        tombstone = cast(dict[str, object], json.loads(tombstone_path.read_bytes()))
        tombstone["schema_version"] = schema_version
        tombstone_path.write_bytes(client._canonical_json_bytes(tombstone))

        if operation == "publish-sidecar":
            with pytest.raises(
                _MassiveMetricsPersistenceError,
                match="lacks its exact generic tombstone binding",
            ) as publication_error:
                client._persist_probe_failure_diagnostic(
                    ProbeFailureDiagnostic(ProbeFailureClass.TRANSPORT_FAILURE)
                )
            rendered = str(publication_error.value)
        else:
            with pytest.raises(
                MassiveResponseDriftError,
                match="lacks its exact durable tombstone",
            ) as retrieval_error:
                client.probe_failure_diagnostic()
            rendered = str(retrieval_error.value)

    assert str(schema_version) not in rendered
    assert not (client._private_root / "final-summary.json").exists()
    assert not (client._private_root / "empirical").exists()
    with pytest.raises(MassiveResponseDriftError, match="permanently invalid"):
        client.acquire(HistoricalDataRequest("/v3/reference/tickers"))


def test_malformed_retryable_http_status_is_tombstoned_as_response_contract(
    tmp_path: Path,
) -> None:
    client, sessions, checkpoint, winner = _checkpoint_before_ticker_events(tmp_path)
    request = client._ticker_events_request(winner)
    client._opener = FakeOpener(
        [
            HTTPError(
                MassiveHttpsClient._massive_url(request),
                cast(int, 500.5),
                "private-malformed-status",
                Message(),
                BytesIO(b"invalid"),
            )
        ]
    )

    blocker, progress, _, tombstone, _ = _run_failed_ticker_events_transaction(
        client, sessions, checkpoint, winner
    )

    assert blocker == (
        f"{_FAILED_PROBE_TRANSACTION_REASON}; failure_class=response-contract-validation"
    )
    assert progress.request_count == 1
    assert progress.response_bytes == 0
    assert (
        tombstone["reason_sha256"]
        == sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
    )


@pytest.mark.parametrize(
    ("statuses", "expected_class"),
    (
        ((404, 404, 200), "provider-http-status-rejection; http_status=404"),
        ((200, 500), "provider-http-status-rejection; http_status=200"),
    ),
    ids=("404-then-404-then-200", "200-then-500"),
)
def test_final_http_error_status_snapshot_alone_controls_provider_decisions(
    tmp_path: Path,
    statuses: tuple[object, ...],
    expected_class: str,
) -> None:
    client, sessions, checkpoint, winner = _checkpoint_before_ticker_events(tmp_path)
    request = client._ticker_events_request(winner)
    error = StatefulHTTPError(MassiveHttpsClient._massive_url(request), statuses)
    opener = FakeOpener([error, FakeResponse(MassiveHttpsClient._massive_url(request))])
    client._opener = opener

    blocker, progress, persisted, tombstone, failed_request = _run_failed_ticker_events_transaction(
        client, sessions, checkpoint, winner
    )

    assert blocker == f"{_FAILED_PROBE_TRANSACTION_REASON}; failure_class={expected_class}"
    assert "private-stateful-status-detail" not in blocker
    assert error.code_read_count == 1
    assert len(opener.requests) == 1
    assert progress.artifact_count == 15
    assert progress.request_count == 1
    assert progress.response_bytes == 1
    assert set(cast(dict[str, object], persisted["pending_requests"])) == {"ticker_events_sample"}
    assert (
        tombstone["reason_sha256"]
        == sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
    )
    request_root = client._private_root / "raw" / failed_request.request_id[:2]
    assert not (request_root / failed_request.request_id).exists()


@pytest.mark.parametrize(
    "status",
    (
        200.0,
        True,
        "200",
        None,
        EqualityConfusableStatus(),
        99,
        600,
        RuntimeError("private-hostile-status-getter"),
    ),
    ids=(
        "float-equal-to-success",
        "bool-equal-to-status",
        "string",
        "missing",
        "hostile-equality",
        "below-http-range",
        "above-http-range",
        "hostile-getter",
    ),
)
def test_final_http_error_status_snapshot_rejects_malformed_or_hostile_values(
    tmp_path: Path, status: object
) -> None:
    client, sessions, checkpoint, winner = _checkpoint_before_ticker_events(tmp_path)
    request = client._ticker_events_request(winner)
    error = StatefulHTTPError(MassiveHttpsClient._massive_url(request), (status,))
    opener = FakeOpener([error, FakeResponse(MassiveHttpsClient._massive_url(request))])
    client._opener = opener

    blocker, progress, persisted, tombstone, failed_request = _run_failed_ticker_events_transaction(
        client, sessions, checkpoint, winner
    )

    assert blocker == (
        f"{_FAILED_PROBE_TRANSACTION_REASON}; failure_class=response-contract-validation"
    )
    assert "private-stateful-status-detail" not in blocker
    assert "private-hostile-status-getter" not in blocker
    assert error.code_read_count == 1
    assert len(opener.requests) == 1
    assert progress.artifact_count == 15
    assert progress.request_count == 1
    assert progress.response_bytes == 0
    assert set(cast(dict[str, object], persisted["pending_requests"])) == {"ticker_events_sample"}
    assert (
        tombstone["reason_sha256"]
        == sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
    )
    request_root = client._private_root / "raw" / failed_request.request_id[:2]
    assert not (request_root / failed_request.request_id).exists()


@pytest.mark.parametrize(
    "status",
    (200.0, True, "200", None, EqualityConfusableStatus(), 99, 600),
    ids=(
        "float-equal-to-success",
        "bool-equal-to-status",
        "string",
        "missing",
        "hostile-equality",
        "below-http-range",
        "above-http-range",
    ),
)
def test_malformed_success_status_fails_before_final_raw_publication(
    tmp_path: Path, status: object
) -> None:
    client, sessions, checkpoint, winner = _checkpoint_before_ticker_events(tmp_path)
    request = client._ticker_events_request(winner)
    response = FakeResponse(MassiveHttpsClient._massive_url(request), b"x" * 111)
    response.status = cast(int, status)
    client._opener = FakeOpener([response])

    blocker, progress, persisted, tombstone, failed_request = _run_failed_ticker_events_transaction(
        client, sessions, checkpoint, winner
    )

    assert blocker == (
        f"{_FAILED_PROBE_TRANSACTION_REASON}; failure_class=response-contract-validation"
    )
    assert progress.artifact_count == 15
    assert progress.request_count == 1
    assert progress.response_bytes == 111
    assert set(cast(dict[str, object], persisted["pending_requests"])) == {"ticker_events_sample"}
    assert len(cast(dict[str, object], persisted["artifacts"])) == 15
    assert (
        tombstone["reason_sha256"]
        == sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
    )
    for artifact_root in ("raw", "manifests"):
        request_root = client._private_root / artifact_root / failed_request.request_id[:2]
        assert not (request_root / failed_request.request_id).exists()


def test_exact_non_success_response_status_retains_provider_classification(
    tmp_path: Path,
) -> None:
    client, sessions, checkpoint, winner = _checkpoint_before_ticker_events(tmp_path)
    request = client._ticker_events_request(winner)
    response = FakeResponse(MassiveHttpsClient._massive_url(request), b"x" * 111)
    response.status = 418
    client._opener = FakeOpener([response])

    blocker, progress, persisted, _, failed_request = _run_failed_ticker_events_transaction(
        client, sessions, checkpoint, winner
    )

    assert blocker == (
        f"{_FAILED_PROBE_TRANSACTION_REASON}; "
        "failure_class=provider-http-status-rejection; http_status=418"
    )
    assert progress.artifact_count == 15
    assert set(cast(dict[str, object], persisted["pending_requests"])) == {"ticker_events_sample"}
    for artifact_root in ("raw", "manifests"):
        request_root = client._private_root / artifact_root / failed_request.request_id[:2]
        assert not (request_root / failed_request.request_id).exists()


@pytest.mark.parametrize("stream_case", ("missing_read1", "non_bytes_read1"))
def test_malformed_bounded_stream_is_response_contract_with_conservative_accounting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stream_case: str
) -> None:
    client, sessions, checkpoint, winner = _checkpoint_before_ticker_events(tmp_path)
    request = client._ticker_events_request(winner)
    response = FakeResponse(MassiveHttpsClient._massive_url(request), b"unread-private-body")
    if stream_case == "missing_read1":
        monkeypatch.setattr(response, "read1", None)
    else:
        monkeypatch.setattr(response, "read1", lambda amount=-1: "private-non-byte-fragment")
    client._opener = FakeOpener([response])

    blocker, progress, _, tombstone, _ = _run_failed_ticker_events_transaction(
        client, sessions, checkpoint, winner
    )

    assert blocker == (
        f"{_FAILED_PROBE_TRANSACTION_REASON}; failure_class=response-contract-validation"
    )
    assert progress.request_count == 1
    assert progress.response_bytes == 16 * 1024 * 1024
    assert (
        tombstone["reason_sha256"]
        == sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
    )


def test_hostile_final_destination_is_response_contract_without_traceback_disclosure(
    tmp_path: Path,
) -> None:
    client, sessions, checkpoint, winner = _checkpoint_before_ticker_events(tmp_path)
    marker = "private-redirect-path-and-query"
    response = FakeResponse(f"https://untrusted.invalid/{marker}?source={marker}", b"x" * 111)
    client._opener = FakeOpener([response])

    blocker, progress, _, tombstone, _ = _run_failed_ticker_events_transaction(
        client, sessions, checkpoint, winner
    )

    assert blocker == (
        f"{_FAILED_PROBE_TRANSACTION_REASON}; failure_class=response-contract-validation"
    )
    assert marker not in blocker
    assert progress.request_count == 1
    assert progress.response_bytes == 111
    assert (
        tombstone["reason_sha256"]
        == sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
    )


def test_nested_deadline_invalidation_uses_generic_pending_transaction_tombstone(
    tmp_path: Path,
) -> None:
    clock = ScriptedClock()
    client, _, checkpoint, winner = _checkpoint_before_ticker_events(tmp_path, clock=clock)
    request = client._ticker_events_request(winner)
    client._opener = FakeOpener(
        [
            TrickleFragmentResponse(
                MassiveHttpsClient._massive_url(request),
                b"x",
                clock=clock,
                fragment_bytes=1,
                seconds_per_fragment=20_000.0,
            )
        ]
    )

    blocker, metrics, tombstone, _ = _run_nested_invalidation_ticker_events_transaction(
        client, checkpoint, winner
    )

    assert blocker == (f"{_FAILED_PROBE_TRANSACTION_REASON}; failure_class=deadline-cap-or-policy")
    assert metrics["network_requests"] == 1
    assert metrics["network_bytes"] == 16 * 1024 * 1024
    assert (
        tombstone["reason_sha256"]
        == sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
    )
    assert (
        tombstone["reason_sha256"]
        != sha256(b"private acquisition absolute deadline expired").hexdigest()
    )


def test_atomic_metrics_failure_uses_accounting_class_and_generic_tombstone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _, checkpoint, winner = _checkpoint_before_ticker_events(tmp_path)
    request = client._ticker_events_request(winner)
    client._opener = FakeOpener(
        [FakeResponse(MassiveHttpsClient._massive_url(request), b"unreached")]
    )
    original = MassiveHttpsClient._atomic_replace

    def fail_request_metrics(self: MassiveHttpsClient, target: Path, content: bytes) -> None:
        if target.name == "acquisition-metrics.json" and self._network_requests == 1:
            raise OSError("private-metrics-path-and-os-detail")
        original(self, target, content)

    monkeypatch.setattr(MassiveHttpsClient, "_atomic_replace", fail_request_metrics)

    blocker, metrics, tombstone, _ = _run_nested_invalidation_ticker_events_transaction(
        client, checkpoint, winner
    )

    assert blocker == (
        f"{_FAILED_PROBE_TRANSACTION_REASON}; failure_class=local-accounting-persistence"
    )
    assert metrics["network_requests"] == 0
    assert metrics["network_bytes"] == 0
    assert (
        tombstone["reason_sha256"]
        == sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
    )


def test_empirical_metrics_hints_do_not_change_probe_diagnostic_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    original = MassiveHttpsClient.read_private_json

    def malformed_metrics(self: MassiveHttpsClient, relative_path: str) -> object:
        if relative_path == "state/acquisition-metrics.json":
            return {}
        return original(self, relative_path)

    monkeypatch.setattr(MassiveHttpsClient, "read_private_json", malformed_metrics)
    with client.exclusive_bundle():
        with client._pending_probe_transaction():
            with pytest.raises(MassiveResponseDriftError) as captured:
                client._refresh_metrics_for_attempt(persist=False)
            assert client._pending_failure_hint() is None
            observed = client._pending_failure_diagnostic(
                captured.value, client._pending_failure_hint()
            )

    pre_v4 = MassiveHttpsClient._pending_failure_diagnostic(captured.value, None)
    assert observed == pre_v4 == ProbeFailureDiagnostic(ProbeFailureClass.DEADLINE_CAP_OR_POLICY)
    assert _canonical_test_json(observed.as_dict()) == _canonical_test_json(pre_v4.as_dict())


@pytest.mark.parametrize("publication", ("raw", "manifest", "raw_control", "checkpoint_control"))
def test_guarded_artifact_publication_failures_use_artifact_class_and_generic_tombstone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, publication: str
) -> None:
    client, _, checkpoint, winner = _checkpoint_before_ticker_events(tmp_path)
    request = client._ticker_events_request(winner)
    client._opener = FakeOpener(
        [FakeResponse(MassiveHttpsClient._massive_url(request), b"x" * 111)]
    )
    original_immutable = MassiveHttpsClient._atomic_immutable
    original_replace = MassiveHttpsClient._atomic_replace

    def fail_artifact_target(self: MassiveHttpsClient, target: Path, content: bytes) -> None:
        relative = target.relative_to(self._private_root).as_posix()
        if publication == "raw" and relative.startswith("raw/"):
            raise OSError("private-raw-path-and-os-detail")
        if publication == "manifest" and relative.startswith("manifests/"):
            raise OSError("private-manifest-path-and-os-detail")
        original_immutable(self, target, content)

    def fail_artifact_control(self: MassiveHttpsClient, target: Path, content: bytes) -> None:
        if publication == "raw_control" and target.name == "authority-write-guard.json":
            control = json.loads(content)
            pending = control.get("pending") if type(control) is dict else None
            if type(pending) is dict and pending.get("semantic_label") == "raw_artifact":
                raise OSError("private-control-path-and-os-detail")
        if publication == "checkpoint_control" and target.name == "authority-write-guard.json":
            control = json.loads(content)
            pending = control.get("pending") if type(control) is dict else None
            if (
                type(pending) is dict
                and pending.get("semantic_label") == "ticker_events_sample"
                and pending.get("sequence") == 2 * len(_probe_artifact_order(1))
            ):
                raise OSError("private-checkpoint-control-path-and-os-detail")
        original_replace(self, target, content)

    monkeypatch.setattr(MassiveHttpsClient, "_atomic_immutable", fail_artifact_target)
    monkeypatch.setattr(MassiveHttpsClient, "_atomic_replace", fail_artifact_control)

    blocker, metrics, tombstone, _ = _run_nested_invalidation_ticker_events_transaction(
        client, checkpoint, winner
    )

    assert blocker == (
        f"{_FAILED_PROBE_TRANSACTION_REASON}; failure_class=local-artifact-persistence-or-integrity"
    )
    assert metrics["network_requests"] == 1
    assert metrics["network_bytes"] == 111
    assert (
        tombstone["reason_sha256"]
        == sha256(_FAILED_PROBE_TRANSACTION_REASON.encode("utf-8")).hexdigest()
    )


@pytest.mark.parametrize(
    ("error", "expected_class"),
    (
        (
            _MassiveMetricsPersistenceError("private-accounting-detail"),
            "local-accounting-persistence",
        ),
        (MassiveAcquisitionError("private-policy-detail"), "deadline-cap-or-policy"),
        (ValueError("private-internal-detail"), "unexpected-internal-failure"),
    ),
)
def test_pending_failure_fallback_classes_are_fixed_and_payload_free(
    error: BaseException, expected_class: str
) -> None:
    diagnostic = MassiveHttpsClient._pending_failure_diagnostic(error)

    assert diagnostic.failure_class.value == expected_class
    assert diagnostic.http_status is None
    assert "private" not in diagnostic.failure_class


@pytest.mark.parametrize("schema_version", (8, 9, 10, 11))
def test_legacy_checkpoint_cannot_authorize_decoupled_ticker_event_semantics(
    schema_version: int,
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    checkpoint = _new_probe_checkpoint(client)
    checkpoint["schema_version"] = schema_version
    legacy = client._seal_provider_checkpoint(checkpoint)

    with pytest.raises(MassiveResponseDriftError, match="legacy provider checkpoint"):
        client._validated_provider_checkpoint(
            legacy, expected_bundle_id=_bundle_id(client), require_clean=True
        )


def test_prepared_checkpoint_final_cas_is_metadata_only_and_history_invariant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _, checkpoint, witness = _checkpoint_before_ticker_events(tmp_path)
    request = client._ticker_events_request(witness)
    with client.exclusive_bundle():
        payload = client._freeze(request, _ticker_event_timeline_body(), 200)
        candidate = dict(checkpoint)
        candidate_artifacts = dict(cast(dict[str, object], checkpoint["artifacts"]))
        candidate_artifacts["ticker_events_sample"] = payload.artifact.as_dict()
        candidate["artifacts"] = candidate_artifacts
        candidate["pending_requests"] = {}
        candidate_before = client._canonical_json_bytes(candidate)
        prepared, validated = client._prepare_checkpoint_transition(candidate)

    assert client._canonical_json_bytes(candidate) == candidate_before
    assert prepared.generation == client.generation_id
    assert prepared.process_id == os.getpid()
    assert prepared.expected_control.receipt_count == len(client._verified_authority_receipts)
    assert prepared.candidate_content == client._canonical_json_bytes(validated)
    assert prepared.candidate_state_sha256 == validated["state_sha256"]
    assert prepared.deadline_lineage_head == validated["deadline_lineage_head"]
    assert prepared.deadline_effective_at == validated["deadline_effective_at"]
    assert len(prepared.artifact_bindings) == 16

    receipt_root = client._private_root / "state" / "authority-receipts"
    receipt_identity = (receipt_root.stat().st_dev, receipt_root.stat().st_ino)
    provider_target_identities = {
        (path.stat().st_dev, path.stat().st_ino)
        for binding in prepared.artifact_bindings
        for path in (
            client._private_root / binding.raw_target,
            client._private_root / binding.manifest_target,
        )
    }
    original_listdir = os.listdir
    original_read_private = MassiveHttpsClient._read_private_bytes
    original_descriptor_sha256 = MassiveHttpsClient._descriptor_sha256

    def reject_receipt_history_enumeration(
        path: int | str | os.PathLike[str],
    ) -> list[str]:
        if type(path) is int:
            status = os.fstat(path)
            if (status.st_dev, status.st_ino) == receipt_identity:
                raise AssertionError("checkpoint final CAS enumerated receipt history")
        return original_listdir(path)

    def reject_prior_raw_or_manifest_read(
        instance: MassiveHttpsClient, relative_path: str
    ) -> bytes:
        if relative_path.startswith(("raw/", "manifests/")):
            raise AssertionError("checkpoint final CAS reread prior provider content")
        return original_read_private(instance, relative_path)

    def reject_prior_raw_or_manifest_descriptor_hash(descriptor: int) -> str:
        status = os.fstat(descriptor)
        if (status.st_dev, status.st_ino) in provider_target_identities:
            raise AssertionError("checkpoint final CAS rehashed prior provider content")
        return original_descriptor_sha256(descriptor)

    def reject_receipt_reconstruction(
        instance: MassiveHttpsClient, *, expected_count: int, expected_head_sha256: str
    ) -> tuple[_AuthorityReceipt, ...]:
        del instance, expected_count, expected_head_sha256
        raise AssertionError("checkpoint final CAS replayed historical receipts")

    def reject_semantic_replay(
        instance: MassiveHttpsClient,
        value: Mapping[str, object],
        *,
        expected_sessions: tuple[XnysSession, ...] | None = None,
    ) -> tuple[
        tuple[AcquiredArtifact, ...],
        dict[str, HistoricalDataRequest],
        dict[str, AcquiredPayload],
    ]:
        del instance, value, expected_sessions
        raise AssertionError("checkpoint final CAS reran the semantic graph")

    monkeypatch.setattr(os, "listdir", reject_receipt_history_enumeration)
    monkeypatch.setattr(
        MassiveHttpsClient, "_read_private_bytes", reject_prior_raw_or_manifest_read
    )
    monkeypatch.setattr(
        MassiveHttpsClient,
        "_descriptor_sha256",
        staticmethod(reject_prior_raw_or_manifest_descriptor_hash),
    )
    monkeypatch.setattr(
        MassiveHttpsClient,
        "_read_verified_authority_receipt_chain",
        reject_receipt_reconstruction,
    )
    monkeypatch.setattr(
        MassiveHttpsClient, "_verify_checkpoint_artifact_bindings", reject_semantic_replay
    )

    started = perf_counter()
    client._commit_prepared_checkpoint_transition(prepared)
    elapsed = perf_counter() - started

    persisted = cast(
        dict[str, object],
        json.loads((client._private_root / "probe/provider-checkpoint.json").read_bytes()),
    )
    assert persisted == validated
    assert persisted["schema_version"] == _CHECKPOINT_SCHEMA_VERSION == 12
    assert client._canonical_json_bytes(candidate) == candidate_before
    assert elapsed < 620
    assert MAXIMUM_DURATION_SECONDS == 10_800
    assert not (client._private_root / "final-summary.json").exists()


def _prepare_initial_checkpoint_transition(
    tmp_path: Path,
) -> tuple[MassiveHttpsClient, object, dict[str, object]]:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    checkpoint = _new_probe_checkpoint(client)
    with client.exclusive_bundle():
        prepared, validated = client._prepare_checkpoint_transition(checkpoint)
    return client, prepared, validated


@pytest.mark.parametrize("substitution", ("copy", "replace", "constructor"))
def test_prepared_checkpoint_reconstruction_burns_exact_process_local_issuance(
    tmp_path: Path, substitution: str
) -> None:
    client, prepared_value, _ = _prepare_initial_checkpoint_transition(tmp_path)
    prepared = cast(Any, prepared_value)
    if substitution == "copy":
        reconstructed = copy(prepared)
    elif substitution == "replace":
        reconstructed = replace(prepared)
    else:
        reconstructed = type(prepared)(
            **{field.name: getattr(prepared, field.name) for field in fields(prepared)}
        )
    assert reconstructed is not prepared

    with pytest.raises(MassiveResponseDriftError, match="issued process-local transition"):
        client._commit_prepared_checkpoint_transition(reconstructed)
    with pytest.raises(MassiveResponseDriftError, match="issued process-local transition"):
        client._commit_prepared_checkpoint_transition(prepared)

    assert not (client._private_root / "probe/provider-checkpoint.json").exists()
    assert not (client._private_root / "final-summary.json").exists()


def test_prepared_checkpoint_tamper_and_reuse_are_one_shot(
    tmp_path: Path,
) -> None:
    client, prepared_value, _ = _prepare_initial_checkpoint_transition(tmp_path)
    prepared = cast(Any, prepared_value)
    object.__setattr__(prepared, "candidate_content", prepared.candidate_content + b" ")

    with pytest.raises(MassiveResponseDriftError, match="issued process-local transition"):
        client._commit_prepared_checkpoint_transition(prepared)
    with pytest.raises(MassiveResponseDriftError, match="issued process-local transition"):
        client._commit_prepared_checkpoint_transition(prepared)


def test_prepared_checkpoint_success_cannot_be_replayed_or_cross_substituted(
    tmp_path: Path,
) -> None:
    first, first_value, first_validated = _prepare_initial_checkpoint_transition(tmp_path / "first")
    first_prepared = cast(Any, first_value)
    first._commit_prepared_checkpoint_transition(first_prepared)
    with pytest.raises(MassiveResponseDriftError, match="issued process-local transition"):
        first._commit_prepared_checkpoint_transition(first_prepared)
    assert (
        json.loads((first._private_root / "probe/provider-checkpoint.json").read_bytes())
        == first_validated
    )

    second, second_value, _ = _prepare_initial_checkpoint_transition(tmp_path / "second")
    second_prepared = cast(Any, second_value)
    with pytest.raises(MassiveResponseDriftError, match="issued process-local transition"):
        second._commit_prepared_checkpoint_transition(first_prepared)
    with pytest.raises(MassiveResponseDriftError, match="issued process-local transition"):
        second._commit_prepared_checkpoint_transition(second_prepared)


@pytest.mark.parametrize(
    "drift",
    ("probe-entry", "raw-entry", "journal-entry", "state-metadata"),
)
def test_prepared_checkpoint_rejects_bounded_directory_drift_before_dirty(
    tmp_path: Path,
    drift: str,
) -> None:
    client, _, checkpoint, witness = _checkpoint_before_ticker_events(tmp_path)
    request = client._ticker_events_request(witness)
    with client.exclusive_bundle():
        payload = client._freeze(request, _ticker_event_timeline_body(), 200)
        candidate = dict(checkpoint)
        artifacts = dict(cast(dict[str, object], checkpoint["artifacts"]))
        artifacts["ticker_events_sample"] = payload.artifact.as_dict()
        candidate["artifacts"] = artifacts
        candidate["pending_requests"] = {}
        prepared, _ = client._prepare_checkpoint_transition(candidate)
    guard_before = (client._private_root / "state/authority-write-guard.json").read_bytes()

    if drift == "probe-entry":
        (client._private_root / "probe/unexpected-sibling").write_bytes(b"x")
    elif drift == "raw-entry":
        raw_parent = client._private_root / Path(prepared.artifact_bindings[0].raw_target).parent
        (raw_parent / "unexpected-sibling").write_bytes(b"x")
    elif drift == "journal-entry":
        (client._private_root / "state/authority-receipts/unexpected-sibling").write_bytes(b"x")
    else:
        state = client._private_root / "state"
        current = state.stat().st_mtime_ns
        os.utime(state, ns=(current, current + 1_000_000))

    with pytest.raises(
        MassiveResponseDriftError,
        match="bounded directory identity or entries changed",
    ):
        client._commit_prepared_checkpoint_transition(prepared)

    assert (client._private_root / "state/authority-write-guard.json").read_bytes() == guard_before
    assert client._active_authority_transaction is None
    assert client._pending_failure_state.phase is ProbeFailurePhase.CANDIDATE_VALIDATION
    assert not (client._private_root / "final-summary.json").exists()


@pytest.mark.parametrize("target_kind", ("expected-head-receipt", "deadline-head"))
def test_checkpoint_cas_same_inode_consumed_target_mutation_is_permanently_inert(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target_kind: str,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    checkpoint = _new_probe_checkpoint(client)
    original_commit = client._commit_prepared_checkpoint_transition
    mutated_path: Path | None = None
    mutated_content: bytes | None = None
    observed_phases: list[ProbeFailurePhase] = []

    def mutate_consumed_target_then_commit(prepared: Any) -> None:
        nonlocal mutated_path, mutated_content
        suffix = (
            "state/deadline-lineage/head.json"
            if target_kind == "deadline-head"
            else "state/authority-receipts/"
        )
        binding = next(
            value
            for value in prepared.consumed_target_bindings
            if value.relative_path == suffix
            or (target_kind == "expected-head-receipt" and value.relative_path.startswith(suffix))
        )
        path = client._private_root / binding.relative_path
        before = path.stat()
        content = bytearray(path.read_bytes())
        content[-1] = ord("]") if content[-1] != ord("]") else ord("}")
        descriptor = os.open(path, os.O_WRONLY)
        try:
            os.ftruncate(descriptor, 0)
            os.write(descriptor, content)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        after = path.stat()
        assert (after.st_dev, after.st_ino, after.st_size) == (
            before.st_dev,
            before.st_ino,
            before.st_size,
        )
        assert after.st_ctime_ns != before.st_ctime_ns
        mutated_path = path
        mutated_content = bytes(content)
        original_commit(prepared)

    monkeypatch.setattr(
        client,
        "_commit_prepared_checkpoint_transition",
        mutate_consumed_target_then_commit,
    )
    monkeypatch.setattr(client, "_checkpoint_transition_failpoint", observed_phases.append)

    with client.exclusive_bundle():
        with pytest.raises(MassiveResponseDriftError):
            client._write_provider_checkpoint(checkpoint)

    assert mutated_path is not None
    assert mutated_content is not None
    assert mutated_path.read_bytes() == mutated_content
    assert observed_phases == [ProbeFailurePhase.CANDIDATE_VALIDATION]
    guard = json.loads((client._private_root / "state/authority-write-guard.json").read_bytes())
    assert guard["phase"] == "DIRTY"
    assert (client._private_root / "state/generation-tombstone.json").is_file()
    assert not (client._private_root / "probe/provider-checkpoint.json").exists()
    assert not (client._private_root / "final-summary.json").exists()
    assert not (client._private_root / "empirical").exists()
    tombstone_before = (client._private_root / "state/generation-tombstone.json").read_bytes()
    guard_before = (client._private_root / "state/authority-write-guard.json").read_bytes()
    with client.exclusive_bundle():
        with pytest.raises(MassiveResponseDriftError):
            client._write_provider_checkpoint(checkpoint)
    assert (
        client._private_root / "state/generation-tombstone.json"
    ).read_bytes() == tombstone_before
    assert (client._private_root / "state/authority-write-guard.json").read_bytes() == guard_before


@pytest.mark.parametrize("attack", ("same-inode-mutation", "path-substitution"))
def test_checkpoint_cas_pins_consumed_predecessor_across_precommit_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    attack: str,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    checkpoint = _new_probe_checkpoint(client)
    target = client._private_root / "state/deadline-lineage/head.json"
    original = target.read_bytes()
    adversarial = bytearray(original)
    adversarial[-1] = ord("]") if adversarial[-1] != ord("]") else ord("}")
    attacked = False
    observed_phases: list[ProbeFailurePhase] = []

    def attack_after_initial_verification(phase: ProbeFailurePhase) -> None:
        nonlocal attacked
        observed_phases.append(phase)
        if phase is not ProbeFailurePhase.PRECOMMIT_CAS or attacked:
            return
        attacked = True
        before = target.stat()
        if attack == "same-inode-mutation":
            descriptor = os.open(target, os.O_WRONLY)
            try:
                os.ftruncate(descriptor, 0)
                os.write(descriptor, adversarial)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            after = target.stat()
            assert (after.st_dev, after.st_ino, after.st_size) == (
                before.st_dev,
                before.st_ino,
                before.st_size,
            )
            assert after.st_ctime_ns != before.st_ctime_ns
        else:
            replacement = target.with_name("head.replacement")
            replacement.write_bytes(adversarial)
            os.replace(replacement, target)
            after = target.stat()
            assert (after.st_dev, after.st_ino) != (before.st_dev, before.st_ino)

    monkeypatch.setattr(
        client, "_checkpoint_transition_failpoint", attack_after_initial_verification
    )

    with client.exclusive_bundle():
        with pytest.raises(MassiveResponseDriftError):
            client._write_provider_checkpoint(checkpoint)

    assert attacked is True
    assert observed_phases == [
        ProbeFailurePhase.CANDIDATE_VALIDATION,
        ProbeFailurePhase.PRECOMMIT_CAS,
    ]
    assert target.read_bytes() == bytes(adversarial)
    guard = json.loads((client._private_root / "state/authority-write-guard.json").read_bytes())
    assert guard["phase"] == "DIRTY"
    assert (client._private_root / "state/generation-tombstone.json").is_file()
    assert not (client._private_root / "probe/provider-checkpoint.json").exists()
    assert not (client._private_root / "final-summary.json").exists()
    assert not (client._private_root / "empirical").exists()


@pytest.mark.parametrize("target_kind", ("clean-guard", "prior-checkpoint"))
def test_checkpoint_cas_content_binds_replaced_predecessor_descriptor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target_kind: str,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    checkpoint = _new_probe_checkpoint(client)
    if target_kind == "prior-checkpoint":
        with client.exclusive_bundle():
            checkpoint = client._write_provider_checkpoint(checkpoint)
    original_verify = client._verify_pinned_checkpoint_targets
    attacked = False

    def verify_then_mutate(targets: Any) -> None:
        nonlocal attacked
        pinned = tuple(targets)
        original_verify(pinned)
        paths = {target.relative_path for target in pinned}
        desired = (
            "state/authority-write-guard.json"
            if target_kind == "clean-guard"
            else "probe/provider-checkpoint.json"
        )
        if attacked or desired not in paths:
            return
        if target_kind == "prior-checkpoint" and "state/authority-write-guard.json" in paths:
            return
        attacked = True
        path = client._private_root / desired
        before = path.stat()
        content = bytearray(path.read_bytes())
        content[-1] = ord("]") if content[-1] != ord("]") else ord("}")
        descriptor = os.open(path, os.O_WRONLY)
        try:
            os.ftruncate(descriptor, 0)
            os.write(descriptor, content)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        os.utime(
            path,
            ns=(before.st_atime_ns, before.st_mtime_ns),
        )
        after = path.stat()
        assert (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) == (
            before.st_dev,
            before.st_ino,
            before.st_size,
            before.st_mtime_ns,
        )
        assert after.st_ctime_ns != before.st_ctime_ns

    monkeypatch.setattr(client, "_verify_pinned_checkpoint_targets", verify_then_mutate)

    with client.exclusive_bundle():
        with pytest.raises(MassiveResponseDriftError):
            client._write_provider_checkpoint(checkpoint)

    assert attacked is True
    guard = json.loads((client._private_root / "state/authority-write-guard.json").read_bytes())
    assert guard["phase"] == "DIRTY"
    assert (client._private_root / "state/generation-tombstone.json").is_file()
    assert not (client._private_root / "final-summary.json").exists()
    assert not (client._private_root / "empirical").exists()
    with client.exclusive_bundle():
        with pytest.raises(MassiveResponseDriftError):
            client._write_provider_checkpoint(checkpoint)


def test_durable_schema_11_generation_is_inert_to_fresh_schema_12_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    monkeypatch.setattr("ai_trading_lab.adapters.massive._CHECKPOINT_SCHEMA_VERSION", 11)
    checkpoint = _new_probe_checkpoint(client)
    with client.exclusive_bundle():
        legacy = client._write_provider_checkpoint(checkpoint)
    assert legacy["schema_version"] == 11
    old_root = client._private_root
    old_bytes = {
        path.relative_to(old_root).as_posix(): path.read_bytes()
        for path in old_root.rglob("*")
        if path.is_file()
    }
    old_directory_identities = {
        (path.stat().st_dev, path.stat().st_ino)
        for path in (old_root, *(path for path in old_root.rglob("*") if path.is_dir()))
    }
    monkeypatch.setattr("ai_trading_lab.adapters.massive._CHECKPOINT_SCHEMA_VERSION", 12)
    guard = json.loads((old_root / "state/authority-write-guard.json").read_bytes())
    receipts = [
        json.loads(path.read_bytes())
        for path in sorted((old_root / "state/authority-receipts").glob("receipt-*.json"))
    ]
    checkpoint_content = (old_root / "probe/provider-checkpoint.json").read_bytes()
    checkpoint_receipts = [
        value for value in receipts if value.get("target") == "probe/provider-checkpoint.json"
    ]
    assert guard["phase"] == "RECEIPT"
    assert guard["receipt_count"] == len(receipts)
    assert guard["head_sha256"] == receipts[-1]["receipt_sha256"]
    assert checkpoint_receipts[-1]["state_sha256"] == sha256(checkpoint_content).hexdigest()
    original_listdir = os.listdir

    def reject_old_generation_enumeration(path: int | str | os.PathLike[str]) -> list[str]:
        if type(path) is int:
            status = os.fstat(path)
            if (status.st_dev, status.st_ino) in old_directory_identities:
                raise AssertionError("fresh client enumerated a schema-11 generation")
        elif Path(cast(str | os.PathLike[str], path)).resolve().is_relative_to(old_root.resolve()):
            raise AssertionError("fresh client enumerated a schema-11 generation")
        return original_listdir(path)

    monkeypatch.setattr(os, "listdir", reject_old_generation_enumeration)
    restart_opener = FakeOpener([])
    restarted = _client(tmp_path, restart_opener, FakeClock())

    assert restarted.generation_id != client.generation_id
    assert restarted._private_root != old_root
    assert restart_opener.requests == []
    assert old_bytes == {
        path.relative_to(old_root).as_posix(): path.read_bytes()
        for path in old_root.rglob("*")
        if path.is_file()
    }
    assert not (old_root / "final-summary.json").exists()
    assert not (old_root / "empirical").exists()


@pytest.mark.parametrize(
    "boundary",
    (
        "pending-commit",
        "transport",
        "raw-publication",
        "manifest-publication",
        *tuple(phase.value for phase in ProbeFailurePhase),
    ),
)
def test_abrupt_checkpoint_transition_restart_observer_proves_generation_inertness(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    boundary: str,
) -> None:
    context = get_context("fork")
    private = tmp_path / "private"
    repository = tmp_path / "repository"
    private.mkdir()
    repository.mkdir()
    downstream_marker = tmp_path / "downstream-semantic-step"

    def crash_at_boundary() -> None:
        request = HistoricalDataRequest(
            "/v2/aggs/grouped/locale/us/market/stocks/2026-08-19",
            (("adjusted", "false"), ("include_otc", "false")),
        )
        clock = FakeClock()
        client = MassiveHttpsClient(
            api_key="unit-test-secret",
            private_root=private,
            repository_root=repository,
            opener=FakeOpener(
                [
                    FakeResponse(
                        MassiveHttpsClient._massive_url(request),
                        b'{"results":[]}',
                    )
                ]
            ),
            monotonic=clock.monotonic,
            sleep=clock.sleep,
            now=lambda: datetime(2026, 8, 19, 23, tzinfo=UTC),
        )
        checkpoint = _new_probe_checkpoint(client)

        def failpoint(phase: ProbeFailurePhase) -> None:
            if boundary == "pending-commit":
                if (
                    not client._pending_probe_transaction_active()
                    and phase is ProbeFailurePhase.POSTCOMMIT_VERIFICATION
                ):
                    os._exit(91)
                return
            if client._pending_probe_transaction_active() and phase.value == boundary:
                os._exit(91)

        client._checkpoint_transition_failpoint = failpoint  # type: ignore[method-assign]
        if boundary == "transport":

            def crash_after_transport(
                request_value: HistoricalDataRequest,
                body: bytes,
                status_code: int,
            ) -> AcquiredPayload:
                del request_value, body, status_code
                os._exit(91)

            client._freeze = crash_after_transport  # type: ignore[assignment]
        elif boundary in {"raw-publication", "manifest-publication"}:
            original_publish = client._publish_guarded_authority

            def crash_after_artifact_publication(
                target: Path,
                content: bytes,
                *,
                immutable: bool,
                request_id: str,
                semantic_label: str,
                sequence: int,
            ) -> None:
                original_publish(
                    target,
                    content,
                    immutable=immutable,
                    request_id=request_id,
                    semantic_label=semantic_label,
                    sequence=sequence,
                )
                if (boundary == "raw-publication" and semantic_label == "raw_artifact") or (
                    boundary == "manifest-publication" and semantic_label == "artifact_manifest"
                ):
                    os._exit(91)

            client._publish_guarded_authority = (  # type: ignore[method-assign]
                crash_after_artifact_publication
            )

        with client.exclusive_bundle():
            client._fetch_probe_artifact(
                "grouped_daily_canary", request, AcquisitionBudget(), checkpoint
            )
        sessions = completed_xnys_sessions(datetime(2026, 8, 19, 23, tzinfo=UTC))
        client._validate_probe_progress_request("grouped_daily_canary", request, sessions)
        downstream_marker.write_text("unexpected", encoding="ascii")

    process = context.Process(target=crash_at_boundary)
    process.start()
    process.join(timeout=20)
    assert process.exitcode == 91

    generations = tuple((private / "generations").iterdir())
    assert len(generations) == 1
    failed_root = generations[0]
    assert not downstream_marker.exists()
    assert not (failed_root / "final-summary.json").exists()
    assert not (failed_root / "empirical").exists()
    raw_and_manifest = tuple((failed_root / "raw").rglob("*.json")) + tuple(
        (failed_root / "manifests").rglob("*.json")
    )
    immutable_before = {
        path.relative_to(failed_root).as_posix(): path.read_bytes() for path in raw_and_manifest
    }
    rendered = b"\n".join(path.read_bytes() for path in failed_root.rglob("*") if path.is_file())
    assert b"credential" not in rendered
    assert b"request-payload" not in rendered
    assert b"provider-secret" not in rendered

    guard = cast(
        dict[str, object],
        json.loads((failed_root / "state/authority-write-guard.json").read_bytes()),
    )
    if guard["phase"] == "RECEIPT":
        receipt_paths = tuple(
            sorted((failed_root / "state/authority-receipts").glob("receipt-*.json"))
        )
        receipts = [json.loads(path.read_bytes()) for path in receipt_paths]
        assert guard["receipt_count"] == len(receipts)
        assert guard["head_sha256"] == receipts[-1]["receipt_sha256"]
        checkpoint_content = (failed_root / "probe/provider-checkpoint.json").read_bytes()
        checkpoint_receipts = [
            value for value in receipts if value.get("target") == "probe/provider-checkpoint.json"
        ]
        assert checkpoint_receipts
        assert checkpoint_receipts[-1]["state_sha256"] == sha256(checkpoint_content).hexdigest()
    else:
        assert guard["phase"] == "DIRTY"

    old_directory_identities = {
        (path.stat().st_dev, path.stat().st_ino)
        for path in (
            failed_root,
            *(path for path in failed_root.rglob("*") if path.is_dir()),
        )
    }
    original_listdir = os.listdir

    def reject_failed_generation_enumeration(path: int | str | os.PathLike[str]) -> list[str]:
        if type(path) is int:
            status = os.fstat(path)
            if (status.st_dev, status.st_ino) in old_directory_identities:
                raise AssertionError("restart enumerated failed generation")
        elif (
            Path(cast(str | os.PathLike[str], path)).resolve().is_relative_to(failed_root.resolve())
        ):
            raise AssertionError("restart enumerated failed generation")
        return original_listdir(path)

    monkeypatch.setattr(os, "listdir", reject_failed_generation_enumeration)
    restart_opener = FakeOpener([])
    restarted = _client(tmp_path, restart_opener, FakeClock())
    assert restarted._private_root != failed_root
    assert restart_opener.requests == []
    assert immutable_before == {
        path.relative_to(failed_root).as_posix(): path.read_bytes() for path in raw_and_manifest
    }
    assert not (failed_root / "final-summary.json").exists()


@pytest.mark.parametrize("phase", tuple(ProbeFailurePhase))
def test_checkpoint_transition_failpoints_leave_only_inert_bounded_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: ProbeFailurePhase
) -> None:
    request = HistoricalDataRequest(
        "/v2/aggs/grouped/locale/us/market/stocks/2026-08-19",
        (("adjusted", "false"), ("include_otc", "false")),
    )
    opener = FakeOpener(
        [
            FakeResponse(
                MassiveHttpsClient._massive_url(request),
                b'{"results":[]}',
            )
        ]
    )
    client = _client(tmp_path, opener, FakeClock())
    checkpoint = _new_probe_checkpoint(client)
    sensitive = "private-path credential request-payload provider-secret"

    def fail_at_exact_clean_transition(observed: ProbeFailurePhase) -> None:
        if client._pending_probe_transaction_active() and observed is phase:
            raise OSError(sensitive)

    monkeypatch.setattr(client, "_checkpoint_transition_failpoint", fail_at_exact_clean_transition)
    with client.exclusive_bundle():
        with pytest.raises(MassiveResponseDriftError) as caught:
            client._fetch_probe_artifact(
                "grouped_daily_canary", request, AcquisitionBudget(), checkpoint
            )

    assert sensitive not in str(caught.value)
    assert len(opener.requests) == 1
    raw_files = tuple((client._private_root / "raw").rglob("*.json"))
    manifest_files = tuple((client._private_root / "manifests").rglob("*.json"))
    assert len(raw_files) == len(manifest_files) == 1
    immutable_before = {
        path.relative_to(client._private_root).as_posix(): path.read_bytes()
        for path in (*raw_files, *manifest_files)
    }
    guard = cast(
        dict[str, object],
        json.loads((client._private_root / "state/authority-write-guard.json").read_bytes()),
    )
    assert guard["phase"] == "DIRTY"
    assert (client._private_root / "state/generation-tombstone.json").is_file()
    assert not (client._private_root / "final-summary.json").exists()
    assert not (client._private_root / "empirical").exists()
    diagnostic = client.probe_failure_diagnostic()
    assert diagnostic.phase is phase
    rendered = (client._private_root / "state/probe-failure-diagnostic.json").read_text()
    assert phase.value in rendered
    assert sensitive not in rendered
    request_count = len(opener.requests)

    with pytest.raises(MassiveResponseDriftError, match="permanently invalid"):
        client._fetch_probe_artifact(
            "grouped_daily_canary", request, AcquisitionBudget(), checkpoint
        )

    assert len(opener.requests) == request_count
    assert immutable_before == {
        path.relative_to(client._private_root).as_posix(): path.read_bytes()
        for path in (*raw_files, *manifest_files)
    }
    assert not (client._private_root / "final-summary.json").exists()


@pytest.mark.parametrize(
    "boundary", ("pending-commit", "transport", "raw-publication", "manifest-publication")
)
def test_precheckpoint_boundary_failures_never_salvage_or_advance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    boundary: str,
) -> None:
    request = HistoricalDataRequest(
        "/v2/aggs/grouped/locale/us/market/stocks/2026-08-19",
        (("adjusted", "false"), ("include_otc", "false")),
    )
    responses: list[FakeResponse | URLError]
    if boundary == "transport":
        responses = [URLError("private transport credential payload") for _ in range(4)]
    else:
        responses = [FakeResponse(MassiveHttpsClient._massive_url(request), b'{"results":[]}')]
    opener = FakeOpener(responses)
    client = _client(tmp_path, opener, FakeClock())
    checkpoint = _new_probe_checkpoint(client)
    sensitive = "private-path credential request-payload provider-secret"

    if boundary == "pending-commit":

        def fail_after_pending_commit(phase: ProbeFailurePhase) -> None:
            if (
                not client._pending_probe_transaction_active()
                and phase is ProbeFailurePhase.POSTCOMMIT_VERIFICATION
            ):
                raise OSError(sensitive)

        monkeypatch.setattr(client, "_checkpoint_transition_failpoint", fail_after_pending_commit)
    elif boundary in {"raw-publication", "manifest-publication"}:
        original_publish = client._publish_guarded_authority

        def fail_after_artifact_commit(
            target: Path,
            content: bytes,
            *,
            immutable: bool,
            request_id: str,
            semantic_label: str,
            sequence: int,
        ) -> None:
            original_publish(
                target,
                content,
                immutable=immutable,
                request_id=request_id,
                semantic_label=semantic_label,
                sequence=sequence,
            )
            if (boundary == "raw-publication" and semantic_label == "raw_artifact") or (
                boundary == "manifest-publication" and semantic_label == "artifact_manifest"
            ):
                raise OSError(sensitive)

        monkeypatch.setattr(client, "_publish_guarded_authority", fail_after_artifact_commit)

    with client.exclusive_bundle():
        with pytest.raises((OSError, MassiveResponseDriftError)) as caught:
            client._fetch_probe_artifact(
                "grouped_daily_canary", request, AcquisitionBudget(), checkpoint
            )

    assert sensitive not in str(caught.value)
    assert (client._private_root / "state/generation-tombstone.json").is_file()
    assert not (client._private_root / "final-summary.json").exists()
    assert not (client._private_root / "empirical").exists()
    raw_files = tuple((client._private_root / "raw").rglob("*.json"))
    manifest_files = tuple((client._private_root / "manifests").rglob("*.json"))
    if boundary in {"raw-publication", "manifest-publication"}:
        assert len(raw_files) == 1
    else:
        assert raw_files == ()
    if boundary == "manifest-publication":
        assert len(manifest_files) == 1
    else:
        assert manifest_files == ()
    immutable_before = {path: path.read_bytes() for path in (*raw_files, *manifest_files)}
    request_count = len(opener.requests)

    with pytest.raises(MassiveResponseDriftError, match="permanently invalid"):
        client._fetch_probe_artifact(
            "grouped_daily_canary", request, AcquisitionBudget(), checkpoint
        )

    assert len(opener.requests) == request_count
    assert immutable_before == {path: path.read_bytes() for path in immutable_before}
    diagnostic_path = client._private_root / "state/probe-failure-diagnostic.json"
    if diagnostic_path.exists():
        rendered = diagnostic_path.read_text()
        assert sensitive not in rendered
        assert request.request_id not in rendered


def test_current_checkpoint_cannot_authorize_old_topology_without_spy(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, FakeOpener([]), FakeClock())
    checkpoint = _new_probe_checkpoint(client)
    checkpoint["artifacts"] = {
        label: {} for label in _probe_artifact_order(1) if label != _SPY_BENCHMARK_DETAIL_LABEL
    }
    checkpoint["sequence"] = 2 * len(cast(dict[str, object], checkpoint["artifacts"]))
    legacy_topology = client._seal_provider_checkpoint(checkpoint)

    with pytest.raises(MassiveResponseDriftError, match="artifact sequence"):
        client._validated_provider_checkpoint(
            legacy_topology,
            expected_bundle_id=_bundle_id(client),
            require_clean=True,
        )


def test_inactive_identity_requires_matching_session0_composite_figi() -> None:
    inactive, detail, request, session0, last_session = _inactive_identity_fixture()

    MassiveHttpsClient._validate_inactive_identity(
        inactive, detail, request, session0, last_session
    )

    detail["composite_figi"] = "BBG000000025"
    with pytest.raises(MassiveAcquisitionError, match="does not match"):
        MassiveHttpsClient._validate_inactive_identity(
            inactive, detail, request, session0, last_session
        )


def test_inactive_identity_rejects_valid_stable_identity_equal_to_ticker() -> None:
    inactive, detail, _, session0, last_session = _inactive_identity_fixture()
    inactive["ticker"] = inactive["composite_figi"]
    detail["ticker"] = inactive["ticker"]
    request = HistoricalDataRequest(
        f"/v3/reference/tickers/{inactive['ticker']}", (("date", session0.isoformat()),)
    )

    with pytest.raises(MassiveResponseDriftError, match="valid distinct stable security identity"):
        MassiveHttpsClient._validate_inactive_identity(
            inactive, detail, request, session0, last_session
        )


@pytest.mark.parametrize(
    ("target", "field", "value", "message"),
    (
        ("inactive", "composite_figi", "", "stable security identity"),
        ("detail", "composite_figi", "", "stable security identity"),
        ("inactive", "primary_exchange", "XNAS", "delisted XNYS common stock"),
        ("inactive", "type", "ETF", "delisted XNYS common stock"),
        ("detail", "primary_exchange", "XNAS", "XNYS common stock"),
        ("detail", "type", "ETF", "XNYS common stock"),
        ("detail", "active", False, "current-state substitution"),
    ),
)
def test_inactive_identity_rejects_missing_or_wrong_security_evidence(
    target: str, field: str, value: object, message: str
) -> None:
    inactive, detail, request, session0, last_session = _inactive_identity_fixture()
    record = inactive if target == "inactive" else detail
    record[field] = value

    with pytest.raises(MassiveAcquisitionError, match=message) as caught:
        MassiveHttpsClient._validate_inactive_identity(
            inactive, detail, request, session0, last_session
        )
    assert "figi" not in str(caught.value).lower()


def test_inactive_identity_rejects_non_session0_detail_request() -> None:
    inactive, detail, _, session0, last_session = _inactive_identity_fixture()
    current_state_request = HistoricalDataRequest("/v3/reference/tickers/OLD")

    with pytest.raises(MassiveAcquisitionError, match="session 0"):
        MassiveHttpsClient._validate_inactive_identity(
            inactive,
            detail,
            current_state_request,
            session0,
            last_session,
        )


@pytest.mark.parametrize(
    ("delisted_utc", "message"),
    (
        ("2025-01-15-NOT-ISO", "invalid delisting date"),
        ("2099-01-15", "after the frozen horizon"),
        ("2025-01-15T00:00:00", "invalid delisting date"),
        ("2025-01-15T00:00:00-05:00", "invalid delisting date"),
        ("2025-01-15T00Z", "invalid delisting date"),
        ("2025-01-15T00+00:00", "invalid delisting date"),
        ("2025-01-15T00:00Z", "invalid delisting date"),
    ),
)
def test_inactive_identity_requires_strict_horizon_bounded_utc_delisting(
    delisted_utc: str, message: str
) -> None:
    inactive, detail, request, session0, last_session = _inactive_identity_fixture()
    inactive["delisted_utc"] = delisted_utc

    with pytest.raises(MassiveResponseDriftError, match="recently delisted"):
        MassiveHttpsClient._inactive_candidates([inactive], session0, last_session)
    with pytest.raises(MassiveResponseDriftError, match=message):
        MassiveHttpsClient._validate_inactive_identity(
            inactive, detail, request, session0, last_session
        )
