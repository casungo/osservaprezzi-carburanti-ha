"""Device actions for individual stations."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.device_automation.exceptions import InvalidDeviceAutomationConfig
from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN, SERVICE_REFRESH_PRICES
from .entity import station_id_for_device

if TYPE_CHECKING:
    from homeassistant.core import Context, HomeAssistant
    from homeassistant.helpers.typing import ConfigType

if (MAJOR_VERSION, MINOR_VERSION) >= (2026, 10):
    import probatio as vol
else:
    import voluptuous as vol  # type: ignore[no-redef]

ACTION_SCHEMA = cv.DEVICE_ACTION_BASE_SCHEMA.extend({vol.Required("type"): SERVICE_REFRESH_PRICES})


async def async_get_actions(hass: HomeAssistant, device_id: str) -> list[dict[str, str]]:
    """List the refresh action for a station device."""
    if station_id_for_device(hass, device_id) is None:
        return []
    return [{"device_id": device_id, "domain": DOMAIN, "type": SERVICE_REFRESH_PRICES}]


async def async_call_action_from_config(
    hass: HomeAssistant,
    config: ConfigType,
    variables: dict[str, Any],
    context: Context | None,
) -> None:
    """Refresh the station through the integration action."""
    device_id = config["device_id"]
    if (station_id := station_id_for_device(hass, device_id)) is None:
        raise InvalidDeviceAutomationConfig(f"Station device {device_id} not found")
    await hass.services.async_call(
        DOMAIN,
        SERVICE_REFRESH_PRICES,
        {"station_ids": [station_id]},
        blocking=True,
        context=context,
    )
