from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.const import MATCH_ALL, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from .const import EVENT_STATION_OPENING_CHANGED, HUB_UNIQUE_ID, STATION_SERVICE_KEYS
from .csv_manager import get_shared_csv_manager
from .entity import (
    OsservaprezziBaseEntity,
    ScheduleAwareEntity,
    _get_available_service_ids,
    hub_device_info,
)
from .schedule import (
    find_schedule_for_day,
    has_valid_opening_hours,
    is_italian_holiday,
    is_self_service_h24_row,
    is_station_open,
    schedule_intervals_for_date,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from homeassistant.config_entries import ConfigSubentry
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import CarburantiDataUpdateCoordinator
    from .runtime import OsservaprezziConfigEntry

PARALLEL_UPDATES = 0

SERVICE_BINARY_SENSOR_DESCRIPTIONS: tuple[BinarySensorEntityDescription, ...] = tuple(
    BinarySensorEntityDescription(
        key=service_id,
        translation_key=translation_key,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    )
    for service_id, translation_key in STATION_SERVICE_KEYS.items()
)


def _has_open_closed_schedule(data: Mapping[str, Any] | None) -> bool:
    """Recognize reported schedules even if only self-service is offered."""
    return has_valid_opening_hours(data) or any(
        _self_service_h24(row) for row in (data or {}).get("opening_hours", [])
    )


def _self_service_h24(schedule: dict[str, Any]) -> bool:
    """Recognize MIMIT's always-available self-service on staffed closure days."""
    return is_self_service_h24_row(schedule)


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
                _has_open_closed_schedule(data)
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
        async_add_entities(
            [StationUsingCachedDataBinarySensor(station.coordinator, station.coordinator.subentry)],
            config_subentry_id=subentry_id,
        )
    async_add_entities([HubCsvRegistryStaleBinarySensor()], config_subentry_id=None)


class HubCsvRegistryStaleBinarySensor(BinarySensorEntity):
    """Report a missing or expired station registry."""

    _attr_device_info = hub_device_info()
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_unique_id = f"{HUB_UNIQUE_ID}_csv_registry_stale"
    _attr_translation_key = "csv_registry_stale"
    _attr_should_poll = False
    _expiry_listener: Callable[[], None] | None = None

    @property
    def is_on(self) -> bool:
        """Return whether the registry is stale."""
        return bool(get_shared_csv_manager(self.hass).registry_status()["is_stale"])

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            get_shared_csv_manager(self.hass).async_add_listener(self._registry_changed)
        )
        self.async_on_remove(self._cancel_expiry)
        self._schedule_expiry()

    @callback
    def _cancel_expiry(self) -> None:
        if self._expiry_listener is not None:
            self._expiry_listener()
            self._expiry_listener = None

    @callback
    def _schedule_expiry(self) -> None:
        expiry = get_shared_csv_manager(self.hass).stale_at
        if expiry is not None and expiry > dt_util.now():
            self._expiry_listener = async_track_point_in_utc_time(
                self.hass, self._expiry_reached, dt_util.as_utc(expiry)
            )

    @callback
    def _registry_changed(self) -> None:
        self._cancel_expiry()
        self._schedule_expiry()
        self.async_write_ha_state()

    @callback
    def _expiry_reached(self, now: datetime) -> None:
        self._expiry_listener = None
        self.async_write_ha_state()


