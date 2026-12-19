"""Deterministic financial value objects."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import (
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    MIN_ETINY,
    ROUND_DOWN,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    Clamped,
    Context,
    Decimal,
    DecimalException,
    DivisionByZero,
    Inexact,
    InvalidOperation,
    Overflow,
    Rounded,
)
from enum import StrEnum


class RoundingMode(StrEnum):
    """Approved explicit rounding policies for financial values."""

    DOWN = ROUND_DOWN
    HALF_EVEN = ROUND_HALF_EVEN
    HALF_UP = ROUND_HALF_UP


def _deterministic_context(
    rounding: RoundingMode = RoundingMode.HALF_EVEN, *, require_exact: bool = False
) -> Context:
    """Return an isolated context that cannot inherit caller precision or traps."""
    traps: list[type[DecimalException]] = [InvalidOperation, DivisionByZero, Overflow]
    if require_exact:
        traps.extend((Inexact, Rounded, Clamped))
    return Context(
        prec=MAX_PREC,
        rounding=rounding.value,
        Emin=MIN_EMIN,
        Emax=MAX_EMAX,
        capitals=1,
        clamp=0,
        flags=[],
        traps=traps,
    )


def _require_decimal(value: Decimal, *, field: str) -> None:
    if not isinstance(value, Decimal):
        raise TypeError(f"{field} must be a Decimal")
    if not value.is_finite():
        raise ValueError(f"{field} must be finite")


def _quantum(decimal_places: int) -> Decimal:
    if not isinstance(decimal_places, int) or isinstance(decimal_places, bool):
        raise TypeError("decimal_places must be an integer")
    if decimal_places < 0:
        raise ValueError("decimal_places must not be negative")
    exponent = -decimal_places
    if exponent < MIN_ETINY:
        raise ValueError("decimal_places exceeds the supported Decimal exponent range")
    return Decimal((0, (1,), exponent))


def _quantize(value: Decimal, decimal_places: int, rounding: RoundingMode) -> Decimal:
    if not isinstance(rounding, RoundingMode):
        raise TypeError("rounding must be a RoundingMode")
    return _deterministic_context(rounding).quantize(value, _quantum(decimal_places))


def _divide_by_one_hundred(value: Decimal) -> Decimal:
    """Divide a finite Decimal by 100 exactly, without consulting a context."""
    parts = value.as_tuple()
    if not isinstance(parts.exponent, int):
        raise ValueError("percentage must be finite")
    exponent = parts.exponent - 2
    if exponent < MIN_ETINY:
        raise ValueError("percentage ratio exceeds the supported Decimal exponent range")
    return Decimal((parts.sign, parts.digits, exponent))


@dataclass(frozen=True, slots=True)
class CurrencyCode:
    """Three-letter uppercase currency code."""

    value: str

    def __post_init__(self) -> None:
        if not isinstance(self.value, str):
            raise TypeError("currency code must be a string")
        if len(self.value) != 3 or not self.value.isascii() or not self.value.isalpha():
            raise ValueError("currency code must contain exactly three ASCII letters")
        if self.value != self.value.upper():
            raise ValueError("currency code must be uppercase")

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class Money:
    """Currency-bearing monetary amount with no implicit rounding."""

    amount: Decimal
    currency: CurrencyCode

    def __post_init__(self) -> None:
        _require_decimal(self.amount, field="amount")
        if not isinstance(self.currency, CurrencyCode):
            raise TypeError("currency must be a CurrencyCode")

    def _require_compatible_operand(self, other: object) -> Money:
        if not isinstance(other, Money):
            raise TypeError("money arithmetic requires another Money value")
        if self.currency != other.currency:
            raise ValueError("money values must have the same currency")
        return other

    def __add__(self, other: object) -> Money:
        compatible = self._require_compatible_operand(other)
        amount = _deterministic_context(require_exact=True).add(self.amount, compatible.amount)
        return Money(amount, self.currency)

    def __sub__(self, other: object) -> Money:
        compatible = self._require_compatible_operand(other)
        amount = _deterministic_context(require_exact=True).subtract(self.amount, compatible.amount)
        return Money(amount, self.currency)

    def quantized(self, decimal_places: int, rounding: RoundingMode) -> Money:
        """Return a value rounded under an explicitly selected policy."""
        return Money(_quantize(self.amount, decimal_places, rounding), self.currency)


@dataclass(frozen=True, slots=True)
class Price:
    """Strictly positive currency-bearing unit price."""

    amount: Decimal
    currency: CurrencyCode

    def __post_init__(self) -> None:
        _require_decimal(self.amount, field="amount")
        if self.amount <= 0:
            raise ValueError("price must be greater than zero")
        if not isinstance(self.currency, CurrencyCode):
            raise TypeError("currency must be a CurrencyCode")

    def quantized(self, decimal_places: int, rounding: RoundingMode) -> Price:
        """Return a price rounded under an explicitly selected policy."""
        return Price(_quantize(self.amount, decimal_places, rounding), self.currency)


@dataclass(frozen=True, slots=True)
class Quantity:
    """Non-negative quantity with an explicit unit."""

    value: Decimal
    unit: str

    def __post_init__(self) -> None:
        _require_decimal(self.value, field="quantity")
        if self.value < 0:
            raise ValueError("quantity must not be negative")
        if not isinstance(self.unit, str):
            raise TypeError("unit must be a string")
        if not self.unit or self.unit != self.unit.strip():
            raise ValueError("unit must be non-empty and contain no surrounding whitespace")

    def quantized(self, decimal_places: int, rounding: RoundingMode) -> Quantity:
        """Return a quantity rounded under an explicitly selected policy."""
        return Quantity(_quantize(self.value, decimal_places, rounding), self.unit)


@dataclass(frozen=True, slots=True)
class Percentage:
    """A finite percentage value, where 100 represents one whole."""

    value: Decimal

    def __post_init__(self) -> None:
        _require_decimal(self.value, field="percentage")

    def as_ratio(self) -> Decimal:
        """Return the percentage as a unit ratio without binary floating point."""
        return _divide_by_one_hundred(self.value)
