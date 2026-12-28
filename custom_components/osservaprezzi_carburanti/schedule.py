"""Interpret station opening hours in local time."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from .const import CONF_CUSTOM_HOLIDAYS, ScheduleChangeType

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

_LOGGER = logging.getLogger(__name__)

HOLIDAY_SCHEDULE_ID = 8
FIXED_HOLIDAYS = frozenset(
    {(1, 1), (1, 6), (4, 25), (5, 1), (6, 2), (8, 15), (11, 1), (12, 8), (12, 25), (12, 26)}
)


def valid_custom_holidays(values: Iterable[str]) -> bool:
    """Accept real recurring dates in MM-DD format, including February 29."""
    for value in values:
        try:
            if date.fromisoformat(f"2000-{value}").isoformat()[5:] != value:
                return False
        except ValueError:
            return False
    return True


def station_holidays(
    hub_options: Mapping[str, Any], station_options: Mapping[str, Any]
) -> frozenset[str]:
    """Combine the dates declared on the Hub and this station."""
    return frozenset(hub_options.get(CONF_CUSTOM_HOLIDAYS, ())).union(
        station_options.get(CONF_CUSTOM_HOLIDAYS, ())
    )


def is_italian_holiday(check_date: date) -> bool:
    """Check if a date is an Italian national public holiday."""
    if (check_date.month, check_date.day) in FIXED_HOLIDAYS:
        return True

    # Saint Francis of Assisi national holiday (Italian Law 151/2025, effective 2026).
    if check_date.year >= 2026 and (check_date.month, check_date.day) == (10, 4):
        return True

    easter = _compute_easter(check_date.year)
    return check_date in (easter, easter + timedelta(days=1))


@lru_cache(maxsize=16)
def _compute_easter(year: int) -> date:
    """Compute Easter Sunday using the Anonymous Gregorian algorithm."""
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
    weekday_offset = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * weekday_offset) // 451
    month = (h + weekday_offset - 7 * m + 114) // 31
    day = ((h + weekday_offset - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _is_24_hour_end(raw: object) -> bool:
    """Return whether a raw closing time string explicitly denotes 24:00."""
    if not isinstance(raw, str):
        return False
    cleaned = raw.strip()
    return cleaned in {"24", "24:", "24.", "24:0", "24:00", "24:00:00", "24.0", "24.00"}


def _parse_time(time_str: str | None) -> time | None:
    """Parse time strings used by the opening-hours API payload."""
    if not time_str:
        return None

    try:
        time_str_clean = str(time_str).strip()
        if ":" in time_str_clean:
            parts = time_str_clean.split(":")
            if len(parts) not in (2, 3):
                raise ValueError(f"Invalid time format: {time_str_clean}")
            hour = int(parts[0])
            minute = int(parts[1])
            second = int(parts[2]) if len(parts) == 3 else 0
            if hour == 24 and minute == 0 and second == 0:
                return time(0, 0)
            return time(hour, minute, second)
        if "." in time_str_clean:
            hour_str, minute_str = time_str_clean.split(".")
            hour = int(hour_str)
            minute = int(minute_str) if minute_str else 0
            if hour == 24 and minute == 0:
                return time(0, 0)
            return time(hour, minute)

        hour = int(time_str_clean)
        return time(0 if hour == 24 else hour, 0)
    except (TypeError, ValueError) as err:
        _LOGGER.warning("Failed to parse time string '%s': %s", time_str, err)
        return None


def is_self_service_h24_row(schedule: Mapping[str, Any] | None) -> bool:
    """Recognize MIMIT's always-available self-service on staffed closure days."""
    return bool(schedule and schedule.get("flagChiusura") and schedule.get("flagSelf"))


def _has_reported_schedule_row(day: Mapping[str, Any]) -> bool:
    """Return whether a schedule row declares closure, H24, or at least one time window."""
    if day.get("flagNonComunicato"):
        return False
    if day.get("flagChiusura") or day.get("flagH24"):
        return True
    if day.get("flagOrarioContinuato"):
        return bool(
            day.get("oraAperturaOrarioContinuato") and day.get("oraChiusuraOrarioContinuato")
        )
    return bool(
        (day.get("oraAperturaMattina") and day.get("oraChiusuraMattina"))
        or (day.get("oraAperturaPomeriggio") and day.get("oraChiusuraPomeriggio"))
    )


def has_valid_opening_hours(data: Mapping[str, Any] | None) -> bool:
    """Check if opening hours data contains valid schedule information."""
    if not data:
        return False

    for day in data.get("opening_hours", []):
        if day.get("flagChiusura") or day.get("flagNonComunicato"):
            continue
        if day.get("flagH24"):
            return True
        if day.get("flagOrarioContinuato"):
            if day.get("oraAperturaOrarioContinuato") and day.get("oraChiusuraOrarioContinuato"):
                return True
            continue
        if (day.get("oraAperturaMattina") and day.get("oraChiusuraMattina")) or (
            day.get("oraAperturaPomeriggio") and day.get("oraChiusuraPomeriggio")
        ):
            return True
    return False


