"""Regressions for the shared M7 Massive membership/benchmark contract."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from hashlib import sha256

import pytest

import ai_trading_lab.adapters.massive_membership as membership_module
from ai_trading_lab.adapters.massive_membership import (
    MEMBERSHIP_IDENTITY_POLICY_VERSION,
    CommonStockMembershipEligibility,
    MassiveMembershipContractError,
    dated_spy_benchmark_request,
    dated_xnys_common_stock_membership_request,
    project_massive_membership_and_benchmark,
    validate_common_stock_membership,
    validate_spy_benchmark,
)
from ai_trading_lab.domain.real_data_validation import (
    NEUTRAL_IDENTITY_UNAVAILABLE_REASON,
    NEUTRAL_MEMBERSHIP_IDENTITY_POLICY_VERSION,
    validate_neutral_stable_instrument_id,
)

_SESSION0 = date(2024, 8, 21)


def _figi(index: int) -> str:
    prefix = f"BBG{index:08d}"
    checksum = 0
    for position, character in enumerate(prefix):
        numeric = int(character) if character.isdigit() else ord(character) - ord("A") + 10
        product = numeric * (1 if position % 2 == 0 else 2)
        checksum += product // 10 + product % 10
    return f"{prefix}{(-checksum) % 10}"


def _row(index: int, *, identity: object = ...) -> dict[str, object]:
    value: dict[str, object] = {
        "active": True,
        "primary_exchange": "XNYS",
        "ticker": f"T{index:04d}",
        "type": "CS",
    }
    if identity is ...:
        value["composite_figi"] = _figi(index)
    elif identity != "absent":
        value["composite_figi"] = identity
    return value


def _pages(rows: list[dict[str, object]], *, split: int = 1_000) -> tuple[dict[str, object], ...]:
    chunks = [rows[index : index + split] for index in range(0, len(rows), split)]
    return tuple(
        {
            "count": len(chunk),
            "results": chunk,
            "status": "OK",
            **(
                {"next_url": f"https://api.massive.com/v3/reference/tickers?cursor=p{index + 2}"}
                if index < len(chunks) - 1
                else {}
            ),
        }
        for index, chunk in enumerate(chunks)
    )


def _eligibility(rows: list[dict[str, object]]) -> CommonStockMembershipEligibility:
    return validate_common_stock_membership(
        _pages(rows),
        session0=_SESSION0,
        first_request=dated_xnys_common_stock_membership_request(_SESSION0),
    )


def test_production_shaped_1766_rows_exclude_174_missing_figis() -> None:
    rows = [_row(index) for index in range(1_592)]
    rows.extend(
        _row(index, identity=None if index % 2 else "absent") for index in range(1_592, 1_766)
    )

    result = _eligibility(rows)

    assert result.total_count == 1_766
    assert result.eligible_count == 1_592
    assert result.excluded_count == 174
    assert result.audit_payload()["policy_version"] == MEMBERSHIP_IDENTITY_POLICY_VERSION
    assert result.audit_payload()["reason_counts"] == {"missing_composite_figi": 174}
    excluded_rows = result.audit_payload()["excluded_rows"]
    assert type(excluded_rows) is list
    assert len(excluded_rows) == 174


def test_absent_and_null_identity_are_deterministic_exclusions() -> None:
    rows = [_row(index) for index in range(50)]
    rows.extend((_row(50, identity="absent"), _row(51, identity=None)))

    result = _eligibility(rows)

    assert {value.ticker for value in result.excluded} == {"T0050", "T0051"}
    assert {value.reason for value in result.excluded} == {"missing_composite_figi"}
    audit = result.private_payload()["audit"]
    assert type(audit) is dict
    excluded_rows = audit["excluded_rows"]
    assert type(excluded_rows) is list
    assert {row["reason"] for row in excluded_rows} == {"missing_composite_figi"}


@pytest.mark.parametrize("identity", ("malformed", 7, False, ()))
def test_non_null_invalid_identity_fails_instead_of_becoming_an_exclusion(
    identity: object,
) -> None:
    rows = [_row(index) for index in range(50)]
    rows[0]["composite_figi"] = identity

    with pytest.raises(
        MassiveMembershipContractError,
        match="malformed or wrong-type Composite FIGI",
    ):
        _eligibility(rows)


@pytest.mark.parametrize(
    "mutate",
    (
        lambda rows: rows[0].__setitem__("composite_figi", "malformed"),
        lambda rows: rows[0].__setitem__("composite_figi", 7),
        lambda rows: rows[1].__setitem__("composite_figi", rows[0]["composite_figi"]),
        lambda rows: rows[0].__setitem__("active", False),
        lambda rows: rows[0].__setitem__("primary_exchange", "XNAS"),
        lambda rows: rows[0].__setitem__("type", "ETF"),
        lambda rows: rows[1].__setitem__("ticker", rows[0]["ticker"]),
    ),
)
def test_malformed_wrong_type_duplicate_ambiguity_and_scope_drift_fail_closed(
    mutate: object,
) -> None:
    rows = [_row(index) for index in range(50)]
    mutate(rows)  # type: ignore[operator]

    with pytest.raises(MassiveMembershipContractError):
        _eligibility(rows)


def test_row_and_page_reordering_preserves_eligibility_and_audit_digest() -> None:
    rows = [_row(index) for index in range(60)]
    rows.extend((_row(60, identity=None), _row(61, identity="absent")))
    original = validate_common_stock_membership(
        _pages(rows, split=31),
        session0=_SESSION0,
        first_request=dated_xnys_common_stock_membership_request(_SESSION0),
    )
    reordered_rows = list(reversed(rows))
    reordered = validate_common_stock_membership(
        _pages(reordered_rows, split=31),
        session0=_SESSION0,
        first_request=dated_xnys_common_stock_membership_request(_SESSION0),
    )

    assert original.eligible == reordered.eligible
    assert original.excluded == reordered.excluded
    assert original.audit_digest == reordered.audit_digest


def test_49_eligible_common_stocks_fail_before_any_ranking_input_is_needed() -> None:
    with pytest.raises(MassiveMembershipContractError, match="fewer than 50"):
        _eligibility([_row(index) for index in range(49)])


def _spy_payload(**changes: object) -> dict[str, object]:
    result: dict[str, object] = {
        "active": True,
        "composite_figi": _figi(9_000),
        "primary_exchange": "ARCX",
        "ticker": "SPY",
        "type": "ETF",
    }
    result.update(changes)
    return {"results": result, "status": "OK"}


def _projection(
    membership: CommonStockMembershipEligibility,
) -> membership_module.MassiveMembershipProjection:
    benchmark = validate_spy_benchmark(
        _spy_payload(),
        session0=_SESSION0,
        request=dated_spy_benchmark_request(_SESSION0),
        common_stock_composite_figis=tuple(value.composite_figi for value in membership.eligible),
    )
    return project_massive_membership_and_benchmark(membership, benchmark)


def test_complete_projection_preserves_private_evidence_and_exposes_only_neutral_evidence() -> None:
    membership = _eligibility([*_row_set(60), _row(60, identity=None), _row(61, identity="absent")])
    projection = _projection(membership)

    private_payload = membership.private_payload()
    private_text = json.dumps(private_payload, sort_keys=True)
    assert MEMBERSHIP_IDENTITY_POLICY_VERSION in private_text
    assert "missing_composite_figi" in private_text
    assert _figi(0) in private_text

    neutral_payload = {
        "benchmark": projection.benchmark_selection.payload(),
        "membership": projection.membership_audit.payload(),
    }
    neutral_text = json.dumps(neutral_payload, sort_keys=True).lower()
    assert projection.membership_audit.policy_version == (
        NEUTRAL_MEMBERSHIP_IDENTITY_POLICY_VERSION
    )
    assert projection.membership_audit.exclusions[0].reason == (NEUTRAL_IDENTITY_UNAVAILABLE_REASON)
    assert projection.benchmark_selection.security_kind == "ETF"
    for forbidden in (
        "massive",
        "figi",
        "composite_figi",
        "missing_composite_figi",
        MEMBERSHIP_IDENTITY_POLICY_VERSION,
        "provider_type",
        *(_figi(index).lower() for index in range(60)),
        _figi(9_000).lower(),
    ):
        assert forbidden.lower() not in neutral_text


def _row_set(count: int) -> list[dict[str, object]]:
    return [_row(index) for index in range(count)]


def test_projection_neutral_ids_are_deterministic_unique_and_privately_reversible() -> None:
    membership = _eligibility(_row_set(60))
    first = _projection(membership)
    second = _projection(membership)

    assert first == second
    forward = dict(first.stable_id_by_ticker)
    reverse = dict(first.composite_figi_by_stable_id)
    assert len(forward) == 61
    assert len(reverse) == 61
    assert len(set(forward.values())) == 61
    for ticker, stable_id in forward.items():
        assert validate_neutral_stable_instrument_id(stable_id) == stable_id
        expected_private_identity = (
            _figi(9_000)
            if ticker == "SPY"
            else next(
                value.composite_figi for value in membership.eligible if value.ticker == ticker
            )
        )
        assert reverse[stable_id] == expected_private_identity
        assert expected_private_identity.lower() != stable_id
    assert first.benchmark_selection.stable_instrument_id not in (
        first.membership_audit.eligible_instrument_ids
    )


def test_neutral_id_derivation_is_pinned_to_a_provider_neutral_namespace() -> None:
    private_identity = _figi(0)
    canonical_neutral_identity = json.dumps(
        {
            "identity_scheme": "stable-instrument-identity-v1",
            "identity_value": private_identity,
        },
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("ascii")

    assert membership_module._neutral_stable_instrument_id(private_identity) == (
        f"sid-v1-{sha256(canonical_neutral_identity).hexdigest()}"
    )


def test_private_request_and_record_changes_affect_only_opaque_source_provenance() -> None:
    membership = _eligibility([*_row_set(60), _row(60, identity=None)])
    benchmark = validate_spy_benchmark(
        _spy_payload(),
        session0=_SESSION0,
        request=dated_spy_benchmark_request(_SESSION0),
        common_stock_composite_figis=tuple(value.composite_figi for value in membership.eligible),
    )
    original = project_massive_membership_and_benchmark(membership, benchmark)
    changed_private = project_massive_membership_and_benchmark(
        replace(
            membership,
            request_scope_sha256="0" * 64,
            canonical_rows_sha256="1" * 64,
        ),
        replace(
            benchmark,
            request_scope_sha256="2" * 64,
            source_record_sha256="3" * 64,
        ),
    )

    assert original.stable_id_by_ticker == changed_private.stable_id_by_ticker
    assert (
        original.membership_audit.eligibility_projection_sha256
        == changed_private.membership_audit.eligibility_projection_sha256
    )
    assert (
        original.benchmark_selection.identity_projection_sha256
        == changed_private.benchmark_selection.identity_projection_sha256
    )
    assert (
        original.membership_audit.source_provenance
        != changed_private.membership_audit.source_provenance
    )
    assert (
        original.benchmark_selection.source_provenance
        != changed_private.benchmark_selection.source_provenance
    )


def test_projection_semantic_digests_are_order_independent() -> None:
    rows = [*_row_set(60), _row(60, identity=None), _row(61, identity="absent")]
    original = _projection(_eligibility(rows))
    reordered = _projection(_eligibility(list(reversed(rows))))

    assert original.membership_audit == reordered.membership_audit
    assert original.benchmark_selection == reordered.benchmark_selection
    assert original.stable_id_by_ticker == reordered.stable_id_by_ticker
    assert original.composite_figi_by_stable_id == reordered.composite_figi_by_stable_id


def test_projection_rejects_private_policy_drift_and_neutral_identity_collision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    membership = _eligibility(_row_set(60))
    benchmark = validate_spy_benchmark(
        _spy_payload(),
        session0=_SESSION0,
        request=dated_spy_benchmark_request(_SESSION0),
        common_stock_composite_figis=tuple(value.composite_figi for value in membership.eligible),
    )
    monkeypatch.setattr(
        membership_module,
        "MEMBERSHIP_IDENTITY_POLICY_VERSION",
        "drifted-private-policy",
    )
    with pytest.raises(MassiveMembershipContractError, match="policy"):
        project_massive_membership_and_benchmark(membership, benchmark)

    monkeypatch.setattr(
        membership_module,
        "MEMBERSHIP_IDENTITY_POLICY_VERSION",
        "m7-xnys-cs-composite-figi-v2",
    )
    monkeypatch.setattr(
        membership_module,
        "_neutral_stable_instrument_id",
        lambda _identity: f"sid-v1-{'0' * 64}",
    )
    with pytest.raises(MassiveMembershipContractError, match="collided"):
        project_massive_membership_and_benchmark(membership, benchmark)


def test_spy_absent_from_common_stock_membership_and_valid_dated_detail_succeeds() -> None:
    membership = _eligibility([_row(index) for index in range(50)])

    benchmark = validate_spy_benchmark(
        _spy_payload(),
        session0=_SESSION0,
        request=dated_spy_benchmark_request(_SESSION0),
        common_stock_composite_figis=tuple(value.composite_figi for value in membership.eligible),
    )

    assert benchmark.stable_instrument_id == _figi(9_000).lower()
    assert benchmark.payload()["benchmark_only"] is True
    assert benchmark.payload()["primary_exchange"] == "ARCX"
    projection = project_massive_membership_and_benchmark(membership, benchmark)
    assert projection.probe_summary.benchmark_evidence() == (
        "exact session-0 active ARCX ETF SPY benchmark identity validated"
    )


@pytest.mark.parametrize("next_url", (..., None))
def test_spy_absent_or_null_next_url_is_one_terminal_response(next_url: object) -> None:
    payload = _spy_payload()
    if next_url is not ...:
        payload["next_url"] = next_url

    benchmark = validate_spy_benchmark(
        payload,
        session0=_SESSION0,
        request=dated_spy_benchmark_request(_SESSION0),
        common_stock_composite_figis=(),
    )

    assert benchmark.stable_instrument_id == _figi(9_000).lower()


@pytest.mark.parametrize(
    "next_url",
    (
        "https://api.massive.com/v3/reference/tickers/SPY?cursor=unexpected",
        "",
        0,
        False,
    ),
)
def test_spy_any_non_null_next_url_fails_closed(next_url: object) -> None:
    with pytest.raises(MassiveMembershipContractError, match="one terminal response"):
        validate_spy_benchmark(
            {**_spy_payload(), "next_url": next_url},
            session0=_SESSION0,
            request=dated_spy_benchmark_request(_SESSION0),
            common_stock_composite_figis=(),
        )


@pytest.mark.parametrize(
    "payload",
    (
        {"status": "OK"},
        {"results": [_spy_payload()["results"], _spy_payload()["results"]], "status": "OK"},
        _spy_payload(active=False),
        _spy_payload(primary_exchange="XNYS"),
        _spy_payload(primary_exchange="XNAS"),
        _spy_payload(type="CS"),
        _spy_payload(composite_figi="invalid"),
    ),
)
def test_missing_multiple_inactive_wrong_scope_or_invalid_spy_fails(
    payload: dict[str, object],
) -> None:
    with pytest.raises(MassiveMembershipContractError):
        validate_spy_benchmark(
            payload,
            session0=_SESSION0,
            request=dated_spy_benchmark_request(_SESSION0),
            common_stock_composite_figis=(),
        )


def test_spy_identity_collision_with_common_stock_fails() -> None:
    with pytest.raises(MassiveMembershipContractError, match="collides"):
        validate_spy_benchmark(
            _spy_payload(),
            session0=_SESSION0,
            request=dated_spy_benchmark_request(_SESSION0),
            common_stock_composite_figis=(_figi(9_000),),
        )
