"""Device conditions for station opening hours, price freshness and services."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import selector
from homeassistant.util import dt as dt_util

from .binary_sensor import SERVICE_BINARY_SENSOR_DESCRIPTIONS
from .const import DOMAIN
from .data_helpers import is_fuel_tracked, parse_fuel_key
from .entity import _get_available_service_ids, station_id_for_device
from .options_helpers import effective_station_options
from .price_metadata import finite_price, price_stale_at
from .schedule import has_valid_opening_hours, is_station_open, station_holidays

if TYPE_CHECKING:
    from homeassistant.helpers.condition import ConditionCheckerType
    from homeassistant.helpers.typing import ConfigType, TemplateVarsType

    from .coordinator import CarburantiDataUpdateCoordinator
    from .runtime import OsservaprezziConfigEntry

if (MAJOR_VERSION, MINOR_VERSION) >= (2026, 10):
    import probatio as vol
else:
    import voluptuous as vol  # type: ignore[no-redef]

_OPENING_CONDITIONS = {"is_open": True, "is_closed": False}
_PRICE_CONDITIONS = ("is_price_stale", "has_fresh_prices")
_SERVICE_IDS = {
    description.translation_key: description.key
    for description in SERVICE_BINARY_SENSOR_DESCRIPTIONS
    if description.translation_key is not None
}
_SERVICE_FIELD = {
    vol.Required("service"): selector.SelectSelector(
        selector.SelectSelectorConfig(options=list(_SERVICE_IDS), translation_key="station_service")
    )
}
_CONDITION_TYPES = (*_OPENING_CONDITIONS, *_PRICE_CONDITIONS, "has_service")

CONDITION_SCHEMA = vol.Any(
    cv.DEVICE_CONDITION_BASE_SCHEMA.extend({vol.Required("type"): vol.In(_CONDITION_TYPES[:-1])}),
    cv.DEVICE_CONDITION_BASE_SCHEMA.extend({vol.Required("type"): "has_service", **_SERVICE_FIELD}),
)


async def async_get_conditions(hass: HomeAssistant, device_id: str) -> list[dict[str, str]]:
    """List the conditions supported by a station device."""
    if station_id_for_device(hass, device_id) is None:
        return []
    return [
        {"condition": "device", "domain": DOMAIN, "device_id": device_id, "type": condition_type}
        for condition_type in _CONDITION_TYPES
    ]


async def async_get_condition_capabilities(
    hass: HomeAssistant, config: ConfigType
) -> dict[str, vol.Schema]:
    """Expose the station service selector."""
    if config["type"] != "has_service":
        return {}
    return {"extra_fields": vol.Schema(_SERVICE_FIELD)}


def _has_prices(coordinator: CarburantiDataUpdateCoordinator, condition_type: str) -> bool:
    """Check tracked valid prices against the station's freshness threshold."""
    if coordinator.data is None:
        return False
    station_options = effective_station_options(coordinator.config_entry, coordinator.subentry)
    stale_hours = int(station_options.stale_hours)
    tracked_fuels, tracked_modes = station_options.fuel_filters()
    now = dt_util.now()
    deadlines = [
        price_stale_at(fuel.get("last_update"), stale_hours)
        for key, fuel in coordinator.data.get("fuels", {}).items()
        if isinstance(key, str)
        and isinstance(fuel, dict)
        and is_fuel_tracked(*parse_fuel_key(key), tracked_fuels, tracked_modes)
        and (price := finite_price(fuel.get("price"))) is not None
        and price > 0
    ]
    if condition_type == "is_price_stale":
        return any(deadline is not None and now >= deadline for deadline in deadlines)
    return bool(deadlines) and all(
        deadline is not None and now < deadline for deadline in deadlines
    )


@callback
def async_condition_from_config(hass: HomeAssistant, config: ConfigType) -> ConditionCheckerType:
    """Build a condition that reads the currently loaded station."""
    device_id = config["device_id"]
    condition_type = config["type"]

    @callback
    def check_station(hass: HomeAssistant, variables: TemplateVarsType = None) -> bool:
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
                if data is None:
                    return False
                if condition_type == "has_service":
                    return _SERVICE_IDS[config["service"]] in _get_available_service_ids(
                        data.get("services", [])
                    )
                if condition_type in _PRICE_CONDITIONS:
                    return _has_prices(station.coordinator, condition_type)
                return (
                    has_valid_opening_hours(data)
                    and is_station_open(
                        data["opening_hours"],
                        dt_util.now(),
                        station_holidays(
                            station.coordinator.config_entry.options,
                            station.coordinator.subentry.data,
                        ),
                    )
                    == _OPENING_CONDITIONS[condition_type]
                )
        return False

    return check_station
