"""Device triggers for station prices and opening hours."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.device_automation import DEVICE_TRIGGER_BASE_SCHEMA
from homeassistant.components.device_automation.exceptions import InvalidDeviceAutomationConfig
from homeassistant.components.homeassistant.triggers import event as event_trigger
from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from homeassistant.helpers import selector

from .const import (
    DOMAIN,
    EVENT_PRICE_CHANGED,
    EVENT_STATION_OPENING_CHANGED,
    PriceDirection,
    ServiceMode,
)
from .data_helpers import fuel_display_name
from .entity import station_id_for_device

if TYPE_CHECKING:
    from homeassistant.core import CALLBACK_TYPE, HomeAssistant
    from homeassistant.helpers.trigger import TriggerActionType, TriggerInfo
    from homeassistant.helpers.typing import ConfigType

if (MAJOR_VERSION, MINOR_VERSION) >= (2026, 10):
    import probatio as vol
else:
    import voluptuous as vol  # type: ignore[no-redef]

_PRICE_DIRECTIONS = {
    "price_changed": None,
    "price_decreased": PriceDirection.DOWN,
    "price_increased": PriceDirection.UP,
    "reached_30d_low": PriceDirection.DOWN,
}
_OPENING_STATES = {"station_opened": True, "station_closed": False}
_PRICE_FILTERS = {
    vol.Optional("fuel"): selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=["Benzina", "Gasolio", "GPL", "Metano", "HVO", "GNL", "Blue Diesel"],
            custom_value=True,
        )
    ),
    vol.Optional("service_mode"): selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=[ServiceMode.SELF, ServiceMode.SERVED], translation_key="service_mode"
        )
    ),
}

TRIGGER_SCHEMA = DEVICE_TRIGGER_BASE_SCHEMA.extend(
    {vol.Required("type"): vol.In([*_PRICE_DIRECTIONS, *_OPENING_STATES]), **_PRICE_FILTERS}
)


async def async_get_triggers(hass: HomeAssistant, device_id: str) -> list[dict[str, str]]:
    """List price and opening-hours triggers for a station device."""
    if station_id_for_device(hass, device_id) is None:
        return []
    return [
        {"platform": "device", "domain": DOMAIN, "device_id": device_id, "type": trigger_type}
        for trigger_type in (*_PRICE_DIRECTIONS, *_OPENING_STATES)
    ]


async def async_get_trigger_capabilities(
    hass: HomeAssistant, config: ConfigType
) -> dict[str, vol.Schema]:
    """Expose optional fuel and service mode selectors for price triggers."""
    if config["type"] not in _PRICE_DIRECTIONS:
        return {}
    return {"extra_fields": vol.Schema(_PRICE_FILTERS)}


async def async_attach_trigger(
    hass: HomeAssistant, config: ConfigType, action: TriggerActionType, trigger_info: TriggerInfo
) -> CALLBACK_TYPE:
    """Forward matching station events with their payload and context."""
    device_id = config["device_id"]
    station_id = station_id_for_device(hass, device_id)
    if station_id is None:
        raise InvalidDeviceAutomationConfig(f"Station device {device_id} not found")

    trigger_type = config["type"]
    event_data: dict[str, str | bool] = {"station_id": station_id}
    if trigger_type in _OPENING_STATES:
        event_type = EVENT_STATION_OPENING_CHANGED
        event_data["is_open"] = _OPENING_STATES[trigger_type]
    else:
        event_type = EVENT_PRICE_CHANGED
        if (direction := _PRICE_DIRECTIONS[trigger_type]) is not None:
            event_data["direction"] = direction
        if trigger_type == "reached_30d_low":
            event_data["is_30d_low"] = True
        if fuel := config.get("fuel", "").strip():
            event_data["fuel_name"] = fuel_display_name(fuel)
        if service_mode := config.get("service_mode"):
            event_data["service_mode"] = service_mode

    event_config = event_trigger.TRIGGER_SCHEMA(
        {"platform": "event", "event_type": event_type, "event_data": event_data}
    )
    return await event_trigger.async_attach_trigger(
        hass, event_config, action, trigger_info, platform_type="device"
    )
