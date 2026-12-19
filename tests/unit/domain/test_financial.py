"""Tests for deterministic financial value objects."""

from dataclasses import FrozenInstanceError
from decimal import (
    MIN_ETINY,
    ROUND_CEILING,
    ROUND_DOWN,
    ROUND_UP,
    Decimal,
    InvalidOperation,
    localcontext,
)
from operator import add, sub
from typing import Any, cast

import pytest

from ai_trading_lab.domain.financial import (
    CurrencyCode,
    Money,
    Percentage,
    Price,
    Quantity,
    RoundingMode,
)


def test_currency_code_requires_three_uppercase_ascii_letters() -> None:
    usd = CurrencyCode("USD")

    assert usd.value == "USD"
    assert str(usd) == "USD"

    for invalid in ("", "US", "USDD", "usd", "U1D", "ÉUR"):
        with pytest.raises(ValueError):
            CurrencyCode(invalid)

    with pytest.raises(TypeError):
        CurrencyCode(cast(Any, 840))


@pytest.mark.parametrize("invalid", [cast(Any, 1), cast(Any, 1.0), cast(Any, "1")])
def test_authoritative_financial_values_reject_non_decimals(invalid: Any) -> None:
    usd = CurrencyCode("USD")

    with pytest.raises(TypeError):
        Money(invalid, usd)
    with pytest.raises(TypeError):
        Price(invalid, usd)
    with pytest.raises(TypeError):
        Quantity(invalid, "share")
    with pytest.raises(TypeError):
        Percentage(invalid)


