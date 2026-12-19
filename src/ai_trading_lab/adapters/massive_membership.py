"""Shared Massive membership and benchmark request/semantic contract.

This module is provider-specific by design.  Both the capability probe and the
same-generation empirical selector call these exact constructors and validators so a probe
cannot bless a membership shape that empirical selection would reject.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from typing import cast

from ai_trading_lab.application.ports.market_data_acquisition import HistoricalDataRequest
from ai_trading_lab.domain.real_data_validation import (
    NEUTRAL_IDENTITY_UNAVAILABLE_REASON,
    NEUTRAL_MEMBERSHIP_IDENTITY_POLICY_VERSION,
    BenchmarkSelection,
    MembershipEligibilityAudit,
    MembershipIdentityExclusion,
    OpaqueSourceProvenance,
    neutral_benchmark_identity_projection_sha256,
    neutral_membership_eligibility_projection_sha256,
)

MEMBERSHIP_IDENTITY_POLICY_VERSION = "m7-xnys-cs-composite-figi-v2"
MEMBERSHIP_PAGE_LIMIT = 1_000
MAXIMUM_MEMBERSHIP_PAGES = 5
MINIMUM_IDENTITY_ELIGIBLE_COMMON_STOCKS = 50
MISSING_COMPOSITE_FIGI_REASON = "missing_composite_figi"
SPY_BENCHMARK_TICKER = "SPY"
SPY_PRIMARY_EXCHANGE = "ARCX"
SPY_PROVIDER_TYPE = "ETF"

_SAFE_TICKER = re.compile(r"[A-Z0-9][A-Z0-9.-]{0,31}\Z")
_COMPOSITE_FIGI = re.compile(r"BBG[0-9B-DF-HJ-NP-TV-Z]{8}[0-9]\Z")


class MassiveMembershipContractError(ValueError):
    """Untrusted provider membership or benchmark evidence failed closed."""


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
        "ascii"
    )


def _digest(value: object) -> str:
    return sha256(_canonical_bytes(value)).hexdigest()


def valid_composite_figi(value: object) -> bool:
    """Return exact provider-format/checksum validity; ticker text is never considered."""
    if type(value) is not str or _COMPOSITE_FIGI.fullmatch(value) is None:
        return False
    checksum = 0
    for index, character in enumerate(value[:-1]):
        numeric = int(character) if character.isdigit() else ord(character) - ord("A") + 10
        product = numeric * (1 if index % 2 == 0 else 2)
        checksum += product // 10 + product % 10
    return int(value[-1]) == (-checksum) % 10


def dated_xnys_common_stock_membership_request(session0: date) -> HistoricalDataRequest:
    if type(session0) is not date:
        raise TypeError("session-0 membership date must be an exact date")
    return HistoricalDataRequest(
        "/v3/reference/tickers",
        (
            ("active", "true"),
            ("date", session0.isoformat()),
            ("exchange", "XNYS"),
            ("limit", str(MEMBERSHIP_PAGE_LIMIT)),
            ("market", "stocks"),
            ("order", "asc"),
            ("sort", "ticker"),
            ("type", "CS"),
        ),
    )


def dated_spy_benchmark_request(session0: date) -> HistoricalDataRequest:
    if type(session0) is not date:
        raise TypeError("session-0 benchmark date must be an exact date")
    return HistoricalDataRequest(
        f"/v3/reference/tickers/{SPY_BENCHMARK_TICKER}",
        (("date", session0.isoformat()),),
    )


def membership_page_label(page_number: int) -> str:
    if type(page_number) is not int or not 1 <= page_number <= MAXIMUM_MEMBERSHIP_PAGES:
        raise MassiveMembershipContractError("membership page escaped its five-page bound")
    return f"dated_xnys_membership_page_{page_number}"


@dataclass(frozen=True, slots=True)
class EligibleCommonStockIdentity:
    ticker: str
    composite_figi: str

    @property
    def stable_instrument_id(self) -> str:
        return self.composite_figi.lower()

    def payload(self) -> dict[str, str]:
        return {
            "composite_figi": self.composite_figi,
            "stable_instrument_id": self.stable_instrument_id,
            "ticker": self.ticker,
        }


@dataclass(frozen=True, slots=True)
class IdentityUnavailableExclusion:
    row_locator: str
    ticker: str
    reason: str = MISSING_COMPOSITE_FIGI_REASON

    def payload(self) -> dict[str, str]:
        return {
            "reason": self.reason,
            "row_locator": self.row_locator,
            "ticker": self.ticker,
        }


@dataclass(frozen=True, slots=True)
class CommonStockMembershipEligibility:
    session0_date: date
    request_scope_sha256: str
    canonical_rows_sha256: str
    page_count: int
    total_count: int
    eligible: tuple[EligibleCommonStockIdentity, ...]
    excluded: tuple[IdentityUnavailableExclusion, ...]

    def __post_init__(self) -> None:
        if type(self.session0_date) is not date:
            raise TypeError("membership eligibility requires one session-0 date")
        if not 1 <= self.page_count <= MAXIMUM_MEMBERSHIP_PAGES:
            raise ValueError("membership eligibility page count is outside its bound")
        if self.total_count != len(self.eligible) + len(self.excluded):
            raise ValueError("membership accounting is incomplete")
        if len(self.eligible) < MINIMUM_IDENTITY_ELIGIBLE_COMMON_STOCKS:
            raise ValueError("membership requires at least 50 identity-eligible common stocks")

    @property
    def eligible_count(self) -> int:
        return len(self.eligible)

    @property
    def excluded_count(self) -> int:
        return len(self.excluded)

    def audit_payload(self) -> dict[str, object]:
        return {
            "canonical_rows_sha256": self.canonical_rows_sha256,
            "eligible_count": self.eligible_count,
            "excluded_count": self.excluded_count,
            "excluded_rows": [value.payload() for value in self.excluded],
            "page_count": self.page_count,
            "policy_version": MEMBERSHIP_IDENTITY_POLICY_VERSION,
            "reason_counts": {MISSING_COMPOSITE_FIGI_REASON: self.excluded_count},
            "request_scope_sha256": self.request_scope_sha256,
            "session0_date": self.session0_date.isoformat(),
            "total_count": self.total_count,
        }

    @property
    def audit_digest(self) -> str:
        return _digest(self.audit_payload())

    def private_payload(self) -> dict[str, object]:
        return {
            "audit": self.audit_payload(),
            "audit_sha256": self.audit_digest,
            "eligible": [value.payload() for value in self.eligible],
        }


@dataclass(frozen=True, slots=True)
class SpyBenchmarkIdentity:
    session0_date: date
    request_scope_sha256: str
    source_record_sha256: str
    composite_figi: str

    @property
    def stable_instrument_id(self) -> str:
        return self.composite_figi.lower()

    def payload(self) -> dict[str, object]:
        return {
            "active": True,
            "benchmark_only": True,
            "composite_figi": self.composite_figi,
            "primary_exchange": SPY_PRIMARY_EXCHANGE,
            "provider_type": SPY_PROVIDER_TYPE,
            "request_scope_sha256": self.request_scope_sha256,
            "session0_date": self.session0_date.isoformat(),
            "source_record_sha256": self.source_record_sha256,
            "stable_instrument_id": self.stable_instrument_id,
            "ticker": SPY_BENCHMARK_TICKER,
        }

    @property
    def digest(self) -> str:
        return _digest(self.payload())


def _complete_membership_rows(
    pages: Sequence[Mapping[str, object]],
) -> tuple[Mapping[str, object], ...]:
    """Validate complete bounded pagination/count semantics before inspecting any row."""
    if not 1 <= len(pages) <= MAXIMUM_MEMBERSHIP_PAGES:
        raise MassiveMembershipContractError(
            "dated membership requires one complete bounded five-page-or-smaller response"
        )
    rows: list[Mapping[str, object]] = []
    for index, payload in enumerate(pages):
        if type(payload) is not dict or payload.get("status") != "OK":
            raise MassiveMembershipContractError("dated membership page status is invalid")
        values = payload.get("results")
        if type(values) is not list or any(type(value) is not dict for value in values):
            raise MassiveMembershipContractError("dated membership page has no exact results array")
        count = payload.get("count")
        if type(count) is not int or count != len(values):
            raise MassiveMembershipContractError("dated membership page count is inconsistent")
        if len(values) > MEMBERSHIP_PAGE_LIMIT:
            raise MassiveMembershipContractError("dated membership page exceeded its fixed limit")
        next_url = payload.get("next_url")
        final = index == len(pages) - 1
        if not final and (
            type(next_url) is not str or not next_url or next_url != next_url.strip()
        ):
            raise MassiveMembershipContractError("dated membership pagination ended early")
        if final and next_url is not None:
            raise MassiveMembershipContractError("dated membership pagination is incomplete")
        if not final and not values:
            raise MassiveMembershipContractError("dated membership contains an empty interior page")
        if final and len(values) == MEMBERSHIP_PAGE_LIMIT:
            raise MassiveMembershipContractError("dated membership terminal page is ambiguous")
        rows.extend(cast(list[Mapping[str, object]], values))
    if not rows:
        raise MassiveMembershipContractError("dated membership is empty")
    return tuple(rows)


def validate_common_stock_membership(
    pages: Sequence[Mapping[str, object]],
    *,
    session0: date,
    first_request: HistoricalDataRequest,
) -> CommonStockMembershipEligibility:
    expected_request = dated_xnys_common_stock_membership_request(session0)
    if first_request != expected_request:
        raise MassiveMembershipContractError("dated membership request scope drifted")
    rows = _complete_membership_rows(pages)

    seen_tickers: set[str] = set()
    seen_figis: set[str] = set()
    eligible: list[EligibleCommonStockIdentity] = []
    excluded: list[IdentityUnavailableExclusion] = []
    canonical_rows: list[dict[str, object]] = []
    for row in rows:
        ticker = row.get("ticker")
        if type(ticker) is not str or _SAFE_TICKER.fullmatch(ticker) is None:
            raise MassiveMembershipContractError("dated membership ticker is missing or malformed")
        if ticker == SPY_BENCHMARK_TICKER:
            raise MassiveMembershipContractError(
                "SPY cannot appear in the ranked common-stock membership"
            )
        if ticker in seen_tickers:
            raise MassiveMembershipContractError("dated membership contains a duplicate ticker")
        seen_tickers.add(ticker)
        if (
            row.get("active") is not True
            or row.get("primary_exchange") != "XNYS"
            or row.get("type") != "CS"
        ):
            raise MassiveMembershipContractError("dated membership contains scope-drift evidence")

        identity_present = "composite_figi" in row
        composite_figi = row.get("composite_figi")
        canonical_row = {
            "active": True,
            "composite_figi": composite_figi if identity_present else None,
            "primary_exchange": "XNYS",
            "ticker": ticker,
            "type": "CS",
        }
        canonical_rows.append(canonical_row)
        if not identity_present or composite_figi is None:
            locator = _digest(canonical_row)
            excluded.append(IdentityUnavailableExclusion(locator, ticker))
            continue
        if type(composite_figi) is not str or not valid_composite_figi(composite_figi):
            raise MassiveMembershipContractError(
                "dated membership contains malformed or wrong-type Composite FIGI evidence"
            )
        if composite_figi in seen_figis:
            raise MassiveMembershipContractError(
                "dated membership contains a duplicate or ambiguous Composite FIGI"
            )
        seen_figis.add(composite_figi)
        eligible.append(EligibleCommonStockIdentity(ticker, composite_figi))

    eligible_result = tuple(
        sorted(eligible, key=lambda value: (value.ticker, value.composite_figi))
    )
    excluded_result = tuple(
        sorted(excluded, key=lambda value: (value.row_locator, value.ticker, value.reason))
    )
    if len(eligible_result) < MINIMUM_IDENTITY_ELIGIBLE_COMMON_STOCKS:
        raise MassiveMembershipContractError(
            "dated membership has fewer than 50 identity-eligible common stocks"
        )
    return CommonStockMembershipEligibility(
        session0,
        first_request.request_id,
        _digest(sorted(canonical_rows, key=lambda value: cast(str, value["ticker"]))),
        len(pages),
        len(rows),
        eligible_result,
        excluded_result,
    )


def validate_spy_benchmark(
    payload: Mapping[str, object],
    *,
    session0: date,
    request: HistoricalDataRequest,
    common_stock_composite_figis: Sequence[str],
) -> SpyBenchmarkIdentity:
    expected_request = dated_spy_benchmark_request(session0)
    if request != expected_request:
        raise MassiveMembershipContractError("SPY benchmark request is not exact session-0 detail")
    if type(payload) is not dict or payload.get("status") != "OK":
        raise MassiveMembershipContractError("SPY benchmark response status is invalid")
    if payload.get("next_url") is not None:
        raise MassiveMembershipContractError("SPY benchmark must be one terminal response")
    result = payload.get("results")
    if type(result) is not dict:
        raise MassiveMembershipContractError("SPY benchmark requires exactly one detail result")
    detail = cast(Mapping[str, object], result)
    composite_figi = detail.get("composite_figi")
    if (
        detail.get("ticker") != SPY_BENCHMARK_TICKER
        or detail.get("active") is not True
        or detail.get("primary_exchange") != SPY_PRIMARY_EXCHANGE
        or detail.get("type") != SPY_PROVIDER_TYPE
        or type(composite_figi) is not str
        or not valid_composite_figi(composite_figi)
    ):
        raise MassiveMembershipContractError(
            "SPY benchmark lacks exact active ARCX ETF Composite FIGI evidence"
        )
    if any(type(value) is not str for value in common_stock_composite_figis):
        raise TypeError("common-stock identities must be exact Composite FIGI strings")
    if composite_figi in set(common_stock_composite_figis):
        raise MassiveMembershipContractError(
            "SPY benchmark Composite FIGI collides with common-stock membership"
        )
    source = {
        "active": True,
        "composite_figi": composite_figi,
        "primary_exchange": SPY_PRIMARY_EXCHANGE,
        "ticker": SPY_BENCHMARK_TICKER,
        "type": SPY_PROVIDER_TYPE,
    }
    return SpyBenchmarkIdentity(session0, request.request_id, _digest(source), composite_figi)


@dataclass(frozen=True, slots=True)
class NeutralMembershipProbeSummary:
    """Provider-neutral probe/accounting summary produced by the one conversion seam."""

    session0_date: date
    page_count: int
    total_count: int
    eligible_count: int
    excluded_count: int
    benchmark_ticker: str
    benchmark_security_kind: str

    def __post_init__(self) -> None:
        if type(self.session0_date) is not date:
            raise TypeError("neutral probe summary requires one exact session-0 date")
        if (
            type(self.page_count) is not int
            or not 1 <= self.page_count <= MAXIMUM_MEMBERSHIP_PAGES
            or type(self.total_count) is not int
            or type(self.eligible_count) is not int
            or type(self.excluded_count) is not int
            or self.total_count != self.eligible_count + self.excluded_count
            or self.eligible_count < MINIMUM_IDENTITY_ELIGIBLE_COMMON_STOCKS
        ):
            raise ValueError("neutral probe membership accounting is invalid")
        if self.benchmark_ticker != SPY_BENCHMARK_TICKER:
            raise ValueError("neutral probe benchmark ticker is invalid")
        if self.benchmark_security_kind != SPY_PROVIDER_TYPE:
            raise ValueError("neutral probe benchmark security kind is invalid")

    def membership_evidence(self) -> str:
        return (
            f"date={self.session0_date.isoformat()}; {self.page_count} complete "
            f"scope-bound pages; total={self.total_count}; eligible={self.eligible_count}; "
            f"excluded={self.excluded_count}"
        )

    def benchmark_evidence(self) -> str:
        return (
            f"exact session-0 active {SPY_PRIMARY_EXCHANGE} "
            f"{self.benchmark_security_kind} {self.benchmark_ticker} benchmark identity validated"
        )


@dataclass(frozen=True, slots=True)
class MassiveMembershipProjection:
    """Complete private-to-neutral membership and benchmark conversion result."""

    membership_audit: MembershipEligibilityAudit
    benchmark_selection: BenchmarkSelection
    stable_id_by_ticker: tuple[tuple[str, str], ...]
    composite_figi_by_stable_id: tuple[tuple[str, str], ...]
    probe_summary: NeutralMembershipProbeSummary

    def __post_init__(self) -> None:
        if type(self.membership_audit) is not MembershipEligibilityAudit:
            raise TypeError("projection requires exact neutral membership evidence")
        if type(self.benchmark_selection) is not BenchmarkSelection:
            raise TypeError("projection requires exact neutral benchmark evidence")
        if type(self.probe_summary) is not NeutralMembershipProbeSummary:
            raise TypeError("projection requires one exact neutral probe summary")
        if (
            type(self.stable_id_by_ticker) is not tuple
            or any(
                type(value) is not tuple
                or len(value) != 2
                or any(type(item) is not str for item in value)
                for value in self.stable_id_by_ticker
            )
            or tuple(sorted(self.stable_id_by_ticker)) != self.stable_id_by_ticker
            or len(dict(self.stable_id_by_ticker)) != len(self.stable_id_by_ticker)
        ):
            raise ValueError("projection ticker-to-neutral-identity map is invalid")
        if (
            type(self.composite_figi_by_stable_id) is not tuple
            or any(
                type(value) is not tuple
                or len(value) != 2
                or any(type(item) is not str for item in value)
                for value in self.composite_figi_by_stable_id
            )
            or tuple(sorted(self.composite_figi_by_stable_id)) != self.composite_figi_by_stable_id
            or len(dict(self.composite_figi_by_stable_id)) != len(self.composite_figi_by_stable_id)
        ):
            raise ValueError("projection private reverse identity map is invalid")
        stable_ids = tuple(value for _, value in self.stable_id_by_ticker)
        reverse_ids = tuple(value for value, _ in self.composite_figi_by_stable_id)
        if len(set(stable_ids)) != len(stable_ids) or set(stable_ids) != set(reverse_ids):
            raise ValueError("projection neutral identities are duplicate or incomplete")
        forward = dict(self.stable_id_by_ticker)
        if (
            forward.get(SPY_BENCHMARK_TICKER) != self.benchmark_selection.stable_instrument_id
            or set(self.membership_audit.eligible_instrument_ids)
            != {
                stable_id
                for ticker, stable_id in self.stable_id_by_ticker
                if ticker != SPY_BENCHMARK_TICKER
            }
            or self.probe_summary.total_count != self.membership_audit.total_count
            or self.probe_summary.eligible_count != self.membership_audit.eligible_count
            or self.probe_summary.excluded_count != self.membership_audit.excluded_count
            or self.probe_summary.page_count != self.membership_audit.page_count
        ):
            raise ValueError("projection neutral evidence and identity maps are inconsistent")
        if any(not valid_composite_figi(value) for _, value in self.composite_figi_by_stable_id):
            raise ValueError("projection private reverse identities are invalid")
        if (
            self.benchmark_selection.session0_date != self.membership_audit.session0_date
            or self.probe_summary.session0_date != self.membership_audit.session0_date
        ):
            raise ValueError("projection membership and benchmark dates differ")


def _neutral_stable_instrument_id(composite_figi: str) -> str:
    if not valid_composite_figi(composite_figi):
        raise MassiveMembershipContractError("private stable identity is invalid before projection")
    neutral_namespaced_identity = {
        "identity_scheme": "stable-instrument-identity-v1",
        "identity_value": composite_figi,
    }
    return f"sid-v1-{_digest(neutral_namespaced_identity)}"


def project_massive_membership_and_benchmark(
    membership: CommonStockMembershipEligibility,
    benchmark: SpyBenchmarkIdentity,
) -> MassiveMembershipProjection:
    """Translate the complete private identity contract exactly once before it crosses inward."""
    if type(membership) is not CommonStockMembershipEligibility:
        raise TypeError("membership projection requires exact private membership evidence")
    if type(benchmark) is not SpyBenchmarkIdentity:
        raise TypeError("membership projection requires exact private benchmark evidence")
    private_audit = membership.audit_payload()
    if (
        MEMBERSHIP_IDENTITY_POLICY_VERSION != "m7-xnys-cs-composite-figi-v2"
        or private_audit.get("policy_version") != MEMBERSHIP_IDENTITY_POLICY_VERSION
    ):
        raise MassiveMembershipContractError("private membership policy is not allowlisted")
    if (
        membership.total_count != len(membership.eligible) + len(membership.excluded)
        or membership.eligible_count < MINIMUM_IDENTITY_ELIGIBLE_COMMON_STOCKS
        or benchmark.session0_date != membership.session0_date
    ):
        raise MassiveMembershipContractError(
            "private membership and benchmark accounting or date is inconsistent"
        )
    if any(type(value) is not EligibleCommonStockIdentity for value in membership.eligible):
        raise MassiveMembershipContractError("private eligible identities are not exact evidence")
    if any(type(value) is not IdentityUnavailableExclusion for value in membership.excluded):
        raise MassiveMembershipContractError("private exclusions are not exact evidence")
    if any(value.reason != MISSING_COMPOSITE_FIGI_REASON for value in membership.excluded):
        raise MassiveMembershipContractError("private exclusion reason is not allowlisted")

    private_rows = tuple(
        sorted(
            ((value.ticker, value.composite_figi) for value in membership.eligible),
            key=lambda value: value[0],
        )
    )
    if (
        len({ticker for ticker, _ in private_rows}) != len(private_rows)
        or len({identity for _, identity in private_rows}) != len(private_rows)
        or any(not valid_composite_figi(identity) for _, identity in private_rows)
        or not valid_composite_figi(benchmark.composite_figi)
        or benchmark.composite_figi in {identity for _, identity in private_rows}
    ):
        raise MassiveMembershipContractError(
            "private membership or benchmark identities are duplicate, colliding, or invalid"
        )

    common_pairs = tuple(
        (ticker, _neutral_stable_instrument_id(identity)) for ticker, identity in private_rows
    )
    benchmark_stable_id = _neutral_stable_instrument_id(benchmark.composite_figi)
    stable_id_by_ticker = tuple(
        sorted((*common_pairs, (SPY_BENCHMARK_TICKER, benchmark_stable_id)))
    )
    if len({stable_id for _, stable_id in stable_id_by_ticker}) != len(stable_id_by_ticker):
        raise MassiveMembershipContractError("neutral stable identity derivation collided")
    private_identity_by_ticker = dict(private_rows)
    private_identity_by_ticker[SPY_BENCHMARK_TICKER] = benchmark.composite_figi
    reverse_map = tuple(
        sorted(
            (stable_id, private_identity_by_ticker[ticker])
            for ticker, stable_id in stable_id_by_ticker
        )
    )

    neutral_exclusions = tuple(
        sorted(
            (
                MembershipIdentityExclusion(
                    _digest(
                        {
                            "reason": NEUTRAL_IDENTITY_UNAVAILABLE_REASON,
                            "session0_date": membership.session0_date.isoformat(),
                            "ticker": value.ticker,
                        }
                    ),
                    value.ticker,
                    NEUTRAL_IDENTITY_UNAVAILABLE_REASON,
                )
                for value in membership.excluded
            ),
            key=lambda value: (value.row_locator, value.ticker, value.reason),
        )
    )
    neutral_eligible_ids = tuple(sorted(stable_id for _, stable_id in common_pairs))
    membership_projection_digest = neutral_membership_eligibility_projection_sha256(
        policy_version=NEUTRAL_MEMBERSHIP_IDENTITY_POLICY_VERSION,
        session0_date=membership.session0_date,
        page_count=membership.page_count,
        total_count=membership.total_count,
        eligible_instrument_ids=neutral_eligible_ids,
        exclusions=neutral_exclusions,
    )
    membership_audit = MembershipEligibilityAudit(
        NEUTRAL_MEMBERSHIP_IDENTITY_POLICY_VERSION,
        membership.session0_date,
        OpaqueSourceProvenance(membership.audit_digest),
        membership_projection_digest,
        membership.page_count,
        membership.total_count,
        neutral_eligible_ids,
        neutral_exclusions,
    )
    benchmark_projection_digest = neutral_benchmark_identity_projection_sha256(
        stable_instrument_id=benchmark_stable_id,
        session0_date=benchmark.session0_date,
        ticker=SPY_BENCHMARK_TICKER,
        security_kind="ETF",
        benchmark_only=True,
    )
    benchmark_selection = BenchmarkSelection(
        benchmark_stable_id,
        benchmark.session0_date,
        OpaqueSourceProvenance(benchmark.digest),
        benchmark_projection_digest,
        SPY_BENCHMARK_TICKER,
        "ETF",
        True,
    )
    probe_summary = NeutralMembershipProbeSummary(
        membership.session0_date,
        membership.page_count,
        membership.total_count,
        membership.eligible_count,
        membership.excluded_count,
        SPY_BENCHMARK_TICKER,
        "ETF",
    )
    return MassiveMembershipProjection(
        membership_audit,
        benchmark_selection,
        stable_id_by_ticker,
        reverse_map,
        probe_summary,
    )
