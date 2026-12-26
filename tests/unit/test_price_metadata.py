"""Action and entity price metadata must use the same freshness rules."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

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
    assert metadata_module.price_change_percentage(price, previous) == (
        round((price / previous - 1) * 100, 2)
        if isinstance(price, float) and previous is not None
        else None
    )
    assert result["price_direction"] == direction
    assert "price_age_minutes" not in result
    assert result["price_is_stale"] is None


def test_invalid_numeric_prices_have_no_delta():
    result = metadata_module.price_metadata(
        price=1.8, previous_price=10**400, last_update=None, stale_hours=24
    )

    assert result["price_delta"] is None
    assert result["price_direction"] == "new"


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
        ("2026-10-04T08:00:00+00:00", False),
        ("2026-10-04T07:59:00+00:00", True),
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


def test_history_statistics_and_invalid_values(monkeypatch):
    monkeypatch.setattr(metadata_module.dt_util, "now", lambda: datetime(2026, 10, 5, tzinfo=UTC))
    result = metadata_module.price_history_metadata(
        1.5,
        [
            {"date": "2026-10-05", "price": 1.5},
            {"date": "2026-09-28", "price": 2.5},
            {"price": None},
            None,
        ],
    )
    assert result == {
        "avg_7d": 1.5,
        "vs_avg_7d_pct": 0.0,
        "delta_7d": None,
        "best_weekday_30d": 1,
        "min_30d": 1.5,
        "max_30d": 2.5,
        "avg_30d": 2.0,
        "vs_avg_30d_pct": -25.0,
        "is_30d_low": True,
        "is_30d_high": False,
        "history_days": 2,
    }
    for price, historic_price in ((1.0, 0), (1.7e308, 0.001)):
        history = metadata_module.price_history_metadata(price, [{"price": historic_price}])
        assert history["vs_avg_30d_pct"] is None


def test_price_stale_at_uses_elapsed_time_across_spring_dst(monkeypatch):
    parsed = datetime(2026, 3, 29, 1, 30, tzinfo=ZoneInfo("Europe/Rome"))
    monkeypatch.setattr(metadata_module.dt_util, "parse_datetime", lambda value: parsed)
    assert metadata_module.price_stale_at("timestamp", 2) == datetime(
        2026, 3, 29, 2, 31, tzinfo=UTC
    )


def test_one_history_day_is_neither_a_record_high_nor_low(monkeypatch):
    monkeypatch.setattr(
        metadata_module.dt_util, "now", lambda: datetime(2026, 10, 18, 12, tzinfo=UTC)
    )
    entry = {"date": "2026-10-18", "price": 1.5}
    history = metadata_module.price_history_metadata(1.5, [entry, entry])

    assert history["history_days"] == 1
    assert history["is_30d_low"] is None
    assert history["is_30d_high"] is None


def test_history_metadata_respects_dates_and_window(monkeypatch):
    monkeypatch.setattr(
        metadata_module.dt_util, "now", lambda: datetime(2026, 6, 1, 10, tzinfo=UTC)
    )
    history = [
        {"date": "2026-06-01", "price": 1.6},
        {"date": "2026-05-31", "price": 1.7},
        {"date": "2026-05-30", "price": 1.8},
        {"date": "2026-05-20", "price": 1.9},
        {"date": "2026-04-15", "price": 2.0},
        {"date": "2026-03-01", "price": 3.0},
        {"date": "2026-06-02", "price": 9.99},
    ]
    result = metadata_module.price_history_metadata(1.55, history)
    assert result["avg_7d"] == 1.7
    assert result["delta_7d"] == -0.25
    assert result["best_weekday_30d"] == 1
    assert result["min_30d"] == 1.6
    assert result["max_30d"] == 1.9
    assert result["avg_30d"] == 1.75
    assert result["vs_avg_30d_pct"] == -11.43
    assert result["is_30d_low"] is True

    window = metadata_module.price_history_metadata(1.55, history, days=60)
    assert window["min_60d"] == 1.6
    assert window["max_60d"] == 2.0
    assert window["avg_60d"] == 1.8
    assert window["min_30d"] == 1.6


def test_window_min_max_deduplicates_dates_and_honors_intraday_extrema(monkeypatch):
    monkeypatch.setattr(
        metadata_module.dt_util, "now", lambda: datetime(2026, 6, 1, 10, tzinfo=UTC)
    )
    history = [
        {"date": "2026-06-01", "price": 1.8, "min_price": 1.5, "max_price": 2.1},
        {"date": "2026-06-01", "price": 1.8},
        {"date": "2026-05-31", "price": 1.7},
    ]
    result = metadata_module.price_history_metadata(1.8, history, days=60)
    assert result["min_30d"] == 1.5
    assert result["min_60d"] == 1.5
    assert result["max_30d"] == 2.1
    assert result["max_60d"] == 2.1
    assert result["avg_30d"] == 1.75
    assert result["avg_60d"] == 1.75

    single_day = metadata_module.price_history_metadata(1.8, [{"date": "2026-06-01", "price": 1.8}])
    assert single_day["best_weekday_30d"] is None


@pytest.mark.parametrize(
    ("fuel_name", "price", "expected_suspect"),
    [
        ("Benzina", 1.8, False),
        ("Benzina", 4.5, True),
        ("Metano", 4.5, False),
        ("Metano", 6.5, True),
        ("H2", 15.0, False),
        ("H2", 1.5, True),
    ],
)
def test_price_is_suspect_respects_fuel_unit(fuel_name, price, expected_suspect):
    result = metadata_module.price_metadata(
        price=price,
        previous_price=None,
        last_update=None,
        stale_hours=24,
        fuel_name=fuel_name,
    )
    assert result["price_is_suspect"] is expected_suspect