@pytest.mark.parametrize("invalid", [Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")])
def test_authoritative_financial_values_reject_non_finite_decimals(invalid: Decimal) -> None:
    usd = CurrencyCode("USD")

    with pytest.raises(ValueError):
        Money(invalid, usd)
    with pytest.raises(ValueError):
        Price(invalid, usd)
    with pytest.raises(ValueError):
        Quantity(invalid, "share")
    with pytest.raises(ValueError):
        Percentage(invalid)


def test_money_is_signed_and_does_not_round_implicitly() -> None:
    usd = CurrencyCode("USD")
    amount = Money(Decimal("-1.2300"), usd)

    assert amount.amount == Decimal("-1.2300")
    assert amount.amount.as_tuple().exponent == -4
    assert Money(Decimal("0"), usd).amount == Decimal("0")


def test_money_arithmetic_requires_matching_currency() -> None:
    usd = CurrencyCode("USD")
    eur = CurrencyCode("EUR")
    left = Money(Decimal("12.50"), usd)
    right = Money(Decimal("2.25"), usd)

    assert left + right == Money(Decimal("14.75"), usd)
    assert left - right == Money(Decimal("10.25"), usd)

    with pytest.raises(ValueError, match="same currency"):
        _ = left + Money(Decimal("2.25"), eur)
    with pytest.raises(ValueError, match="same currency"):
        _ = left - Money(Decimal("2.25"), eur)


@pytest.mark.parametrize("operation", [add, sub])
def test_money_arithmetic_rejects_incompatible_operand_types(operation: Any) -> None:
    usd = CurrencyCode("USD")
    money = Money(Decimal("12.50"), usd)
    price = Price(Decimal("2.25"), usd)

    for incompatible in (
        price,
        Price(Decimal("2.25"), CurrencyCode("EUR")),
        Decimal("2.25"),
        Quantity(Decimal("2.25"), "share"),
        Percentage(Decimal("2.25")),
        object(),
    ):
        with pytest.raises(TypeError, match="another Money"):
            operation(money, incompatible)

    with pytest.raises(TypeError):
        operation(price, money)


def test_price_and_quantity_enforce_explicit_sign_rules() -> None:
    usd = CurrencyCode("USD")

    assert Price(Decimal("0.01"), usd).amount == Decimal("0.01")
    assert Quantity(Decimal("0"), "share").value == Decimal("0")

    for invalid in (Decimal("0"), Decimal("-0.01")):
        with pytest.raises(ValueError):
            Price(invalid, usd)
    with pytest.raises(ValueError):
        Quantity(Decimal("-0.01"), "share")


def test_currency_and_unit_types_are_validated() -> None:
    with pytest.raises(TypeError):
        Money(Decimal("1"), cast(Any, "USD"))
    with pytest.raises(TypeError):
        Price(Decimal("1"), cast(Any, "USD"))
    with pytest.raises(TypeError):
        Quantity(Decimal("1"), cast(Any, 1))

    for invalid in ("", " ", " share", "share "):
        with pytest.raises(ValueError):
            Quantity(Decimal("1"), invalid)


def test_rounding_is_explicit_and_preserves_the_selected_scale() -> None:
    usd = CurrencyCode("USD")
    money = Money(Decimal("1.225"), usd)

    half_even = money.quantized(2, RoundingMode.HALF_EVEN)
    half_up = money.quantized(2, RoundingMode.HALF_UP)
    down = money.quantized(2, RoundingMode.DOWN)

    assert half_even.amount == Decimal("1.22")
    assert half_up.amount == Decimal("1.23")
    assert down.amount == Decimal("1.22")
    assert half_even.amount.as_tuple().exponent == -2
    assert money.amount == Decimal("1.225")

    assert Price(Decimal("10.126"), usd).quantized(2, RoundingMode.DOWN).amount == Decimal("10.12")
    assert Quantity(Decimal("3.456"), "share").quantized(1, RoundingMode.HALF_UP) == Quantity(
        Decimal("3.5"), "share"
    )


@pytest.mark.parametrize("decimal_places", [-1, cast(Any, 1.5), cast(Any, True)])
def test_quantization_rejects_invalid_scale(decimal_places: Any) -> None:
    money = Money(Decimal("1.25"), CurrencyCode("USD"))

    with pytest.raises((TypeError, ValueError)):
        money.quantized(decimal_places, RoundingMode.HALF_EVEN)


def test_quantization_requires_an_approved_rounding_mode() -> None:
    money = Money(Decimal("1.25"), CurrencyCode("USD"))

    with pytest.raises(TypeError):
        money.quantized(2, cast(Any, "ROUND_HALF_EVEN"))


@pytest.mark.parametrize("trap_invalid_operation", [False, True])
def test_context_free_scaling_rejects_unsupported_exponents_deterministically(
    trap_invalid_operation: bool,
) -> None:
    money = Money(Decimal("1"), CurrencyCode("USD"))
    minimum_exponent_percentage = Percentage(Decimal((0, (1,), MIN_ETINY)))

    with localcontext() as ambient:
        ambient.traps[InvalidOperation] = trap_invalid_operation
        ambient.clear_flags()

        with pytest.raises(ValueError, match="Decimal exponent range"):
            money.quantized(-MIN_ETINY + 1, RoundingMode.HALF_EVEN)
        with pytest.raises(ValueError, match="Decimal exponent range"):
            minimum_exponent_percentage.as_ratio()

        assert not any(ambient.flags.values())


def test_percentage_uses_decimal_percentage_points() -> None:
    assert Percentage(Decimal("12.5")).as_ratio() == Decimal("0.125")
    assert Percentage(Decimal("-25")).as_ratio() == Decimal("-0.25")
    trailing_zero_ratio = Percentage(Decimal("12.5000")).as_ratio()
    assert trailing_zero_ratio == Decimal("0.125000")
    assert trailing_zero_ratio.as_tuple().exponent == -6


@pytest.mark.parametrize(
    ("precision", "ambient_rounding"),
    [(1, ROUND_UP), (2, ROUND_DOWN), (7, ROUND_CEILING)],
)
def test_financial_operations_ignore_hostile_decimal_contexts(
    precision: int, ambient_rounding: str
) -> None:
    usd = CurrencyCode("USD")
    large_amount = Decimal("123456789012345678901234567890.123456789")
    increment = Decimal("0.000000001")

    with localcontext() as ambient:
        ambient.prec = precision
        ambient.rounding = ambient_rounding
        ambient.Emax = 9
        ambient.Emin = -9
        for signal in ambient.traps:
            ambient.traps[signal] = True
        ambient.clear_flags()

        added = Money(large_amount, usd) + Money(increment, usd)
        subtracted = Money(large_amount, usd) - Money(increment, usd)
        money_quantized = Money(Decimal("123456789012345678901234567890.555"), usd).quantized(
            2, RoundingMode.HALF_EVEN
        )
        price_quantized = Price(Decimal("123456789012345678901234567890.555"), usd).quantized(
            2, RoundingMode.DOWN
        )
        quantity_quantized = Quantity(
            Decimal("123456789012345678901234567890.555"), "share"
        ).quantized(1, RoundingMode.HALF_UP)
        fine_scale = Money(Decimal("1"), usd).quantized(20, RoundingMode.HALF_EVEN)
        ratio = Percentage(large_amount).as_ratio()

        assert ambient.prec == precision
        assert ambient.rounding == ambient_rounding
        assert not any(ambient.flags.values())

    assert added.amount == Decimal("123456789012345678901234567890.123456790")
    assert added.amount.as_tuple().exponent == -9
    assert subtracted.amount == Decimal("123456789012345678901234567890.123456788")
    assert subtracted.amount.as_tuple().exponent == -9
    assert money_quantized.amount == Decimal("123456789012345678901234567890.56")
    assert money_quantized.amount.as_tuple().exponent == -2
    assert price_quantized.amount == Decimal("123456789012345678901234567890.55")
    assert price_quantized.amount.as_tuple().exponent == -2
    assert quantity_quantized.value == Decimal("123456789012345678901234567890.6")
    assert quantity_quantized.value.as_tuple().exponent == -1
    assert fine_scale.amount == Decimal("1.00000000000000000000")
    assert fine_scale.amount.as_tuple().exponent == -20
    assert ratio == Decimal("1234567890123456789012345678.90123456789")
    assert ratio.as_tuple().exponent == -11


def test_money_arithmetic_preserves_extreme_precision_gaps() -> None:
    usd = CurrencyCode("USD")
    whole = Money(Decimal("1"), usd)
    tiny = Money(Decimal("1E-120"), usd)

    with localcontext() as ambient:
        ambient.prec = 1
        ambient.Emax = 2
        ambient.Emin = -2
        for signal in ambient.traps:
            ambient.traps[signal] = True
        ambient.clear_flags()

        combined = whole + tiny
        recovered = combined - whole

        assert not any(ambient.flags.values())

    assert combined.amount == Decimal(f"1.{'0' * 119}1")
    assert combined.amount.as_tuple().exponent == -120
    assert recovered == tiny


def test_large_money_arithmetic_and_quantization_preserve_precision() -> None:
    usd = CurrencyCode("USD")
    nines = "9" * 500
    large = Money(Decimal(f"{nines}.99"), usd)
    cent = Money(Decimal("0.01"), usd)

    with localcontext() as ambient:
        ambient.prec = 1
        ambient.Emax = 2
        ambient.Emin = -2
        for signal in ambient.traps:
            ambient.traps[signal] = True
        ambient.clear_flags()

        total = large + cent
        recovered = total - cent
        rounded_price = Price(Decimal(f"{nines}.995"), usd).quantized(2, RoundingMode.HALF_UP)

        assert not any(ambient.flags.values())

    expected_total = Decimal(f"1{'0' * 500}.00")
    assert total.amount == expected_total
    assert total.amount.as_tuple().exponent == -2
    assert recovered == large
    assert rounded_price.amount == expected_total
    assert rounded_price.amount.as_tuple().exponent == -2


def test_financial_values_are_frozen_slotted_and_hashable() -> None:
    money = Money(Decimal("10.00"), CurrencyCode("USD"))

    assert hash(money) == hash(Money(Decimal("10.00"), CurrencyCode("USD")))
    assert not hasattr(money, "__dict__")
    with pytest.raises((FrozenInstanceError, AttributeError)):
        money.amount = Decimal("11.00")  # type: ignore[misc]