def _index_opening_hours(opening_hours: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """Map weekday IDs (1..8) to their first schedule row."""
    indexed: dict[int, dict[str, Any]] = {}
    for day in opening_hours:
        day_id = day.get("giornoSettimanaId")
        if isinstance(day_id, int) and not isinstance(day_id, bool) and day_id not in indexed:
            indexed[day_id] = day
    return indexed


def find_schedule_for_day(
    opening_hours: list[dict[str, Any]],
    weekday: int,
    check_date: date,
    custom_holidays: frozenset[str] = frozenset(),
    *,
    by_day_id: Mapping[int, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Find the schedule entry for a given weekday, considering holidays."""
    lookup = by_day_id if by_day_id is not None else _index_opening_hours(opening_hours)
    if check_date.isoformat()[5:] in custom_holidays or is_italian_holiday(check_date):
        holiday = lookup.get(HOLIDAY_SCHEDULE_ID)
        if holiday is not None and _has_reported_schedule_row(holiday):
            return holiday
        sunday = lookup.get(7)
        if sunday is not None and not sunday.get("flagNonComunicato"):
            return sunday

    return lookup.get(weekday)


def is_self_service_h24_for_date(
    opening_hours: list[dict[str, Any]],
    check_date: date,
    custom_holidays: frozenset[str] = frozenset(),
) -> bool:
    """Return whether the station offers 24/7 self-service on a staffed closure day."""
    if not opening_hours:
        return False
    schedule = find_schedule_for_day(
        opening_hours, check_date.isoweekday(), check_date, custom_holidays
    )
    return is_self_service_h24_row(schedule)


def _to_comparable(value: datetime) -> datetime:
    """Normalize tz-aware datetimes to UTC so DST fold comparisons reflect elapsed time."""
    return value.astimezone(UTC) if value.tzinfo is not None else value


def schedule_intervals_for_date(
    schedule: dict[str, Any] | None,
    local_date: date,
    timezone: tzinfo | None,
) -> list[tuple[datetime, datetime]]:
    """Convert one schedule row into local, date-aware opening intervals."""
    if not schedule or schedule.get("flagChiusura") or schedule.get("flagNonComunicato"):
        return []

    day_start = datetime.combine(local_date, time.min, timezone)
    if schedule.get("flagH24"):
        return [(day_start, datetime.combine(local_date + timedelta(days=1), time.min, timezone))]

    pairs = (
        (("oraAperturaOrarioContinuato", "oraChiusuraOrarioContinuato"),)
        if schedule.get("flagOrarioContinuato")
        else (
            ("oraAperturaMattina", "oraChiusuraMattina"),
            ("oraAperturaPomeriggio", "oraChiusuraPomeriggio"),
        )
    )
    intervals: list[tuple[datetime, datetime]] = []
    for open_key, close_key in pairs:
        raw_open = schedule.get(open_key)
        raw_close = schedule.get(close_key)
        open_time = _parse_time(raw_open)
        close_time = _parse_time(raw_close)
        if open_time is None or close_time is None:
            continue
        # Ignore empty 00:00-00:00 form placeholders; allow explicit 00:00-24:00 windows.
        if open_time == time.min and close_time == time.min and not _is_24_hour_end(raw_close):
            continue
        opens_at = datetime.combine(local_date, open_time, timezone)
        close_date = local_date + timedelta(days=close_time <= open_time)
        closes_at = datetime.combine(close_date, close_time, timezone)
        intervals.append((opens_at, closes_at))
    return intervals


def compute_next_change(
    opening_hours: list[dict[str, Any]],
    now: datetime,
    custom_holidays: frozenset[str] = frozenset(),
) -> tuple[ScheduleChangeType, datetime | None]:
    """Find the next opening or closing transition."""
    if not opening_hours:
        return ScheduleChangeType.NO_SCHEDULE, None

    by_day_id = _index_opening_hours(opening_hours)
    intervals: list[tuple[datetime, datetime]] = []
    for day_offset in range(-1, 8):
        local_date = now.date() + timedelta(days=day_offset)
        schedule = find_schedule_for_day(
            opening_hours,
            local_date.weekday() + 1,
            local_date,
            custom_holidays,
            by_day_id=by_day_id,
        )
        intervals.extend(schedule_intervals_for_date(schedule, local_date, now.tzinfo))

    merged: list[list[datetime]] = []
    for opens_at, closes_at in sorted(
        intervals, key=lambda pair: (_to_comparable(pair[0]), _to_comparable(pair[1]))
    ):
        if merged and _to_comparable(opens_at) <= _to_comparable(merged[-1][1]):
            if _to_comparable(closes_at) > _to_comparable(merged[-1][1]):
                merged[-1][1] = closes_at
        else:
            merged.append([opens_at, closes_at])

    horizon_end = _to_comparable(
        datetime.combine(
            now.date() + timedelta(days=8),
            time.min,
            now.tzinfo,
        )
    )
    now_cmp = _to_comparable(now)
    for opens_at, closes_at in merged:
        opens_cmp = _to_comparable(opens_at)
        closes_cmp = _to_comparable(closes_at)
        if opens_cmp <= now_cmp < closes_cmp:
            if closes_cmp >= horizon_end:
                return ScheduleChangeType.ALWAYS_OPEN, None
            return ScheduleChangeType.CLOSES_AT, closes_at
        if opens_cmp > now_cmp:
            return ScheduleChangeType.OPENS_AT, opens_at
    return ScheduleChangeType.NO_OPENING, None


def is_station_open(
    opening_hours: list[dict[str, Any]],
    now: datetime,
    custom_holidays: frozenset[str] = frozenset(),
) -> bool:
    """Return whether the station is open, including intervals from yesterday."""
    if not opening_hours:
        return False

    by_day_id = _index_opening_hours(opening_hours)
    now_cmp = _to_comparable(now)
    for day_offset in (-1, 0):
        local_date = now.date() + timedelta(days=day_offset)
        schedule = find_schedule_for_day(
            opening_hours,
            local_date.weekday() + 1,
            local_date,
            custom_holidays,
            by_day_id=by_day_id,
        )
        if any(
            _to_comparable(opens_at) <= now_cmp < _to_comparable(closes_at)
            for opens_at, closes_at in schedule_intervals_for_date(schedule, local_date, now.tzinfo)
        ):
            return True
    return False
