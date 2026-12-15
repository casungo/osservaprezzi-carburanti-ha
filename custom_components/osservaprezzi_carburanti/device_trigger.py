"""Device triggers for station price changes."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.device_automation import DEVICE_TRIGGER_BASE_SCHEMA
from homeassistant.components.device_automation.exceptions import InvalidDeviceAutomationConfig
from homeassistant.components.homeassistant.triggers import event as event_trigger

from .const import DOMAIN, EVENT_PRICE_CHANGED, PriceDirection
from .entity import station_id_for_device
from .schema import automation_schema as vol

if TYPE_CHECKING:
    from homeassistant.core import CALLBACK_TYPE, HomeAssistant
    from homeassistant.helpers.trigger import TriggerActionType, TriggerInfo
    from homeassistant.helpers.typing import ConfigType

_PRICE_DIRECTIONS = {
    "price_changed": None,
    "price_decreased": PriceDirection.DOWN,
    "price_increased": PriceDirection.UP,
}

TRIGGER_SCHEMA = DEVICE_TRIGGER_BASE_SCHEMA.extend(
    {vol.Required("type"): vol.In(_PRICE_DIRECTIONS)}
)


async def async_get_triggers(hass: HomeAssistant, device_id: str) -> list[dict[str, str]]:
    """List price triggers for a station device."""
    if station_id_for_device(hass, device_id) is None:
        return []
    return [
        {"platform": "device", "domain": DOMAIN, "device_id": device_id, "type": trigger_type}
        for trigger_type in _PRICE_DIRECTIONS
    ]


async def async_attach_trigger(
    hass: HomeAssistant, config: ConfigType, action: TriggerActionType, trigger_info: TriggerInfo
) -> CALLBACK_TYPE:
    """Forward matching price events with their payload and context."""
    device_id = config["device_id"]
    station_id = station_id_for_device(hass, device_id)
    if station_id is None:
        raise InvalidDeviceAutomationConfig(f"Station device {device_id} not found")

    event_data = {"station_id": station_id}
    if (direction := _PRICE_DIRECTIONS[config["type"]]) is not None:
        event_data["direction"] = direction

    event_config = event_trigger.TRIGGER_SCHEMA(
        {"platform": "event", "event_type": EVENT_PRICE_CHANGED, "event_data": event_data}
    )
    return await event_trigger.async_attach_trigger(
        hass, event_config, action, trigger_info, platform_type="device"
    )