class StationUsingCachedDataBinarySensor(OsservaprezziBaseEntity, BinarySensorEntity):
    """Report when the coordinator is serving a cached station payload."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "using_cached_data"

    def __init__(
        self, coordinator: CarburantiDataUpdateCoordinator, subentry: ConfigSubentry
    ) -> None:
        super().__init__(coordinator, subentry)
        self._attr_unique_id = f"{self._station_id}_using_cached_data"

    @property
    def is_on(self) -> bool:
        """Return whether the latest station payload comes from cache."""
        return self.coordinator.last_refresh_from_cache

    @property
    def available(self) -> bool:
        """Require a station payload before reporting its source."""
        return super().available and self.coordinator.data is not None


def _schedule_description(schedule: dict[str, Any] | None, now: datetime) -> tuple[str, str | None]:
    """Describe the reported staffed schedule for one day."""
    if schedule is None:
        return "unavailable", None
    if schedule.get("flagChiusura"):
        return "closed", None
    if schedule.get("flagNonComunicato"):
        return "unavailable", None
    if schedule.get("flagH24"):
        return "always_open", "24/7"
    intervals = schedule_intervals_for_date(schedule, now.date(), now.tzinfo)
    if intervals:
        return "scheduled", ", ".join(f"{start:%H:%M}-{end:%H:%M}" for start, end in intervals)
    return "unavailable", None


class StationOpenClosedBinarySensor(ScheduleAwareEntity, BinarySensorEntity):
    """Binary sensor indicating if the station is currently open."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({MATCH_ALL})
    _open: bool | None = None
    _opening_state_known = False
    _cached_weekly_rows: list[dict[str, Any]] | None = None
    _cached_weekly_schedule: dict[str, dict[str, str | None]] | None = None

    def __init__(
        self, coordinator: CarburantiDataUpdateCoordinator, subentry: ConfigSubentry
    ) -> None:
        """Initialize the open/closed binary sensor."""
        super().__init__(coordinator, subentry)
        self._attr_translation_key = "station_open_closed"
        self._attr_unique_id = f"{self._station_id}_open_closed"
        self._open = self._is_currently_open()
        self._opening_state_known = self.available
        self._cached_weekly_rows = None
        self._cached_weekly_schedule = None

    def _is_currently_open(self, now: datetime | None = None) -> bool:
        """Check if the station is currently open."""
        opening_hours = (
            self.coordinator.data.get("opening_hours", []) if self.coordinator.data else []
        )
        return is_station_open(opening_hours, now or dt_util.now(), self._custom_holidays())

    @callback
    def _next_transition_time(self, now: datetime | None = None) -> datetime | None:
        """Refresh today's schedule at local midnight or the next state change."""
        if not _has_open_closed_schedule(self.coordinator.data):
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

    def _weekly_schedule(
        self, rows: list[dict[str, Any]], now: datetime
    ) -> dict[str, dict[str, str | None]]:
        """Cache the parsed weekly schedule while the opening_hours list is unchanged."""
        if self._cached_weekly_schedule is not None and rows is self._cached_weekly_rows:
            return self._cached_weekly_schedule
        by_day_id: dict[int, dict[str, Any]] = {}
        for row in rows:
            day_id = row.get("giornoSettimanaId")
            if isinstance(day_id, int) and not isinstance(day_id, bool) and day_id not in by_day_id:
                by_day_id[day_id] = row
        weekly_schedule: dict[str, dict[str, str | None]] = {}
        for day_id, day in enumerate(
            (
                "monday",
                "tuesday",
                "wednesday",
                "thursday",
                "friday",
                "saturday",
                "sunday",
                "holidays",
            ),
            start=1,
        ):
            day_status, day_hours = _schedule_description(by_day_id.get(day_id), now)
            weekly_schedule[day] = {"status": day_status, "hours": day_hours}
        self._cached_weekly_rows = rows
        self._cached_weekly_schedule = weekly_schedule
        return weekly_schedule

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return today's schedule and service availability."""
        now = dt_util.now()
        rows = self.coordinator.data.get("opening_hours", []) if self.coordinator.data else []
        custom_holidays = self._custom_holidays()
        schedule = find_schedule_for_day(rows, now.isoweekday(), now.date(), custom_holidays)
        status, hours = _schedule_description(schedule, now)
        weekly_schedule = self._weekly_schedule(rows, now)
        result: dict[str, Any] = {
            "self_service_available": None,
            "served_available": None,
            "today_schedule": hours,
            "today_schedule_status": status,
            "is_holiday_today": (
                now.date().isoformat()[5:] in custom_holidays or is_italian_holiday(now.date())
            ),
            "weekly_schedule": weekly_schedule,
            # MIMIT can report staffed closure with self-service still offered 24/7.
            "self_service_h24": schedule is not None and _self_service_h24(schedule),
        }
        if schedule is not None:
            for key, field in (
                ("self_service_available", "flagSelf"),
                ("served_available", "flagServito"),
            ):
                if schedule.get(field) is not None:
                    result[key] = bool(schedule[field])
        return result

    @property
    def available(self) -> bool:
        """Return True if schedule data is available."""
        return bool(super().available and _has_open_closed_schedule(self.coordinator.data))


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
