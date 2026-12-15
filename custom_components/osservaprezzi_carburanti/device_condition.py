"""Device conditions for station opening hours."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.condition import ConditionCheckerType
from homeassistant.helpers.typing import ConfigType, TemplateVarsType
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .entity import station_id_for_device
from .runtime import OsservaprezziConfigEntry
from .schedule import has_valid_opening_hours, is_station_open, station_holidays

_CONDITION_TYPES = ("is_open", "is_closed")

CONDITION_SCHEMA = cv.DEVICE_CONDITION_BASE_SCHEMA.extend(
    {vol.Required("type"): vol.In(_CONDITION_TYPES)}
)


async def async_get_conditions(hass: HomeAssistant, device_id: str) -> list[dict[str, str]]:
    """List opening hours conditions for a station device."""
    if station_id_for_device(hass, device_id) is None:
        return []
    return [
        {"condition": "device", "domain": DOMAIN, "device_id": device_id, "type": condition_type}
        for condition_type in _CONDITION_TYPES
    ]


@callback
def async_condition_from_config(hass: HomeAssistant, config: ConfigType) -> ConditionCheckerType:
    """Build a condition that reads the current station opening hours."""
    device_id = config["device_id"]
    expect_open = config["type"] == "is_open"

    @callback
    def check_opening_hours(hass: HomeAssistant, variables: TemplateVarsType = None) -> bool:
        """Evaluate the condition against the loaded station."""
        station_id = station_id_for_device(hass, device_id)
        if station_id is None:
            return False

        entry: OsservaprezziConfigEntry
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            runtime = getattr(entry, "runtime_data", None)
            if runtime is None:
                continue
            for station in runtime.stations.values():
                if station.station_id != station_id:
                    continue
                data = station.coordinator.data
                return (
                    data is not None
                    and has_valid_opening_hours(data)
                    and is_station_open(
                        data["opening_hours"],
                        dt_util.now(),
                        station_holidays(
                            station.coordinator.config_entry.options,
                            station.coordinator.subentry.data,
                        ),
                    )
                    == expect_open
                )
        return False

    return check_opening_hours
