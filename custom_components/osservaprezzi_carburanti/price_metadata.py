"""Derived price attributes shared by entities and action responses."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from statistics import mean
from typing import Any

from homeassistant.util import dt as dt_util

from .const import (
    ATTR_PRICE_DELTA,
    ATTR_PRICE_DIRECTION,
    ATTR_PRICE_IS_STALE,
    PriceDirection,
)


def finite_price(value: object) -> float | None:
    """Return a finite numeric price as float, if representable."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def parse_price_update(last_update: object) -> datetime | None:
    """Parse a timezone-aware price update timestamp."""
    parsed = dt_util.parse_datetime(last_update) if isinstance(last_update, str) else None
    if not isinstance(parsed, datetime) or parsed.tzinfo is None:
        return None
    return parsed


def price_stale_at(last_update: object, stale_hours: int) -> datetime | None:
    """Return the first full minute beyond the staleness threshold."""
    parsed = parse_price_update(last_update)
    if parsed is None:
        return None
    return parsed.astimezone(UTC) + timedelta(hours=stale_hours, minutes=1)


def price_change_percentage(price: object, reference_price: object) -> float | None:
    """Return a finite percentage change for a nonzero reference price."""
    current = finite_price(price)
    reference = finite_price(reference_price)
    if current is None or not reference:
        return None
    percentage = (current / reference - 1) * 100
    return round(percentage, 2) if math.isfinite(percentage) else None


def price_metadata(
    *,
    price: object,
    previous_price: object,
    last_update: object,
    stale_hours: int,
) -> dict[str, Any]:
    """Return derived, presentation-safe price metadata."""
    current_price = finite_price(price)
    finite_previous_price = finite_price(previous_price)
    price_delta: float | None = None
    price_direction: PriceDirection | None = None
    if current_price is not None and finite_previous_price is not None:
        delta = current_price - finite_previous_price
        direction_delta = delta
        if math.isfinite(delta):
            price_delta = round(delta, 3)
            direction_delta = price_delta
        if direction_delta > 0:
            price_direction = PriceDirection.UP
        elif direction_delta < 0:
            price_direction = PriceDirection.DOWN
        else:
            price_direction = PriceDirection.UNCHANGED
    elif current_price is not None:
        price_direction = PriceDirection.NEW

    price_is_stale: bool | None = None
    parsed_update = parse_price_update(last_update)
    if parsed_update is not None:
        age_minutes = max(
            0,
            int((dt_util.now() - parsed_update).total_seconds() / 60),
        )
        price_is_stale = age_minutes > stale_hours * 60

    return {
        ATTR_PRICE_DELTA: price_delta,
        ATTR_PRICE_DIRECTION: price_direction,
        ATTR_PRICE_IS_STALE: price_is_stale,
        "price_is_suspect": current_price is not None and not 0.30 <= current_price <= 4.00,
    }


def price_history_metadata(
    price: float | None,
    history: object,
    days: int = 30,
    *,
    today: date | None = None,
) -> dict[str, Any]:
    """Return finite statistics for recorded prices."""
    current_day = today if today is not None else dt_util.now().date()
    cutoff = current_day - timedelta(days=29)
    cutoff_7d = current_day - timedelta(days=6)
    window_start = current_day - timedelta(days=days - 1)
    prices: list[float] = []
    window_prices: list[float] = []
    dated_30d: dict[date, float] = {}
    recent_prices: dict[date, float] = {}
    weekdays: dict[int, list[float]] = {}
    minimum: float | None = None
    for entry in history if isinstance(history, list) else []:
        if not isinstance(entry, dict) or (number := finite_price(entry.get("price"))) is None:
            continue
        daily_minimum = finite_price(entry.get("min_price"))
        sample_min = (
            daily_minimum if daily_minimum is not None and 0 < daily_minimum < number else number
        )
        if "date" not in entry:
            prices.append(number)
            minimum = min(minimum, sample_min) if minimum is not None else sample_min
            continue
        raw_date = entry.get("date")
        if not isinstance(raw_date, str):
            continue
        try:
            recorded = date.fromisoformat(raw_date)
        except ValueError:
            continue
        if recorded > current_day:
            continue
        if recorded >= window_start:
            window_prices.append(number)
        if recorded >= cutoff:
            prices.append(number)
            dated_30d[recorded] = number
            minimum = min(minimum, sample_min) if minimum is not None else sample_min
            weekdays.setdefault(recorded.isoweekday(), []).append(number)
        if recorded >= cutoff_7d:
            recent_prices[recorded] = number
    maximum = max(prices) if prices else None
    average = round(sum(value / len(prices) for value in prices), 3) if prices else None
    history_days = len(dated_30d)
    average_7d = round(mean(recent_prices.values()), 3) if recent_prices else None
    current = finite_price(price)
    baseline = recent_prices[min(recent_prices)] if recent_prices else None
    delta_7d = (
        current - baseline
        if current is not None and baseline is not None and min(recent_prices) < current_day
        else None
    )
    return {
        "avg_7d": average_7d,
        "vs_avg_7d_pct": price_change_percentage(current, average_7d),
        "delta_7d": round(delta_7d, 3)
        if delta_7d is not None and math.isfinite(delta_7d)
        else None,
        "best_weekday_30d": min(weekdays, key=lambda day: (mean(weekdays[day]), day))
        if weekdays
        else None,
        **(
            {
                "min_" + str(days) + "d": min(window_prices) if window_prices else None,
                "max_" + str(days) + "d": max(window_prices) if window_prices else None,
                "avg_" + str(days) + "d": round(mean(window_prices), 3) if window_prices else None,
            }
            if days != 30
            else {}
        ),
        "min_30d": minimum,
        "max_30d": maximum,
        "avg_30d": average,
        "vs_avg_30d_pct": price_change_percentage(current, average),
        "history_days": history_days,
        "is_30d_low": current <= minimum
        if history_days >= 2 and current is not None and minimum is not None
        else None,
        "is_30d_high": current >= maximum
        if history_days >= 2 and current is not None and maximum is not None
        else None,
    }
