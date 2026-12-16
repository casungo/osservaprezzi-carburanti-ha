from __future__ import annotations

from datetime import UTC, datetime, timedelta
from itertools import pairwise

from cronsim import CronSim
from cronsim import CronSimError as CronSimError

from homeassistant.util import dt as dt_util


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

    # A Gregorian calendar repeats every 400 years. Iterate at most one run per day.
    midnight = CronSim("0 0 0 " + " ".join(cron.parts[3:]), datetime(2000, 1, 1, tzinfo=UTC))
    for day in midnight:
        if day.year >= 2400:
            break
        previous = day.date() - timedelta(days=1)
        if previous.month in cron.months and cron.match_day(previous):
            return True
    return False


def get_next_run_time(cron_expr: str, base_time: datetime | None = None) -> datetime:
    """Get the next run time for a cron expression."""
    if base_time is None:
        base_time = dt_util.now()

    cron = CronSim(cron_expr, base_time)
    return next(cron)
