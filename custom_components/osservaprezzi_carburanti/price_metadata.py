"""Derived price attributes shared by entities and action responses."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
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


def _parse_price_update(last_update: object) -> datetime | None:
    """Parse a timezone-aware price update timestamp."""
    parsed = dt_util.parse_datetime(last_update) if isinstance(last_update, str) else None
    if not isinstance(parsed, datetime) or parsed.tzinfo is None:
        return None
    return parsed


def price_stale_at(last_update: object, stale_hours: int) -> datetime | None:
    """Return the first full minute beyond the staleness threshold."""
    parsed = _parse_price_update(last_update)
    if parsed is None:
        return None
    return parsed + timedelta(hours=stale_hours, minutes=1)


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
    parsed_update = _parse_price_update(last_update)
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
    }


def price_history_metadata(
    price: float | None,
    history: object,
) -> dict[str, Any]:
    """Return finite statistics for recorded prices."""
    prices: list[float] = []
    minimum: float | None = None
    for entry in history if isinstance(history, list) else []:
        if not isinstance(entry, dict) or (sample := finite_price(entry.get("price"))) is None:
            continue
        prices.append(sample)
        daily_minimum = finite_price(entry.get("min_price"))
        if daily_minimum is not None and 0 < daily_minimum < sample:
            sample = daily_minimum
        minimum = min(minimum, sample) if minimum is not None else sample
    maximum = max(prices) if prices else None
    average = round(sum(value / len(prices) for value in prices), 3) if prices else None
    current = finite_price(price)
    percentage = None
    if average and current is not None:
        difference = (current / average - 1) * 100
        if math.isfinite(difference):
            percentage = round(difference, 2)
    return {
        "min_30d": minimum,
        "max_30d": maximum,
        "avg_30d": average,
        "vs_avg_30d_pct": percentage,
        "is_30d_low": current <= minimum if current is not None and minimum is not None else None,
    }
