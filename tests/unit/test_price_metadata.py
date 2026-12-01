"""Action and entity price metadata must use the same freshness rules."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from custom_components.osservaprezzi_carburanti import price_metadata as metadata_module


@pytest.mark.parametrize(
    ("price", "previous", "delta", "direction"),
    [
        (1.8, 1.9, -0.1, "down"),
        (1.8, 1.8, 0, "unchanged"),
        (1.8, None, None, "new"),
        (None, 1.8, None, None),
        (True, 1.8, None, None),
    ],
)
def test_price_direction_and_missing_history(price, previous, delta, direction):
    result = metadata_module.price_metadata(
        price=price, previous_price=previous, last_update=None, stale_hours=24
    )
    assert result["price_delta"] == delta
    assert result["price_direction"] == direction
    assert "price_age_minutes" not in result
    assert result["price_is_stale"] is None


@pytest.mark.parametrize(
    ("price", "previous", "direction"),
    [
        (float("nan"), 1.7, None),
        (float("inf"), 1.7, None),
        (10**400, 1.7, None),
        (1.8, float("nan"), "new"),
        (1.8, float("inf"), "new"),
        (1.8, 10**400, "new"),
    ],
)
def test_invalid_numeric_prices_have_no_delta(price, previous, direction):
    result = metadata_module.price_metadata(
        price=price, previous_price=previous, last_update=None, stale_hours=24
    )

    assert result["price_delta"] is None
    assert result["price_direction"] == direction


def test_finite_prices_with_overflowing_delta_keep_direction():
    result = metadata_module.price_metadata(
        price=1.7e308,
        previous_price=-1.7e308,
        last_update=None,
        stale_hours=24,
    )

    assert result["price_delta"] is None
    assert result["price_direction"] == "up"


def test_direction_uses_rounded_delta_for_small_changes():
    result = metadata_module.price_metadata(
        price=1.80001,
        previous_price=1.8,
        last_update=None,
        stale_hours=24,
    )

    assert result["price_delta"] == 0
    assert result["price_direction"] == "unchanged"


@pytest.mark.parametrize(
    ("date", "stale"),
    [
        ("2026-10-05T07:00:00+00:00", False),
        ("2026-10-04T08:00:00+00:00", False),
        ("2026-10-04T07:59:00+00:00", True),
        ("2026-10-04T07:00:00+00:00", True),
        ("2026-10-06T08:00:00+00:00", False),
        ("invalid", None),
        ("2026-10-05T07:00:00", None),
    ],
)
def test_price_freshness_and_invalid_timestamps(monkeypatch, date, stale):
    monkeypatch.setattr(
        metadata_module.dt_util, "now", lambda: datetime(2026, 10, 5, 8, tzinfo=UTC)
    )

    def parse(value):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None

    monkeypatch.setattr(metadata_module.dt_util, "parse_datetime", parse)
    result = metadata_module.price_metadata(
        price=1.8, previous_price=1.7, last_update=date, stale_hours=24
    )
    assert result["price_is_stale"] == stale


def test_history_statistics_and_invalid_values():
    result = metadata_module.price_history_metadata(
        1.5, [{"price": 1.5}, {"price": 2.5}, {"price": None}, None]
    )
    assert result == {
        "min_30d": 1.5,
        "max_30d": 2.5,
        "avg_30d": 2.0,
        "vs_avg_30d_pct": -25.0,
        "is_30d_low": True,
    }
    assert metadata_module.price_history_metadata(1.0, [{"price": 0}])["vs_avg_30d_pct"] is None
    assert (
        metadata_module.price_history_metadata(1.7e308, [{"price": 0.001}])["vs_avg_30d_pct"]
        is None
    )
