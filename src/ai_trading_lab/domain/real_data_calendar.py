"""Pinned, provider-neutral XNYS calendar rules for Milestone 7."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ai_trading_lab.domain.real_data_validation_evidence import REQUIRED_SESSION_COUNT
from ai_trading_lab.domain.temporal import UtcTimestamp

CALENDAR_VERSION = "xnys-rules-2026.08.19-v1"
PINNED_LEAN_CALENDAR_COMMIT = "5767a8f870e7d1b746b665fe7664b5d9f62c8142"
PINNED_LEAN_CALENDAR_VERSION = "QuantConnect.Lean-2.5.17924-market-hours-v1"

_NEW_YORK = ZoneInfo("America/New_York")
_SPECIAL_FULL_CLOSURES = frozenset({date(2025, 1, 9)})
_FIXED_HORIZON_START = date(2024, 8, 21)
_FIXED_HORIZON_END = date(2026, 8, 19)
_PINNED_LEAN_EARLY_CLOSES = {
    date(2024, 11, 29): time(13, 0),
    date(2024, 12, 24): time(13, 0),
    date(2025, 7, 3): time(13, 0),
    date(2025, 11, 28): time(13, 0),
    date(2025, 12, 24): time(13, 0),
}


@dataclass(frozen=True, slots=True)
class XnysSession:
    """One completed XNYS session derived from versioned local rules."""

    index: int
    session_date: date
    opens_at: UtcTimestamp
    closes_at: UtcTimestamp
    early_close: bool

    def __post_init__(self) -> None:
        if isinstance(self.index, bool) or not isinstance(self.index, int):
            raise TypeError("index must be an integer")
        if self.index < 0:
            raise ValueError("index must not be negative")
        if not isinstance(self.session_date, date):
            raise TypeError("session_date must be a date")
        if not isinstance(self.opens_at, UtcTimestamp) or not isinstance(
            self.closes_at, UtcTimestamp
        ):
            raise TypeError("session times must be UtcTimestamp values")
        if self.closes_at <= self.opens_at:
            raise ValueError("session close must follow session open")
        if type(self.early_close) is not bool:
            raise TypeError("early_close must be exact built-in bool")


def _nth_weekday(year: int, month: int, weekday: int, occurrence: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (occurrence - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    next_month = date(year + (month == 12), 1 if month == 12 else month + 1, 1)
    last = next_month - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed_fixed(value: date) -> date:
    if value.weekday() == 5:
        return value - timedelta(days=1)
    if value.weekday() == 6:
        return value + timedelta(days=1)
    return value


def _easter_sunday(year: int) -> date:
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month = (h + ell - 7 * m + 114) // 31
    day = (h + ell - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def xnys_holidays(year: int) -> frozenset[date]:
    if isinstance(year, bool) or not isinstance(year, int):
        raise TypeError("year must be an integer")
    holidays = {
        _observed_fixed(date(year, 1, 1)),
        _nth_weekday(year, 1, 0, 3),
        _nth_weekday(year, 2, 0, 3),
        _easter_sunday(year) - timedelta(days=2),
        _last_weekday(year, 5, 0),
        _observed_fixed(date(year, 6, 19)),
        _observed_fixed(date(year, 7, 4)),
        _nth_weekday(year, 9, 0, 1),
        _nth_weekday(year, 11, 3, 4),
        _observed_fixed(date(year, 12, 25)),
    }
    holidays.update(value for value in _SPECIAL_FULL_CLOSURES if value.year == year)
    observed_next_new_year = _observed_fixed(date(year + 1, 1, 1))
    if observed_next_new_year.year == year:
        holidays.add(observed_next_new_year)
    return frozenset(holidays)


def _is_early_close(value: date) -> bool:
    if _FIXED_HORIZON_START <= value <= _FIXED_HORIZON_END:
        return value in _PINNED_LEAN_EARLY_CLOSES
    thanksgiving = _nth_weekday(value.year, 11, 3, 4)
    return (
        value == thanksgiving + timedelta(days=1)
        or (value.month == 12 and value.day == 24 and value.weekday() < 5)
        or (value.month == 7 and value.day == 3 and value.weekday() < 5)
    )


def completed_xnys_sessions(
    as_of: datetime, *, count: int = REQUIRED_SESSION_COUNT
) -> tuple[XnysSession, ...]:
    if not isinstance(as_of, datetime) or as_of.tzinfo is None:
        raise TypeError("as_of must be a timezone-aware datetime")
    if isinstance(count, bool) or not isinstance(count, int):
        raise TypeError("count must be an integer")
    if count <= 0 or count > 5000:
        raise ValueError("count must be between 1 and 5000")
    canonical_as_of = as_of.astimezone(UTC)
    candidate = canonical_as_of.astimezone(_NEW_YORK).date()
    values: list[tuple[date, datetime, datetime, bool]] = []
    while len(values) < count:
        if candidate.weekday() < 5 and candidate not in xnys_holidays(candidate.year):
            early = _is_early_close(candidate)
            opens = datetime.combine(candidate, time(9, 30), _NEW_YORK).astimezone(UTC)
            close_time = time(13, 0) if early else time(16, 0)
            closes = datetime.combine(candidate, close_time, _NEW_YORK).astimezone(UTC)
            if closes <= canonical_as_of:
                values.append((candidate, opens, closes, early))
        candidate -= timedelta(days=1)
        if candidate.year < canonical_as_of.year - 30:
            raise RuntimeError("unable to derive the requested completed-session window")
    values.reverse()
    return tuple(
        XnysSession(index, session_date, UtcTimestamp(opens), UtcTimestamp(closes), early)
        for index, (session_date, opens, closes, early) in enumerate(values)
    )


def minute_sample_xnys_sessions(
    sessions: tuple[XnysSession, ...],
) -> tuple[XnysSession, ...]:
    if type(sessions) is not tuple or any(type(value) is not XnysSession for value in sessions):
        raise TypeError("sessions must be an exact tuple of XnysSession values")
    positions = tuple(
        position
        for position, value in enumerate(sessions)
        if value.session_date in _PINNED_LEAN_EARLY_CLOSES and position >= 4
    )
    if not positions:
        raise ValueError("500-session XNYS horizon has no pinned-LEAN early-close evidence")
    position = positions[-1]
    early_close = sessions[position]
    sample = sessions[position - 4 : position + 1]
    if not early_close.early_close or any(value.early_close for value in sample[:-1]):
        raise ValueError("500-session XNYS horizon has no qualifying early-close minute sample")
    for value in sample[:-1]:
        local_open = value.opens_at.value.astimezone(_NEW_YORK)
        local_close = value.closes_at.value.astimezone(_NEW_YORK)
        if (
            local_open.date() != value.session_date
            or local_close.date() != value.session_date
            or local_open.time() != time(9, 30)
            or local_close.time() != time(16, 0)
        ):
            raise ValueError("regular minute-sample session has malformed XNYS boundaries")
    local_open = early_close.opens_at.value.astimezone(_NEW_YORK)
    local_close = early_close.closes_at.value.astimezone(_NEW_YORK)
    if (
        local_open.date() != early_close.session_date
        or local_close.date() != early_close.session_date
        or local_open.time() != time(9, 30)
        or local_close.time() != _PINNED_LEAN_EARLY_CLOSES[early_close.session_date]
    ):
        raise ValueError("early-close minute-sample session has malformed XNYS boundaries")
    return sample
