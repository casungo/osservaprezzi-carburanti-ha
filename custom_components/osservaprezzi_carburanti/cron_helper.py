from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from itertools import pairwise

from cronsim import CronSim
from cronsim import CronSimError as CronSimError

from homeassistant.util import dt as dt_util

# All 14 unique Gregorian calendar templates: 7 non-leap (Jan 1 Mon..Sun) + 7 leap (Jan 1 Mon..Sun).
_CALENDAR_TEMPLATE_YEARS: tuple[int, ...] = (
    2001,
    2002,
    2003,
    2009,
    2010,
    2005,
    2006,
    2024,
    2008,
    2020,
    2004,
    2016,
    2000,
    2012,
)


def validate_cron_expression(cron_expr: str) -> bool:
    """Validate a cron expression using CronSim."""
    try:
        CronSim(cron_expr, dt_util.now())
        return True
    except CronSimError, TypeError, ValueError:
        return False


def cron_has_short_interval(cron_expr: str, minimum: timedelta) -> bool:
    """Check all daily intervals and the midnight gap on consecutive matching dates."""
    cron = CronSim(cron_expr, dt_util.now())
    times = sorted(
        hour * 3600 + minute * 60 + second
        for hour in cron.hours
        for minute in cron.minutes
        for second in cron.seconds
    )
    seconds = minimum.total_seconds()
    if any(after - before < seconds for before, after in pairwise(times)):
        return True
    if 86400 + times[0] - times[-1] >= seconds:
        return False

    months = cron.months
    match_day = cron.match_day
    for year in _CALENDAR_TEMPLATE_YEARS:
        for month in months:
            days_in_month = calendar.monthrange(year, month)[1]
            for day_num in range(1, days_in_month + 1):
                current = date(year, month, day_num)
                if not match_day(current):
                    continue
                previous = current - timedelta(days=1)
                if previous.month in months and match_day(previous):
                    return True
    return False


def get_next_run_time(cron_expr: str, base_time: datetime | None = None) -> datetime:
    """Get the next run time for a cron expression."""
    if base_time is None:
        base_time = dt_util.now()

    cron = CronSim(cron_expr, base_time)
    return next(cron)
