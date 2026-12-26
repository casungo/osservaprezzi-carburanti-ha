"""Tests for cron expression validation and interval checks."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.osservaprezzi_carburanti.cron_helper import (
    cron_has_short_interval,
    get_next_run_time,
    validate_cron_expression,
)


def test_validate_cron_expression_accepts_valid_and_rejects_invalid() -> None:
    assert validate_cron_expression("0 8 * * *") is True
    assert validate_cron_expression("*/30 * * * *") is True
    assert validate_cron_expression("not a cron") is False
    assert validate_cron_expression("99 99 * * *") is False
    assert validate_cron_expression("") is False


def test_cron_has_short_interval_detects_intraday_and_midnight_wraps() -> None:
    # Intraday short interval (30 min < 60 min)
    assert cron_has_short_interval("0,30 8 * * *", timedelta(minutes=60)) is True
    # Safe daily interval (24h >= 60 min)
    assert cron_has_short_interval("0 8 * * *", timedelta(minutes=60)) is False
    # Midnight wrap on consecutive days (23:30 -> 00:10 = 40 min < 60 min)
    assert cron_has_short_interval("30 23 * * *", timedelta(minutes=60)) is False
    assert cron_has_short_interval("0 0,23 * * *", timedelta(minutes=90)) is True
    # Midnight wrap on non-consecutive days (Mon & Wed: 23:00 Mon -> 00:00 Wed is 25h)
    assert cron_has_short_interval("0 0,23 * * 1,3", timedelta(minutes=90)) is False
    # Fast template check for non-consecutive vs consecutive days and year/leap boundaries
    assert cron_has_short_interval("0,55 0,23 * * 1,3,5", timedelta(minutes=15)) is False
    assert cron_has_short_interval("0,55 0,23 * * 5,6", timedelta(minutes=15)) is True
    assert cron_has_short_interval("0,55 0,23 28,29 2 *", timedelta(minutes=15)) is True
    assert cron_has_short_interval("0,55 0,23 31 12 *", timedelta(minutes=15)) is False


def test_get_next_run_time_respects_base_time_and_default() -> None:
    base = datetime(2026, 12, 18, 7, 30, tzinfo=UTC)
    assert get_next_run_time("0 8 * * *", base) == datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
    assert isinstance(get_next_run_time("0 8 * * *"), datetime)
