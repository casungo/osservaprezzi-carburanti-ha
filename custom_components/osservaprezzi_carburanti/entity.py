from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import CONF_CUSTOM_NAME, CONF_STATION_ID, DOMAIN, HUB_UNIQUE_ID, ScheduleChangeType
from .coordinator import CarburantiDataUpdateCoordinator
from .data_helpers import clean_text, normalize_brand, station_detail_url, station_display_name
from .schedule import compute_next_change, station_holidays

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime

    from homeassistant.config_entries import ConfigSubentry

_SUPPORTS_VIA_DEVICE_ID = "via_device_id" in getattr(DeviceInfo, "__annotations__", {})


def hub_device_kwargs() -> dict[str, Any]:
    """Return keyword arguments for registering the hub device."""
    return {
        "identifiers": {(DOMAIN, HUB_UNIQUE_ID)},
        "entry_type": DeviceEntryType.SERVICE,
        "manufacturer": "MIMIT",
        "model": "Osservaprezzi Carburanti",
        "translation_key": "hub",
        "configuration_url": "https://carburanti.mise.gov.it/",
    }


def hub_device_info() -> DeviceInfo:
    """Return the device info for the hub and its market summary sensors."""
    return DeviceInfo(
        identifiers={(DOMAIN, HUB_UNIQUE_ID)},
        entry_type=DeviceEntryType.SERVICE,
        manufacturer="MIMIT",
        model="Osservaprezzi Carburanti",
        translation_key="hub",
        configuration_url="https://carburanti.mise.gov.it/",
    )


@callback
def station_id_for_device(hass: HomeAssistant, device_id: str) -> str | None:
    """Resolve a station ID from the device registry."""
    device = dr.async_get(hass).async_get(device_id)
    if device is not None:
        for domain, identifier in device.identifiers:
            if domain == DOMAIN and identifier not in {HUB_UNIQUE_ID, "market_summary"}:
                return identifier
    return None


def _get_available_service_ids(services: list[Any]) -> set[str]:
    """Normalize available service ids from the API payload."""
    available_ids: set[str] = set()
    for service in services:
        if isinstance(service, dict) and service.get("id") is not None:
            available_ids.add(str(service["id"]))
        elif isinstance(service, (int, str)):
            available_ids.add(str(service))
    return available_ids


class OsservaprezziBaseEntity(CoordinatorEntity[CarburantiDataUpdateCoordinator]):
    """Shared entity helpers for this integration."""

    def __init__(
        self, coordinator: CarburantiDataUpdateCoordinator, subentry: ConfigSubentry
    ) -> None:
        """Initialize the shared entity base."""
        super().__init__(coordinator)
        self._subentry = subentry
        self._station_id = str(subentry.data[CONF_STATION_ID])

    @property
    def station_info(self) -> Mapping[str, Any]:
        """Return cached station info."""
        return self.coordinator.data.get("station_info", {}) if self.coordinator.data else {}

    @property
    def device_info(self) -> DeviceInfo:
        """Return the device info shared by all station entities."""
        station_info = self.station_info
        station_name = self._subentry.data.get(CONF_CUSTOM_NAME) or station_display_name(
            station_info, self._station_id
        )
        brand = normalize_brand(station_info.get("brand"))
        station_type = clean_text(station_info.get("station_type"))
        if (
            _SUPPORTS_VIA_DEVICE_ID
            and (hub_device_id := self.coordinator.config_entry.runtime_data.hub_device_id)
            is not None
        ):
            return DeviceInfo(
                identifiers={(DOMAIN, self._station_id)},
                serial_number=self._station_id,
                entry_type=DeviceEntryType.SERVICE,
                name=station_name,
                manufacturer=brand or None,
                model=station_type or "Fuel Station",
                configuration_url=station_detail_url(self._station_id),
                via_device_id=hub_device_id,
            )
        # Home Assistant versions before 2026.8 use the hub identifier.
        device_info = DeviceInfo(
            identifiers={(DOMAIN, self._station_id)},
            serial_number=self._station_id,
            entry_type=DeviceEntryType.SERVICE,
            name=station_name,
            manufacturer=brand or None,
            model=station_type or "Fuel Station",
            configuration_url=station_detail_url(self._station_id),
        )
        cast("dict[str, object]", device_info)["via_device"] = (DOMAIN, HUB_UNIQUE_ID)
        return device_info


class ScheduleAwareEntity(OsservaprezziBaseEntity):
    """Entity mixin for time-sensitive opening-hours sensors."""

    def __init__(
        self, coordinator: CarburantiDataUpdateCoordinator, subentry: ConfigSubentry
    ) -> None:
        """Initialize the schedule-aware entity."""
        super().__init__(coordinator, subentry)
        self._time_listener: Callable[[], None] | None = None
        self._scheduled_transition_utc: datetime | None = None

    async def async_added_to_hass(self) -> None:
        """Schedule the next opening-hours transition."""
        await super().async_added_to_hass()
        self._schedule_transition()

    @callback
    def _next_transition_time(self, now: datetime | None = None) -> datetime | None:
        """Return the next transition datetime used to arm the one-shot timer."""
        _, change_time = self._compute_next_change(now)
        return change_time

    @callback
    def _schedule_transition(self, now: datetime | None = None) -> None:
        """Replace the timer with the next transition, if one exists."""
        change_time = self._next_transition_time(now)
        target_utc = dt_util.as_utc(change_time) if change_time is not None else None
        if (
            self._time_listener is not None
            and target_utc is not None
            and target_utc == self._scheduled_transition_utc
        ):
            return
        if self._time_listener:
            self._time_listener()
            self._time_listener = None
        self._scheduled_transition_utc = target_utc
        if target_utc is not None:
            self._time_listener = async_track_point_in_utc_time(
                self.hass, self._handle_time_tick, target_utc
            )

    async def async_will_remove_from_hass(self) -> None:
        """Cancel the transition timer."""
        if self._time_listener:
            self._time_listener()
            self._time_listener = None
        self._scheduled_transition_utc = None
        await super().async_will_remove_from_hass()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Reschedule when opening hours change."""
        self._schedule_transition()
        super()._handle_coordinator_update()

    @callback
    def _handle_time_tick(self, now: datetime) -> None:
        """Update the state and schedule the following transition."""
        self._time_listener = None
        self._scheduled_transition_utc = None
        self._schedule_transition(dt_util.as_local(now))
        self.async_write_ha_state()

    def _custom_holidays(self) -> frozenset[str]:
        options = getattr(getattr(self.coordinator, "config_entry", None), "options", {})
        return station_holidays(options, getattr(getattr(self, "_subentry", None), "data", {}))

    def _compute_next_change(
        self, now: datetime | None = None
    ) -> tuple[ScheduleChangeType, datetime | None]:
        """Compute the next opening or closing time and type."""
        opening_hours = (
            self.coordinator.data.get("opening_hours", []) if self.coordinator.data else []
        )
        return compute_next_change(opening_hours, now or dt_util.now(), self._custom_holidays())
