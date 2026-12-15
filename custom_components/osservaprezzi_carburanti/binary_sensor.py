from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity, BinarySensorEntityDescription
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import MATCH_ALL, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import EVENT_STATION_OPENING_CHANGED
from .coordinator import CarburantiDataUpdateCoordinator
from .entity import (
    OsservaprezziBaseEntity,
    ScheduleAwareEntity,
    _get_available_service_ids,
)
from .runtime import OsservaprezziConfigEntry
from .schedule import (
    find_schedule_for_day,
    has_valid_opening_hours,
    is_station_open,
    schedule_intervals_for_date,
)

PARALLEL_UPDATES = 0

SERVICE_BINARY_SENSOR_DESCRIPTIONS: tuple[BinarySensorEntityDescription, ...] = tuple(
    BinarySensorEntityDescription(
        key=service_id,
        translation_key=translation_key,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    )
    for service_id, translation_key in (
        ("1", "food_beverage"),
        ("2", "workshop"),
        ("3", "parking"),
        ("4", "dump_station"),
        ("5", "playground"),
        ("6", "atm"),
        ("7", "disabled_access"),
        ("8", "wifi"),
        ("9", "tire_service"),
        ("10", "car_wash"),
        ("11", "ev_charging"),
    )
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OsservaprezziConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up binary sensors for each station."""

    def setup_station(subentry_id: str, coordinator: CarburantiDataUpdateCoordinator) -> None:
        subentry = coordinator.subentry
        station_id = coordinator.station_id
        known_unique_ids: set[str] = set()

        @callback
        def _async_discover_entities() -> None:
            data = coordinator.data or {}
            entities: list[BinarySensorEntity] = []
            if (
                has_valid_opening_hours(data)
                and f"{station_id}_open_closed" not in known_unique_ids
            ):
                entities.append(StationOpenClosedBinarySensor(coordinator, subentry))
            available_service_ids = _get_available_service_ids(data.get("services", []))
            for description in SERVICE_BINARY_SENSOR_DESCRIPTIONS:
                service_id = description.key
                if (
                    service_id in available_service_ids
                    and f"{station_id}_service_{service_id}" not in known_unique_ids
                ):
                    entities.append(StationServiceBinarySensor(coordinator, subentry, description))
            if not entities:
                return
            known_unique_ids.update(
                entity._attr_unique_id for entity in entities if entity._attr_unique_id is not None
            )
            async_add_entities(entities, update_before_add=False, config_subentry_id=subentry_id)

        _async_discover_entities()
        entry.async_on_unload(coordinator.async_add_listener(_async_discover_entities))

    for subentry_id, station in entry.runtime_data.stations.items():
        setup_station(subentry_id, station.coordinator)


class StationOpenClosedBinarySensor(ScheduleAwareEntity, BinarySensorEntity):
    """Binary sensor indicating if the station is currently open."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({MATCH_ALL})
    _open: bool | None = None
    _opening_state_known = False

    def __init__(
        self, coordinator: CarburantiDataUpdateCoordinator, subentry: ConfigSubentry
    ) -> None:
        """Initialize the open/closed binary sensor."""
        super().__init__(coordinator, subentry)
        self._attr_translation_key = "station_open_closed"
        self._attr_unique_id = f"{self._station_id}_open_closed"
        self._open = self._is_currently_open()
        self._opening_state_known = self.available

    def _is_currently_open(self, now: datetime | None = None) -> bool:
        """Check if the station is currently open."""
        opening_hours = (
            self.coordinator.data.get("opening_hours", []) if self.coordinator.data else []
        )
        return is_station_open(opening_hours, now or dt_util.now())

    @callback
    def _next_transition_time(self, now: datetime | None = None) -> datetime | None:
        """Refresh today's schedule at local midnight or the next state change."""
        if not has_valid_opening_hours(self.coordinator.data):
            return None
        current = now or dt_util.now()
        next_midnight = datetime.combine(
            current.date() + timedelta(days=1), time.min, current.tzinfo
        )
        change_time = super()._next_transition_time(current)
        return min(change_time, next_midnight) if change_time is not None else next_midnight

    @callback
    def _update_opening_state(self, now: datetime | None = None) -> None:
        is_open = self._is_currently_open(now)
        was_known = self._opening_state_known
        was_open = self._open
        self._opening_state_known = self.available
        self._open = is_open
        if was_known and self._opening_state_known and was_open != is_open:
            self.hass.bus.async_fire(
                EVENT_STATION_OPENING_CHANGED, {"station_id": self._station_id, "is_open": is_open}
            )

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_opening_state()
        super()._handle_coordinator_update()

    @callback
    def _handle_time_tick(self, now: datetime) -> None:
        self._update_opening_state(dt_util.as_local(now))
        super()._handle_time_tick(now)

    @property
    def is_on(self) -> bool:
        """Return True if the station is currently open."""
        if self._open is None:
            return self._is_currently_open()
        return self._open

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return today's schedule and service availability."""
        now = dt_util.now()
        rows = self.coordinator.data.get("opening_hours", []) if self.coordinator.data else []
        schedule = find_schedule_for_day(rows, now.isoweekday(), now.date())
        result: dict[str, Any] = {
            "self_service_available": None,
            "served_available": None,
            "today_schedule": None,
            "today_schedule_status": "unavailable",
        }
        if schedule is None:
            return result
        for key, field in (
            ("self_service_available", "flagSelf"),
            ("served_available", "flagServito"),
        ):
            if schedule.get(field) is not None:
                result[key] = bool(schedule[field])
        if schedule.get("flagChiusura"):
            result["today_schedule_status"] = "closed"
        elif schedule.get("flagNonComunicato"):
            return result
        elif schedule.get("flagH24"):
            result["today_schedule"] = "24/7"
            result["today_schedule_status"] = "always_open"
        else:
            intervals = schedule_intervals_for_date(schedule, now.date(), now.tzinfo)
            if intervals:
                result["today_schedule"] = ", ".join(
                    f"{start:%H:%M}-{end:%H:%M}" for start, end in intervals
                )
                result["today_schedule_status"] = "scheduled"
        return result

    @property
    def available(self) -> bool:
        """Return True if schedule data is available."""
        return bool(super().available and has_valid_opening_hours(self.coordinator.data))


class StationServiceBinarySensor(OsservaprezziBaseEntity, BinarySensorEntity):
    """Representation of a binary sensor for a specific station service."""

    entity_description: BinarySensorEntityDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: CarburantiDataUpdateCoordinator,
        subentry: ConfigSubentry,
        description: BinarySensorEntityDescription,
    ) -> None:
        """Initialize the service binary sensor."""
        super().__init__(coordinator, subentry)
        self.entity_description = description
        self._attr_unique_id = f"{self._station_id}_service_{description.key}"

    @property
    def is_on(self) -> bool:
        """Return True if the service is available at the station."""
        if not self.coordinator.data:
            return False
        return self.entity_description.key in _get_available_service_ids(
            self.coordinator.data.get("services", [])
        )
