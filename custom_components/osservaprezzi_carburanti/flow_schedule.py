"""Fields and validation shared by hub and station schedule forms."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CRON_EXPRESSION,
    CONF_PRICE_STALE_HOURS,
    CONF_TRACKED_FUELS,
    CONF_TRACKED_SERVICE_MODES,
    DEFAULT_CRON_EXPRESSION,
    PRICE_STALE_HOUR_OPTIONS,
    ServiceMode,
)
from .schema import flow_schema as vol

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime

    from .options_helpers import StationOptions

CONF_REFRESH_SCHEDULE = "refresh_schedule"
REFRESH_SCHEDULES = {
    "daily": DEFAULT_CRON_EXPRESSION,
    "twice_daily": "30 7,19 * * *",
    "every_six_hours": "0 */6 * * *",
    "weekdays": "0 8 * * 1-5",
}


def _format_datetime(value: datetime | None) -> str:
    """Format a timestamp in the Home Assistant local timezone."""
    return dt_util.as_local(value).strftime("%Y-%m-%d %H:%M %Z") if value else "—"


def validate_schedule_options(user_input: Mapping[str, Any]) -> tuple[str, int, dict[str, str]]:
    """Read the selected schedule and validate the stale price threshold."""
    errors: dict[str, str] = {}
    schedule = user_input[CONF_REFRESH_SCHEDULE]
    try:
        stale_hours = int(user_input[CONF_PRICE_STALE_HOURS])
    except TypeError, ValueError:
        stale_hours = 0
    if stale_hours not in PRICE_STALE_HOUR_OPTIONS:
        errors[CONF_PRICE_STALE_HOURS] = "invalid_stale_hours"
    if schedule != "custom" and schedule not in REFRESH_SCHEDULES:
        errors[CONF_REFRESH_SCHEDULE] = "invalid_schedule"
    return schedule, stale_hours, errors


def schedule_options(current: StationOptions, fuel_options: list[str]) -> dict[Any, Any]:
    """Build the common schedule and tracked-price fields."""
    current_schedule = next(
        (key for key, cron in REFRESH_SCHEDULES.items() if cron == current.cron_expression),
        "custom",
    )
    return {
        vol.Required(CONF_REFRESH_SCHEDULE, default=current_schedule): SelectSelector(
            SelectSelectorConfig(
                options=[*REFRESH_SCHEDULES, "custom"],
                translation_key="refresh_schedule",
            )
        ),
        vol.Required(CONF_PRICE_STALE_HOURS, default=str(current.stale_hours)): SelectSelector(
            SelectSelectorConfig(
                options=[str(hours) for hours in PRICE_STALE_HOUR_OPTIONS],
                translation_key="price_stale_hours",
            )
        ),
        vol.Optional(CONF_TRACKED_FUELS, default=current.tracked_fuels): SelectSelector(
            SelectSelectorConfig(options=fuel_options, multiple=True, custom_value=True)
        ),
        vol.Optional(
            CONF_TRACKED_SERVICE_MODES, default=current.tracked_service_modes
        ): SelectSelector(
            SelectSelectorConfig(
                options=[ServiceMode.SELF.value, ServiceMode.SERVED.value],
                multiple=True,
                translation_key="service_mode",
            )
        ),
    }


def custom_cron_form(
    user_input: Mapping[str, Any] | None, current_cron: str, validate: Callable[[str], bool]
) -> tuple[str | None, vol.Schema, dict[str, str]]:
    """Validate the submitted expression and build the custom schedule field."""
    schema = vol.Schema({vol.Required(CONF_CRON_EXPRESSION, default=current_cron): str})
    if user_input is None:
        return None, schema, {}
    cron = user_input[CONF_CRON_EXPRESSION].strip()
    if validate(cron):
        return cron, schema, {}
    return None, schema, {CONF_CRON_EXPRESSION: "invalid_cron_expression"}
